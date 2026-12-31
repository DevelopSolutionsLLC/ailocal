#!/usr/bin/env python3
"""Test `ailocal check` and the read-only commands.

Only the live section runs against this installation; the rest is in-process.
"""
from __future__ import annotations

import os
import plistlib
import socket
import ssl
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import REPO, Suite, run  # noqa: E402

from ailocal import clients, environment, install, update  # noqa: E402
from ailocal import policy as P  # noqa: E402
from ailocal import tls  # noqa: E402
from ailocal.checks import FAIL, PASS, WARN  # noqa: E402
from ailocal.checks import host as H  # noqa: E402
from ailocal.checks import services as S  # noqa: E402

suite = Suite("CHECKS AND READ-ONLY COMMANDS")
check = suite.check


def services() -> None:
    suite.section("service probes")
    # A reinstall leaves a healthy container on an empty mount; fix: start.
    verdicts = []
    for out in (SimpleNamespace(returncode=0, stdout="", stderr=""),
                SimpleNamespace(returncode=1, stdout="", stderr="ls: No such file or directory")):
        with patch.object(S, "container_state", return_value=("running", "")), \
                patch.object(S, "_run", return_value=out):
            r = S.check_config_mount()
        verdicts.append((r.status, r.remediation))
    # #151: one answering engine must not hide a refused or silent one.
    probes = {"every engine answers": "9\nkeenable,mwmbl\n\nkeenable,mwmbl\n",
              "one refused": "7\nmwmbl\nkeenable (Suspended: access denied)\nkeenable,mwmbl\n",
              "one silent": "7\nmwmbl\n\nkeenable,mwmbl\n"}
    external = {}
    for label, out in probes.items():
        with patch.object(S, "container_state", return_value=("running", "")), \
                patch.object(S, "_run", return_value=SimpleNamespace(returncode=0, stdout=out, stderr="")):
            r = S.check_searxng_external()
        external[label] = (r.status, "keenable (" in r.summary)
    want = {"every engine answers": (PASS, False), "one refused": (WARN, True), "one silent": (WARN, True)}

    # #223: the probe must fail on any answer that is not the guard's own.
    guarded = []
    for message in ("request field custom_llm_provider is not accepted: fixed", "Invalid model name passed in"):
        with patch.object(S, "http_json", return_value={"error": {"message": message}}):
            guarded.append(S.check_request_guard("sk-test").status)
    # Only an answer proves that a model took the oversized prompt.
    window = {}
    for label, doc in {"refused": {"error": {"provider_specific_fields": {"code": "context_length_exceeded"}}},
                       "engine down": {"error": {"message": "Connection error."}}, "taken": {"choices": []}}.items():
        with patch.object(S, "http_json", return_value=doc):
            r = S.check_context_window("sk-test")
        window[label] = (r.status, "NOT enforced" in r.summary)
    released = {}
    for label, loaded, answer in (("absent before", [set(), {"m:1"}], "smoke-ok"), ("never loaded", [set(), set()], ""),
                                  ("already loaded", [{"m:1"}], "smoke-ok"), ("failed", [set(), {"m:1"}], "")):
        with patch.object(S, "ollama_loaded", side_effect=loaded), \
                patch.object(S, "http_json", return_value={"choices": [{"message": {"content": answer}}]}) as calls:
            status = S.check_generation("sk-test", "ailocal-fast", "m:1").status
        released[label] = (status, [c.kwargs["payload"] for c in calls.call_args_list if "/api/" in c.args[0]])
    check(verdicts == [(FAIL, "ailocal start")] * 2 and external == want and guarded == [PASS, FAIL]
          and released == {"absent before": (PASS, [{"model": "m:1", "keep_alive": 0}]),
                           "never loaded": (FAIL, []), "already loaded": (PASS, []),
                           "failed": (FAIL, [{"model": "m:1", "keep_alive": 0}])}
          and window == {"refused": (PASS, False), "engine down": (FAIL, False), "taken": (FAIL, True)},
          "a detached config mount fails and points at `ailocal start`, the external search names a "
          "refused or silent engine beside the ones that answered (#151), an unguarded proxy fails, and "
          "only a model the check loaded is released (#223), and only an answered oversized prompt is "
          "called truncation (#282)",
          repr((verdicts, external, guarded, released, window)))

    # #126: only the TLS sidecar leaves loopback, and only serving verified TLS.
    def listener(context: ssl.SSLContext | None) -> int:
        srv = socket.create_server(("127.0.0.1", 0))
        servers.append(srv)

        def answer() -> None:
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                try:
                    conn.settimeout(5)
                    if context:
                        conn = context.wrap_socket(conn, server_side=True)
                        conn.recv(1)
                    else:
                        conn.recv(1024)
                        conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
                except OSError:
                    pass
                finally:
                    conn.close()
        threading.Thread(target=answer, daemon=True).start()
        return srv.getsockname()[1]

    def docker(name, mapping):
        return lambda argv, **_kw: SimpleNamespace(returncode=0, stdout=(
            mapping if argv[1] == "port" else "/" + name if argv[-1] == "{{.Name}}" else "x"))
    servers: list[socket.socket] = []
    outcomes = {}
    # A certificate supplied on this Mac would otherwise name every address.
    with tempfile.TemporaryDirectory() as state, \
            patch.dict(os.environ, {"AILOCAL_STATE": state, "AILOCAL_CONFIG": f"{state}/config"}):
        tls.ensure("10.11.12.13")
        served = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        served.load_cert_chain(tls.server_cert(), tls.server_key())
        plain, verified = listener(None), listener(served)
        cases = {"loopback proxy": ("127.0.0.1", S.CONTAINER, "4000/tcp -> 127.0.0.1:4000"),
                 "proxy on every interface": ("127.0.0.1", S.CONTAINER, f"4000/tcp -> 0.0.0.0:{plain}"),
                 "proxy off loopback while bound": ("10.11.12.13", S.CONTAINER, f"4000/tcp -> 0.0.0.0:{plain}"),
                 "sidecar serving plain HTTP": ("10.11.12.13", S.TLS_CONTAINER, f"4443/tcp -> 10.11.12.13:{plain}"),
                 "sidecar for another address": ("10.11.12.99", S.TLS_CONTAINER, f"4443/tcp -> 10.11.12.99:{verified}"),
                 "sidecar serving verified TLS": ("10.11.12.13", S.TLS_CONTAINER, f"4443/tcp -> 10.11.12.13:{verified}")}
        for label, (bind, name, mapping) in cases.items():
            with patch.object(S, "_run", side_effect=docker(name, mapping)), \
                    patch.object(S, "_running_containers", lambda **_kw: ["x"]), \
                    patch.object(S, "_dial", lambda m: ("127.0.0.1", int(m.rsplit(":", 1)[1]))), \
                    patch.object(environment, "bind", lambda b=bind: b):
                first = S.check_loopback()[0]
                outcomes[label] = (first.status, "plain HTTP" in first.summary)
    for srv in servers:
        srv.close()
    plain_cases = ("proxy on every interface", "proxy off loopback while bound", "sidecar serving plain HTTP")
    want = {label: (FAIL, label in plain_cases) for label in cases} \
        | {"loopback proxy": (PASS, False), "sidecar serving verified TLS": (PASS, False)}
    check(outcomes == want, "only the TLS sidecar leaves loopback, and `ailocal check` fails any off-loopback "
          "listener that serves plain HTTP or TLS the ailocal CA does not verify (#126)", repr(outcomes))


