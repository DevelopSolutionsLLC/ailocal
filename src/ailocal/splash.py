"""Serve GGUF models through Splash, beside Ollama, as launchd agents.

Only roles with `engine = "splash"` use it. A server holds one model, the main
or the cyber one, and the proxy's model_room hook lets one of them hold weights
at a time. ailocal keeps the weights itself, by pinned revision. Nothing here
falls back to Ollama: without its server an alias fails.
"""
from __future__ import annotations

import contextlib
import json
import platform
import re
import shutil
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import engine_runtime, environment, model_sources, policy
from .engine_runtime import KEY, EngineError
from .primitives import Unreachable, command_output, wait_until
from .primitives import fetch as http_fetch
from .report import ok, step, warn

#: Memory in GB that macOS and Docker keep beside every model.
SYSTEM_GB = 16
#: The oldest macOS that the pinned engine is built for.
MIN_MACOS = [26, 4]


@dataclass(frozen=True)
class Server:
    """One Splash process: the model that `serves` names, on its own port."""
    name: str
    port: int
    serves: tuple[str, ...]

    @property
    def label(self) -> str:
        return f"com.ailocal.splash-{self.name}"

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def container_url(self) -> str:
        """Where the proxy's container reaches it."""
        return f"http://host.docker.internal:{self.port}/v1"

    @property
    def home(self) -> Path:
        return _data() / self.name


#: In start order: the main model loads last and stays in memory.
SERVERS = (Server("cyber", 11436, ("cyber",)), Server("main", 11435, ("primary", "fast")))


def server_of(role: str) -> Server:
    return next(server for server in SERVERS if role in server.serves)


def spec() -> dict:
    """Return the pinned release."""
    with (policy.data_root() / "deploy/splash/runtime.toml").open("rb") as stream:
        return tomllib.load(stream)


def roles(server: Server | None = None) -> dict[str, dict]:
    """Return the resolved roles on Splash, or those of one server."""
    return {name: role for name, role in policy.effective_summary()["roles"].items()
            if role["enabled"] and role["engine"] == "splash" and (server is None or name in server.serves)}


def settings() -> dict:
    """Return the active profile's `[splash]` section."""
    return policy.load_profile(policy.resolve_active_tier())["splash"]


def runtime_dir() -> Path:
    return engine_runtime.root_of("splash") / spec()["version"]


def _data() -> Path:
    return policy.state_root() / "splash"


def _drafts() -> Path:
    return engine_runtime.root_of("splash-draft")


def _draft_dir() -> Path:
    return _drafts() / settings()["draft"]["revision"]


def host_problem(ram_gb: float | None = None, wired_limit_mb: str | None = None) -> str | None:
    """Return why this Mac cannot run the profile's Splash roles, or None."""
    version = command_output("/usr/bin/sw_vers", "-productVersion")
    if [int(part) for part in re.findall(r"\d+", version)[:2]] < MIN_MACOS:
        return (f"Splash needs macOS {'.'.join(map(str, MIN_MACOS))} or newer; "
                f"this Mac has {version or 'an unreadable version'}")
    chip = command_output("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string")
    if platform.machine() != "arm64" or re.match(r"Apple M[12]\b", chip):
        return f"Splash needs an Apple M3 or newer; this Mac has {chip or platform.machine()}"
    if ram_gb is None:
        ram_gb = int(command_output("/usr/sbin/sysctl", "-n", "hw.memsize") or 0) / 1024 ** 3
    own = settings()
    need = own["max_memory_gb"] + own["reserve_gb"] + SYSTEM_GB
    if need > ram_gb:
        return (f"splash.max_memory_gb {own['max_memory_gb']} + splash.reserve_gb {own['reserve_gb']} (renders and "
                f"Ollama models loaded beside Splash) + {SYSTEM_GB} GB for macOS and Docker = {need} GB; "
                f"this Mac has {ram_gb:.0f} GB")
    if wired_limit_mb is None:
        wired_limit_mb = command_output("/usr/sbin/sysctl", "-n", "iogpu.wired_limit_mb")
    if wired_limit_mb != "0":
        return (f"iogpu.wired_limit_mb is {wired_limit_mb or 'unreadable'}, so models may take the memory macOS needs; "
                "set it back to 0")
    return None


