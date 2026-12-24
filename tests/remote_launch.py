#!/usr/bin/env python3
"""Run the Codex and Claude launchers against stub clients in scratch roots."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import REPO, Suite  # noqa: E402
from ailocal import remote  # noqa: E402

ORIGIN = "https://gateway.example"
MODELS = {"ailocal-primary": {"max_input_tokens": 100, "max_output": 20, "supports_function_calling": True}}
STUB = """#!PYTHON
import json, os, sys
if sys.argv[1:] == ["--version"]:
    print(os.environ["STUB_VERSION"])
    sys.exit()
json.dump({"argv": sys.argv[1:], "env": dict(os.environ), "pid": os.getpid()}, open(os.environ["STUB_LOG"], "w"))
sys.exit(17)
"""
KEPT = {"SSH_AUTH_SOCK": "agent", "JAVA_HOME": "jdk", "NODE_ENV": "test"}
DROPPED = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_BEDROCK", "CLAUDECODE", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN",
           "LITELLM_API_KEY", "HTTPS_PROXY", "https_proxy", "NODE_OPTIONS", "SSL_CERT_FILE", "AILOCAL_STATE",
           "ALL_PROXY", "NODE_TLS_REJECT_UNAUTHORIZED", "NODE_USE_SYSTEM_CA", "SSL_CERT_DIR", "CURL_CA_BUNDLE")


def main() -> int:
    suite = Suite("CLIENT-ONLY LAUNCH")
    with tempfile.TemporaryDirectory(prefix="ailocal-remote-launch-") as folder:
        root = Path(folder)
        (work := root / "work").mkdir()
        (binaries := root / "bin").mkdir()
        for name in ("codex", "claude"):
            (binaries / name).write_text(STUB.replace("PYTHON", sys.executable))
            (binaries / name).chmod(0o700)
        (root / "source.pem").write_text("public CA fixture")
        with patch.object(remote, "discover_gateway", return_value=MODELS):
            remote.prepare_connection(root / "state", ORIGIN, "sk-fixture", ca_bundle=root / "source.pem")
        ca = root / "state/remote/ca.pem"
        # A linked worktree with its own Codex settings is ordinary use.
        (work / ".git").write_text("gitdir: elsewhere\n")
        (work / ".codex").mkdir()
        (work / ".codex/config.toml").write_text('model = "other"\n')

        def launch(name, *args, version=None):
            log = root / "log.json"
            log.unlink(missing_ok=True)
            env = {"HOME": os.environ["HOME"], "PATH": f"{binaries}:/usr/bin:/bin", "PYTHONPATH": str(REPO / "src"),
                   **KEPT, **dict.fromkeys(DROPPED, "hosted"), "AILOCAL_STATE": str(root / "state"),
                   "AILOCAL_CLIENTS": str(root / "clients"), "STUB_LOG": str(log),
                   "STUB_VERSION": version or {"codex": "codex-cli 0.179.0", "claude": "2.1.356 (Claude Code)"}[name]}
            with subprocess.Popen([sys.executable, "-P", "-m", "ailocal.cli", "launch-remote", name, *args],
                                  env=env, cwd=work, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                _, err = process.communicate(timeout=30)
            seen = json.loads(log.read_text()) if log.exists() else {}
            return process.returncode, seen, err, seen.get("pid") == process.pid

        code, codex, err, replaced = launch("codex", "exec", "--json", "hello")
        suite.check(code == 17 and replaced and codex["argv"] == [*remote.codex_arguments(ORIGIN, MODELS),
                                                                  "exec", "--json", "hello"]
                    and codex["env"]["AILOCAL_REMOTE_KEY"] == "sk-fixture"
                    and codex["env"]["CODEX_CA_CERTIFICATE"] == str(ca)
                    and codex["env"]["CODEX_HOME"] == str(root / "clients/remote/codex"),
                    "Codex replaces the launcher and gets its routing, key, CA and the caller's arguments", err)
        code, claude, err, replaced = launch("claude", "--continue", "-p", "hello")
        settings = json.dumps(remote.claude_settings(MODELS))
        suite.check(code == 17 and replaced and claude["argv"] == [
            "--setting-sources", "user", "--strict-mcp-config", "--settings", settings, "--continue", "-p", "hello"]
                    and claude["env"]["ANTHROPIC_AUTH_TOKEN"] == "sk-fixture"
                    and claude["env"]["NODE_EXTRA_CA_CERTS"] == str(ca)
                    and claude["env"]["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] == "1"
                    and "hasCompletedOnboarding" in (root / "clients/remote/claude/.claude.json").read_text(),
                    "Claude replaces the launcher and loads only its own root's settings", err)
        leaked = {name: value for seen in (codex, claude) for name, value in seen["env"].items() if value == "hosted"}
        suite.check(not leaked and all(seen["env"].get(k) == v for seen in (codex, claude) for k, v in KEPT.items()),
                    "tools keep the caller's environment without hosted credentials, proxies or routing", repr(leaked))
        # Both clients save choices into their own root between launches.
        (root / "clients/remote/codex/config.toml").write_text("[tui]\ntheme = \"dark\"\n")
        (root / "clients/remote/claude/settings.json").write_text('{"model": "other"}')
        again = [launch(name)[0] for name in ("codex", "claude")]
        versions = {(name, text): launch(name, version=text)[0] for name, text in (
            ("claude", "2.1.346 (Claude Code)"), ("claude", "2.1.345 (Claude Code)"), ("claude", "unknown"),
            ("codex", "codex-cli 0.177.4"), ("codex", "codex-cli 0.177.3"))}
        suite.check(again == [17, 17] and list(versions.values()) == [17, 1, 1, 17, 1],
                    "a saved client setting never blocks a launch; only a client below the tested floor does",
                    f"{again} {versions}")
        ca.unlink()
        code, seen, err, _ = launch("codex")
        suite.check(code == 1 and not seen and str(ca) in err and "sk-fixture" not in err,
                    "a missing CA copy stops the launch and is named", err)
    return suite.report()


if __name__ == "__main__":
    sys.exit(main())
