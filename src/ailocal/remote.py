"""Validated network gateway origins for remote clients.

Credentials must be scoped to a canonical origin before any request is made.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import policy

_ROUTING_PREFIXES = ("ANTHROPIC_", "CLAUDE", "OPENAI_", "CODEX_", "OPENCODE", "LITELLM_", "AILOCAL_")
_ROUTING_NAMES = frozenset((
    "NODE_OPTIONS", "NODE_EXTRA_CA_CERTS", "NODE_TLS_REJECT_UNAUTHORIZED", "NODE_USE_ENV_PROXY",
    "NODE_USE_SYSTEM_CA", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"))


def gateway_origin(value: str) -> str:
    """Accept a DNS or IP HTTPS origin, optionally ending in /v1.

    Reject credentials, ambiguity and URL components that could change where
    an authenticated request goes. The result never contains a path.
    """
    if not value or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in value) or "\\" in value:
        raise ValueError("gateway endpoint must be an HTTPS origin")
    try:
        parts = urlsplit(value)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise ValueError("gateway endpoint has an invalid host or port") from None
    if (parts.scheme.lower() != "https" or not host or "@" in parts.netloc
            or "?" in value or "#" in value or parts.path not in ("", "/", "/v1", "/v1/")):
        raise ValueError("gateway endpoint must be an HTTPS origin with optional /v1")
    authority_pattern = r"\[[0-9A-Fa-f:.]+\](?::[0-9]+)?" if parts.netloc.startswith("[") else r"[^:]+(?::[0-9]+)?"
    if not re.fullmatch(authority_pattern, parts.netloc):
        raise ValueError("gateway endpoint has an invalid authority")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("gateway endpoint has an invalid port")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        host = host.lower()
        labels = host.split(".")
        if (host.endswith(".") or len(host) > 253 or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in labels) or re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]*)", labels[-1])):
            raise ValueError("gateway endpoint has an invalid hostname")
        authority = host
    else:
        authority = f"[{ip.compressed}]" if ip.version == 6 else str(ip)
    if port is not None and port != 443:
        authority += f":{port}"
    return f"https://{authority}"


def validate_key(key: str) -> str:
    """Reject keys that cannot be transported safely as a bearer value."""
    if not 1 <= len(key) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise ValueError("proxy key must be a nonempty printable ASCII token without whitespace")
    return key


def client_environment() -> dict[str, str]:
    """Return the caller's environment without provider routing or credentials.

    A hosted token or proxy left in place would reach the gateway, or move the
    gateway key somewhere else.
    """
    return {name: value for name, value in os.environ.items()
            if not name.startswith(_ROUTING_PREFIXES) and name.upper() not in _ROUTING_NAMES}


def connection_path(state_root: Path) -> Path:
    """Return where a state root keeps its gateway record."""
    return Path(state_root) / "remote" / "connection.json"


def private_directory(path: Path, *, create: bool = False) -> Path:
    """Require a directory only this user can enter, creating it on request."""
    path = Path(path)
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"{path} must be a directory private to you (mode 0700)")
    return path


def write_private(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Replace a file atomically; a reader never sees a partial credential."""
    fd, temp = tempfile.mkstemp(prefix=".ailocal-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _parse_json(text: str | bytes, problem: str) -> Any:
    """Parse JSON, refusing repeated fields: parsers disagree on which wins."""
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(problem)
        return result

    try:
        return json.loads(text, object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError(problem) from None


def read_record(path: Path) -> dict[str, Any]:
    """Read an endpoint-bound connection from a private regular file."""
    path = Path(path)
    private_directory(path.parent)
    problem = f"{path} is not a valid connection record; run `ailocal teardown`, then repeat client-only setup"
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise ValueError(problem) from None
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 16384):
            raise ValueError(f"{path} must be a file private to you (mode 0600)")
        text = stream.read()
    data = _parse_json(text, problem)
    if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1
            or not isinstance(data.get("origin"), str) or not isinstance(data.get("key"), str)
            or type(data.get("private_ca")) is not bool or not isinstance(data.get("models"), dict)):
        raise ValueError(problem)
    try:
        valid = gateway_origin(data["origin"]) == data["origin"] and bool(validate_key(data["key"]))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(problem)
    return data


def ca_file(state_root: Path, record: dict[str, Any]) -> Path | None:
    """Return the saved CA copy; a missing one must not mean public trust."""
    if not record["private_ca"]:
        return None
    path = connection_path(state_root).with_name("ca.pem")
    if not path.is_file():
        raise ValueError(f"{path} is missing; repeat client-only setup with --ca-file")
    return path.absolute()


def check_state(state_root: Path, origin: str) -> None:
    """Refuse a root holding a full install or another gateway's key."""
    if policy.has_local_install(state_root):
        raise ValueError(f"{state_root} holds a full install; use separate client-only roots")
    connection = connection_path(state_root)
    if os.path.lexists(connection) and read_record(connection)["origin"] != origin:
        raise ValueError(f"{connection} is bound to another gateway; run `ailocal teardown` first")