def verify() -> bool:
    """Return whether the installed runtime is the pinned one, unmodified."""
    return engine_runtime.intact(runtime_dir()) == spec()["sha256"]


def _pinned(unpacked: Path) -> bool:
    return json.loads((unpacked / "release.json").read_text()).get("commit") == spec()["commit"]


def _install_draft() -> None:
    target = _draft_dir()
    if (target / "model.safetensors").is_file():
        return
    fetched = model_sources.fetch(settings()["draft"])
    shutil.rmtree(target.parent, ignore_errors=True)    # An earlier revision.
    target.parent.mkdir(parents=True)
    shutil.move(fetched, target)
    ok("Splash draft model installed")


def _weights(model: str, source: dict) -> tuple[Path, Path | None]:
    """Return the stored weights, by the first part, and the projector."""
    paths = model_sources.stored(source)
    if not paths:
        raise EngineError(f"the files of {model} are not in {policy.weights_root()}; run ailocal install")
    heads = [path for path in paths if "mmproj" in path.name]
    return min(path for path in paths if path not in heads), heads[0] if heads else None


def command(server: Server) -> list[str]:
    """Return the server's command line for the active profile."""
    served, own, root = roles(server), settings(), runtime_dir()
    model = next(iter(served.values()))["model"]
    weights, projector = _weights(model, next(iter(served.values()))["source"])
    idle = [str(policy.splash_idle_release(role["keep_alive"])) for role in served.values()]
    return ["/bin/sh", "-c", engine_runtime.wrapper(KEY), str(environment.generated_file()),
            str(root / "python/bin/python3"), "-B", "-m", "install.launcher", "serve",
            "--model", "local/" + model.replace(":", "-"), "--served-model-name", model,
            "--model-dir", str(weights), *(["--mmproj", str(projector)] if projector else ["--language-only"]),
            "--draft-model", str(_draft_dir()), "--offline", "--no-webui",
            "--host", "127.0.0.1", "--port", str(server.port), "--allowed-host", "host.docker.internal",
            # Without it the model ended 8 of 31 checks inside its thinking.
            "--strict-thinking", "auto",
            "--max-context", str(max(role["total_context"] for role in served.values())),
            "--max-memory", f"{own['max_memory_gb']}G", "--idle-release", max(idle, key=policy.idle_seconds)]


def _ask(server: Server, path: str, timeout: float, payload: dict | None = None) -> int:
    """Return the status of a request with the server's own key."""
    return http_fetch(server.url + path, payload=payload, timeout=timeout, direct=True,
                      headers={"Authorization": f"Bearer {environment.value(KEY)}"})[0]


#: The states of a live server that does not serve, and what each one means.
WHY = {"not ready": "runs but is not ready: memory is short or its engine is recovering",
       "stuck": "is stuck: macOS has not ended its failed engine; if this lasts for minutes, restart this Mac"}


def state(server: Server) -> str:
    """Return "ready", or what the server does instead.

    "not ready" is a live server that is short of memory or recovering; a
    restart would end its requests and load the model again. "stuck" is one
    whose failed engine macOS has not ended (incoai/splash#1189). The server
    recovers if that engine ends; if not, only a restart of the Mac helps.
    """
    try:
        status = _ask(server, "/v1/models", timeout=5)
        if status != 200:
            return f"answering {status} to its own key"
        ready, health = (http_fetch(f"{server.url}/{name}", timeout=5, direct=True)[0] for name in ("ready", "health"))
        return "ready" if ready == 200 else "stuck" if health == 503 else "not ready"
    except Unreachable:
        return "not answering"


def _alive(server: Server) -> bool:
    return state(server) in WHY | {"ready": ""}


def _released(server: Server) -> bool:
    """Ask the server to free its weights; return whether it holds none.

    It answers 409 or 503 while it works or loads, and any other error when it
    holds nothing. A later request loads the weights again.
    """
    try:
        return _ask(server, "/v1/memory/release", payload={}, timeout=10) not in (409, 503)
    except Unreachable:
        return True


