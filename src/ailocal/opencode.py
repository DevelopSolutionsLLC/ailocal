"""Launch OpenCode's native LiteLLM provider with a private server."""
from __future__ import annotations

import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from . import policy
from .remote import client_environment, gateway_origin, validate_key

# Isolation depends on the CLI passing project=false to ConfigDiscovery.
# https://github.com/anomalyco/opencode/blob/v2.6.1/packages/cli/src/server-process.ts
VERSION = "2.6.1"
ARCHIVE_URL = f"https://github.com/anomalyco/opencode/releases/download/v{VERSION}/opencode-darwin-arm64.zip"
ARCHIVE_SHA256 = "9e7a7088b10584442031523d6881a105f9b8cf290ff2dab3bb1f28ee1876c7b9"
PACKAGE = "@opencode/ai/providers/openai-compatible"
#: OpenCode starts on its newest model when it cannot resolve the default one.
NEWEST = "2099-12-31"


def model_entries(models: dict[str, dict[str, Any]], *, newest: bool = False) -> dict[str, Any]:
    """Render the chat aliases with their verified limits.

    `newest` dates the primary so that OpenCode falls back to it, not online.
    """
    entries: dict[str, Any] = {}
    for name in ("ailocal-primary", "ailocal-fast", "ailocal-cyber"):
        if name not in models:
            continue
        info = models[name]
        admission, output = info.get("max_input_tokens"), info.get("max_output")
        tools = info.get("supports_function_calling")
        if (type(admission) is not int or admission <= 0 or type(output) is not int
                or output <= 0 or type(tools) is not bool):
            raise ValueError("invalid OpenCode model metadata")
        limits = policy.geometry(admission, output)
        if limits["total_context"] > 2**53 - 1:
            raise ValueError("OpenCode cannot represent the context window")
        entries[name] = {"limit": {"context": limits["total_context"],
                                   "input": admission, "output": output},
                         "capabilities": {"tools": tools}}
        if info.get("label"):
            entries[name]["name"] = policy.capability_label(name, info["label"])
    if "ailocal-primary" not in entries:
        raise ValueError("OpenCode needs ailocal-primary")
    if newest:
        entries["ailocal-primary"]["releaseDate"] = NEWEST
    return entries


