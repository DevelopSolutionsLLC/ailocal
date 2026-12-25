#!/usr/bin/env python3
"""Client-only command dispatch with isolated roots and no service calls."""
from __future__ import annotations

import contextlib
import fcntl
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal import cli, mcp, opencode_setup, remote, remote_commands, remote_launch  # noqa: E402

suite = Suite("CLIENT-ONLY CLI DISPATCH")


def lock_scope(root: Path) -> bool:
    """An MCP server starts per client and per delegate; a lock breaks it."""
    state = root / "locked"
    state.mkdir()
    with patch.dict(os.environ, {"AILOCAL_STATE": str(state)}), open(state / "lifecycle.lock", "w") as held, \
            patch.object(mcp, "main", return_value=0) as served:
        fcntl.flock(held, fcntl.LOCK_EX)
        free = cli.main(["mcp", "agent-policy"]) == 0 and served.called
        try:
            cli.main(["clients", "codex"])
        except SystemExit:
            return free
    return False


def ownership(wrappers: Path) -> dict[str, bool]:
    """Follow one wrapper through a moved interpreter and a user's edit."""
    path = wrappers / "codex-local"
    found = {"private": path.stat().st_mode & 0o777 == 0o700,
             "isolated Python": " -I -m ailocal.cli launch-remote codex " in path.read_text(),
             "valid sh": all(subprocess.run(["sh", "-n", p], check=False).returncode == 0 for p in wrappers.iterdir())}
    with patch.object(remote_commands.sys, "executable", "/other venv/bin/python"):
        found["rewritten"] = cli.main(["clients", "codex"]) == 0 and "/other venv/bin/python" in path.read_text()
    found["removed after a move"] = cli.main(["clients", "codex", "--remove"]) == 0 and not path.exists()
    path.write_text("#!/bin/sh\nmine\n")
    found["edit kept"] = (cli.main(["clients", "codex"]) == cli.main(["clients", "--remove", "all"]) == 1
                          and path.read_text() == "#!/bin/sh\nmine\n" and (wrappers / "claude-local").exists())
    path.unlink()
    found["restored"] = cli.main(["clients", "codex"]) == 0
    return found


def broken_teardown(root: Path) -> dict[str, bool]:
    """Clear states whose record cannot be read; they select this mode too."""
    found = {}
    for name in ("empty", "readable by others", "invalid", "interrupted write"):
        state = root / name
        with patch.dict(os.environ, {"AILOCAL_STATE": str(state), "AILOCAL_CLIENTS": str(root / "none")}):
            directory = remote.private_directory(state / "remote", create=True)
            if name == "interrupted write":
                (directory / ".ailocal-abc").write_text("sk-fixture")
            elif name != "empty":
                (directory / "connection.json").write_text("{}")
                (directory / "connection.json").chmod(0o644 if name == "readable by others" else 0o600)
            found[name] = cli.main(["check"]) == 1 and cli.main(["teardown"]) == 0 and not directory.exists()
            found[name + ", repeated"] = cli.main(["teardown"]) == 1
    return found


