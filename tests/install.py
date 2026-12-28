#!/usr/bin/env python3
"""Test install: weights, cfg ownership, Ollama, loopback, teardown consent.

Writes only temp roots; never reaches this machine's Docker or Ollama.
"""
import contextlib
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import RESOURCES, Suite  # noqa: E402
from ailocal import docker_desktop as D, install as I, model_sources as M  # noqa: E402

# No test may reach this machine's Docker Desktop: a real restore restarts it.
_NOWHERE = Path(tempfile.mkdtemp(prefix="ailocal-dd-"))
D.STORE, D.BACKEND, D.RECEIPT = _NOWHERE / "store.json", _NOWHERE / "backend.sock", _NOWHERE / "receipt.json"

S = Suite("INSTALL")
check, po = S.check, patch.object
quiet = lambda: contextlib.redirect_stdout(io.StringIO())  # noqa: E731


def native_gguf():
    S.section("native GGUF aliases bind the reviewed pins (#87)")
    native = {"model": "hf.co/fixture/model:weights.gguf", "sha256": "d" * 64, "renderer": "qwen3.5", "parser": "qwen3.5"}
    paired = {**native, "draft_model": "hf.co/fixture/model:head.gguf", "draft_sha256": "f" * 64}
    visual = {**paired, "projector_model": "hf.co/fixture/model:mmproj.gguf", "projector_sha256": "c" * 64}
    blobs = M.policy.ollama_model_store() / "blobs"
    target, head, wrong, proj = (blobs / ("sha256-" + c * 64) for c in "dfec")
    show = lambda mf: io.BytesIO(json.dumps({"modelfile": mf, "renderer": "qwen3.5", "parser": "qwen3.5"}).encode())  # noqa: E731

    def daemon(modelfile):
        def answer(request, **k):
            if request.full_url.endswith("/api/show"):
                return show(modelfile(json.loads(request.data)["model"]))
            return io.BytesIO(b'{"status":"success"}')
        return po(M.urllib.request, "urlopen", side_effect=answer)
    # The publisher's pull has its own projector (`wrong`); the reviewed one
    # is its own tag (model + projector); the alias shows FROM, DRAFT, FROM.
    trio = lambda alias: lambda m: (f"FROM {proj}\nFROM {proj}\n" if m == visual["projector_model"]  # noqa: E731
                                    else f"FROM {head}\n" if m == visual["draft_model"]
                                    else f"FROM {target}\nFROM {wrong}\n" if m == visual["model"] else alias)
    single = lambda m: f"FROM {target}\n"  # noqa: E731
    pair = lambda m: f"FROM {head}\n" if m == paired["draft_model"] else f"FROM {target}\nDRAFT {head}\n"  # noqa: E731
    cases = {"reviewed target, head and projector": ("fixture:ok", visual, trio(f"FROM {target}\nDRAFT {head}\nFROM {proj}\n")),
             "different weight digest": ("fixture:w", {**native, "sha256": "e" * 64}, single),
             "wrong FROM hiding the target in TEMPLATE": ("fixture:t", native,
                                                          lambda m: f'FROM {wrong}\nTEMPLATE """\nFROM {target}\n"""\n'),
             "mismatched draft digest": ("fixture:d", {**paired, "draft_sha256": "a" * 64}, pair),
             "create that omits DRAFT": ("fixture:o", {**paired, "draft_sha256": "d" * 64}, single),
             "mismatched projector digest": ("fixture:p", {**visual, "projector_sha256": "a" * 64},
                                             trio(f"FROM {target}\nDRAFT {head}\nFROM {proj}\n")),
             "publisher's projector instead of the reviewed one": ("fixture:u", visual,
                                                                  trio(f"FROM {target}\nDRAFT {head}\nFROM {wrong}\n"))}
    got = {}
    with tempfile.TemporaryDirectory() as box, po(M.policy, "state_root", return_value=Path(box)), \
            po(M.policy, "ollama_binary", return_value="ollama"), po(M, "verify_load", return_value=True), \
            po(M.subprocess, "run", return_value=NS(returncode=0)), po(M, "_digest", return_value="sha256:n"):
        for label, (tag, recipe, modelfile) in cases.items():
            with daemon(modelfile), quiet():
                got[label] = bool(M.install(tag, recipe)) and bool(M.current(tag, recipe))
    want = {label: label.startswith("reviewed") for label in cases}
    check(got == want, "only an alias whose weights, head and projector match the reviewed digests installs",
          repr({k: v for k, v in got.items() if v != want[k]}))


