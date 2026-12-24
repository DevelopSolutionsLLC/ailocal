"""Validated network gateway origins for remote clients.

Credentials must be scoped to a canonical origin before any request is made.
"""
from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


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


def _private_directory(path: Path) -> None:
    import os
    import stat

    directory = Path(path)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("remote connection directory must be private and owned by this user")


def read_record(path: Path) -> dict[str, Any]:
    """Read an endpoint-bound connection from a private regular file."""
    import json
    import os
    import stat

    path = Path(path)
    _private_directory(path.parent)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 16384):
            raise ValueError("remote connection file must be private and owned by this user")

        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result = {}
            for name, value in pairs:
                if name in result:
                    raise ValueError("invalid remote connection file")
                result[name] = value
            return result

        with os.fdopen(fd, "r", encoding="utf-8") as stream:
            fd = -1
            try:
                data = json.load(stream, object_pairs_hook=unique)
            except (UnicodeError, json.JSONDecodeError):
                raise ValueError("invalid remote connection file") from None
    finally:
        if fd != -1:
            os.close(fd)
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("invalid remote connection file")
    origin, key = data.get("origin"), data.get("key")
    if not isinstance(origin, str) or not isinstance(key, str) or gateway_origin(origin) != origin:
        raise ValueError("invalid remote connection file")
    validate_key(key)
    ca = data.get("ca_bundle")
    if ca is not None and (not isinstance(ca, str) or not Path(ca).is_absolute()):
        raise ValueError("invalid remote connection file")
    digest = data.get("ca_sha256")
    if ca is not None and (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
        raise ValueError("invalid remote connection file")
    if ca is None and digest is not None:
        raise ValueError("invalid remote connection file")
    models = data.get("models")
    if models is not None and not isinstance(models, dict):
        raise ValueError("invalid remote connection file")
    return data


def read_connection(path: Path) -> tuple[str, str]:
    """Read the endpoint and key without exposing other saved state."""
    data = read_record(path)
    return data["origin"], data["key"]


def write_connection(path: Path, origin: str, key: str, *, ca_bundle: Path | None = None,
                     models: dict[str, dict[str, Any]] | None = None,
                     ca_sha256: str | None = None) -> None:
    """Atomically save a credential; rotation cannot change its origin."""
    import json
    import os
    import tempfile

    path = Path(path)
    origin, key = gateway_origin(origin), validate_key(key)
    if ca_bundle is not None and not ca_bundle.is_absolute():
        raise ValueError("CA bundle path must be absolute")
    directory = path.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _private_directory(directory)
    if path.exists() or path.is_symlink():
        previous, _ = read_connection(path)
        if previous != origin:
            raise ValueError("the saved key is bound to another gateway; remove it before changing endpoint")
    fd, temp = tempfile.mkstemp(prefix=".connection-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "origin": origin, "key": key,
                       "ca_bundle": str(ca_bundle) if ca_bundle is not None else None,
                       "ca_sha256": ca_sha256, "models": models}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _fetch_json(origin: str, key: str, path: str, ca_bundle: Path | None) -> Any:
    """Fetch one approved gateway resource over verified HTTPS."""
    import http.client
    import json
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
        context = ssl.create_default_context(cafile=str(ca_bundle) if ca_bundle else None)
    except (OSError, ssl.SSLError):
        raise ValueError("gateway CA bundle cannot be loaded") from None
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                            urllib.request.HTTPSHandler(context=context), NoRedirect())
        if path not in ("/v1/models", "/model/info"):
            raise ValueError("unsupported gateway resource")
        request = urllib.request.Request(origin + path)
        request.add_unredirected_header("Authorization", "Bearer " + key)
        with opener.open(request, timeout=10) as response:
            payload = response.read(1048577)
        if len(payload) > 1048576:
            raise ValueError("gateway model response exceeds the size limit")
        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result = {}
            for name, value in pairs:
                if name in result:
                    raise ValueError("gateway returned duplicate JSON fields")
                result[name] = value
            return result

        return json.loads(payload, object_pairs_hook=unique)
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
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("gateway returned an invalid model list") from None


def discover_models(origin: str, key: str, *, ca_bundle: Path | None = None) -> list[str]:
    """Discover aliases; these alone do not establish model geometry."""
    data = _fetch_json(origin, key, "/v1/models", ca_bundle)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("gateway returned an invalid model list")
    aliases = []
    for entry in data["data"]:
        alias = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", alias):
            raise ValueError("gateway returned an invalid model list")
        aliases.append(alias)
    return aliases


def discover_geometry(origin: str, key: str, aliases: list[str], *,
                      ca_bundle: Path | None = None) -> dict[str, dict[str, Any]]:
    """Validate geometry advertised by the same authenticated gateway."""
    return advertised_geometry(aliases, _fetch_json(origin, key, "/model/info", ca_bundle))


def advertised_geometry(aliases: list[str], document: Any) -> dict[str, dict[str, Any]]:
    """Validate advertised chat geometry without persisting deployments."""
    from .policy import geometry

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
        result[name] = {**geometry(input_limit, output_limit), "supports_function_calling": tools}
    if set(result) != names:
        raise ValueError("gateway is missing model metadata")
    return result


