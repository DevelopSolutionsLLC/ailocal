#!/usr/bin/env python3
"""Client-only command dispatch with isolated roots and no service calls."""
from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal import cli, remote, remote_launch  # noqa: E402

suite = Suite("CLIENT-ONLY CLI DISPATCH")


def main() -> None:
    models = {"ailocal-primary": {"max_input_tokens": 100, "max_output": 20,
                                  "supports_function_calling": True}}
    with tempfile.TemporaryDirectory(prefix="ailocal-remote-cli-") as box:
        root = Path(box)
        env = {"AILOCAL_STATE": str(root / "state"), "AILOCAL_CLIENTS": str(root / "clients"),
               "AILOCAL_CONFIG": str(root / "config")}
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
            suite.check(all(code == 1 for code in blocked), "local service commands fail closed in client-only mode")
            checked = cli.main(["check"])
            configured = cli.main(["clients", "codex", "claude", "opencode"])
            wrappers = root / "clients/remote/bin"
            suite.check(checked == 0 and configured == 0 and all((wrappers / f"{n}-local").is_file()
                                                                 for n in ("codex", "claude", "opencode")),
                        "remote check and clients create isolated launchers")
            with patch.object(remote_launch, "launch", return_value=7) as launch:
                code = cli.main(["launch", "codex", "exec", "hello"])
            suite.check(code == 7 and launch.call_args.args == ("codex", ["exec", "hello"]),
                        "launch dispatch preserves client exit status and arguments")
            (wrappers / "opencode-local").write_text("user edit\n")
            removed = cli.main(["teardown"])
            suite.check(removed == 0 and not marker.exists() and (wrappers / "opencode-local").is_file()
                        and not (wrappers / "codex-local").exists() and not (wrappers / "claude-local").exists(),
                        "teardown removes the credential and owned wrappers while preserving edits")
        if "sk-fixture" in output.getvalue():
            raise AssertionError("fixture credential was printed")
    sys.exit(suite.report())


if __name__ == "__main__":
    main()
