"""Host-machine checks that only doctor renders.

Mostly WARN: a misplaced store or a cold model is expensive, not broken.
"""

from __future__ import annotations

import os
import pathlib
import shutil

from . import PASS, SKIP, WARN, CheckResult
from ailocal import policy as P
from ailocal.primitives import command_output
from .services import INSPECT_TIMEOUT, OLLAMA, Unreachable, http_json, ollama_listener_pid, ollama_loaded

#: Oldest stock Ollama to run, and why; raise it when an advisory is fixed.
OLLAMA_MINIMUM = ("0.40.24", "it links the x/net fixed for GO-2026-7051")

def check_env_file() -> CheckResult:
    """Check both env files; the hand-edited user file is the one loosened."""
    from .. import environment
    generated = environment.generated_file()
    if not generated.is_file():
        return CheckResult("env", WARN, f"{generated.name} not found",
                           remediation="ailocal install")
    loose = [p for p in (generated, environment.user_file())
             if p.is_file() and p.stat().st_mode & 0o077]
    if loose:
        return CheckResult("env", WARN, "environment file readable by other users",
                           ", ".join(f"{p}: {oct(p.stat().st_mode & 0o777)}"
                                     for p in loose),
                           "chmod 600 " + " ".join(str(p) for p in loose))
    return CheckResult("env", PASS, "environment present (generated + user)")


def check_cli_tools() -> list[CheckResult]:
    out = []
    # Required tools only; jq use always falls back. rg: generated instructions
    # use it, macOS ships none, Claude Code falls back to PATH's (#64).
    for tool, fix in (("docker", "brew install --cask docker-desktop"),
                      *([("ollama", "brew install --cask ollama-binary")] if P.uses_ollama() else []),
                      ("rg", "brew install ripgrep")):
        found = shutil.which(tool)
        out.append(CheckResult(f"cli:{tool}", PASS if found else WARN,
                               f"{tool} present" if found else f"{tool} CLI not found",
                               remediation=None if found else fix))
    return out


def ollama_upgrade() -> str:
    """Return the command that upgrades the stock Ollama on PATH."""
    real = os.path.realpath(P.stock_ollama_binary())
    if "/Caskroom/" in real:
        return "brew upgrade --cask ollama-binary"
    if "/Cellar/" in real:
        return "brew upgrade ollama && ailocal install"  # no watcher restarts a formula
    return "install a newer Ollama, then run ailocal install"


def check_ollama_release() -> CheckResult:
    """Check the running stock Ollama is not older than the minimum."""
    from .. import version_policy
    minimum, why = OLLAMA_MINIMUM
    if P.ollama_patch_selection():
        return CheckResult("ollama-release", SKIP, "patched Ollama selected; the stock minimum does not apply")
    try:
        running = version_policy.stable(str(http_json(f"{OLLAMA}/api/version").get("version") or ""))
    except Unreachable:
        running = ""
    if not running:
        return CheckResult("ollama-release", SKIP, "Ollama release unknown: the daemon named none")
    if version_policy.key(running) < version_policy.key(minimum):
        return CheckResult("ollama-release", WARN, f"Ollama {running} is older than {minimum}",
                           f"{minimum} is the minimum because {why}", ollama_upgrade())
    return CheckResult("ollama-release", PASS, f"Ollama {running} meets the minimum {minimum}")


def check_opencode_release() -> CheckResult:
    """Check the `opencode` on PATH is not older than the tested release."""
    from .. import opencode, opencode_setup
    found = opencode.installed_version()
    if found is None:
        return CheckResult("client", SKIP, "OpenCode not installed (optional)")
    if opencode_setup.is_older(found):
        return CheckResult("client", WARN, f"OpenCode {found or 'release unknown'} is not the tested {opencode.VERSION}",
                           remediation=opencode_setup.remedy())
    return CheckResult("client", PASS, f"OpenCode {found}")


def outdated_tools() -> list[CheckResult]:
    """Return a warning for each supporting tool that needs an upgrade."""
    results = [check_ollama_release()] if P.uses_ollama() else []
    return [r for r in (*results, check_opencode_release()) if r.status is WARN]


def _models_dir() -> str:
    """Return the running daemon's OLLAMA_MODELS, else the launchctl value."""
    pid = ollama_listener_pid()
    if pid:
        for tok in command_output("ps", "eww", "-p", pid, timeout=INSPECT_TIMEOUT).split():
            if tok.startswith("OLLAMA_MODELS="):
                return tok.split("=", 1)[1]
    return command_output("launchctl", "getenv", "OLLAMA_MODELS", timeout=INSPECT_TIMEOUT)


def check_model_store() -> list[CheckResult]:
    """Check the model store; unset OLLAMA_MODELS silently uses ~/.ollama."""
    out = []
    target = _models_dir()
    home_store = pathlib.Path.home() / ".ollama" / "models"
    if not target:
        out.append(CheckResult(
            "model-store", WARN,
            "OLLAMA_MODELS unset — models go to ~/.ollama, not the shared store",
            remediation="ailocal install, then restart Ollama"))
    elif not os.path.isdir(target):
        out.append(CheckResult("model-store", WARN,
                               f"OLLAMA_MODELS={target} does not exist"))
    elif not os.access(target, os.W_OK):
        out.append(CheckResult("model-store", WARN,
                               f"OLLAMA_MODELS={target} is not writable — pulls will fail"))
    else:
        size = command_output("du", "-sh", target,
                              timeout=INSPECT_TIMEOUT).split("\t")[0] or "?"
        out.append(CheckResult("model-store", PASS, f"OLLAMA_MODELS={target} ({size})"))

    if (home_store.is_dir() and any(home_store.iterdir())
            and str(home_store) != target):
        size = command_output("du", "-sh", str(home_store),
                              timeout=INSPECT_TIMEOUT).split("\t")[0] or "?"
        out.append(CheckResult(
            "orphan-store", WARN,
            f"{home_store} holds {size} that Ollama cannot see",
            remediation="ailocal install"))
    return out


def check_residency(model: str) -> CheckResult:
    """Report whether the model is loaded; idle unloading is normal."""
    loaded = {m.split(":", 1)[0] for m in ollama_loaded()}
    if model.split(":", 1)[0] in loaded:
        return CheckResult("residency", PASS, f"model loaded: {model}")
    return CheckResult("residency", PASS, f"model not loaded: {model}; the next request loads it")


def check_parallelism(context: int) -> CheckResult:
    """Report parallelism with context; KV cache is allocated per slot."""
    npar = os.environ.get("OLLAMA_NUM_PARALLEL") or command_output(
        "launchctl", "getenv", "OLLAMA_NUM_PARALLEL", timeout=INSPECT_TIMEOUT) or "default"
    return CheckResult("parallelism", PASS,
                       f"OLLAMA_NUM_PARALLEL={npar}, primary context={context} "
                       f"(KV is allocated per slot)")


def doctor_only_checks(primary_model: str, primary_context: int) -> list[CheckResult]:
    results = [check_env_file(), *check_cli_tools()]
    if not P.uses_ollama():
        return results
    return [*results, check_ollama_release(), *check_model_store(),
            check_residency(primary_model), check_parallelism(primary_context)]
