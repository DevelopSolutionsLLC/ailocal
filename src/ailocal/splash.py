"""Serve one GGUF model through Splash, beside Ollama, as a launchd agent.

Only roles with `engine = "splash"` use it. The weights are hard links to the
blobs that Ollama imported under the profile's pin, so they take no disk space.
Nothing here falls back to Ollama: without the server its aliases fail.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import tarfile
import tomllib
import urllib.request
from pathlib import Path

from . import environment, model_sources, policy
from .primitives import Unreachable, command_output, sha256_file, wait_until
from .primitives import fetch as http_fetch
from .report import ok, step, warn

LABEL = "com.ailocal.splash"
PORT = 11435
URL = f"http://127.0.0.1:{PORT}"
#: Where the proxy's container reaches it.
CONTAINER_URL = f"http://host.docker.internal:{PORT}/v1"
KEY = "SPLASH_API_KEY"
#: Memory in GB that macOS and Docker keep beside every model.
SYSTEM_GB = 16

#: Launch agents are world-readable, so the key comes from the 0600 file.
WRAPPER = f"""\
{KEY}=$(/usr/bin/sed -n 's/^{KEY}=//p' "$0")
[ -n "${KEY}" ] || {{ echo "no {KEY} in $0; run ailocal install" >&2; exit 78; }}
export {KEY}
exec "$@"
"""


class SplashError(RuntimeError):
    """A failed Splash step, worded for the operator."""


def spec() -> dict:
    """Return the pinned release."""
    with (policy.data_root() / "deploy/splash/runtime.toml").open("rb") as stream:
        return tomllib.load(stream)


def roles() -> dict[str, dict]:
    """Return the active profile's roles on Splash, resolved."""
    return {name: role for name, role in policy.effective_summary()["roles"].items()
            if role["enabled"] and role["engine"] == "splash"}


def settings() -> dict:
    """Return the active profile's `[splash]` section."""
    return policy.load_profile(policy.resolve_active_tier())["splash"]


def runtime_dir() -> Path:
    return _runtimes() / spec()["version"]


def _runtimes() -> Path:
    """Return a root apart from Ollama's, which prunes what it does not own."""
    return policy.ollama_runtime_root().parent / "splash"


def _data() -> Path:
    return policy.state_root() / "splash"


def _draft_dir() -> Path:
    return _data() / "draft" / settings()["draft"]["revision"]


def host_problem(ram_gb: float | None = None, wired_limit_mb: str | None = None) -> str | None:
    """Return why this Mac cannot run the profile's Splash roles, or None."""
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


def _inventory(root: Path) -> dict[str, str]:
    """Hash every file; a link counts by its target."""
    return {str(p.relative_to(root)): f"-> {os.readlink(p)}" if p.is_symlink() else sha256_file(p)
            for p in sorted(root.rglob("*"))
            if (p.is_symlink() or p.is_file()) and p != root / "receipt.json"}


def _intact(root: Path) -> str | None:
    """Return the archive checksum of an unmodified runtime, or None.

    It finds damage, not a change by someone who also rewrites the receipt.
    """
    try:
        receipt = json.loads((root / "receipt.json").read_text())
        return receipt["sha256"] if receipt["owner"] == "ailocal" and receipt["files"] == _inventory(root) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def verify() -> bool:
    """Return whether the installed runtime is the pinned one, unmodified."""
    return _intact(runtime_dir()) == spec()["sha256"]


def _prune(keep: Path | None = None) -> list[Path]:
    """Remove intact runtimes other than `keep`; return the modified ones."""
    others = [p for p in _runtimes().iterdir() if p != keep] if _runtimes().is_dir() else []
    for path in others:
        if _intact(path):
            shutil.rmtree(path)
    return [path for path in others if path.exists()]


def _install_runtime() -> None:
    pin, root = spec(), runtime_dir()
    if verify():
        return
    if root.exists():
        raise SplashError(f"{root} is not the release ailocal installed; look at it, delete it, then retry")
    work = root.with_name(root.name + ".incoming")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        archive = work / "archive.tar.gz"
        with urllib.request.urlopen(pin["url"], timeout=60) as response, archive.open("wb") as stream:
            shutil.copyfileobj(response, stream, 1024 * 1024)
        if sha256_file(archive) != pin["sha256"]:
            raise SplashError(f"Splash {pin['version']}: the archive differs from the pinned checksum")
        with tarfile.open(archive) as bundle:
            bundle.extractall(work / "out", filter="data")
        tops = list((work / "out").iterdir())
        if len(tops) != 1 or json.loads((tops[0] / "release.json").read_text()).get("commit") != pin["commit"]:
            raise SplashError(f"Splash {pin['version']}: the archive is not the pinned commit")
        (tops[0] / "receipt.json").write_text(json.dumps(
            {"owner": "ailocal", "sha256": pin["sha256"], "files": _inventory(tops[0])}, indent=1))
        tops[0].rename(root)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ok(f"Splash {pin['version']} installed")


def _install_draft() -> None:
    target = _draft_dir()
    if (target / "model.safetensors").is_file():
        return
    fetched = model_sources.fetch(settings()["draft"])
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(fetched, target)
    ok("Splash draft model installed")


