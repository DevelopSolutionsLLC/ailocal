#!/usr/bin/env python3
"""Test the claude-local and codex-local zsh launchers against stub clients.

Offline: stub claude, codex and curl on PATH; a scratch AILOCAL_STATE key.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import REPO, Suite  # noqa: E402

suite = Suite("CLAUDE-LOCAL AND CODEX-LOCAL LAUNCHERS")
check = suite.check
TEMPLATE = REPO / "src/ailocal/resources/clients/configure.template.zsh"
KEY = "sk-test=with=equals"
STUB = '#!/bin/sh\necho "$0"; env | sort; printf "arg:%s\\n" "$@"\n'


def _box(key: bool) -> dict[str, str]:
    root = Path(tempfile.mkdtemp(prefix="ailocal-launch-"))
    (bin_ := root / "bin").mkdir()
    for name in ("claude", "codex", "ailocal"):
        (bin_ / name).write_text(STUB)
        (bin_ / name).chmod(0o755)
    # The override check reads /v1/models; serve only ailocal-primary.
    (bin_ / "curl").write_text('#!/bin/sh\n'
                              'case "$*" in *sk-test*) exit 99;; esac\n'
                              'IFS= read -r header\n'
                              '[ "$header" = \'header = "Authorization: Bearer sk-test=with=equals"\' ] || exit 98\n'
                              'echo \'{"data":[{"id":"ailocal-primary"}]}\'\n')
    (bin_ / "curl").chmod(0o755)
    (state := root / "state").mkdir()
    if key:
        (state / "env").write_text(f"OTHER=1\nLITELLM_MASTER_KEY={KEY}\n")
    return {"HOME": os.environ["HOME"], "XDG_CONFIG_HOME": str(root / "config"),
            "PATH": f"{bin_}:/usr/bin:/bin", "AILOCAL_STATE": str(state)}


def _zsh(script: str, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(["zsh", "-fc", f"source {TEMPLATE}\n{script}"], env=env,
                          capture_output=True, text=True, timeout=10)


def _vars(out: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line
                and not line.startswith("arg:"))


def environment() -> None:
    suite.section("each launcher hands its client the proxy, key and config")
    env = _box(key=True)
    config = env["XDG_CONFIG_HOME"]
    claude = _zsh("claude-local a 'b c'", env)
    codex = _zsh("codex-local x", env)
    got_c, got_x = _vars(claude.stdout), _vars(codex.stdout)
    want_c = {"ANTHROPIC_BASE_URL": "http://127.0.0.1:4000", "ANTHROPIC_API_KEY": KEY,
              "CLAUDE_CONFIG_DIR": f"{config}/ailocal/claude",
              "LOCAL_AGENT_CALLER": "local", "CLAUDE_CODE_DISABLE_1M_CONTEXT": "1",
              "ENABLE_TOOL_SEARCH": "true", "CLAUDE_CODE_DISABLE_WORKFLOWS": "1",
              "API_TIMEOUT_MS": "900000", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "81920",
              "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "16384"}
    want_x = {"OPENAI_BASE_URL": "http://127.0.0.1:4000/v1", "OPENAI_API_KEY": KEY,
              "CODEX_HOME": f"{config}/ailocal/codex"}
    bad = {k: got_c.get(k) for k, v in want_c.items() if got_c.get(k) != v}
    bad |= {k: got_x.get(k) for k, v in want_x.items() if got_x.get(k) != v}
    slots = {k: v for k, v in got_c.items() if k.startswith("ANTHROPIC_DEFAULT_")}
    if not slots or not all(v.startswith("ailocal-") for v in slots.values()):
        bad["slots"] = repr(slots)
    if "arg:a\narg:b c" not in claude.stdout:
        bad["claude args"] = claude.stdout[-200:]
    if 'arg:mcp_servers.agent.env.LOCAL_AGENT_CALLER="local"' not in codex.stdout \
            or not codex.stdout.rstrip().endswith("arg:x"):
        bad["codex args"] = codex.stdout[-300:]
    opencode = _zsh("opencode-local run 'hello world'", env)
    if opencode.returncode or not opencode.stdout.rstrip().endswith(
            "arg:launch\narg:opencode\narg:run\narg:hello world"):
        bad["opencode args"] = opencode.stdout[-200:]
    verified = _zsh("claude-local", env | {"AILOCAL_PRIMARY_ALIAS_OVERRIDE": "ailocal-primary"})
    if verified.returncode:
        bad["alias validation"] = verified.stderr
    custom = env | {"AILOCAL_PROXY": "http://127.0.0.1:4999", "AILOCAL_LITELLM_PORT": "4999"}
    local_c, local_x = _zsh("claude-local", custom), _zsh("codex-local", custom)
    if _vars(local_c.stdout).get("ANTHROPIC_BASE_URL") != "http://127.0.0.1:4999":
        bad["custom claude port"] = local_c.stderr
    if 'arg:model_providers.ailocal.base_url="http://127.0.0.1:4999/v1"' not in local_x.stdout:
        bad["custom codex port"] = local_x.stderr
    for proxy in ("http://h:9", "http://127.0.0.1:4999"):
        for launcher in ("claude-local", "codex-local"):
            rejected = _zsh(launcher, env | {"AILOCAL_PROXY": proxy})
            if rejected.returncode == 0 or "arg:" in rejected.stdout:
                bad[f"unsafe {launcher}"] = rejected.stdout
    check(claude.returncode == codex.returncode == 0 and not bad,
          "claude-local and codex-local pass base URL, key, config dir, slots and args", repr(bad))


def failures() -> None:
    suite.section("a launcher fails closed and leaks nothing")
    missing = _box(key=False)
    results = {}
    for fn in ("claude-local", "codex-local"):
        r = _zsh(fn, missing)
        results[fn] = (r.returncode, f"{fn}: no key in" in r.stderr, "arg:" in r.stdout)
    env = _box(key=True)
    r = _zsh("claude-local", env | {"AILOCAL_PRIMARY_ALIAS_OVERRIDE": "ailocal-bogus"})
    results["unserved override"] = (r.returncode, "is not served" in r.stderr, "arg:" in r.stdout)
    # Locals must stay inside the functions, or a sourced rc file leaks the key.
    leak = _zsh('claude-local >/dev/null; codex-local >/dev/null\n'
                'print -r -- "${key-unset}|${base-unset}|${state-unset}|${slots-unset}"', env)
    results["leak"] = leak.stdout.strip()
    # The opt-in shell environment must also reject a network endpoint before
    # reading the key, and preserve unrelated proxy exclusions.
    source = REPO / "src/ailocal/resources/clients/env.sh"
    script = f'source "{source}" >/dev/null; printf "%s|%s" "$OPENAI_BASE_URL" "$NO_PROXY"'
    normal = subprocess.run(["bash", "-c", script], env=env | {"NO_PROXY": "internal.example"},
                            capture_output=True, text=True, timeout=10)
    rejected = subprocess.run(["bash", "-c", f'source "{source}"'],
                              env=env | {"AILOCAL_PROXY": "http://example.test:4000"},
                              capture_output=True, text=True, timeout=10)
    results["shell environment"] = (normal.returncode, normal.stdout, rejected.returncode)
    want = {"claude-local": (1, True, False), "codex-local": (1, True, False),
            "unserved override": (1, True, False), "leak": "unset|unset|unset|unset",
            "shell environment": (0, "http://127.0.0.1:4000/v1|internal.example,127.0.0.1,localhost", 1)}
    check(results == want, "no key or an unserved alias exits 1 before the client runs, "
          "and no launcher variable reaches the caller", repr(results))


def contract_launcher() -> None:
    suite.section("the contract's published launcher runs claude-local (#195)")
    from ailocal import generation
    argv = [*generation.CLAUDE_LAUNCHER[:-1], str(TEMPLATE), "-p", "a 'b' c"]
    r = subprocess.run(argv, env=_box(key=True), capture_output=True, text=True, timeout=10)
    got = _vars(r.stdout)
    check(r.returncode == 0 and r.stdout.rstrip().endswith("arg:-p\narg:a 'b' c")
          and got.get("ANTHROPIC_API_KEY") == KEY
          and generation.CLAUDE_LAUNCHER[-1] == str(generation.CONFIGURE_ZSH),
          "launchers.claude starts claude-local and passes arguments unchanged",
          r.stdout[-300:] + r.stderr[-300:])


def main() -> int:
    if not TEMPLATE.is_file() or not os.access("/bin/zsh", os.X_OK):
        suite.skip("launchers", "zsh or the template is missing")
        return suite.report()
    for section in (environment, failures, contract_launcher):
        try:
            section()
        except Exception as exc:  # noqa: BLE001
            suite.error(section.__name__, exc)
    return suite.report()


if __name__ == "__main__":
    sys.exit(main())
