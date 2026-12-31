#!/usr/bin/env python3
"""Test install: weights, cfg ownership, Ollama, loopback, teardown consent.

Writes only temp roots; never reaches this machine's Docker or Ollama.
"""
import contextlib
import hashlib
import io
import json
import plistlib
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


def stopped_pulls() -> dict[str, bool]:
    """Return which imports install when Ollama ends the pull early (#261)."""
    parts = {"weights": b"w", "picture part": b"p"}
    pins = {name: hashlib.sha256(data).hexdigest() for name, data in parts.items()}
    recipe = {"model": "hf.co/fixture/model:w.gguf", "sha256": pins["weights"], "renderer": "qwen4", "parser": "qwen4",
              "projector_model": "hf.co/fixture/model:p.gguf", "projector_sha256": pins["picture part"]}
    bare = {key: value for key, value in recipe.items() if not key.startswith("projector")}
    cases = {"reviewed weights, pull ended after them": (recipe, parts), "pull ended before the weights": (recipe, {}),
             "pull ended before the picture part": (recipe, {"weights": b"w"}), "stored weights changed": (recipe, {**parts, "weights": b"x"}),
             "stored weights changed, pull complete": (recipe, {**parts, "weights": b"x"}),
             "picture part without a pin": (bare, parts), "not from Hugging Face": ({**recipe, "model": "fixture:q4"}, parts)}
    got, asked = {}, []
    for label, (recipe, stored) in cases.items():
        with tempfile.TemporaryDirectory() as box, po(M.policy, "state_root", return_value=Path(box)), \
                po(M.policy, "ollama_model_store", return_value=Path(box)), po(M.policy, "ollama_binary", return_value="ollama"), \
                po(M, "verify_load", return_value=True), po(M.subprocess, "run", return_value=NS(returncode=int("complete" not in label))), \
                po(M, "_digest", return_value="sha256:n"):
            blobs = Path(box) / "blobs"
            blobs.mkdir()
            for name, data in stored.items():
                (blobs / f"sha256-{pins[name]}").write_bytes(data)

            def answer(request, _blobs=blobs, **k):
                asked.append((request.full_url.rpartition("/")[2], json.loads(request.data)))
                return io.BytesIO(json.dumps({"status": "success", "renderer": "qwen4", "parser": "qwen4", "modelfile":
                                              "".join(f"FROM {_blobs / ('sha256-' + pin)}\n" for pin in pins.values())}).encode())
            with po(M.urllib.request, "urlopen", side_effect=answer), quiet():
                got[label] = bool(M.install("fixture:s", recipe)) and bool(M.current("fixture:s", recipe))
            if label.startswith("stored weights changed"):
                got[f"nothing damaged stays: {label}"] = not (blobs / f"sha256-{pins['weights']}").exists()
    made = [body["files"] for path, body in asked if path == "create"]
    got["only the checked files are used"] = made == [{"model.gguf": "sha256:" + pins["weights"],
                                                      "mmproj.gguf": "sha256:" + pins["picture part"]}]
    got["nothing unlisted is deleted"] = "delete" not in [path for path, _ in asked]
    return got


def original_weights() -> dict[str, bool]:
    """Return how original weights are fetched and quantized (#269)."""
    files = {"model.safetensors": b"w", "config.json": b"{}", "run.py": b"code", "tok/tokenizer.json": b"t", "tok/config.json": b"other"}
    blob = lambda data: hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: E731
    recipe = {"repository": "fixture/model", "revision": "a" * 40, "quantize": "nvfp4", "renderer": "qwen4", "parser": "qwen4", "tokenizer": "tok"}
    listing = {"sha": "a" * 40, "siblings": [{"rfilename": n, "size": len(d), "blobId": blob(d)} for n, d in files.items()]}
    got = {}
    changed = {**files, "model.safetensors": b"x"}
    for label, served, digest, free in (("reviewed originals", files, "sha256:n", 10**9), ("changed originals", changed, "sha256:n", 10**9),
                                        ("import the daemon does not list", files, None, 10**9), ("too little disk space", files, "sha256:n", 3)):
        made, asked = {}, []

        def run(command, _made=made, **k):
            if "create" in command:
                root = Path(command[-1]).parent
                _made.update(command=command, store=k["env"]["OLLAMA_MODELS"], files={f.name: f.read_text() for f in root.iterdir()})
            return NS(returncode=0)

        def answer(request, _served=served, _asked=asked, **k):
            url = getattr(request, "full_url", request)
            _asked.append(url)
            return io.BytesIO(b'{"renderer": "qwen4", "parser": "qwen4"}' if url.endswith("/api/show") else json.dumps(listing).encode()
                              if "/api/" in url else _served[url.split("a" * 40 + "/")[1]])
        with tempfile.TemporaryDirectory() as box, po(M.policy, "state_root", return_value=Path(box)), \
                po(M.policy, "ollama_model_store", return_value=Path("/store")), po(M.policy, "ollama_binary", return_value="ollama"), \
                po(M, "verify_load", return_value=True), po(M, "_digest", return_value=digest), \
                po(M.shutil, "disk_usage", return_value=NS(free=free)), po(M.subprocess, "run", side_effect=run), po(M.urllib.request, "urlopen", side_effect=answer), quiet():
            got[label] = M.install("fixture:s", recipe) and M.current("fixture:s", recipe)
            kept = (Path(box) / "model-sources" / ("a" * 40) / "model.safetensors").exists()
        if digest is None:
            got["nothing is downloaded twice after a failed import"] = kept
        if free == 3:
            got["nothing is downloaded without the space for it"] = not [url for url in asked if "/resolve/" in url]
        if label.startswith("reviewed"):
            got["only model files and the named tokenizer are used"] = (
                set(made["files"]) == {"model.safetensors", "config.json", "tokenizer.json", "Modelfile"} and made["files"]["config.json"] == "{}")
            got["only the pinned quantization and chat format are used"] = (
                made["command"][1:5] == ["create", "fixture:s", "-q", "nvfp4"] and made["store"] == "/store"
                and "RENDERER qwen4\nPARSER qwen4\n" in made["files"]["Modelfile"])
    return got