def discover_gateway(origin: str, key: str, *, ca_bundle: Path | None = None) -> dict[str, dict[str, Any]]:
    """Discover aliases and their geometry from one authenticated gateway."""
    aliases = discover_models(origin, key, ca_bundle=ca_bundle)
    return discover_geometry(origin, key, aliases, ca_bundle=ca_bundle)


def _limits(models: dict[str, dict[str, Any]], names: list[str], field: str) -> list[int]:
    values: list[int] = []
    for name in names:
        value = models[name].get(field)
        if type(value) is not int or value <= 0:
            raise ValueError("model geometry is missing")
        values.append(value)
    return values


def codex_config(origin: str, models: dict[str, dict[str, Any]]) -> str:
    """Render an isolated Codex provider without embedding any credential."""
    import json

    origin = gateway_origin(origin)
    if "ailocal-primary" not in models:
        raise ValueError("primary model geometry is missing")
    admission = min(_limits(models, list(models), "max_input_tokens"))
    url = json.dumps(origin + "/v1")
    return ("# Generated by ailocal. Do not edit.\n"
            'model = "ailocal-primary"\n'
            'model_provider = "ailocal"\n'
            f"model_context_window = {admission}\n"
            f"openai_base_url = {url}\n"
            'web_search = "disabled"\n'
            'sandbox_mode = "workspace-write"\n'
            '\n[model_providers.ailocal]\n'
            'name = "ailocal (LiteLLM)"\n'
            f"base_url = {url}\n"
            'env_key = "AILOCAL_REMOTE_KEY"\n'
            'wire_api = "responses"\n'
            'stream_idle_timeout_ms = 600000\n'
            '\n[shell_environment_policy]\n'
            'ignore_default_excludes = false\n'
            '\n[shell_environment_policy.filters]\n'
            'AILOCAL_REMOTE_KEY = "exclude"\n')


def claude_config(models: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Render Claude settings with only gateway-advertised chat models."""
    names = [name for name in ("ailocal-primary", "ailocal-fast", "ailocal-cyber") if name in models]
    if not names or names[0] != "ailocal-primary":
        raise ValueError("primary model geometry is missing")
    admissions = _limits(models, names, "max_input_tokens")
    outputs = _limits(models, names, "max_output")
    hosted = Path.home() / ".claude"
    return {"//": "Generated by ailocal. Do not edit.", "model": "ailocal-primary",
            "claudeMdExcludes": [str(hosted / "CLAUDE.md"), str(hosted / "rules") + "/**"],
            "modelPicker": {"replaceBuiltInOptions": True,
                            "options": [{"model": name, "label": name} for name in names]},
            "env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(min(admissions)),
                    "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(min(outputs))}}


def prepare_connection(state_root: Path, origin: str, key: str, *,
                       ca_bundle: Path | None = None,
                       expected_ca_sha256: str | None = None) -> dict[str, dict[str, Any]]:
    """Validate a connection before saving it in an isolated state root."""
    origin, key = gateway_origin(origin), validate_key(key)
    state_root = Path(state_root)
    for local in ("env", "active-profile", "install-manifest.json"):
        candidate = state_root / local
        if candidate.exists() or candidate.is_symlink():
            raise ValueError("local installation state exists; use separate client-only roots")
    connection = state_root / "remote" / "connection.json"
    if connection.exists() or connection.is_symlink():
        previous, _ = read_connection(connection)
        if previous != origin:
            raise ValueError("saved credential is bound to another gateway")
    import hashlib
    import tempfile

    ca = ca_bundle.resolve(strict=True) if ca_bundle is not None else None
    digest = None
    if ca is not None:
        if not ca.is_file() or ca.stat().st_size > 1048576:
            raise ValueError("CA bundle must be a readable public certificate file")
        pem = ca.read_bytes()
        if b"PRIVATE KEY" in pem:
            raise ValueError("CA bundle must not contain private keys")
        digest = hashlib.sha256(pem).hexdigest()
        if expected_ca_sha256 is not None and digest != expected_ca_sha256:
            raise ValueError("gateway CA bundle changed; explicitly select it to renew trust")
        with tempfile.TemporaryDirectory(prefix="ailocal-ca-") as folder:
            snapshot = Path(folder) / "ca.pem"
            snapshot.write_bytes(pem)
            models = discover_gateway(origin, key, ca_bundle=snapshot)
    else:
        models = discover_gateway(origin, key)
    write_connection(connection, origin, key, ca_bundle=ca, ca_sha256=digest, models=models)
    return models


from contextlib import contextmanager  # noqa: E402
from collections.abc import Iterator  # noqa: E402


@contextmanager
def approved_ca(record: dict[str, Any]) -> Iterator[Path | None]:
    """Supply an immutable temporary copy of the approved public CA bundle."""
    import hashlib
    import hmac
    import tempfile

    source = record.get("ca_bundle")
    if source is None:
        yield None
        return
    path = Path(source)
    if not path.is_file() or path.stat().st_size > 1048576:
        raise ValueError("approved gateway CA bundle is unavailable")
    pem = path.read_bytes()
    if not hmac.compare_digest(hashlib.sha256(pem).hexdigest(), record.get("ca_sha256", "")):
        raise ValueError("gateway CA bundle changed; repeat client-only setup")
    with tempfile.TemporaryDirectory(prefix="ailocal-ca-") as folder:
        snapshot = Path(folder) / "ca.pem"
        snapshot.write_bytes(pem)
        yield snapshot