def provenance():
    S.section("config ownership")
    with tempfile.TemporaryDirectory() as box:
        box = Path(box)
        src, cfg, state = box / "src", box / "config", box / "state"
        (src / "profiles").mkdir(parents=True)
        for n in "abcd":
            (src / f"profiles/{n}.toml").write_text(f"{n} = 1\n")
        I.provision(src, cfg, state)
        edited, keep = cfg / "profiles/a.toml", "a = 'operator'\n"
        edited.write_text(keep)
        survived = all(edited.read_text() == keep and "profiles/a.toml" in I.provision(src, cfg, state)["preserved"]
                       for _ in range(2))  # manifest records shipped → edit survives
        (cfg / "profiles/d.toml").write_text("d = 'operator'\n")
        for n in "cd":
            (src / f"profiles/{n}.toml").unlink()
        I.provision(src, cfg, state)
        retired = not (cfg / "profiles/c.toml").exists() and (cfg / "profiles/d.toml").read_text() == "d = 'operator'\n"
        (cfg / "profiles/x.toml").write_text("never shipped\n")
        (state / I.MANIFEST_NAME).write_text("{ not json")
        I.provision(src, cfg, state)
        corrupt = edited.read_text() == keep and (cfg / "profiles/x.toml").is_file()
    check(survived and retired and corrupt,
          "provisioning replaces or removes a config file only while it matches what shipped; "
          "a corrupt manifest licenses no overwrite", f"survived={survived} retired={retired} corrupt={corrupt}")


def watched() -> dict[str, tuple]:
    """Run the shipped ollama-watch; curl is real and talks to a server that hangs.

    Each case gives (ended by SIGQUIT, kickstarted, requests made, output).
    """
    silent = socket.create_server(("127.0.0.1", 0))
    healthy = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)  # answers 501
    threading.Thread(target=healthy.serve_forever, daemon=True).start()
    closed = socket.create_server(("127.0.0.1", 0))
    refused = closed.getsockname()[1]
    closed.close()

    def watch(port: int, managed: bool = True, upgraded: bool = False, stubborn: bool = False):
        with tempfile.TemporaryDirectory() as box:
            root = Path(box).resolve()
            # Exit 2 on SIGQUIT, as a Go program does: dying of it shows a macOS crash dialog.
            action = "signal.SIG_IGN" if stubborn else "lambda *_: os._exit(2)"
            server = subprocess.Popen([sys.executable, "-c", f"import os, signal, time; signal.signal(signal.SIGQUIT, {action}); "
                                       "print(1, flush=True); time.sleep(60)"], stdout=subprocess.PIPE)
            assert server.stdout
            server.stdout.readline()
            reaper = threading.Thread(target=server.wait, daemon=True)
            reaper.start()
            for name in ("ollama", "llama-server"):
                (root / name).touch(0o755)
            (root / "link").symlink_to(root / "ollama")
            running = root / ("old" if upgraded else "ollama")
            fakes = {"lsof": f'case "$*" in *-tiTCP*) echo {server.pid};; *) echo "n{running}";; esac',
                     "launchctl": f'[ "$1" = print ] && printf "\\tpid = {server.pid if managed else 1}\\n" || echo "$*" >> {root}/calls',
                     "curl": f'echo x >> {root}/asked; exec /usr/bin/curl -s -o /dev/null -m 1 http://127.0.0.1:{port}/',
                     "sleep": "exec /bin/sleep 1"}
            for name, body in fakes.items():
                (root / name).write_text(f"#!/bin/sh\n{body}\n")
                (root / name).chmod(0o755)
            env = {"PATH": f"{root}:/usr/bin:/bin", "AILOCAL_LSOF": f"{root}/lsof",
                   "AILOCAL_LAUNCHCTL": f"{root}/launchctl", "AILOCAL_CURL": f"{root}/curl"}
            done = subprocess.run(["/bin/sh", "-c", I.OLLAMA_WATCH, "ollama-watch", str(root / "link")],
                                  env=env, capture_output=True, text=True, timeout=30)
            quit_ = server.poll() == 2
            server.kill()
            reaper.join(5)
            read = lambda name: (root / name).read_text() if (root / name).exists() else ""  # noqa: E731
            return quit_, "kickstart -k" in read("calls"), len(read("asked").split()), done.stdout + done.stderr

    hang, ok_port = silent.getsockname()[1], healthy.server_port
    with ThreadPoolExecutor() as pool:
        cases = {"frozen": (hang,), "healthy": (ok_port,), "refused": (refused,), "foreign": (hang, False),
                 "upgraded": (hang, True, True), "stubborn": (hang, True, False, True)}
        jobs = {name: pool.submit(watch, *args) for name, args in cases.items()}
        got = {name: job.result() for name, job in jobs.items()}
    silent.close()
    healthy.shutdown()
    healthy.server_close()
    return got