def split_weights() -> dict[str, bool]:
    """Return how pinned GGUF files are checked and imported (#270)."""
    parts = {"q4/m-1-of-2.gguf": b"one", "q4/m-2-of-2.gguf": b"two", "mmproj.gguf": b"eye"}
    listed = {**parts, "q8/m-1-of-2.gguf": b"other", "config.json": b"{}"}
    recipe = {"repository": "fixture/model", "revision": "a" * 40, "files": list(parts), "renderer": "qwen4", "parser": "qwen4"}
    listing = {"sha": "a" * 40, "siblings": [{"rfilename": n, "size": len(d), "lfs": {"sha256": hashlib.sha256(d).hexdigest()}}
                                             for n, d in listed.items()]}
    got = {}
    for label, served, source in (("reviewed parts", listed, recipe), ("changed part", {**listed, "q4/m-2-of-2.gguf": b"TWO"}, recipe),
                                  ("part the commit lacks", listed, {**recipe, "files": [*parts, "q4/m-3-of-3.gguf"]})):
        made: list[str] = []

        def run(command, _made=made, **k):
            _made.append(Path(command[-1]).read_text())
            return NS(returncode=0)

        def answer(request, _served=served, **k):
            url = getattr(request, "full_url", request)
            return io.BytesIO(b'{"renderer": "qwen4", "parser": "qwen4"}' if url.endswith("/api/show") else json.dumps(listing).encode()
                              if "/api/" in url else _served[url.split("a" * 40 + "/")[1]])
        with tempfile.TemporaryDirectory() as box, po(M.policy, "state_root", return_value=Path(box)), \
                po(M.policy, "ollama_model_store", return_value=Path("/store")), po(M.policy, "ollama_binary", return_value="ollama"), \
                po(M, "verify_load", return_value=True), po(M, "_digest", return_value="sha256:n"), \
                po(M.subprocess, "run", side_effect=run), po(M.urllib.request, "urlopen", side_effect=answer), quiet():
            got[label] = M.install("fixture:s", source) and M.current("fixture:s", source)
            root = Path(box) / "model-sources" / ("a" * 40)
        if label.startswith("reviewed"):
            got["only the named files are imported, in their order"] = made == [
                "".join(f'FROM "{root / Path(n).name}"\n' for n in parts) + "RENDERER qwen4\nPARSER qwen4\n"]
    role = {"role": "Primary", "active": "qwen4:35b", "context_input": 1024, "max_output": 64}
    for label, files in {"reviewed file list": list(parts), "no file": [], "file outside the repository": ["../m.gguf"],
                         "absolute file": ["/m.gguf"], "file of another kind": ["run.py"], "same name twice": ["a/m.gguf", "b/m.gguf"],
                         "file with a line break": ["m.gguf\nADAPTER x.gguf"], "text instead of a list": "m.gguf"}.items():
        try:
            M.policy._validate_role("primary", {**role, "source": {**recipe, "files": files}})
            got[label] = True
        except M.policy.ProfileError:
            got[label] = False
    return got