def outdated_tools() -> dict:
    """Return each case where a supporting tool's upgrade is misreported."""
    from ailocal import opencode
    cask, formula = "/opt/homebrew/Caskroom/ollama-binary/0.40.22/ollama", "/opt/homebrew/Cellar/ollama/0.40.22/bin/ollama"
    # version, patch selection, resolved binary, OpenCode release -> remedies
    cases = {"old cask": ("0.40.22", "", cask, opencode.VERSION, ["brew upgrade --cask ollama-binary"]),
             "old formula": ("0.40.22", "", formula, None, ["brew upgrade ollama && ailocal install"]),
             "minimum": (H.OLLAMA_MINIMUM[0], "", cask, opencode.VERSION, []),
             "newer": ("0.100.0", "", cask, None, []),
             "patched": ("0.40.15-ailocal.1", "18631", cask, None, []),
             "daemon down": (None, "", cask, None, []),
             "older OpenCode": ("0.100.0", "", cask, "1.19.6", ["ailocal clients opencode"]),
             "newer OpenCode": ("0.100.0", "", cask, "9.0.0", [])}
    bad = {}
    for label, (version, patched, real, client, want) in cases.items():
        answer = {"return_value": {"version": version}} if version else {"side_effect": S.Unreachable("down")}
        with patch.object(H, "http_json", **answer), patch.object(P, "ollama_patch_selection", return_value=patched), \
                patch.object(P, "stock_ollama_binary", return_value=real), \
                patch.object(opencode, "installed_version", return_value=client):
            got = [r.remediation or "" for r in H.outdated_tools()]
        if len(got) != len(want) or any(part not in text for part, text in zip(want, got)):
            bad[label] = got
    minimum = H.OLLAMA_MINIMUM[0]
    for newest, running, want in (("0.40.23", "0.40.22", minimum), ("0.99.0", minimum, "0.99.0"), ("0.40.23", minimum, "")):
        releases = [{"tag_name": f"v{v}", "published_at": "2026-01-01T00:00:00Z"}
                    for v in (newest, P.ollama_patch_spec()["base_version"])]
        with patch.object(S, "http_json", side_effect=lambda url, **_: {"version": running} if "/api/version" in url else releases), \
                patch.object(P, "ollama_patch_selection", return_value=""), \
                patch.object(P, "stock_ollama_binary", return_value=cask), \
                patch.object(update, "advisory_fixes", return_value=([], "")):
            notes = [n for n in update._ollama(update.LOCAL).notes if "upgrade it: brew" in n]
        if len(notes) != bool(want) or want not in "".join(notes):
            bad[f"update {newest} {running}"] = notes
    with tempfile.TemporaryDirectory() as box, patch.dict(os.environ, {"ZDOTDIR": box}):
        rows = {}
        for text in (None, "alias x=y\n", "source configure.zsh  # ailocal-configure\n"):
            if text is not None:
                (Path(box) / ".zshrc").write_text(text)
            with patch.object(clients, "present", side_effect=lambda name: name in ("claude", "opencode")), \
                    patch.object(opencode, "installed_version", return_value="1.19.6"):
                audit = install.client_audit()
            rows[text] = ([r.remediation for r in audit if "does not load" in r.summary],
                          [r.status for r in audit if "1.19.6" in r.summary])
        unloaded = (["ailocal clients claude"], [WARN])
        if list(rows.values()) != [unloaded, unloaded, ([], [WARN])]:
            bad["clients"] = rows
    return bad