def _read_ca(path: Path) -> bytes:
    if not path.is_file() or path.stat().st_size > 1048576:
        raise ValueError("CA bundle must be a readable public certificate file")
    pem = path.read_bytes()
    if b"PRIVATE KEY" in pem:
        raise ValueError("CA bundle must not contain private keys")
    return pem


def prepare_connection(state_root: Path, origin: str, key: str, *,
                       ca_bundle: Path | None = None) -> dict[str, dict[str, Any]]:
    """Verify a gateway, then save it; a failure leaves the saved one intact.

    Without `ca_bundle`, a repeated setup keeps the CA copy saved before.
    """
    origin, key = gateway_origin(origin), validate_key(key)
    check_state(state_root, origin)
    connection = connection_path(state_root)
    saved = None
    if ca_bundle is None and connection.exists():
        saved = ca_file(state_root, read_record(connection))
    source = ca_bundle or saved
    pem = _read_ca(Path(source)) if source else None
    models = discover_gateway(origin, key, ca_pem=pem)
    private_directory(connection.parent, create=True)
    if pem is not None:
        write_private(connection.with_name("ca.pem"), pem)
    write_private(connection, json.dumps({"version": 1, "origin": origin, "key": key,
                                          "private_ca": pem is not None, "models": models}).encode())
    return models