def config(origin: str, models: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Render only verified geometry and restrict inference to LiteLLM."""
    local = re.fullmatch(r"http://127\.0\.0\.1:([0-9]+)", origin)
    if local:
        if not 1 <= int(local.group(1)) <= 65535:
            raise ValueError("invalid local proxy port")
    else:
        origin = gateway_origin(origin)
    entries = {"ailocal-completion": {"disabled": True}, **model_entries(models)}
    # OpenCode picks a small model by hosted family names, so it would title
    # every session on the primary.
    agents = {"title": {"model": "litellm/ailocal-fast"}} if "ailocal-fast" in entries else {}
    return {
        "agents": agents,
        "model": "litellm/ailocal-primary", "share": "disabled", "update": "disable",
        "experimental": {"litellm": True},
        "providers": {"litellm": {"package": PACKAGE,
                                  "settings": {"baseURL": origin + "/v1"}, "models": entries}},
        "policies": [
            {"action": "provider.use", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": "litellm", "effect": "allow"},
        ],
    }


def _binary() -> str | None:
    from . import opencode_setup
    owned = opencode_setup.binary()
    return str(owned) if owned.is_file() else shutil.which("opencode")


def _private_roots(root: Path) -> dict[str, str]:
    return {f"XDG_{name}_HOME": str(root / name.lower()) for name in ("CONFIG", "CACHE", "DATA", "STATE")}


def _version(binary: str, env: dict[str, str], cwd: Path) -> str:
    result = subprocess.run([binary, "--version"], env=env, capture_output=True, text=True,
                            errors="replace", timeout=10, cwd=cwd)
    return "" if result.returncode else result.stdout.strip().removeprefix("opencode v")


def installed_version() -> str | None:
    """Return the installed `opencode`'s release, "" if unknown, or None.

    `opencode --version` creates its data directories, so it gets private ones.
    """
    from . import opencode_setup
    binary = opencode_setup.command()
    if not binary:
        return None
    with tempfile.TemporaryDirectory(prefix="ailocal-opencode-") as folder:
        try:
            return _version(binary, {**os.environ, **_private_roots(Path(folder))}, Path(folder))
        except (OSError, subprocess.SubprocessError):
            return ""


def _managed_paths() -> tuple[Path, ...]:
    """Managed settings outrank inline configuration even in standalone mode."""
    if sys.platform != "darwin":
        return (Path("/etc/opencode"),)
    root = Path("/Library/Managed Preferences")
    plist = "ai.opencode.managed.plist"
    return (Path("/Library/Application Support/opencode"), root / plist,
            root / pwd.getpwuid(os.getuid()).pw_name / plist)


def _instructions(cwd: Path) -> list[str]:
    """Restore AGENTS files while project configuration stays disabled."""
    found = []
    for directory in (cwd, *cwd.parents):
        if directory == Path.home() and directory != cwd:
            break
        path = directory / "AGENTS.md"
        if path.is_file():
            text = str(path)
            if "{" in text or "}" in text or any(ord(char) < 32 for char in text):
                raise ValueError("project instruction path cannot be isolated")
            found.append(text)
        if (directory / ".git").exists():
            break
    return list(reversed(found))


@contextmanager
def _unwind_on_signal() -> Iterator[None]:
    """Turn the first termination signal into an exit that runs cleanup.

    The default action would end this process at once and leave the key in
    OpenCode's database.
    """
    def stop(number: int, _frame: object) -> None:
        for each in previous:
            signal.signal(each, _ignore)
        raise SystemExit(128 + number)

    previous = {each: signal.getsignal(each) for each in
                (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)}
    for each in previous:
        signal.signal(each, stop)
    try:
        yield
    finally:
        for each, handler in previous.items():
            signal.signal(each, handler)


def _ignore(_number: int, _frame: object) -> None:
    """Do nothing; unlike SIG_IGN, a child does not inherit this handler."""


def _supervise(command: list[str], env: dict[str, str]) -> int:
    """Run the client to its end and return a shell-style exit status."""
    # The terminal sends Ctrl-C to the client too, which decides what it means.
    signal.signal(signal.SIGINT, _ignore)
    child = subprocess.Popen(command, env=env)
    try:
        status = child.wait()
    except SystemExit as stopped:
        number = int(str(stopped.code)) - 128
        # SIGQUIT would end the client as a crash, with a macOS crash report.
        child.send_signal(signal.SIGTERM if number == signal.SIGQUIT else number)
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        raise
    return 128 - status if status < 0 else status


def launch(origin: str, key: str, models: dict[str, dict[str, Any]], argv: list[str],
           *, ca_bundle: Path | None = None) -> int:
    """Run an interactive session or a single prompt without a shared daemon."""
    document = config(origin, models)
    instructions = _instructions(Path.cwd().resolve())
    if instructions:
        document["instructions"] = instructions
    validate_key(key)
    if argv and (len(argv) != 2 or argv[0] != "run" or argv[1].startswith("-")):
        raise ValueError("OpenCode accepts no arguments or run 'prompt'")
    for path in _managed_paths():
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise ValueError("managed OpenCode configuration may override the gateway")
    binary = _binary()
    if not binary:
        raise ValueError(f"OpenCode {VERSION} is not installed; run ailocal clients opencode")
    with _unwind_on_signal(), tempfile.TemporaryDirectory(prefix="ailocal-opencode-") as folder:
        root = Path(folder)
        env = client_environment()
        env.update(_private_roots(root))
        env.update(OPENCODE_CONFIG_DIR=str(root / "config" / "opencode"),
                   OPENCODE_CONFIG_PROJECT_DISABLE="1", OPENCODE_DISABLE_CLAUDE_CODE="1",
                   OPENCODE_DISABLE_MODELS_FETCH="1", OPENCODE_CONFIG_CONTENT=json.dumps(document))
        try:
            found = _version(binary, env, root)
        except subprocess.TimeoutExpired:
            raise ValueError("OpenCode version check timed out") from None
        if found != VERSION:
            raise ValueError(f"OpenCode {VERSION} is required for verified isolation; run ailocal clients opencode")
        credential = [{"id": "cred_" + uuid.uuid4().hex, "integrationID": "litellm", "label": "ailocal",
                       "active": True, "value": {"type": "key", "key": key, "metadata": {"baseURL": origin}}}]
        try:
            imported = subprocess.run([binary, "--standalone", "auth", "import"], input=json.dumps(credential),
                                      env=env, cwd=root, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            raise ValueError("OpenCode credential import failed") from None
        if imported.returncode or "Imported 1 credential" not in imported.stderr:
            raise ValueError("OpenCode credential import failed")
        if ca_bundle is not None:
            env["NODE_EXTRA_CA_CERTS"] = str(ca_bundle.resolve(strict=True))
        return _supervise([binary, "--standalone", *argv], env)


def local_models() -> dict[str, dict[str, Any]]:
    """Return the active profile's chat aliases in the gateway's terms."""
    from . import generation

    profile = generation.load_models_yaml(policy.profile_path(policy.active_tier()))
    models: dict[str, dict[str, Any]] = {}
    for role in ("primary", "fast", "cyber"):
        if role not in profile:
            continue
        info = profile[role]
        limits = policy.geometry(info.get("context_input"), info.get("max_output"))
        if limits["max_output"] is None:
            raise ValueError("local profile is missing output geometry")
        models["ailocal-" + role] = {**limits, "supports_function_calling": True,
                                     "label": policy.model_name(info, info.get("guidance", {}))}
    return models
