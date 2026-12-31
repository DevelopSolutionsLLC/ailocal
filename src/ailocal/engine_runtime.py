"""Install a pinned engine release under ailocal's own root, with a receipt."""
from __future__ import annotations

import json
import os
import shutil
import tarfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

from . import policy
from .primitives import sha256_file
from .report import ok


class EngineError(RuntimeError):
    """A failed engine step, worded for the operator."""


#: Launch agents are world-readable, so the key comes from the 0600 file. One
#: key serves every local engine.
KEY = "SPLASH_API_KEY"


def wrapper(variable: str) -> str:
    """Return the shell line that hands an engine the key as `variable`."""
    return f"""\
{variable}=$(/usr/bin/sed -n 's/^{KEY}=//p' "$0")
[ -n "${variable}" ] || {{ echo "no {KEY} in $0; run ailocal install" >&2; exit 78; }}
export {variable}
exec "$@"
"""


def root_of(engine: str) -> Path:
    """Return a root apart from Ollama's, which prunes what it does not own."""
    return policy.ollama_runtime_root().parent / engine


def inventory(root: Path) -> dict[str, str]:
    """Hash every file; a link counts by its target."""
    return {str(p.relative_to(root)): f"-> {os.readlink(p)}" if p.is_symlink() else sha256_file(p)
            for p in sorted(root.rglob("*"))
            if (p.is_symlink() or p.is_file()) and p != root / "receipt.json"}


def intact(root: Path) -> str | None:
    """Return the archive checksum of an unmodified runtime, or None.

    It finds damage, not a change by someone who also rewrites the receipt.
    """
    try:
        receipt = json.loads((root / "receipt.json").read_text())
        return receipt["sha256"] if receipt["owner"] == "ailocal" and receipt["files"] == inventory(root) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def prune(engine: str, keep: Path | None = None) -> list[Path]:
    """Remove intact runtimes other than `keep`; return the modified ones."""
    runtimes = root_of(engine)
    others = [p for p in runtimes.iterdir() if p != keep] if runtimes.is_dir() else []
    for path in others:
        if intact(path):
            shutil.rmtree(path)
    return [path for path in others if path.exists()]


def install(name: str, pin: dict, root: Path, accept: Callable[[Path], bool]) -> None:
    """Put the pinned release in `root` unless it is there, unmodified.

    `accept` sees the unpacked folder, may drop files, and says whether it is
    the pinned release.
    """
    if intact(root) == pin["sha256"]:
        return
    if root.exists():
        raise EngineError(f"{root} is not the release ailocal installed; look at it, delete it, then retry")
    work = root.with_name(root.name + ".incoming")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        archive = work / "archive.tar.gz"
        with urllib.request.urlopen(pin["url"], timeout=60) as response, archive.open("wb") as stream:
            shutil.copyfileobj(response, stream, 1024 * 1024)
        if sha256_file(archive) != pin["sha256"]:
            raise EngineError(f"{name} {pin['version']}: the archive differs from the pinned checksum")
        with tarfile.open(archive) as bundle:
            bundle.extractall(work / "out", filter="data")
        tops = list((work / "out").iterdir())
        if len(tops) != 1 or not accept(tops[0]):
            raise EngineError(f"{name} {pin['version']}: the archive is not the pinned release")
        (tops[0] / "receipt.json").write_text(json.dumps(
            {"owner": "ailocal", "sha256": pin["sha256"], "files": inventory(tops[0])}, indent=1))
        tops[0].rename(root)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ok(f"{name} {pin['version']} installed")