def managed_ollama() -> None:
    suite.section("managed Ollama runtime (#74) and supporting tools (#234)")
    with tempfile.TemporaryDirectory() as box:
        real = Path(box).resolve() / "Caskroom/ollama"  # lsof reports /private/var, not /var
        real.parent.mkdir()
        real.write_text("")
        (link := Path(box) / "ollama").symlink_to(real)
        plist = Path(box) / "com.ailocal.ollama.plist"
        app = "/Applications/Ollama.app/Contents/Resources/ollama"
        cases = {"unreadable plist": (None, [str(link), "serve"], str(real)),
                 "plist names another program": (str(link), [app, "serve"], str(real)),
                 "daemon runs another executable": (str(link), [str(link), "serve"], app),
                 "no listener": (str(link), [str(link), "serve"], ""),
                 "dangling cask symlink": (str(link), [str(link), "serve"], str(real)),
                 "settings of an older release": (str(link), [str(link), "serve"], str(real)),
                 "32 GB without the cache limit": (str(link), [str(link), "serve"], str(real)),
                 "64 GB with the limit of 32 GB": (str(link), [str(link), "serve"], str(real)),
                 "selected binary on 11434": (str(link), [str(link), "serve"], str(real))}
        got = {}
        for label, (selected, program, running) in cases.items():
            plist.unlink(missing_ok=True)
            if selected:
                held = {k: v for k, v in install._ollama_env().items() if label != "settings of an older release" or k != "OLLAMA_NO_CLOUD"} | {"OLLAMA_NUM_PARALLEL": "2", "OLLAMA_MODELS": "/other"}
                held |= install.SMALL_RUNNER_ENV if "with the limit" in label else {}
                plist.write_bytes(plistlib.dumps({"ProgramArguments": program, "EnvironmentVariables": held}))
            if label == "dangling cask symlink":
                real.unlink()
            elif not real.exists():
                real.write_text("")
            with patch.object(S, "MANAGED_OLLAMA", plist), \
                    patch.object(P, "ollama_binary", return_value=selected or str(link)), \
                    patch.object(P, "resolve_active_tier", return_value="32gb" if label.startswith("32") else "64gb"), \
                    patch.object(S, "_listener_executable", return_value=running):
                r = S.check_managed_ollama_runtime()
            remedy = "ailocal install" + (f" --profile {label[:2]}gb" if " GB with" in label else " --profile 64gb" if "older" in label else "")
            got[label] = r.status if r.status is PASS or r.remediation == remedy else "no-remediation"
        # A cask Ollama also needs this release's watcher (#258).
        cask = Path(box).resolve() / "Caskroom/ollama/1.0/ollama"
        (link := Path(box) / "cask-link").symlink_to(cask)
        plist.write_bytes(plistlib.dumps({"ProgramArguments": [str(link), "serve"], "EnvironmentVariables": install._ollama_env()}))
        real.unlink()
        cask.parent.mkdir(parents=True)
        cask.write_text("")
        command = install.ollama_watch_command(str(link))
        for label, held in (("no watcher", None), ("watcher of an older release", [*command[:2], "old", *command[3:]]), ("watcher not loaded", command), ("current watcher", command)):
            if held:
                plist.with_name("com.ailocal.ollama-watch.plist").write_bytes(plistlib.dumps({"ProgramArguments": held}))
            with patch.object(S, "MANAGED_OLLAMA", plist), patch.object(P, "ollama_binary", return_value=str(link)), \
                    patch.object(P, "resolve_active_tier", return_value="64gb"), \
                    patch.object(S, "_listener_executable", return_value=str(cask)), \
                    patch.object(S, "_agent_loaded", return_value=label != "watcher not loaded"):
                r = S.check_managed_ollama_runtime()
            got[label] = r.status if r.status is PASS or r.remediation == "ailocal install" else "no-remediation"
    want = {label: FAIL for label in cases} | {"selected binary on 11434": PASS, "no watcher": FAIL,
                                               "watcher of an older release": FAIL, "watcher not loaded": FAIL, "current watcher": PASS}

    # A client connected to :11434 lists before the daemon in plain lsof (#132).
    def lsof_ps(*argv: str, timeout: float | None = None) -> str:
        if argv[0] == "lsof":
            return "222" if "-sTCP:LISTEN" in argv else "111\n222"
        return {"111": "OLLAMA_MODELS=/client", "222": "OLLAMA_MODELS=/daemon"}.get(argv[-1], "")
    with patch("ailocal.primitives.command_output", lsof_ps), \
            patch.object(H, "command_output", lsof_ps):
        got["models dir"] = H._models_dir()
    want["models dir"] = "/daemon"
    with patch.object(P, "uses_ollama", return_value=True):
        misreported = outdated_tools()
    check(got == want and not misreported,
          "only the selected Ollama binary listening on 11434 passes, anything else fails with `ailocal install`, "
          "as does a cask Ollama whose watcher is missing, of another release or not loaded, "
          "and the models dir is the listener's; an Ollama below the minimum, any OpenCode but the required one and "
          "a shell without the launchers are named with their fix", repr((got, misreported)))