def native_gguf():
    S.section("native GGUF aliases bind the reviewed pins (#87)")
    pin = {c: hashlib.sha256(c.encode()).hexdigest() for c in "dfeca"}
    native = {"model": "hf.co/fixture/model:weights.gguf", "sha256": pin["d"], "renderer": "qwen3.5", "parser": "qwen3.5"}
    paired = {**native, "draft_model": "hf.co/fixture/model:head.gguf", "draft_sha256": pin["f"]}
    visual = {**paired, "projector_model": "hf.co/fixture/model:mmproj.gguf", "projector_sha256": pin["c"]}
    store = tempfile.TemporaryDirectory()
    blobs = Path(store.name) / "blobs"
    blobs.mkdir()
    for c, digest in pin.items():
        (blobs / f"sha256-{digest}").write_text(c)
    target, head, wrong, proj = (blobs / f"sha256-{pin[c]}" for c in "dfec")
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
             "different weight digest": ("fixture:w", {**native, "sha256": pin["e"]}, single),
             "wrong FROM hiding the target in TEMPLATE": ("fixture:t", native,
                                                          lambda m: f'FROM {wrong}\nTEMPLATE """\nFROM {target}\n"""\n'),
             "mismatched draft digest": ("fixture:d", {**paired, "draft_sha256": pin["a"]}, pair),
             "create that omits DRAFT": ("fixture:o", {**paired, "draft_sha256": pin["d"]}, single),
             "mismatched projector digest": ("fixture:p", {**visual, "projector_sha256": pin["a"]},
                                             trio(f"FROM {target}\nDRAFT {head}\nFROM {proj}\n")),
             "publisher's projector instead of the reviewed one": ("fixture:u", visual,
                                                                  trio(f"FROM {target}\nDRAFT {head}\nFROM {wrong}\n"))}
    got = {}
    with store as box, po(M.policy, "state_root", return_value=Path(box)), po(M.policy, "ollama_model_store", return_value=Path(box)), \
            po(M.policy, "ollama_binary", return_value="ollama"), po(M, "verify_load", return_value=True), \
            po(M.subprocess, "run", return_value=NS(returncode=0)), po(M, "_digest", return_value="sha256:n"):
        for label, (tag, recipe, modelfile) in cases.items():
            with daemon(modelfile), quiet():
                got[label] = bool(M.install(tag, recipe)) and bool(M.current(tag, recipe))
        # A library build brings its own head; Ollama cannot load two.
        own = {**native, "draft_model": native["model"], "draft_sha256": pin["f"]}
        with daemon(lambda m: f"FROM {target}\nDRAFT {head}\n") as asked, quiet():
            got["reviewed head of the library build itself"] = bool(M.install("fixture:l", own)) and \
                not any(b"draft_files" in call.args[0].data for call in asked.call_args_list)
    want = {label: label.startswith("reviewed") for label in got}
    loads = checked_models()
    stopped = {**stopped_pulls(), **original_weights(), **split_weights()}
    check(got == want and loads == {"busy reported": (0, ["idle:1b"]), "server silent": (0, ["busy:1b", "idle:1b"])}
          and stopped == {label: label.startswith(("reviewed", "only", "nothing")) for label in stopped},
          "only an alias whose weights, head and projector match the reviewed digests installs, also when the pull ends "
          "after them (#261); original weights are checked and quantized as pinned (#269); a model in several GGUF files is imported from the files the profile names (#270); install loads each installed model to check it, except one that Ollama holds in memory (#260)",
          repr(({k: v for k, v in got.items() if v != want[k]}, stopped, loads)))


def checked_models():
    """Return which installed models install loads to check them."""
    roles = {**{name: {"model": f"{name}:1b", "engine": "ollama"} for name in ("busy", "idle")},
             "splash": {"model": "never:1b", "engine": "splash"}}
    replies = {"busy reported": {"return_value": (200, b'{"models": [{"name": "busy:1b"}]}')},
               "server silent": {"side_effect": OSError("down")}}
    got = {}
    for label, reply in replies.items():
        with po(I.policy, "ollama_binary", return_value="ollama"), po(I, "command_output", return_value="listed"), \
                po(I.policy, "effective_summary", return_value={"roles": roles}), po(M, "http_fetch", **reply), \
                po(I, "_installed_models", return_value={"busy:1b": 1.0, "idle:1b": 1.0}), \
                po(M, "verify_load", return_value=True) as load, quiet():
            got[label] = I.pull_models(), [c.args[0] for c in load.call_args_list]
    return got


