#!/usr/bin/env python3
"""Exercise generated client ownership and interrupted upgrades offline."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from harness import Suite
from ailocal import remote_owned as owned

OLD = 'model_context_window = 100\n[provider]\nname = "local"\n'
NEW = OLD.replace("100", "200")
TRUST = '\n[projects."/a b"]\ntrust_level = "trusted"\n\n[projects."/b"]\ntrust_level = "untrusted"\n'


def refused(path):
    try:
        owned.write_owned(path, NEW, codex=True)
    except (OSError, ValueError):
        return True
    return False


def main():
    suite = Suite("REMOTE CLIENT OWNERSHIP")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        config = root / "config.toml"
        owned.write_owned(config, OLD, codex=True)
        config.write_text(OLD + TRUST)
        owned.write_owned(config, NEW, codex=True)
        inode = config.stat().st_ino
        owned.write_owned(config, NEW, codex=True)
        suite.check(config.read_text() == NEW + TRUST and config.stat().st_ino == inode
                    and config.stat().st_mode & 0o777 == 0o600 and not owned.remove_owned(config, codex=True),
                    "geometry updates retain trust records byte-for-byte and repeats do not rewrite")
        edits = (OLD, NEW + 'projects."/repo".trust_level = "trusted"\n', NEW + TRUST + 'notify = ["unowned"]\n', NEW + '[mcp_servers.example]\n',
                 NEW + TRUST.replace("trusted", "other"), NEW + TRUST.replace("/a b", "relative"))
        rejected = []
        for text in edits:
            config.write_text(text)
            rejected.append(refused(config) and config.read_text() == text)
        foreign = root / "foreign"
        foreign.write_text(NEW)
        foreign.chmod(0o600)
        suite.check(all(rejected) and refused(foreign) and not owned.remove_owned(foreign)
                    and foreign.read_text() == NEW, "modified and unowned content stays untouched")
        settings = root / "settings.json"
        owned.write_owned(settings, '{"model":1}')
        owned.write_owned(settings, '{"model":2}')
        suite.check(settings.read_text() == '{"model":2}' and owned.remove_owned(settings)
                    and not settings.exists() and not (root / ".settings.json.ailocal-baseline").exists(),
                    "unchanged owned settings and their baseline can be removed")
        unsafe = root / "unsafe"
        unsafe.symlink_to(foreign)
        link = refused(unsafe)
        unsafe.unlink()
        os.mkfifo(unsafe, 0o600)
        fifo = refused(unsafe)
        marker = root / ".unsafe.ailocal-baseline"
        unsafe.unlink()
        marker.symlink_to(foreign)
        link_marker = refused(unsafe)
        insecure = root / "public"
        insecure.mkdir()
        insecure.chmod(0o755)
        suite.check(link and fifo and link_marker and refused(insecure / "config.toml")
                    and foreign.read_text() == NEW, "symlinks, FIFOs and non-private directories are rejected")
        interrupted = root / "partial"
        owned.write_owned(interrupted, OLD, codex=True)
        atomic = owned._atomic

        def fail_second(directory, name, data, previous):
            if name.endswith(".ailocal-baseline"):
                raise OSError("fixture interruption")
            atomic(directory, name, data, previous)

        with patch.object(owned, "_atomic", side_effect=fail_second):
            failed = refused(interrupted)
        suite.check(failed and interrupted.read_text() == NEW and refused(interrupted)
                    and not owned.remove_owned(interrupted), "a torn update never grants ownership of new bytes")
    return suite.report()


if __name__ == "__main__":
    raise SystemExit(main())
