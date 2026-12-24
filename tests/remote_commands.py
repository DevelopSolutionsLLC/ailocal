#!/usr/bin/env python3
"""Client-only command ownership checks in scratch roots."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal import remote_commands as C  # noqa: E402

suite = Suite("CLIENT-ONLY COMMANDS")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="ailocal-remote-cmd-") as box, \
            patch.object(C.policy, "deployed_client_root", return_value=Path(box) / "clients"), \
            patch.object(C.policy, "state_root", return_value=Path(box) / "state"), \
            patch.object(C, "_record", return_value={}), contextlib.redirect_stdout(io.StringIO()):
        root = Path(box) / "clients" / "remote" / "bin"
        dry = C.clients(["all", "--dry-run"]) == 0 and not root.exists()
        made = C.clients(["all"]) == 0
        paths = [root / f"{name}-local" for name in C.CLIENTS]
        syntax = all(subprocess.run(["sh", "-n", path], check=False).returncode == 0 for path in paths)
        valid = all(path.is_file() and path.stat().st_mode & 0o777 == 0o700 for path in paths)
        paths[-1].write_text("user edit\n")
        try:
            C.clients(["all", "--remove"])
        except ValueError:
            preserved = all(path.exists() for path in paths)
        else:
            preserved = False
        paths[-1].write_text(C._script("opencode"))
        removed = C.clients(["all", "--remove"]) == 0 and not any(p.exists() for p in paths)
    suite.check(dry and made and syntax and valid, "dry-run and owned launchers stay in isolated roots")
    suite.check(preserved and removed, "modified files stop removal before any wrapper is deleted")
    return_code = suite.report()
    sys.exit(return_code)


if __name__ == "__main__":
    main()
