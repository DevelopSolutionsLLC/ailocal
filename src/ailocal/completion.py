"""Serve autocomplete through llama.cpp's llama-server, as a launchd agent.

Only a `[completion]` role with `engine = "llama-server"` uses it; Splash has
no autocomplete, and Ollama would run for this one small model alone.
"""
from __future__ import annotations

import shutil
import subprocess
import tomllib
from fnmatch import fnmatchcase
from pathlib import Path

from . import engine_runtime, environment, model_sources, policy
from .engine_runtime import EngineError
from .primitives import Unreachable, wait_until
from .primitives import fetch as http_fetch
from .report import ok, step, warn

ENGINE = "llama-server"
LABEL = "com.ailocal.completion"
PORT = 11437
URL = f"http://127.0.0.1:{PORT}"
CONTAINER_URL = f"http://host.docker.internal:{PORT}/v1"
#: The archive's other programs are not needed, one of them an RPC server.
KEPT = ("llama-server", "lib*.dylib", "LICENSE*")
#: The prompt is already in the model's fill-in-the-middle form.
PLAIN = "{% for message in messages %}{{ message.content }}{% endfor %}"


def spec() -> dict:
    """Return the pinned release."""
    with (policy.data_root() / "deploy/llama/runtime.toml").open("rb") as stream:
        return tomllib.load(stream)


def role() -> dict | None:
    """Return the resolved role when llama-server serves it."""
    found = policy.effective_summary()["roles"].get("completion")
    return found if found and found["enabled"] and found["engine"] == ENGINE else None


def runtime_dir() -> Path:
    return engine_runtime.root_of("llama") / spec()["version"]


def verify() -> bool:
    """Return whether the installed runtime is the pinned one, unmodified."""
    return engine_runtime.intact(runtime_dir()) == spec()["sha256"]


def _accept(unpacked: Path) -> bool:
    for path in unpacked.iterdir():
        if not any(fnmatchcase(path.name, kept) for kept in KEPT):
            path.unlink() if path.is_symlink() or path.is_file() else shutil.rmtree(path)
    said = subprocess.run([str(unpacked / "llama-server"), "--version"], capture_output=True, text=True, timeout=30)
    return f"build {spec()['version'].removeprefix('b')}," in said.stdout + said.stderr


def install() -> None:
    """Fetch the runtime and the model; without the role, delete the runtime."""
    held = role()
    if not held:
        if engine_runtime.root_of("llama").is_dir():
            remove()
        return
    step("Autocomplete")
    environment.ensure_generated()
    engine_runtime.install("llama-server", spec(), runtime_dir(), _accept)
    model_sources.store(held["source"])
    ok(f"{held['model']} present")


def command(held: dict) -> list[str]:
    """Return the server's command line for the active profile."""
    paths, idle = model_sources.stored(held["source"]), str(policy.splash_idle_release(held["keep_alive"]))
    if not paths:
        raise EngineError(f"the file of {held['model']} is not in {policy.weights_root()}; run ailocal install")
    return ["/bin/sh", "-c", engine_runtime.wrapper("LLAMA_API_KEY"), str(environment.generated_file()),
            str(runtime_dir() / "llama-server"), "--model", str(paths[0]), "--alias", held["model"],
            "--host", "127.0.0.1", "--port", str(PORT), "--ctx-size", str(held["total_context"]), "--parallel", "1",
            "--jinja", "--chat-template", PLAIN, "--no-ui", "--no-slots", "--offline", "--log-verbosity", "2",
            "--sleep-idle-seconds", "-1" if idle == "off" else str(policy.idle_seconds(idle))]


def state() -> str:
    """Return "ready", or what the server does instead; it may be asleep."""
    try:
        if http_fetch(f"{URL}/health", timeout=5, direct=True)[0] != 200:
            return "not ready"
        status, _ = http_fetch(f"{URL}/props", timeout=5, direct=True,
                               headers={"Authorization": f"Bearer {environment.value(engine_runtime.KEY)}"})
        return "ready" if status == 200 else f"answering {status} to its own key"
    except Unreachable:
        return "not answering"


def stop() -> bool:
    """Unregister the server; return whether it was registered."""
    from . import install as services
    path = services.LA_DIR / f"{LABEL}.plist"
    if not path.exists():
        return False
    services._bootout(LABEL)
    path.unlink()
    return True


def start() -> None:
    """Run the server the profile asks for, or remove it."""
    held = role()
    if not held:
        if stop():
            ok("the autocomplete server stopped: no role of the profile uses it")
        return
    if not verify():
        stop()
        raise EngineError("llama-server is not installed for this profile; run ailocal install")
    from . import install as services
    argv = command(held)
    if not (services.agent_runs(LABEL, argv) and state() == "ready"):
        services._write_agent(LABEL, argv, keep_alive=True, cwd=runtime_dir())
        if not wait_until(lambda: state() == "ready", 60, 1):
            stop()      # Or launchd would retry for ever.
            raise EngineError(f"ailocal-completion: llama-server is {state()}; "
                              f"see {services.LOG_DIR / f'{LABEL}.err.log'}")
    ok("llama-server serves ailocal-completion")
    engine_runtime.prune("llama", runtime_dir())


def remove() -> None:
    """Remove the agent and every intact runtime, not the model."""
    stop()
    for path in (kept := engine_runtime.prune("llama")):
        warn(f"kept a modified llama-server; delete it yourself if you do not use it: {path}")
    if engine_runtime.root_of("llama").is_dir() and not kept:
        engine_runtime.root_of("llama").rmdir()
