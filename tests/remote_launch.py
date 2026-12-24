#!/usr/bin/env python3
"""Exercise remote launcher routing and isolation with stub processes."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import tomllib
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal import remote_launch as L  # noqa: E402

suite = Suite("REMOTE CLIENT LAUNCH")


def main() -> None:
    models = {"ailocal-primary": {"max_input_tokens": 100, "max_output": 20,
                                  "supports_function_calling": True}}
    record = {"origin": "https://gateway.example", "key": "sk-fixture", "ca_bundle": None,
              "models": models}
    calls = []

    def run(command, **kwargs):
        if command[1:] == ["--version"]:
            version = "codex-cli 0.177.4" if command[0] == "codex" else "2.1.346 (Claude Code)"
            return SimpleNamespace(returncode=0, stdout=version + "\n")
        env = kwargs["env"]
        ca = env.get("CODEX_CA_CERTIFICATE") or env.get("NODE_EXTRA_CA_CERTS")
        calls.append((command, env, Path(ca).read_bytes() if ca else None))
        return SimpleNamespace(returncode=0)

    with tempfile.TemporaryDirectory(prefix="ailocal-remote-client-") as box, \
            patch.object(L.policy, "deployed_client_root", return_value=Path(box)), \
            patch.object(L.Path, "cwd", return_value=Path(box)), \
            patch.object(L.remote, "read_record", return_value=record), \
            patch.object(L.remote, "discover_gateway", return_value=models), \
            patch.object(L.subprocess, "run", side_effect=run):
        ca_path = Path(box) / "ca.pem"
        ca_path.write_bytes(b"public-ca-fixture")
        record["ca_bundle"] = str(ca_path)
        record["ca_sha256"] = hashlib.sha256(ca_path.read_bytes()).hexdigest()
        codex = L.launch("codex", ["exec", "hello"])
        claude = L.launch("claude", ["-p", "hello"])
        codex_doc = tomllib.loads((Path(box) / "remote/codex/config.toml").read_text())
        claude_doc = json.loads((Path(box) / "remote/claude/settings.json").read_text())
        codex_env, claude_env = calls[0][1], calls[1][1]
        suite.check(codex == 0 and claude == 0 and codex_env["AILOCAL_REMOTE_KEY"] == "sk-fixture"
                    and calls[0][2] == b"public-ca-fixture" and calls[1][2] == b"public-ca-fixture"
                    and claude_env["ANTHROPIC_BASE_URL"] == record["origin"]
                    and claude_env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
                    and codex_doc["model_providers"]["ailocal"]["base_url"] == "https://gateway.example/v1"
                    and claude_doc["model"] == "ailocal-primary", "isolated roots and endpoint reach stub clients")
        suite.check("sk-fixture" not in json.dumps(claude_doc) and "sk-fixture" not in json.dumps(codex_doc),
                    "generated configuration contains no credential")
        rejected = []
        for arg in ("--config=x=y", "-cmodel=other", "--remote=ws://other", "--cloud", "--dangerously-skip-permissions"):
            try:
                L._args_safe("codex", [arg], models)
            except ValueError:
                rejected.append(arg)
        with patch.object(L.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="codex-cli 9.0.0")):
            try:
                L._require_client_version("codex")
            except ValueError:
                rejected_version = True
            else:
                rejected_version = False
        suite.check(len(rejected) == 5 and rejected_version
                    and not L._args_safe("codex", ["--model", "ailocal-primary"], models),
                    "reject gateway and permission overrides and unvalidated client versions")
        config = Path(box) / "remote/codex/config.toml"
        config.write_text(config.read_text() + '\n[projects."/example"]\ntrust_level = "trusted"\n')
        L.launch("codex", [])
        suite.check(tomllib.loads(config.read_text())["projects"]["/example"]["trust_level"] == "trusted",
                    "Codex project trust survives repeated setup")
        config.write_text('notify = ["external"]\n' + config.read_text())
        try:
            L.launch("codex", [])
        except ValueError:
            rejected_edit = True
        else:
            rejected_edit = False
        ca_path.write_bytes(b"changed-ca")
        try:
            L.launch("claude", [])
        except ValueError:
            rejected_ca = True
        else:
            rejected_ca = False
        home = Path(box) / "home"
        child = home / "work"
        child.mkdir(parents=True)
        (home / ".git").mkdir()
        with patch.object(L.Path, "home", return_value=home), patch.object(L.Path, "cwd", return_value=child):
            try:
                L._launch_record("codex", [], record, ca_path)
            except ValueError:
                rejected_home = True
            else:
                rejected_home = False
        suite.check(rejected_edit and rejected_ca and rejected_home and 'notify = ["external"]' in config.read_text(),
                    "preserve foreign edits; reject changed CA and a home-directory Git project")
    sys.exit(suite.report())


if __name__ == "__main__":
    main()
