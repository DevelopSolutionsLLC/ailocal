"""Isolated process launchers for a configured network gateway."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from typing import Any

from . import policy, remote, remote_owned


def _client_root(name: str) -> Path:
    return policy.deployed_client_root() / "remote" / name


def _safe_directory(path: Path) -> None:
    base = policy.deployed_client_root()
    if path.parent != base / "remote":
        raise ValueError("invalid client configuration root")
    for directory in (base, base / "remote", path):
        if directory.is_symlink():
            raise ValueError("client configuration root is a symlink")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        remote._private_directory(directory)


def _write_owned(path: Path, content: str) -> None:
    """Write a wrapper only if it is absent or already identical."""
    _safe_directory(path.parent)
    if path.is_symlink():
        raise ValueError("client configuration is a symlink; it was preserved")
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("client configuration is not an owned regular file")
        old = path.read_text(encoding="utf-8")
        if old == content:
            return
        raise ValueError("client configuration was edited; it was preserved")
    fd, temp = tempfile.mkstemp(prefix=".ailocal-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _args_safe(name: str, argv: list[str], models: dict[str, dict[str, Any]]) -> None:
    args = list(argv)
    if args and args[0] in ("--model", "-m"):
        if len(args) < 2 or args[1] not in models:
            raise ValueError("model is not an advertised chat alias")
        args = args[2:]
    allowed = "exec" if name == "codex" else "-p"
    if args and (len(args) != 2 or args[0] != allowed or args[1].startswith("-")):
        raise ValueError("unsupported client arguments; gateway overrides are not allowed")


def _codex_managed() -> bool:
    """Fail closed when machine-level Codex policy could change routing."""
    import sys

    if any((Path("/etc/codex") / name).exists()
           for name in ("config.toml", "requirements.toml", "managed_config.toml")):
        return True
    if sys.platform != "darwin":
        return False
    import ctypes
    import ctypes.util

    library = ctypes.util.find_library("CoreFoundation")
    if not library:
        return True
    cf = ctypes.CDLL(library)
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFPreferencesAppValueIsForced.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    cf.CFPreferencesAppValueIsForced.restype = ctypes.c_bool
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None
    app = cf.CFStringCreateWithCString(None, b"com.openai.codex", 0x08000100)
    if not app:
        return True
    try:
        for value in (b"config_toml_base64", b"requirements_toml_base64"):
            key = cf.CFStringCreateWithCString(None, value, 0x08000100)
            if not key:
                return True
            try:
                if cf.CFPreferencesAppValueIsForced(key, app):
                    return True
            finally:
                cf.CFRelease(key)
        return False
    finally:
        cf.CFRelease(app)


def _environment() -> dict[str, str]:
    allowed = ("PATH", "HOME", "TERM", "COLORTERM", "SHELL", "USER", "LANG", "LC_ALL", "TMPDIR")
    return {name: os.environ[name] for name in allowed if name in os.environ}


def _require_client_version(name: str) -> None:
    expected = {"codex": "codex-cli 0.177.4", "claude": "2.1.346 (Claude Code)"}[name]
    try:
        result = subprocess.run([name, "--version"], env=_environment(), capture_output=True,
                                text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        raise ValueError(f"{name} is unavailable") from None
    if result.returncode or result.stdout.strip() != expected:
        raise ValueError(f"{name} version is not validated for client-only isolation")


def launch(name: str, argv: list[str]) -> int:
    """Launch a client using the saved endpoint without a shell."""
    if name not in ("codex", "claude", "opencode"):
        raise ValueError("unknown remote client")
    record = remote.read_record(policy.state_root() / "remote" / "connection.json")
    with remote.approved_ca(record) as ca:
        return _launch_record(name, argv, record, ca)


def _launch_record(name: str, argv: list[str], record: dict[str, Any], ca: Path | None) -> int:
    origin, key = record["origin"], record["key"]
    saved_models = record.get("models")
    if not isinstance(saved_models, dict):
        raise ValueError("saved gateway metadata is invalid")
    if name == "opencode":
        if argv and (len(argv) != 2 or argv[0] != "run" or argv[1].startswith("-")):
            raise ValueError("OpenCode accepts no arguments or run 'prompt'")
    else:
        _args_safe(name, argv, saved_models)
    if name == "codex":
        if _codex_managed():
            raise ValueError("managed Codex settings may override the gateway")
        cwd = Path.cwd().resolve()
        for directory in (cwd, *cwd.parents):
            if directory == Path.home() and directory != cwd:
                marker = directory / ".git"
                if marker.exists() or marker.is_symlink():
                    raise ValueError("home-directory Git configuration cannot be isolated")
                break
            for filename in ("config.toml", "hooks.json"):
                project_config = directory / ".codex" / filename
                if project_config.exists() or project_config.is_symlink():
                    raise ValueError("project Codex settings may override the gateway")
            git_marker = directory / ".git"
            if git_marker.is_file():
                raise ValueError("linked worktree Codex settings cannot be isolated")
            if git_marker.exists():
                break
    if name in ("codex", "claude"):
        _require_client_version(name)
    models: dict[str, dict[str, Any]] = remote.discover_gateway(origin, key, ca_bundle=ca)
    if models != saved_models:
        raise ValueError("gateway model metadata changed; repeat client-only setup")
    if name == "opencode":
        from . import opencode
        return opencode.launch(origin, key, models, argv, ca_bundle=ca)
    root = _client_root(name)
    env = _environment()
    if name == "codex":
        _safe_directory(root)
        remote_owned.write_owned(root / "config.toml", remote.codex_config(origin, models), codex=True)
        env.update(CODEX_HOME=str(root), AILOCAL_REMOTE_KEY=key)
        if ca is not None:
            env["CODEX_CA_CERTIFICATE"] = str(ca)
        command = ["codex", *argv]
    else:
        _safe_directory(root)
        remote_owned.write_owned(root / "settings.json", json.dumps(remote.claude_config(models), indent=2) + "\n")
        fast = "ailocal-fast" if "ailocal-fast" in models else "ailocal-primary"
        env.update(CLAUDE_CONFIG_DIR=str(root), ANTHROPIC_BASE_URL=origin, ANTHROPIC_API_KEY=key,
                   ANTHROPIC_DEFAULT_OPUS_MODEL="ailocal-primary", ANTHROPIC_DEFAULT_SONNET_MODEL="ailocal-primary",
                   ANTHROPIC_DEFAULT_FABLE_MODEL="ailocal-primary", ANTHROPIC_DEFAULT_HAIKU_MODEL=fast,
                   CLAUDE_CODE_SUBPROCESS_ENV_SCRUB="1", CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST="1",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        if ca is not None:
            env["NODE_EXTRA_CA_CERTS"] = str(ca)
        command = ["claude", "--setting-sources", "user", "--strict-mcp-config", *argv]
    return subprocess.run(command, env=env, check=False).returncode
