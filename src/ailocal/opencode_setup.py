"""Install the tested OpenCode release and point it at the local proxy."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import opencode, policy, version_policy
from .report import ok, warn

PROVIDER = "ailocal"
#: Ollama's own list offers the same models without the profile's limits.
HIDE_OLLAMA = "-opencode.provider.ollama"


def _root() -> Path:
    return policy.ollama_runtime_root().parent / "opencode"


def binary() -> Path:
    """Return where this ailocal release keeps its OpenCode."""
    return _root() / opencode.VERSION / "opencode"


def link() -> Path:
    """Return the command's path: beside `ailocal`, so it is on PATH too."""
    found = shutil.which("ailocal")
    return (Path(found).parent if found else Path.home() / ".local" / "bin") / "opencode"


def settings_path() -> Path:
    """Return OpenCode's user settings; a dotfiles symlink stays a symlink."""
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return (Path(base) / "opencode" / "opencode.json").resolve()


def key_path() -> Path:
    return policy.state_root().absolute() / "opencode.key"


def _owned(path: Path) -> bool:
    return path.is_symlink() and path.readlink().is_relative_to(_root())


def download() -> None:
    """Install the pinned archive whole or not at all."""
    from .primitives import sha256_file
    _root().mkdir(parents=True, exist_ok=True)
    print(f"  Downloading OpenCode {opencode.VERSION}")
    with tempfile.TemporaryDirectory(prefix=".download-", dir=_root()) as folder:
        archive, staged = Path(folder) / "opencode.zip", Path(folder) / opencode.VERSION
        with urllib.request.urlopen(opencode.ARCHIVE_URL, timeout=30) as response, archive.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        if sha256_file(archive) != opencode.ARCHIVE_SHA256:
            raise ValueError("the archive does not match its pinned checksum")
        staged.mkdir()
        with zipfile.ZipFile(archive) as bundle, bundle.open("opencode") as source, \
                (staged / "opencode").open("wb") as stream:
            shutil.copyfileobj(source, stream)
        (staged / "opencode").chmod(0o755)
        os.replace(staged, binary().parent)


def install() -> bool:
    """Install and link the tested release.

    Returns:
        False when a file ailocal did not install holds the command's name.
    """
    from .primitives import sha256_file
    if not binary().is_file():
        download()
    path = link()
    # A hand-made copy of this very release is safe to replace with the link.
    if os.path.lexists(path) and not _owned(path) and not (
            path.is_file() and sha256_file(path) == sha256_file(binary())):
        return False
    if not path.is_symlink() or path.readlink() != binary():
        path.parent.mkdir(parents=True, exist_ok=True)
        staged = path.with_name(f".opencode-{os.getpid()}")
        staged.symlink_to(binary())
        os.replace(staged, path)
        ok(f"OpenCode {opencode.VERSION} installed: {path}")
    for old in _root().iterdir():
        if old != binary().parent:
            shutil.rmtree(old, ignore_errors=True)
    return True


def provider() -> dict[str, Any]:
    """Render the proxy and the active profile's limits as a provider."""
    from . import runtime
    return {"name": PROVIDER, "package": opencode.PACKAGE,
            "settings": {"baseURL": runtime.proxy_url() + "/v1", "apiKey": f"{{file:{key_path()}}}"},
            "models": opencode.model_entries(opencode.local_models())}


def _read() -> dict[str, Any]:
    path = settings_path()
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(data, dict) or not isinstance(data.get("providers", {}), dict) \
            or not isinstance(data.get("plugins", []), list):
        raise ValueError("unexpected structure")
    return data


def configured() -> bool:
    """Return whether the user's settings hold ailocal's provider."""
    try:
        return PROVIDER in _read().get("providers", {})
    except (OSError, ValueError):
        return False


