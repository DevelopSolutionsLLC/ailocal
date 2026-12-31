#!/usr/bin/env python3
"""Run every suite once: the regression gate.

Usage: python3 tests/gate.py [--full]. A suite that cannot run fails;
nothing is skipped to green.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

from ailocal import policy
from ailocal.checks import FAIL
from ailocal.checks import services as S

RES = "src/ailocal/resources"
# Shell suites call this interpreter, not an `ailocal` on PATH.
os.environ.setdefault("AILOCAL_PY", sys.executable)
#: Seconds after which a suite that never ends is a failure.
STUCK_S = 1800
SLOW_S = int(os.environ.get("AILOCAL_GATE_SLOW_S", "10"))
ROOT_ALLOWED = {".gitignore", "AGENTS.md", "CHANGELOG.md", "LICENSE",
                "README.md", "pyproject.toml",
                "docs", "src", "tests"}


def _repo() -> pathlib.Path:
    here = pathlib.Path.cwd()
    for candidate in (here, *here.parents):
        if (candidate / "tests").is_dir() and (candidate / "pyproject.toml").is_file():
            return candidate
    sys.exit("run the gate from a checkout.")


def _refuse(summary: str, remedy: str) -> None:
    sys.exit(f"\n  {summary}\n\n  {remedy}\n  Refusing to run: PRECONDITION NOT MET.")


def _preconditions(repo: pathlib.Path) -> None:
    """Refuse states a later suite would silently repair, greening a rerun.

    Stale install, stale generated cfg, missing local-agent runtime.
    """
    from ailocal import policy as P
    from ailocal.checks.config import check_generated_in_sync
    from ailocal.checks.install_parity import REMEDIATION, compare

    state, health = S.container_state(S.CONTAINER)
    if state != "running":
        _refuse(f"{S.CONTAINER} is not running.", "ailocal start")
    if health not in ("healthy", ""):
        _refuse(f"{S.CONTAINER} health is {health!r}.", "fix the proxy first")
    ok, why = compare(repo)            # before drift: a stale install causes drift
    if not ok:
        _refuse(why, REMEDIATION)
    drift = check_generated_in_sync()
    if drift.status == FAIL:
        _refuse(f"{drift.summary}\n      {(drift.detail or '').strip()}",
                drift.remediation or "ailocal start")
    agent_py = P.state_root() / "local-agent/.venv/bin/python"
    if not agent_py.is_file():
        _refuse(f"local-agent runtime missing: {agent_py}", "ailocal clients claude codex")
    for _ in range(60):                # healthy is not yet serving /v1/models
        try:
            S.http_json(f"{S.PROXY}/v1/models", timeout=5)
            return
        except S.Unreachable as exc:
            if "401" in str(exc):
                return
        time.sleep(1)
    _refuse(f"{S.CONTAINER} did not serve /v1/models within 60s.", "docker logs " + S.CONTAINER)


def _user_files() -> dict[pathlib.Path, bytes | str | None]:
    """Return the user's own files that ailocal edits, by content or target."""
    from ailocal import clients, opencode_setup
    paths = (clients._zshrc(), opencode_setup.link(), opencode_setup.settings_path())
    return {p: os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None for p in paths}


def _suites(full: bool) -> list:
    py = sys.executable
    before = _user_files()

    def user_files_kept(_repo: pathlib.Path) -> tuple[int, str]:
        changed = [str(p) for p, held in _user_files().items() if held != before[p]]
        return (1, "FAIL: a suite changed " + ", ".join(changed)) if changed else (0, "")
    suites = [
        ("SUITES", [
            ("policy: fail-closed profiles, hosted roots, output ceiling, secrets, bind", [py, "tests/policy.py"]),
            ("clients: generation, targets, co-owned config", [py, "tests/clients.py"]),
            ("launchers: claude-local and codex-local env, failure, scope", [py, "tests/launchers.py"]),
            ("install: model provenance, owned config, launchd, teardown", [py, "tests/install.py"]),
            ("audit and update reporting", [py, "tests/audit.py"]),
            ("image-layer scan: findings, never clean unscanned, required trivy", [py, "tests/imagescan.py"]),
            ("patched Ollama runtime", [py, "tests/ollama-patch.py"]),
            ("Splash engine", [py, "tests/splash.py"]),
            ("Autocomplete engine", [py, "tests/completion.py"]),
            ("gateway: tool repair and proxy auth", [py, "tests/gateway.py"]),
            ("gateway in the proxy image: hook import, reasoning effort, tool identity, loop guard",
             ["/bin/bash", "tests/in-container.sh", "tests/gateway-impl.py"]),
            ("one Splash model in memory, in the proxy image",
             ["/bin/bash", "tests/in-container.sh", "tests/model-room.py"]),
            ("model guidance and delegation", [py, "tests/guidance.py"]),
            ("scratchpad hook: private, unescapable", [py, "tests/scratchpad.py"]),
            ("research MCP: network boundary, Brave key and budget, citations", [py, "tests/research.py"]),
            ("bundled artifacts", [py, "tests/artifacts.py"] + (["--full"] if full else [])),
            ("checks, commands and documentation", [py, "tests/checks.py"]),
            ("LAN TLS sidecar: certificates, bind refusal, compose, audit", [py, "tests/tls.py"]),
            ("local endpoint credential boundary", [py, "tests/local_endpoint.py"]),
            ("client-only connection record and routing", [py, "tests/remote.py"]),
            ("remote gateway failure handling", [py, "tests/remote_failures.py"]),
            ("OpenCode native LiteLLM integration", [py, "tests/opencode.py"]),
            ("OpenCode install, settings, upgrade and removal", [py, "tests/opencode-setup.py"]),
            ("client-only install", [py, "tests/remote_install.py"]),
            ("client-only launch", [py, "tests/remote_launch.py"]),
            ("client-only commands", [py, "tests/remote_cli.py"]),
            ("shared key, /ollama pass-through, app models", [py, "tests/sharing.py"]),
            ("measurement drivers (fixtures, no model)", [py, "tests/measurement-contracts.py"]),
        ]),
        ("INVARIANTS", [
            ("generation is a fixed point", _fixed_point),
            ("litellm runtime matches the validated version", _version_current),
            ("shell parses (bash -n, zsh -n) and passes ShellCheck", _shell_clean),
            ("python parses at 3.13 and meets standard §8a (ruff)", _ruff_clean),
            ("src type-checks clean, each integration in its own runtime (pyright)", _pyright_clean),
            ("every module imports on the floor interpreter (3.13)", _floor_imports),
            ("the repository root holds only project concepts", _root_is_clean),
            ("no suite changed the user's own files", user_files_kept),
        ]),
    ]
    if full:
        suites[0][1].insert(0, ("client compatibility (3 dialects x 3 modes)",
                                ["/bin/bash", "tests/client-compatibility.sh"]))
    return suites