def _fetch_json(origin: str, key: str, path: str, ca_pem: bytes | None, timeout: float = 10) -> Any:
    """Fetch one approved gateway resource over verified HTTPS."""
    import http.client
    import ssl
    import urllib.error
    import urllib.request

    origin, key = gateway_origin(origin), validate_key(key)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req: Any, fp: Any, code: Any, msg: Any,
                             headers: Any, newurl: Any) -> None:
            return None

        def refuse(self, req: Any, fp: Any, code: Any, msg: Any, headers: Any) -> None:
            fp.close()
            raise ValueError("gateway redirect refused")

        http_error_301 = refuse
        http_error_302 = refuse
        http_error_303 = refuse
        http_error_307 = refuse
        http_error_308 = refuse

    try:
        # `cadata` must be ASCII; bundles carry UTF-8 names in their comments.
        context = ssl.create_default_context(
            cadata=None if ca_pem is None else ca_pem.decode("ascii", "ignore") or "empty")
    except (OSError, ValueError):
        raise ValueError("gateway CA bundle cannot be loaded") from None
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                            urllib.request.HTTPSHandler(context=context), NoRedirect())
        if path not in ("/v1/models", "/model/info"):
            raise ValueError("unsupported gateway resource")
        request = urllib.request.Request(origin + path)
        request.add_unredirected_header("Authorization", "Bearer " + key)
        with opener.open(request, timeout=timeout) as response:
            payload = response.read(1048577)
        if len(payload) > 1048576:
            raise ValueError("gateway model response exceeds the size limit")
        return _parse_json(payload, "gateway returned invalid JSON")
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise ValueError("gateway rejected authentication") from None
        if 300 <= exc.code < 400:
            raise ValueError("gateway redirect refused") from None
        raise ValueError(f"gateway returned HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise ValueError("gateway TLS certificate verification failed") from None
        if isinstance(exc.reason, TimeoutError):
            raise ValueError("gateway connection timed out") from None
        raise ValueError("gateway connection failed") from None
    except TimeoutError:
        raise ValueError("gateway connection timed out") from None
    except (OSError, ssl.SSLError, http.client.HTTPException):
        raise ValueError("gateway connection or TLS failed") from None


def advertised_geometry(aliases: list[str], document: Any) -> dict[str, dict[str, Any]]:
    """Validate advertised chat geometry without persisting deployments."""
    names = {"ailocal-primary", "ailocal-fast", "ailocal-cyber"}.intersection(aliases)
    if "ailocal-primary" not in names or not isinstance(document, dict) or not isinstance(document.get("data"), list):
        raise ValueError("gateway is missing primary model metadata")
    result: dict[str, dict[str, Any]] = {}
    for entry in document["data"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("model_name"), str):
            continue
        name = entry["model_name"]
        if name not in names:
            continue
        info = entry.get("model_info")
        if name in result or not isinstance(info, dict):
            raise ValueError("gateway returned conflicting model metadata")
        input_limit, output_limit = info.get("max_input_tokens"), info.get("max_output_tokens")
        tools = info.get("supports_function_calling")
        if (type(input_limit) is not int or input_limit <= 0 or type(output_limit) is not int
                or output_limit <= 0 or input_limit + output_limit > 2**31 - 1
                or type(tools) is not bool or (name == "ailocal-primary" and not tools)):
            raise ValueError("gateway returned incomplete model metadata")
        result[name] = {**policy.geometry(input_limit, output_limit), "supports_function_calling": tools}
    if set(result) != names:
        raise ValueError("gateway is missing model metadata")
    return result


def _documents(origin: str, key: str, ca_pem: bytes | None = None, timeout: float = 10) -> tuple[list[str], Any]:
    """Return the aliases this key may call and the gateway's model metadata."""
    data = _fetch_json(origin, key, "/v1/models", ca_pem, timeout)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("gateway returned an invalid model list")
    aliases = []
    for entry in data["data"]:
        alias = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", alias):
            raise ValueError("gateway returned an invalid model list")
        aliases.append(alias)
    return aliases, _fetch_json(origin, key, "/model/info", ca_pem, timeout)


def discover_gateway(origin: str, key: str, *, ca_pem: bytes | None = None) -> dict[str, dict[str, Any]]:
    """Return the chat aliases this key may use, with their limits."""
    return advertised_geometry(*_documents(origin, key, ca_pem))


def discover_peer(origin: str, key: str) -> dict[str, dict[str, Any]]:
    """Return another gateway's chat aliases and the model behind each."""
    aliases, document = _documents(origin, key, timeout=5)
    models = advertised_geometry(aliases, document)
    for entry in document["data"]:
        name = entry.get("model_name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or name not in models:
            continue
        label = entry["model_info"].get("display_name")
        if not isinstance(label, str) or not label.isprintable() or not 0 < len(label) <= 80:
            # Releases before 0.20.0 serve only the backend's own name.
            upstream = entry.get("litellm_params")
            model = upstream.get("model") if isinstance(upstream, dict) else None
            label = re.sub(r"^ollama(_chat)?/", "", str(model))
            if policy.selection_name_error(label):
                continue
        models[name]["label"] = label
    # A profile without a fast role serves that alias as a copy of the primary.
    if models.get("ailocal-fast") == models["ailocal-primary"]:
        del models["ailocal-fast"]
    return models


def _primary_limits(models: dict[str, dict[str, Any]]) -> tuple[int, int]:
    """Return the launch default's limits, which bind the whole process."""
    primary = models.get("ailocal-primary") or {}
    limits = primary.get("max_input_tokens"), primary.get("max_output")
    if any(type(value) is not int or value <= 0 for value in limits):
        raise ValueError("primary model geometry is missing; repeat client-only setup")
    return limits  # type: ignore[return-value]


def codex_arguments(origin: str, models: dict[str, dict[str, Any]]) -> list[str]:
    """Render Codex routing as overrides, which outrank every config file.

    A project's `.codex/config.toml` or a setting Codex saved cannot move the
    key. `-c` is marked deprecated but has no equal: a profile file ranks lower.
    """
    url = gateway_origin(origin) + "/v1"
    values: dict[str, str | int | bool] = {
        "model": "ailocal-primary", "model_provider": "ailocal",
        "model_context_window": _primary_limits(models)[0],
        "openai_base_url": url, "web_search": "disabled", "sandbox_mode": "workspace-write",
        "model_providers.ailocal.name": "ailocal (LiteLLM)",
        "model_providers.ailocal.base_url": url,
        "model_providers.ailocal.env_key": "AILOCAL_REMOTE_KEY",
        "model_providers.ailocal.wire_api": "responses",
        "model_providers.ailocal.stream_idle_timeout_ms": 600000,
        "shell_environment_policy.ignore_default_excludes": False,
        "shell_environment_policy.filters.AILOCAL_REMOTE_KEY": "exclude"}
    return [part for name, value in values.items() for part in ("-c", f"{name}={json.dumps(value)}")]


def claude_settings(models: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Render the settings passed on Claude's command line; they hold no key."""
    hosted = Path.home() / ".claude"
    return {"model": "ailocal-primary",
            "claudeMdExcludes": [str(hosted / "CLAUDE.md"), str(hosted / "rules") + "/**"],
            "modelPicker": {"replaceBuiltInOptions": True,
                            "options": [{"model": name, "label": name} for name in models]}}


def claude_environment(origin: str, key: str, models: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Return the routing, slots and limits for one Claude process."""
    admission, output = _primary_limits(models)
    fast = "ailocal-fast" if "ailocal-fast" in models else "ailocal-primary"
    return {**policy.CLAUDE_GATEWAY_ENV, "ANTHROPIC_BASE_URL": gateway_origin(origin), "ANTHROPIC_AUTH_TOKEN": key,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "ailocal-primary", "ANTHROPIC_DEFAULT_SONNET_MODEL": "ailocal-primary",
            "ANTHROPIC_DEFAULT_FABLE_MODEL": "ailocal-primary", "ANTHROPIC_DEFAULT_HAIKU_MODEL": fast,
            "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(admission), "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(output),
            "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1", "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST": "1"}