def silent_start():
    """Return exit code and success message of starts nothing answers."""
    from ailocal import completion, engine_runtime, generation, opencode_setup, runtime, splash, tls
    got = {}
    for label, (ready, lan, problem, serving) in {
            "proxy silent": (False, "", "", None), "sidecar silent": (True, "192.168.1.9", "no answer", None),
            "Splash silent": (True, "", "", engine_runtime.EngineError("dead")), "all answer": (True, "", "", None)}.items():
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as box, po(runtime.policy, "state_root", return_value=Path(box)), \
                po(runtime, "_require_tls", return_value=(lan, [])), po(runtime, "_preflight"), po(generation, "main", return_value=0), \
                po(runtime, "_running", return_value=[]), po(runtime, "compose"), po(runtime, "_config_fingerprint", return_value="x"), \
                po(runtime, "wait_ready", return_value=ready), po(tls, "url", return_value="https://lan"), po(tls, "probe", return_value=problem), \
                po(tls, "trust_note", return_value="ca"), po(opencode_setup, "refresh"), po(splash, "start", side_effect=serving), po(completion, "start"), po(I.time, "sleep"), contextlib.redirect_stdout(out):
            got[label] = runtime.cmd_start([]), "ailocal is running" in out.getvalue()
    return got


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
    """Run the shipped ollama-watch with real curl against a server that hangs.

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
            # Exit 2 as Go does: dying of SIGQUIT shows a macOS crash dialog.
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
        with po(I, "_write_agent", side_effect=lambda *a, **k: target.write_bytes(b"candidate")) as wrote, \
                po(I.policy, "resolve_active_tier", return_value="32gb"), \
                po(I, "_wait", return_value=False), po(I, "_run", return_value=NS(returncode=0, stdout=job)) as r:
            try:
                I._activate_ollama("fixture-ollama")
                err = ""
            except RuntimeError as e:
                err = str(e)
        restored = target.read_bytes() == b"previous"
        # The daemon gets the limits, and one that runs without them is replaced.
        written, current = wrote.call_args.kwargs["env"], []
        for env in (I._ollama_env(), written):
            target.write_bytes(plistlib.dumps({"ProgramArguments": [str(target), "serve"], "EnvironmentVariables": env, "KeepAlive": True}))
            with po(I.policy, "resolve_active_tier", return_value="32gb"), po(I, "_ollama_binary_version", return_value="1"), \
                    po(I, "_run", return_value=NS(returncode=0, stdout="state = running\n")), \
                    patch("ailocal.checks.services.http_json", return_value={"version": "1"}):
                current.append(I._ollama_is_current(str(target)))
    limited = []
    for tier in I.policy.TIERS:
        with po(I.policy, "resolve_active_tier", return_value=tier):
            limited += [tier] if "LLAMA_ARG_CACHE_RAM" in I._service_env() else []
    got = watched()
    wrong = {name: got[name] for name, want in {
        "frozen": (True, False, 6), "stubborn": (False, True, 6), "healthy": (False, False, 1),
        "refused": (False, False, 1), "foreign": (False, False, 0), "upgraded": (False, True, 0)}.items() if got[name][:3] != want}
    check("last exit code = 78" in err and "private-value" not in err and restored and not wrong
          and sorted(limited) == ["16gb", "32gb"] and current == [False, True] and "LLAMA_ARG_CACHE_RAM" not in I._ollama_env()
          and any(c.args[:2] == ("launchctl", "bootstrap") for c in r.call_args_list),
          "a failed activation reloads the previous agent and reports launchd state without its environment; "
          "ollama-watch restarts only a managed server that is frozen or upgraded (#253); "
          "only the 16 and 32 GB daemons limit the prompt cache (#286)",
          f"restored={restored} error={err} watch={wrong} limited={limited} current={current}")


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
    S.section("lifecycle commands: consent and exit codes")
    from ailocal import clients, runtime
    # Removals are patched: a regression is recorded, never run on this host.
    with po(runtime, "_confirm", return_value=False), po(runtime, "compose") as compose_call, \
            po(I, "remove_login_agents") as agents, po(clients, "remove_client_writes", return_value=[]) as writes, \
            quiet():
        declined = runtime.cmd_teardown([]), runtime.cmd_stop(["--volumes"])
    starts = silent_start()
    check(declined == (1, 1) and not (compose_call.called or agents.called or writes.called)
          and starts == {**dict.fromkeys(("proxy silent", "sidecar silent", "Splash silent"), (1, False)),
                         "all answer": (0, True)},
          "a declined teardown or volume wipe exits 1 and changes nothing; a start whose proxy, TLS sidecar or Splash "
          "never answers exits 1 and does not say that ailocal is running (#260)", repr((declined, starts)))


def main() -> int:
    for section in (native_gguf, provenance, activation, loopback, teardown):
        try:
            section()
        except Exception as exc:  # noqa: BLE001
            S.error(section.__name__, exc)
    return S.report()


if __name__ == "__main__":
    sys.exit(main())
