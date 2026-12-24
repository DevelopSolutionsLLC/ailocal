"""Update generated client settings only from a verified prior rendering."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import tomllib

_LIMIT = 2**20
_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@contextmanager
def _locked(directory: Path) -> Iterator[int]:
    """Pin the private client home and serialize competing launcher writes."""
    fd = os.open(directory, _FLAGS | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("client directory must be private and owned by this user")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield fd
    finally:
        os.close(fd)


def _read(directory: int, name: str) -> bytes | None:
    try:
        fd = os.open(name, _FLAGS, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise ValueError("unsafe client configuration or baseline")
        data = stream.read(_LIMIT + 1)
        if len(data) > _LIMIT:
            raise ValueError("oversized client configuration or baseline")
        return data


def _atomic(directory: int, name: str, data: bytes, previous: bytes | None) -> None:
    temp = ".ailocal-" + secrets.token_hex(16)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if previous is None:
            # A concurrent creator must never be overwritten.
            os.link(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
        else:
            if _read(directory, name) != previous:
                raise ValueError("client configuration changed during update")
            os.replace(temp, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(temp, dir_fd=directory)


def _baseline(rendered: bytes) -> bytes:
    return f"v1 {len(rendered)} {hashlib.sha256(rendered).hexdigest()}\n".encode()


def _suffix(current: bytes, baseline: bytes, codex: bool) -> bytes:
    match = re.fullmatch(rb"v1 ([1-9][0-9]{0,6}) [0-9a-f]{64}\n", baseline)
    if not match:
        raise ValueError("invalid client configuration baseline")
    size = int(match[1])
    if _baseline(current[:size]) != baseline:
        raise ValueError("modified client configuration preserved")
    suffix = current[size:]
    if not suffix:
        return suffix
    if not codex:
        raise ValueError("modified client configuration preserved")
    try:
        tables = tomllib.loads(suffix.decode())
        prefix = tomllib.loads(current[:size].decode())
        if tomllib.loads(current.decode()) != {**prefix, **tables}:
            raise ValueError("project settings changed a generated table")
    except (UnicodeError, tomllib.TOMLDecodeError, RecursionError):
        raise ValueError("invalid Codex project settings") from None
    projects = tables.get("projects")
    if (set(tables) != {"projects"} or not isinstance(projects, dict) or not projects
            or any(not Path(path).is_absolute() or "\x00" in path
                   or not isinstance(item, dict) or set(item) != {"trust_level"}
                   or item["trust_level"] not in ("trusted", "untrusted")
                   for path, item in projects.items())):
        raise ValueError("unsupported Codex project settings")
    return suffix


def write_owned(path: Path, content: str, *, codex: bool = False) -> None:
    """Install or advance the rendering in an existing private client home.

    Write the baseline last. An interrupted pair cannot authorize a rewrite.
    A mismatched pair requires manual recovery, even for an apparent retry.
    """
    rendered = content.encode()
    if not rendered or (codex and not rendered.endswith(b"\n")):
        raise ValueError("invalid client rendering")
    marker = f".{path.name}.ailocal-baseline"
    with _locked(path.parent) as directory:
        current = _read(directory, path.name)
        baseline = _read(directory, marker)
        if (current is None) != (baseline is None):
            raise ValueError("missing client configuration or baseline")
        suffix = b""
        if current is not None and baseline is not None:
            suffix = _suffix(current, baseline, codex)
        updated = rendered + suffix
        if len(updated) > _LIMIT:
            raise ValueError("oversized client configuration")
        if updated == current:
            return
        _atomic(directory, path.name, updated, current)
        _atomic(directory, marker, _baseline(rendered), baseline)


def remove_owned(path: Path, *, codex: bool = False) -> bool:
    """Preserve foreign content and client trust records with their baseline."""
    marker = f".{path.name}.ailocal-baseline"
    with _locked(path.parent) as directory:
        current = _read(directory, path.name)
        baseline = _read(directory, marker)
        if current is None and baseline is None:
            return True
        if current is None or baseline is None:
            return False
        try:
            if _suffix(current, baseline, codex):
                return False
        except ValueError:
            return False
        if _read(directory, path.name) != current:
            return False
        os.unlink(path.name, dir_fd=directory)
        os.unlink(marker, dir_fd=directory)
        return True