def configure(*, adopt: bool) -> bool:
    """Add or refresh the provider in the user's OpenCode settings.

    The first time also sets defaults the user has not chosen. Later calls
    touch only the provider, so a changed default stays changed.

    Args:
        adopt: Allow the first change to settings that already exist.
    """
    from . import clients, remote
    path, block = settings_path(), provider()
    try:
        data = _read()
    except (OSError, ValueError):
        warn(f"{path} is not plain JSON and was left alone. Add this under \"providers\":")
        print(json.dumps({PROVIDER: block}, indent=2))
        return False
    known = data.get("providers", {})
    if PROVIDER not in known and path.exists() and not adopt:
        print(f"  {path} is yours and was not changed. To add the local models: ailocal clients opencode")
        return False
    key = clients._master_key().encode()
    if not key_path().is_file() or key_path().read_bytes() != key:
        remote.write_private(key_path(), key)
    merged = {**data, "providers": {**known, PROVIDER: block}}
    if PROVIDER not in known:
        merged = {"$schema": "https://opencode.ai/config.json", "model": f"{PROVIDER}/ailocal-primary",
                  # ailocal releases carry the tested version.
                  "update": "disable", **merged,
                  "plugins": [*(p for p in data.get("plugins", []) if p != HIDE_OLLAMA), HIDE_OLLAMA]}
    if merged != data:
        clients.backup(path)
        clients._write_json(path, merged, 2)
        ok(f"OpenCode offers the local models: {path}")
    if (chosen := merged.get("model")) != f"{PROVIDER}/ailocal-primary" and PROVIDER not in known:
        print(f"  Your default model stays {chosen}; choose ailocal-primary with /models.")
    return True


def remedy() -> str:
    """Return how to get the tested release onto PATH as `opencode`."""
    found = shutil.which("opencode")
    if not found or _owned(Path(found)):
        return "ailocal clients opencode"
    return f"{found} is not ailocal's: remove it, then run ailocal clients opencode"


def is_older(found: str) -> bool:
    """Return whether a release is older than the tested one, or unreadable."""
    version = version_policy.stable(found)
    return not version or version_policy.key(version) < version_policy.key(opencode.VERSION)


def setup(*, adopt: bool) -> bool:
    """Install and configure OpenCode; a failure leaves the proxy usable."""
    try:
        if not install():
            warn(f"{link()} is not ailocal's and was kept")
    except (OSError, ValueError) as error:
        warn(f"OpenCode {opencode.VERSION} was not installed: {error}")
    found = opencode.installed_version()
    # The settings are for the tested release; an older one may refuse them.
    if found is None or is_older(found):
        warn("OpenCode is not on PATH; its settings were not changed" if found is None else
             f"OpenCode {found or 'release unknown'} is not the tested {opencode.VERSION}; its settings were not changed")
        print(f"      → {remedy()}")
        return False
    return configure(adopt=adopt)


def refresh() -> None:
    """Bring what ailocal installed and configured to this release.

    It adds nothing: `ailocal start` also runs where OpenCode is not wanted.
    """
    if _owned(link()):
        try:
            install()
        except (OSError, ValueError) as error:
            warn(f"OpenCode stays at its current version; {opencode.VERSION} was not installed: {error}")
    if configured():
        configure(adopt=False)


def remove_unlinked() -> None:
    """Remove a client-only download, unless a full install here uses it."""
    if not _owned(link()):
        shutil.rmtree(_root(), ignore_errors=True)


def remove(dry: bool = False) -> list[str]:
    """Remove the release, the key copy and ailocal's settings."""
    verb, lines = "would remove" if dry else "removed", []
    from . import clients
    path = settings_path()
    if configured():
        data = _read()
        data["providers"].pop(PROVIDER)
        data["plugins"] = [p for p in data.get("plugins", []) if p != HIDE_OLLAMA]
        if str(data.get("model", "")).startswith(PROVIDER + "/"):
            data.pop("model")
        kept = {k: v for k, v in data.items() if v or k not in ("providers", "plugins")}
        if not dry:
            clients.backup(path)
            if kept.keys() <= {"$schema", "update"}:
                path.unlink()
            else:
                clients._write_json(path, kept, 2)
        lines.append(f"{verb} the ailocal provider from {path}")
    if _owned(link()):
        if not dry:
            link().unlink()
        lines.append(f"{verb} {link()}")
    for owned in (_root(), key_path()):
        if owned.exists():
            if not dry:
                shutil.rmtree(owned) if owned.is_dir() else owned.unlink()
            lines.append(f"{verb} {owned}")
    return lines