def main() -> None:
    models = {"ailocal-primary": {"max_input_tokens": 100, "max_output": 20,
                                  "supports_function_calling": True}}
    with tempfile.TemporaryDirectory(prefix="ailocal-remote-cli-") as box:
        root = Path(box)
        env = {"AILOCAL_STATE": str(root / "state"), "AILOCAL_CLIENTS": str(root / "clients"),
               "AILOCAL_CONFIG": str(root / "config"), "AILOCAL_RUNTIMES": str(root / "data/runtimes")}
        output = io.StringIO()
        with patch.dict(os.environ, env), patch.object(remote, "discover_gateway", return_value=models), \
                patch.object(sys, "stdin", io.StringIO("sk-fixture\n")), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            dry = cli.main(["install", "--client-only", "--endpoint", "https://gateway.test", "--dry-run"])
            no_writes = not (root / "state").exists()
            invalid = []
            for args in (["--client-onyl", "--yes"], ["--profile"],
                         ["--reset-config", "--profile", "typo"], ["--profile", ""]):
                try:
                    cli.main(["install", *args])
                except SystemExit:
                    invalid.append(True)
            for cmd in ("install", "start", "stop", "clients"):
                invalid.append(cli.main([cmd, "--dry-run=true"]) == 1)
            invalid.extend(cli.main([cmd, "--dry-run"]) == 1 for cmd in ("start", "stop"))
            invalid.extend(cli.main([cmd, "--dry-run-typo"]) == 1 for cmd in ("start", "stop", "teardown"))
            invalid.append(cli.main(["clients", "--remove", "--dry-run-typo"]) == 1)
            invalid.append(cli.main(["docker", "restore", "--dryrun"]) == 1)
            invalid.append(cli.main(["docker", "apply", "--yes", "--dryrun"]) == 1)
            invalid.append(cli.main(["bind", "lan", "--dryrun"]) == 1)
            invalid.append(cli.main(["clients", "--remove", "codex"]) == 1)
            invalid.append(cli.main(["clients", "--remove", "typo"]) == 1)
            no_writes = no_writes and not (root / "state").exists()
            installed = cli.main(["install", "--client-only", "--endpoint", "https://gateway.test"])
            marker = root / "state/remote/connection.json"
            suite.check(dry == 0 and no_writes and installed == 0 and marker.is_file() and len(invalid) == 19 and all(invalid),
                        "install dispatch saves only isolated state after verification")
            blocked = [cli.main([cmd]) for cmd in ("start", "stop", "bind", "docker", "models", "profile")]
            suite.check(all(code == 1 for code in blocked) and lock_scope(root),
                        "service commands fail closed here; MCP servers start under a held lifecycle lock")
            checked = cli.main(["check"])
            with patch.object(opencode_setup, "download", side_effect=OSError("offline")) as fetched:
                configured = cli.main(["clients", "codex", "claude", "opencode"])
            configured += fetched.call_count != 1
            (kept := opencode_setup.binary()).parent.mkdir(parents=True)
            kept.touch()
            wrappers = root / "clients/remote/bin"
            made = all((wrappers / f"{n}-local").is_file() for n in ("codex", "claude", "opencode"))
            owned = ownership(wrappers)
            suite.check(checked == 0 and configured == 0 and made and all(owned.values()),
                        "wrappers follow a moved interpreter and an edited one is kept", repr(owned))
            with patch.object(remote_launch, "launch", return_value=7) as launch:
                code = cli.main(["launch", "codex", "exec", "--help", "--dry-run"])
            suite.check(code == 7 and launch.call_args.args == ("codex", ["exec", "--help", "--dry-run"]),
                        "launch dispatch preserves client exit status and arguments")
            (wrappers / "opencode-local").write_text("user edit\n")
            record = marker.read_bytes()
            marker.unlink()
            unusable = [cli.main(["check"]), "repeat client-only setup" in output.getvalue()]
            marker.write_bytes(record)
            marker.chmod(0o600)
            removed = cli.main(["teardown"])
            unusable += [cli.main(["launch", "opencode"]), "no client-only connection" in output.getvalue(),
                         kept.exists()]
            broken = broken_teardown(root)
            suite.check(removed == 0 and not marker.parent.exists() and (wrappers / "opencode-local").is_file()
                        and not (wrappers / "codex-local").exists() and not (wrappers / "claude-local").exists()
                        and all(broken.values()) and unusable == [1, True, 1, True, False],
                        "teardown clears the credential even without a readable record, and keeps edits; a missing "
                        "record is named, not a traceback", f"{broken} {unusable}")
        if "sk-fixture" in output.getvalue():
            raise AssertionError("fixture credential was printed")
    sys.exit(suite.report())


if __name__ == "__main__":
    main()