def _link_weights(model: str) -> tuple[Path, Path | None]:
    """Link the model's blobs as files; return its weights and projector."""
    blobs = policy.ollama_model_store() / "blobs"
    digest = model_sources._digest(model)
    if not digest:
        raise SplashError(f"Ollama does not list {model}; run ailocal install")
    layers = json.loads((blobs / f"sha256-{digest.removeprefix('sha256:')}").read_text())["layers"]
    kinds = {"application/vnd.ollama.image.model": [], "application/vnd.ollama.image.projector": []}
    for layer in layers:
        kinds.get(layer["mediaType"], []).append(layer)
    weights, projectors = kinds.values()
    if not weights or len(projectors) > 1:
        raise SplashError(f"{model} has {len(weights)} weight files and {len(projectors)} projectors in Ollama's store")
    root = _data() / "weights" / digest.removeprefix("sha256:")[:16]
    root.mkdir(parents=True, exist_ok=True)

    def link(layer: dict, name: str) -> Path:
        # Splash finds the parts of a split GGUF by their published names.
        path, blob = root / name, blobs / layer["digest"].replace(":", "-")
        if not (path.exists() and path.samefile(blob)):
            path.unlink(missing_ok=True)
            os.link(blob, path)
        return path

    named = [link(layer, Path(layer.get("from") or "").name if len(weights) > 1 else "model.gguf")
             for layer in weights]
    for old in root.parent.iterdir():
        if old != root:
            shutil.rmtree(old)      # Links only; Ollama's store keeps its files.
    return named[0], link(projectors[0], "mmproj.gguf") if projectors else None


def command() -> list[str]:
    """Return the server's command line for the active profile."""
    served, own, root = roles(), settings(), runtime_dir()
    model = next(iter(served.values()))["model"]
    weights, projector = _link_weights(model)
    return ["/bin/sh", "-c", WRAPPER, str(environment.generated_file()),
            str(root / "python/bin/python3"), "-B", "-m", "install.launcher", "serve",
            "--model", "local/" + model.replace(":", "-"), "--served-model-name", model,
            "--model-dir", str(weights), *(["--mmproj", str(projector)] if projector else ["--language-only"]),
            "--draft-model", str(_draft_dir()), "--offline", "--no-webui",
            "--host", "127.0.0.1", "--port", str(PORT), "--allowed-host", "host.docker.internal",
            # Without it the model ended 8 of 31 checks inside its thinking.
            "--strict-thinking", "auto",
            "--max-context", str(max(role["total_context"] for role in served.values())),
            "--max-memory", f"{own['max_memory_gb']}G", "--idle-release", own["idle_release"]]


def state() -> str:
    """Return "ready", or what the server does instead.

    "not ready" is a live server that is short of memory or recovering; a
    restart would end its requests and load the model again.
    """
    try:
        status, _ = http_fetch(f"{URL}/v1/models", timeout=5, direct=True,
                               headers={"Authorization": f"Bearer {environment.value(KEY)}"})
        if status != 200:
            return f"answering {status} to its own key"
        return "ready" if http_fetch(f"{URL}/ready", timeout=5, direct=True)[0] == 200 else "not ready"
    except Unreachable:
        return "not answering"


def _alive() -> bool:
    return state() in ("ready", "not ready")


def install() -> None:
    """Fetch the runtime and the draft model; the only step that downloads."""
    if not roles():
        return
    step("Splash")
    if problem := host_problem():
        raise SplashError(problem)
    environment.ensure_generated()
    _install_runtime()
    _install_draft()


def stop() -> bool:
    """Unregister the server and drop its links; return whether there was one.

    A link that stays would hold the weights after `ollama rm`.
    """
    from . import install as services
    path = services.LA_DIR / f"{LABEL}.plist"
    existed = path.exists()
    if existed:
        services._bootout(LABEL)
        path.unlink()
    shutil.rmtree(_data() / "weights", ignore_errors=True)
    return existed


def start() -> None:
    """Run the server the profile asks for, or remove one it no longer names.

    A server that cannot run is unregistered, or launchd would retry for ever.
    """
    if not roles():
        if stop():
            ok("Splash stopped: no role of the profile uses it")
        return
    from . import install as services
    try:
        if problem := host_problem():
            raise SplashError(problem)
        if not verify() or not (_draft_dir() / "model.safetensors").is_file():
            raise SplashError("Splash is not installed for this profile; run ailocal install")
        argv = command()
        # A server that another start has just launched gets time to answer.
        if not (services.agent_runs(LABEL, argv) and wait_until(_alive, 30, 1)):
            services._write_agent(LABEL, argv, keep_alive=True, env={"SPLASH_DATA_DIR": str(_data() / "data")},
                                  cwd=runtime_dir())
            wait_until(lambda: state() == "ready", 120, 1)
        if not _alive():
            raise SplashError(f"Splash is {state()}; see {services.LOG_DIR / f'{LABEL}.err.log'}")
    except (OSError, ValueError, SplashError):
        stop()
        raise
    if state() != "ready":
        raise SplashError("Splash runs but is not ready: memory is short or its engine is recovering")
    _prune(runtime_dir())
    ok(f"Splash serves {', '.join('ailocal-' + name for name in roles())}")


def remove() -> None:
    """Remove the agent, the links, the draft and every intact runtime."""
    stop()
    shutil.rmtree(_data(), ignore_errors=True)
    for path in (kept := _prune()):
        warn(f"kept a modified Splash runtime; delete it yourself if you do not use it: {path}")
    if _runtimes().is_dir() and not kept:
        _runtimes().rmdir()