def commands() -> None:
    suite.section("read-only commands")
    # `trace`/`status` raised NameError on a deleted helper past import checks.
    broken = {}
    for cmd in ("help", "--version", "status", "trace", "profile active-tier"):
        r = run([sys.executable, "-m", "ailocal.cli", *cmd.split()], timeout=120, cwd=REPO)
        if "Traceback" in r.stderr or r.returncode == 124:
            broken[cmd] = (r.stderr.strip().splitlines() or [""])[-1]
    check(not broken, "read-only commands run without a traceback", repr(broken))


def live() -> None:
    suite.section("`ailocal check` against the live installation")

    def rc(env: dict | None = None) -> int:
        return run([sys.executable, "-m", "ailocal.checks.run", "check"], timeout=900,
                   env={**os.environ, **(env or {})}).returncode

    unreachable, healthy = rc({"AILOCAL_PROXY": "http://127.0.0.1:1", "AILOCAL_LITELLM_PORT": "1"}), rc()
    check((unreachable, healthy) == (1, 0),
          "check exits 1 when the proxy is unreachable and 0 on the healthy install",
          f"unreachable={unreachable} healthy={healthy}")


if __name__ == "__main__":
    for section in (services, managed_ollama, commands, live):
        try:
            section()
        except Exception as exc:  # noqa: BLE001 - one broken section must not hide the others
            suite.error(f"{section.__name__} section raised", exc)
    sys.exit(suite.report())