def _fixed_point(repo: pathlib.Path) -> tuple[int, str]:
    """Check the generated cfg is deployed and a second run changes nothing."""
    from ailocal import policy as P
    generated = P.state_root() / "litellm" / "config.yaml"
    before = generated.read_bytes() if generated.is_file() else b""
    r = subprocess.run([sys.executable, "-m", "ailocal.generation"],
                       cwd=repo, capture_output=True, text=True)
    if r.returncode:
        return 1, r.stdout + r.stderr
    return (0, "") if generated.read_bytes() == before else (1, "generation is not a fixed point")


def _version_current(repo: pathlib.Path) -> tuple[int, str]:
    r = S.check_litellm_version()
    return (0 if r.status is not FAIL else 1), r.summary


def _shell_clean(repo: pathlib.Path) -> tuple[int, str]:
    """Run bash -n/zsh -n on all scripts; ShellCheck bash only (no zsh)."""
    if not shutil.which("shellcheck"):
        return 1, "shellcheck is required: brew install shellcheck"
    bad = []
    shells = {"bash": ["tests/**/*.sh", f"{RES}/clients/*.sh", f"{RES}/deploy/**/*.sh"],
              "zsh": [f"{RES}/clients/*.zsh"]}
    for shell, patterns in shells.items():
        for pattern in patterns:
            for f in sorted(repo.glob(pattern)):
                r = subprocess.run([shell, "-n", str(f)], capture_output=True, text=True)
                if r.returncode:
                    bad.append(f"{f.name}: {r.stderr.strip()}")
                if shell == "bash":
                    r = subprocess.run(["shellcheck", "-x", "--severity=warning", "-f", "gcc", str(f)],
                                       capture_output=True, text=True, cwd=repo)
                    if r.stdout.strip():
                        bad.append(r.stdout.strip())
    return (1, "\n".join(bad)) if bad else (0, "")


def _ruff_clean(repo: pathlib.Path) -> tuple[int, str]:
    """Parse at the requires-python floor; enforce standard §8a docstrings."""
    if not shutil.which("ruff"):
        return 1, "ruff is required: pipx install ruff"
    r = subprocess.run(["ruff", "check", "--output-format", "concise", "src", "tests"],
                       capture_output=True, text=True, cwd=repo)
    return r.returncode, r.stdout.strip()


def _pyright_clean(repo: pathlib.Path) -> tuple[int, str]:
    """Type-check src on this venv, each integration in its provisioned one."""
    exe = os.environ.get("AILOCAL_PYRIGHT") or shutil.which("pyright")
    if not exe:
        return 1, "pyright is required: npm i -g pyright, or set AILOCAL_PYRIGHT"
    runs = {"src": [exe, "--outputjson", "--pythonpath", sys.executable, "src"]}
    for d in sorted((repo / RES / "integrations").iterdir()):
        if not (d / "requirements.txt").is_file():
            continue
        py = policy.state_root() / d.name / ".venv/bin/python"
        if not py.is_file():
            return 1, f"{d.name} runtime missing: {py}; run: ailocal clients claude codex"
        runs[d.name] = [exe, "--outputjson", "-p", "tests/pyright-integrations.json",
                        "--pythonpath", str(py), str(d.relative_to(repo))]
    procs = {k: subprocess.Popen(c, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True) for k, c in runs.items()}
    bad = []
    for name, proc in procs.items():
        try:
            out, err = proc.communicate(timeout=600)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        try:
            report = json.loads(out)
        except ValueError:
            bad.append(f"{name}: pyright error (exit {proc.returncode}): {(err or out).strip()[:300]}")
            continue
        # Zero files analysed is a misconfiguration, never a clean pass.
        if proc.returncode or not report["summary"]["filesAnalyzed"]:
            errors = [f"{d['file']}:{d['range']['start']['line'] + 1}: error: {d['message']}"
                      for d in report["generalDiagnostics"] if d["severity"] == "error"]
            bad.append(f"{name}: exit {proc.returncode}, "
                       f"{report['summary']['filesAnalyzed']} files analysed")
            bad += errors
    return (1 if bad else 0), "\n".join(bad)


