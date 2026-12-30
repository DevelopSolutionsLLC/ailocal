"""Install the tested OpenCode release and point it at the local proxy."""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import opencode, policy, version_policy
from .report import ok, warn

PROVIDER = "ailocal"
#: What a new settings file starts with; settings that exist never get these.
DEFAULTS: dict[str, Any] = {
    "$schema": "https://opencode.ai/config.json", "model": f"{PROVIDER}/ailocal-primary",
    # ailocal releases carry the tested version.
    "update": "disable",
    # Ollama's own list offers the same models without the profile's limits.
    "plugins": ["-opencode.provider.ollama"],
    # OpenCode can answer from this keyless online provider without saying so.
    # An empty list is the user's choice to see it, and is kept.
    "policies": [{"action": "provider.use", "resource": "opencode", "effect": "deny"}]}


def binary() -> Path:
    """Return where this ailocal release keeps its OpenCode."""
    return policy.opencode_root() / opencode.VERSION / "opencode"


def link() -> Path:
    """Return the command's path: beside `ailocal`, so it is on PATH too."""
    found = shutil.which("ailocal")
    return (Path(found).parent if found else Path.home() / ".local" / "bin") / "opencode"


def command() -> str | None:
    """Return the `opencode` a shell runs, or ailocal's when PATH lacks it."""
    return shutil.which("opencode") or (str(link()) if link().is_file() else None)


def settings_path() -> Path:
    """Return the OpenCode settings file that ailocal edits."""
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "opencode" / "opencode.json"


def key_path() -> Path:
    return policy.state_root().absolute() / "opencode.key"


def removed_path() -> Path:
    """Return the record of the entries that removal took out."""
    return policy.state_root().absolute() / "opencode-removed.json"