def install() -> None:
    """Fetch the runtime and the draft model; the only step that downloads.

    A profile without a Splash role needs neither, so they are deleted.
    """
    if not roles():
        if engine_runtime.root_of("splash").is_dir() or _drafts().is_dir():
            remove()
        return
    step("Splash")
    if problem := host_problem():
        raise EngineError(problem)
    environment.ensure_generated()
    engine_runtime.install("Splash", spec(), runtime_dir(), _pinned)
    _install_draft()
    for role in roles().values():
        model_sources.store(role["source"])
    ok("Splash weights present")


def stop(*servers: Server) -> bool:
    """Unregister these servers, or all; return whether one was registered."""
    from . import install as services
    existed = False
    for server in servers or SERVERS:
        path = services.LA_DIR / f"{server.label}.plist"
        if path.exists():
            existed = True
            services._bootout(server.label)
            path.unlink()
    return existed


def _free_ollama() -> None:
    """Unload the models that Splash serves now from Ollama's memory."""
    every = policy.effective_summary()["roles"].values()
    kept = {role["model"] for role in every if role["enabled"] and role["engine"] != "splash"}
    for model in ({role["model"] for role in roles().values()} - kept) & model_sources.loaded():
        with contextlib.suppress(Unreachable):
            http_fetch(f"{policy.ollama_url().rstrip('/')}/api/generate", payload={"model": model, "keep_alive": 0},
                       timeout=30)


def _launch(server: Server) -> None:
    """Run one server, or keep the one that already runs this command."""
    from . import install as services
    argv = command(server)
    # A server that another start has just launched gets time to answer.
    if not (services.agent_runs(server.label, argv) and wait_until(lambda: _alive(server), 30, 1)):
        for one in SERVERS:     # A second engine would not fit beside that one's.
            if state(one) == "stuck":
                raise EngineError(f"Splash's {one.name} server {WHY['stuck']}")
        others = [other for other in SERVERS if other != server]
        if not wait_until(lambda: all(map(_released, others)), 60, 1):
            raise EngineError("the other Splash model is answering and keeps its memory; run ailocal start "
                              "when it has finished")
        _free_ollama()
        services._write_agent(server.label, argv, keep_alive=True,
                              env={"SPLASH_DATA_DIR": str(server.home / "data")}, cwd=runtime_dir())
        wait_until(lambda: state(server) == "ready", 120, 1)
    if not _alive(server):
        raise EngineError(f"it is {state(server)}; see {services.LOG_DIR / f'{server.label}.err.log'}")


def start() -> None:
    """Run the servers the profile asks for and remove the others.

    A dead server is unregistered, or launchd would retry for ever. A live one
    stays, with the command it has.
    """
    wanted = [server for server in SERVERS if roles(server)]
    for server in SERVERS:
        if server not in wanted and stop(server):
            ok(f"Splash's {server.name} server stopped: no role of the profile uses it")
    if not wanted:
        return
    if problem := host_problem():
        stop()
        raise EngineError(problem)
    if not verify() or not (_draft_dir() / "model.safetensors").is_file():
        stop()
        raise EngineError("Splash is not installed for this profile; run ailocal install")
    failed = []
    for server in wanted:
        aliases = ", ".join(f"ailocal-{name}" for name in roles(server))
        try:
            _launch(server)
        except (OSError, ValueError, EngineError) as error:
            if not _alive(server):
                stop(server)
            failed.append(f"{aliases}: {error}")
            continue
        if (now_is := state(server)) == "ready":
            ok(f"Splash serves {aliases}")
        else:
            failed.append(f"{aliases}: Splash {WHY.get(now_is, f'is {now_is}')}")
    engine_runtime.prune("splash", runtime_dir())
    if failed:
        raise EngineError("; ".join(failed))
    for server in SERVERS:      # Links of 0.24.0, which its servers reload from.
        shutil.rmtree(server.home / "weights", ignore_errors=True)


def remove() -> None:
    """Remove the agents, the draft and every intact runtime, no weights."""
    stop()
    for root in (_data(), _drafts()):
        shutil.rmtree(root, ignore_errors=True)
    for path in (kept := engine_runtime.prune("splash")):
        warn(f"kept a modified Splash runtime; delete it yourself if you do not use it: {path}")
    if engine_runtime.root_of("splash").is_dir() and not kept:
        engine_runtime.root_of("splash").rmdir()