def activation():
    S.section("Ollama activation and freeze watch")
    with tempfile.TemporaryDirectory() as box, po(I, "LA_DIR", Path(box)), po(I, "LOG_DIR", Path(box) / "logs"), \
            po(I, "_bootout"):
        (target := Path(box) / "com.ailocal.ollama.plist").write_bytes(b"previous")
        job = "Warning: client version is fixture-patched\nstate = exited\nlast exit code = 78\nTOKEN = private-value\n"
        with po(I, "_write_agent", side_effect=lambda *a, **k: target.write_bytes(b"candidate")), \
                po(I, "_wait", return_value=False), po(I, "_run", return_value=NS(returncode=0, stdout=job)) as r:
            try:
                I._activate_ollama("fixture-ollama")
                err = ""
            except RuntimeError as e:
                err = str(e)
        restored = target.read_bytes() == b"previous"
    got = watched()
    wrong = {name: got[name] for name, want in {
        "frozen": (True, False, 3), "stubborn": (False, True, 3), "healthy": (False, False, 1),
        "refused": (False, False, 1), "foreign": (False, False, 0), "upgraded": (False, True, 0)}.items() if got[name][:3] != want}
    check("last exit code = 78" in err and "private-value" not in err and restored and not wrong
          and any(c.args[:2] == ("launchctl", "bootstrap") for c in r.call_args_list),
          "a failed activation reloads the previous agent and reports launchd state without its environment; "
          "ollama-watch restarts only a managed server that is frozen or upgraded (#253)",
          f"restored={restored} error={err} watch={wrong}")


def loopback():
    S.section("listening addresses (#103, #126) and cloud models (#249)")
    # Plain HTTP stays on loopback; only the TLS sidecar follows AILOCAL_BIND.
    following = sorted(str(f.relative_to(RESOURCES)) for f in RESOURCES.glob("deploy/*/compose.yaml")
                       if "${AILOCAL_BIND" in f.read_text())
    check('"127.0.0.1:${AILOCAL_LITELLM_PORT:-4000}:4000"' in (RESOURCES / "deploy/litellm/compose.yaml").read_text()
          and "127.0.0.1:${AILOCAL_SEARXNG_PORT:-8080}:8080" in (RESOURCES / "deploy/searxng/compose.yaml").read_text()
          and (I._ollama_env()["OLLAMA_HOST"], I._ollama_env()["OLLAMA_NO_CLOUD"]) == ("127.0.0.1:11434", "1")
          and following == ["deploy/tls/compose.yaml"],
          "the proxy, SearXNG and Ollama listen on loopback and Ollama refuses cloud models; "
          "only the TLS sidecar follows AILOCAL_BIND",
          repr(following))


def teardown():
    S.section("destructive commands need consent")
    from ailocal import clients, runtime
    # Removals are patched: a regression is recorded, never run on this host.
    with po(runtime, "_confirm", return_value=False), po(runtime, "compose") as compose_call, \
            po(I, "remove_login_agents") as agents, po(clients, "remove_client_writes", return_value=[]) as writes, \
            quiet():
        declined = runtime.cmd_teardown([]), runtime.cmd_stop(["--volumes"])
    check(declined == (1, 1) and not (compose_call.called or agents.called or writes.called),
          "a declined teardown or volume wipe exits 1 and changes nothing", repr(declined))


def main() -> int:
    for section in (native_gguf, provenance, activation, loopback, teardown):
        try:
            section()
        except Exception as exc:  # noqa: BLE001
            S.error(section.__name__, exc)
    return S.report()


if __name__ == "__main__":
    sys.exit(main())
