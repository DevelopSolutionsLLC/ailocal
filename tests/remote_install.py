#!/usr/bin/env python3
"""Check client-only installation with scratch roots and offline discovery."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import hashlib
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from harness import Suite
from ailocal import remote, remote_install

ORIGIN = "https://gateway.example.test"
ARGS = ["--client-only", "--endpoint", ORIGIN + "/v1"]
MODELS = {"ailocal-primary": {"context_input": 100, "max_input_tokens": 100,
                              "max_output": 20, "supports_function_calling": True}}


def invoke(args, key="sk-fixture"):
    output, stdin = StringIO(), StringIO(key + "\n")
    with redirect_stdout(output), redirect_stderr(output), patch.object(sys, "stdin", stdin):
        try:
            status = remote_install.main(args)
        except SystemExit as error:
            status = error.code
    if "sk-" in output.getvalue():
        raise AssertionError("fixture key was exposed")
    return status, stdin.tell()


def main():
    suite = Suite("CLIENT-ONLY INSTALL")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        state = root / "state"
        connection = state / "remote" / "connection.json"
        ca = root / "fixture.pem"
        ca.touch()
        overrides = {name: str(root / name) for name in ("AILOCAL_CONFIG", "AILOCAL_CLIENTS", "AILOCAL_RUNTIMES",
                                                         "ZDOTDIR", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "AILOCAL_VSCODE_USER")}
        with patch.dict(os.environ, {**overrides, "AILOCAL_STATE": str(state)}), \
                patch.object(remote, "discover_gateway", return_value=MODELS) as discover:
            invalid = [ARGS + extras for extras in (["--yes"], ["--endpoint", ORIGIN], ["--ca-file"],
                                                   ["--dry"], ["--key", "sk-argument"], ["--client-only"])]
            suite.check(all(invoke(args) == (2, 0) for args in invalid + [ARGS[:1], ARGS[1:]])
                        and invoke(ARGS + ["--dry-run"]) == (0, 0) and not state.exists() and not discover.called,
                        "strict arguments and dry run require no key, requests or writes")
            state.mkdir()
            refused = []
            for name in ("env", "install-manifest.json", "active-profile", "litellm"):
                marker = state / name
                marker.touch()
                refused.append(invoke(ARGS) == (1, 0))
                marker.unlink()
            suite.check(all(refused) and not discover.called and not connection.exists(),
                        "local state blocks setup before credentials are read")
            first = invoke(ARGS + ["--ca-file", str(ca)])
            saved = remote.read_record(connection)
            repeated = invoke(ARGS, "sk-rotated")
            rotated = remote.read_record(connection)
            suite.check(first[0] == repeated[0] == 0 and saved["key"] == "sk-fixture"
                        and rotated["key"] == "sk-rotated" and rotated["origin"] == ORIGIN
                        and rotated["ca_bundle"] == str(ca.resolve()) and rotated["models"] == MODELS
                        and discover.call_args.kwargs["ca_bundle"].name == "ca.pem"
                        and rotated["ca_sha256"] == hashlib.sha256(ca.read_bytes()).hexdigest()
                        and connection.stat().st_mode & 0o777 == 0o600,
                        "same gateway rotation preserves CA and writes the verified record privately")
            before = connection.read_bytes()
            ca.write_bytes(b"changed CA")
            discover.reset_mock()
            changed_ca_refused = invoke(ARGS)[0] == 1 and not discover.called and connection.read_bytes() == before
            ca.write_bytes(b"")
            refused = invoke(ARGS[:-1] + ["https://different.example.test"]) == (1, 0)
            invalid_key = invoke(ARGS, "sk-invalid key")[0] == 1
            suite.check(refused and invalid_key and changed_ca_refused and not discover.called and connection.read_bytes() == before,
                        "origin changes and invalid keys cannot trigger discovery or replace credentials")
            discover.side_effect = ValueError("gateway rejected authentication")
            suite.check(invoke(ARGS, "sk-wrong")[0] == 1 and connection.read_bytes() == before
                        and all(not Path(p).exists() for p in overrides.values())
                        and set(state.iterdir()) == {connection.parent},
                        "authentication failure preserves credentials and all unrelated roots")
    return suite.report()


if __name__ == "__main__":
    sys.exit(main())