def _removed() -> dict[str, Any]:
    try:
        found = json.loads(removed_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _owned(path: Path) -> bool:
    return path.is_symlink() and path.readlink().is_relative_to(policy.opencode_root())


def download() -> None:
    """Install the pinned archive whole or not at all."""
    from .primitives import sha256_file
    policy.opencode_root().mkdir(parents=True, exist_ok=True)
    print(f"  Downloading OpenCode {opencode.VERSION}")
    with tempfile.TemporaryDirectory(prefix=".download-", dir=policy.opencode_root()) as folder:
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
        shutil.rmtree(binary().parent, ignore_errors=True)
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
    for old in policy.opencode_root().iterdir():
        if old != binary().parent:
            shutil.rmtree(old, ignore_errors=True)
    return True


def host() -> str:
    """Return this Mac's own name; the network can change `gethostname`."""
    try:
        found = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"],
                               capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        found = ""
    return (found or socket.gethostname().split(".")[0]).lower()


def _provider(name: str, origin: str, models: dict[str, Any]) -> dict[str, Any]:
    return {"name": f"{PROVIDER} · {name}", "package": opencode.PACKAGE,
            "settings": {"baseURL": origin + "/v1", "apiKey": f"{{file:{key_path()}}}"}, "models": models}


def provider() -> dict[str, Any]:
    """Render the proxy and the active profile's limits as a provider."""
    from . import runtime
    return _provider(f"{host()} (this Mac)", runtime.proxy_url(),
                     opencode.model_entries(opencode.local_models(), newest=True))


def _shares_key(entry: Any) -> bool:
    """Return whether a provider reads ailocal's own key file."""
    found = entry.get("settings") if isinstance(entry, dict) else None
    return isinstance(found, dict) and found.get("apiKey") == f"{{file:{key_path()}}}"


def _written(known: dict[str, Any]) -> list[str]:
    """Return the providers that ailocal wrote for other gateways."""
    return [name for name, entry in known.items() if name != PROVIDER and _shares_key(entry)
            and str(entry.get("name")).startswith(f"{PROVIDER} · ")]


def peers(known: dict[str, Any], key: str) -> dict[str, Any]:
    """Render a provider for each other gateway in `AILOCAL_PEERS`.

    One that does not answer keeps its last entry.
    """
    from . import remote, runtime
    found: dict[str, Any] = {}
    here = host()
    for value in re.split(r"[\s,]+", runtime.env_value("AILOCAL_PEERS").strip()):
        if not value:
            continue
        # An invalid entry may hold credentials, so it is never printed.
        name = "an entry in AILOCAL_PEERS"
        try:
            origin = remote.gateway_origin(value)
            name = str(urlsplit(origin).hostname).split(".")[0]
            if name == here:
                continue
            if name in (PROVIDER, *found) or name in known and not _shares_key(known[name]):
                raise ValueError("another provider in the settings has this name")
            found[name] = _provider(name, origin, opencode.model_entries(remote.discover_peer(origin, key)))
        except ValueError as error:
            warn(f"OpenCode's models of {name} were not updated: {error}")
            if name not in found and name in _written(known):
                found[name] = known[name]
    return found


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


def _unreadable() -> bool:
    """Return whether settings that name the provider no longer parse."""
    try:
        _read()
    except OSError:
        return False
    except ValueError:
        return f'"{PROVIDER}"' in settings_path().read_text(encoding="utf-8", errors="replace")
    return False


def _write(data: dict[str, Any]) -> None:
    from . import clients
    # Resolved, so a dotfiles symlink stays a symlink.
    clients._write_json(settings_path().resolve(), data, 2)


def configure(*, adopt: bool) -> bool:
    """Add or refresh the provider in the user's OpenCode settings.

    Args:
        adopt: Allow the first change to settings that already exist.
    """
    from . import clients, remote
    path, block = settings_path(), provider()
    existing = path.exists() or path.with_suffix(".jsonc").exists()
    try:
        data = _read()
    except (OSError, ValueError):
        warn(f"{path} is not plain JSON and was left alone. Add this under \"providers\":")
        print(json.dumps({PROVIDER: block}, indent=2))
        return False
    known = data.get("providers", {})
    if PROVIDER not in known and existing and not adopt:
        print("  Your OpenCode settings were not changed. To add the local models"
              f"{' and what the removal took out' if _removed() else ''}: ailocal clients opencode")
        return False
    key = clients._master_key().encode()
    if rotated := not key_path().is_file() or key_path().read_bytes() != key:
        remote.write_private(key_path(), key)
    # Without these a reinstall reopens OpenCode's keyless online provider.
    earlier = {} if PROVIDER in known else _removed()
    gone = _written(known)
    providers = {**{k: v for k, v in known.items() if k not in gone}, **peers(known, key.decode()), PROVIDER: block}
    merged = {**({} if existing else DEFAULTS), **earlier, **data, "providers": providers}
    if merged != data:
        clients.backup(path)
        ok(f"OpenCode offers the local models: {path}")
        if earlier:
            ok(f"Put back from before the removal: {', '.join(earlier)}")
        elif PROVIDER not in known and existing:
            print(f"  Your default model is unchanged; choose {PROVIDER}/ailocal-primary with /models. "
                  "The guide shows how to block online models.")
    # A running OpenCode rereads the key only when its settings are written.
    if merged != data or rotated:
        _write(merged)
    removed_path().unlink(missing_ok=True)
    if adopt and not _online_blocked(merged):
        print("  OpenCode also lists its free online models. A session on one sends your prompts and files there;\n"
              "  the model name under the prompt is the only sign. The guide shows how to block them.")
    return True


def _online_blocked(data: dict[str, Any]) -> bool:
    rules = data.get("policies")
    return isinstance(rules, list) and any(
        isinstance(rule, dict) and rule.get("effect") == "deny" and rule.get("resource") in ("*", "opencode")
        for rule in rules)


def remedy() -> str:
    """Return how to get the tested release onto PATH as `opencode`."""
    found = command()
    if not found or _owned(Path(found)):
        return "ailocal clients opencode"
    return f"{found} is not ailocal's: remove it, then run ailocal clients opencode"


def is_older(found: str) -> bool:
    """Return whether a release is older than the tested one, or unreadable."""
    version = version_policy.stable(found)
    return not version or version_policy.key(version) < version_policy.key(opencode.VERSION)


def setup(*, adopt: bool) -> bool:
    """Install and configure OpenCode; a failure leaves the proxy usable."""
    from .checks import PASS, render
    from .checks.host import check_opencode_release
    try:
        if not install():
            warn(f"{link()} is not ailocal's and was kept")
    except (OSError, ValueError) as error:
        warn(f"OpenCode {opencode.VERSION} was not installed: {error}")
    # The settings are for the tested release; an older one may refuse them.
    if (release := check_opencode_release()).status is not PASS:
        render([release])
        return False
    return _configure_or_warn(adopt=adopt)


def _configure_or_warn(*, adopt: bool) -> bool:
    try:
        return configure(adopt=adopt)
    except (OSError, ValueError, policy.ProfileError) as error:
        warn(f"OpenCode's settings were not updated: {error}")
        return False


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
        _configure_or_warn(adopt=False)
    elif _unreadable():
        warn(f"{settings_path()} is no longer plain JSON; its {PROVIDER} provider was not updated")


def remove_unlinked() -> None:
    """Remove a client-only download, unless a full install here uses it."""
    if not _owned(link()):
        shutil.rmtree(policy.opencode_root(), ignore_errors=True)


def remove(dry: bool = False) -> list[str]:
    """Remove the release, the key copy and ailocal's settings."""
    verb, lines = "would remove" if dry else "removed", []
    from . import clients, remote
    path = settings_path()
    if configured():
        data = _read()
        gone = [*_written(data["providers"]), PROVIDER]
        for name in gone:
            data["providers"].pop(name)
        # Only a file ailocal created holds this entry beside the provider.
        created = data.get("plugins") == DEFAULTS["plugins"]
        kept = {k: v for k, v in data.items()
                if (v or k != "providers") and not (created and v == DEFAULTS.get(k))}
        if str(kept.get("model", "")).split("/")[0] in gone:
            kept.pop("model")
        taken = {k: v for k, v in data.items() if k not in kept and k != "providers"}
        if not dry:
            clients.backup(path)
            removed_path().unlink(missing_ok=True)
            if taken and (kept or path.is_symlink() or taken != DEFAULTS):
                removed_path().parent.mkdir(parents=True, exist_ok=True)
                remote.write_private(removed_path(), json.dumps(taken, indent=2).encode())
            if kept or path.is_symlink():
                _write(kept)
            else:
                path.unlink()
        lines.append(f"{verb} {', '.join(gone)} from the providers in {path}")
    elif _unreadable():
        lines.append(f"KEPT {path}: not plain JSON; delete its {PROVIDER} provider yourself")
    if _owned(link()):
        if not dry:
            link().unlink()
        lines.append(f"{verb} {link()}")
    for owned in (policy.opencode_root(), key_path()):
        if owned.exists():
            if not dry:
                shutil.rmtree(owned) if owned.is_dir() else owned.unlink()
            lines.append(f"{verb} {owned}")
    return lines