def _floor_imports(repo: pathlib.Path) -> tuple[int, str]:
    """Import every ailocal module on the requires-python floor interpreter."""
    minor = re.search(r'requires-python = ">=3\.(\d+)"',
                      (repo / "pyproject.toml").read_text()).group(1)
    exe = shutil.which(f"python3.{minor}")
    if not exe:
        return 1, f"python3.{minor} is required: brew install python@3.{minor}"
    code = ("import importlib, pkgutil, sys; sys.path.insert(0, 'src'); import ailocal\n"
            "bad = []\n"
            "for m in pkgutil.walk_packages(ailocal.__path__, 'ailocal.'):\n"
            "    if '.resources' in m.name: continue\n"
            "    try: importlib.import_module(m.name)\n"
            "    except BaseException as e: bad.append(f'{m.name}: {e!r}')\n"
            "print('\\n'.join(bad)); sys.exit(1 if bad else 0)")
    r = subprocess.run([exe, "-I", "-c", code], capture_output=True, text=True, cwd=repo)
    return r.returncode, (r.stdout + r.stderr).strip()


def _root_is_clean(repo: pathlib.Path) -> tuple[int, str]:
    """Check nothing generated is indexed and suites left no untracked file."""
    tracked = subprocess.run(["git", "ls-files"], cwd=repo, capture_output=True, text=True)
    if tracked.returncode:
        return 1, "could not list the tracked root"
    extra = sorted({p.split("/", 1)[0] for p in tracked.stdout.split()} - ROOT_ALLOWED)
    if extra:
        return 1, "tracked at the repository root: " + ", ".join(extra)
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                            cwd=repo, capture_output=True, text=True)
    created = sorted(l[3:] for l in status.stdout.splitlines() if l.startswith("?? "))
    return (1, "untracked files in the checkout: " + ", ".join(created[:10])) if created else (0, "")


def _gate(argv: list[str]) -> int:
    full = "--full" in argv
    repo = _repo()
    _preconditions(repo)
    print("═" * 70 + "\n ailocal regression gate\n" + "═" * 70)
    passed, failures, slow = 0, [], []
    logs = policy.state_root() / "gate" / time.strftime("%Y%m%dT%H%M%S")
    for heading, entries in _suites(full):
        print(f"\n{heading}")
        for label, runner in entries:
            started = time.monotonic()
            if callable(runner):
                try:
                    rc, out = runner(repo)
                except Exception as exc:  # noqa: BLE001
                    rc, out = 1, f"{type(exc).__name__}: {exc}"
            else:
                try:
                    r = subprocess.run(runner, cwd=repo, capture_output=True, text=True, timeout=STUCK_S)
                    rc, out = r.returncode, r.stdout + r.stderr
                except subprocess.TimeoutExpired as exc:
                    rc, out = 1, f"{(exc.stdout or b'').decode(errors='replace')}\nError: no end after {STUCK_S}s"
            seconds = int(time.monotonic() - started)
            mark = (f" \033[33m[{seconds}s]\033[0m" if seconds >= SLOW_S
                    else f" ({seconds}s)" if seconds >= 2 else "")
            if seconds >= SLOW_S:
                slow.append(f"{label} ({seconds}s)")
            if rc == 0:
                print(f"  \033[32mPASS\033[0m  {label}{mark}")
                passed += 1
                continue
            print(f"  \033[31mFAIL\033[0m  {label}{mark}")
            for line in [l for l in out.splitlines()
                         if re.search(r"FAIL|[Ee]rror|Traceback|not idempotent", l)][:8]:
                print(f"          {line}")
            # The excerpt can miss the cause; a transient needs it all.
            log = logs / (re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:60] + ".log")
            logs.mkdir(parents=True, exist_ok=True)
            log.write_text(out)
            print(f"          full output: {log}")
            failures.append(label)

    print("\n" + "═" * 70)
    if failures:
        print(f" REGRESSION GATE: {len(failures)} FAILED, {passed} passed")
        for label in failures:
            print(f"   - {label}")
        return 1
    print(f" REGRESSION GATE: all {passed} checks passed")
    for label in slow:
        print(f"   slow (>= {SLOW_S}s): {label}")
    if not full:
        print(" (add --full for the client compatibility matrix)")
    return 0


if __name__ == "__main__":
    sys.exit(_gate(sys.argv[1:]))
