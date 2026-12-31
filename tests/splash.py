#!/usr/bin/env python3
"""Splash engine: profile rules, proxy entries, weights, runtime and agent.

Fixtures only: no download, no launchd call and no model.
"""
import contextlib, io, json, os, subprocess, tempfile, unittest  # noqa: E401
from pathlib import Path
from unittest.mock import patch

from harness import unittest_main  # first: puts this checkout's src/ ahead of any installed ailocal
from ailocal import generation, install, policy, splash

SOURCE = {"repository": "o/r", "revision": "a" * 40, "files": ["m-00001-of-00002.gguf", "m-00002-of-00002.gguf"],
          "renderer": "qwen4", "parser": "qwen4"}
SECTION = {"draft": {"repository": "o/d", "revision": "b" * 40}, "max_memory_gb": 36, "reserve_gb": 70}
MAIN, CYBER = splash.server_of("primary"), splash.server_of("cyber")


def role(**more):
    return {"role": "r", "active": "qwen4:35b-calibrated", "source": SOURCE, "context_input": 1000,
            "max_output": 100, "temperature": 0.7, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.0,
            "presence_penalty": 1.5, "keep_alive": "6h", "engine": "splash", **more}


def profile(**more):
    return {"primary": role(reasoning=True), "fast": role(), "splash": SECTION, **more}


def refusal(data):
    """Return why a profile is refused, or None."""
    try:
        for name in policy.ROLES:
            if name in data:
                policy._validate_role(name, data[name])
        policy._validate_splash(data)
    except policy.ProfileError as error:
        return error.detail


class Splash(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.box = Path(temp.name)

    def patched(self, *mocks):
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)

    def test_a_profile_or_a_mac_that_cannot_serve_is_refused(self):
        self.assertIsNone(refusal(profile(cyber=role(active="qwen4:35b-unrestricted", keep_alive="20m"))))
        self.assertIsNone(refusal({"primary": role(engine="ollama"), "splash": {"left": "over"}}))
        for data, words in (
                (profile(primary=role(engine="mlx")), "engine must be one of"),
                (profile(fast=role(active="qwen4:9b")), "one model"),
                (profile(completion=role()), "autocomplete"),
                (profile(splash=None), "[splash] needs"),
                (profile(splash={**SECTION, "max_memory": 1}), "[splash] needs"),
                (profile(splash={**SECTION, "draft": {"repository": "o/d", "revision": "main"}}), "40-character"),
                (profile(splash={**SECTION, "reserve_gb": True}), "positive integer"),
                (profile(cyber=role(keep_alive="1h30m")), "cyber.keep_alive on Splash")):
            self.assertIn(words, refusal(data) or "accepted", data)

        chip = {"machdep.cpu.brand_string": "Apple M5 Max", "-productVersion": "26.4.1"}
        self.patched(patch.object(splash, "settings", return_value=SECTION),
                     patch.object(splash.platform, "machine", return_value="arm64"),
                     patch.object(splash, "command_output", side_effect=lambda *a, **k: chip[a[-1]]))
        self.assertIsNone(splash.host_problem(128, "0"))
        self.assertIn("= 122 GB; this Mac has 121 GB", splash.host_problem(121, "0"))
        for limit, words in (("120000", "is 120000"), ("", "is unreadable")):
            self.assertIn(words, splash.host_problem(128, limit))
        chip["machdep.cpu.brand_string"] = "Apple M2 Max"
        self.assertIn("M3 or newer", splash.host_problem(128, "0"))
        chip["-productVersion"] = "26.3"
        self.assertIn("macOS 26.4 or newer", splash.host_problem(128, "0"))

    def test_the_proxy_sends_limits_sampling_and_no_unasked_thinking(self):
        def params(info, name="primary"):
            lines = generation.gen_role_block(name, info).split("    model_info:")[0].splitlines()[3:]
            return {key.strip(): value.strip() for key, _, value in (line.partition(": ") for line in lines)}
        think, plain = params(role(reasoning=True)), params(role())
        self.assertEqual((think["model"], think["max_tokens"], think["presence_penalty"]),
                         ("custom_openai/qwen4:35b-calibrated", "100", "1.5"))
        self.assertEqual(json.loads(think["extra_body"]), {"top_k": 20, "repetition_penalty": 1.0})
        self.assertEqual((json.loads(think["allowed_openai_params"]), json.loads(think["additional_drop_params"])),
                         (["reasoning_effort"], ["think"]))
        self.assertEqual(json.loads(plain["extra_body"])["chat_template_kwargs"], {"enable_thinking": False})
        self.assertLessEqual({"think", "thinking", "reasoning_effort"}, set(json.loads(plain["additional_drop_params"])))
        self.assertFalse({"num_ctx", "num_predict", "keep_alive", "think"} & (set(think) | set(plain)))
        self.assertEqual([params(role(), name)["api_base"].split(":")[-1] for name in ("primary", "fast", "cyber")],
                         ["11435/v1", "11435/v1", "11436/v1"])
        template = (policy.data_root() / "deploy/litellm/config.template.yaml").read_text()
        self.assertIn("      - custom_openai\n    search_tool_name", template, "a missing provider loses web search")

    def test_weights_are_links_to_the_pinned_blobs(self):
        blobs, digest = self.box / "store/blobs", "c" * 64
        blobs.mkdir(parents=True)
        kind = "application/vnd.ollama.image."
        layers = [{"mediaType": kind + k, "digest": f"sha256:{n}", "from": f"/x/{f}"} for k, n, f in (
            ("model", "1", SOURCE["files"][0]), ("model", "2", SOURCE["files"][1]), ("projector", "3", "p.gguf"),
            ("params", "4", ""))]
        for layer in layers:
            (blobs / layer["digest"].replace(":", "-")).write_text(layer["digest"])
        (blobs / f"sha256-{digest}").write_text(json.dumps({"layers": layers}))
        self.patched(patch.object(policy, "ollama_model_store", return_value=self.box / "store"),
                     patch.object(policy, "state_root", return_value=self.box / "state"),
                     patch.object(splash.model_sources, "_digest", return_value=digest))
        old = self.box / "state/splash/main/weights/old"
        old.mkdir(parents=True)
        os.link(blobs / "sha256-1", old / "model.gguf")
        for _ in range(2):      # A second start keeps the links.
            weights, projector = splash._link_weights("qwen4:35b-calibrated", MAIN.home)
        self.assertEqual(weights.name, SOURCE["files"][0])
        self.assertTrue(weights.samefile(blobs / "sha256-1") and projector.samefile(blobs / "sha256-3"))
        self.assertTrue((weights.parent / SOURCE["files"][1]).samefile(blobs / "sha256-2"))
        self.assertEqual((old.exists(), (blobs / "sha256-1").read_text()), (False, "sha256:1"))
        # The longest keep_alive of a server's roles counts.
        held = {"primary": {**role(keep_alive="90m"), "model": "m", "total_context": 9},
                "fast": {**role(keep_alive="1h"), "model": "m", "total_context": 5}}
        with patch.object(splash, "roles", return_value=held), patch.object(splash, "settings", return_value=SECTION):
            argv = splash.command(MAIN)
            held["fast"]["keep_alive"] = -1
            pinned = splash.command(MAIN)
        after = {flag: argv[argv.index(flag) + 1] for flag in ("--port", "--max-context", "--idle-release")}
        self.assertEqual(after, {"--port": "11435", "--max-context": "9", "--idle-release": "90m"})
        self.assertEqual(pinned[-1], "off")

    def test_only_an_intact_runtime_starts_and_an_unused_server_goes(self):
        self.patched(patch.object(splash, "_runtimes", return_value=self.box / "runtimes"),
                     patch.object(policy, "state_root", return_value=self.box / "state"),
                     patch.object(splash, "settings", return_value=SECTION),
                     patch.object(splash, "host_problem", return_value=None),
                     patch.object(install, "LA_DIR", self.box / "agents"))
        def runtime(name, sha256):
            root = self.box / "runtimes" / name
            (root / "__pycache__").mkdir(parents=True)
            (root / "__pycache__/engine.pyc").write_text("cached code")
            (root / "receipt.json").write_text(json.dumps(
                {"owner": "ailocal", "sha256": sha256, "files": splash._inventory(root)}))
            return root / "__pycache__/engine.pyc"
        pin, old, changed = splash.spec(), runtime("0.9", "d" * 64), runtime("0.8", "e" * 64)
        with patch.object(splash.urllib.request, "urlopen", return_value=io.BytesIO(b"another archive")), \
                self.assertRaisesRegex(splash.SplashError, "pinned checksum"):
            splash._install_runtime()
        self.assertFalse(splash.runtime_dir().exists())
        cached = runtime(pin["version"], pin["sha256"])
        intact = splash.verify()
        cached.write_text("other")
        changed.write_text("other")
        self.assertEqual((intact, splash.verify()), (True, False), "Python runs the cached files of the archive")
        self.assertEqual((splash._prune(splash.runtime_dir()), old.exists()), ([changed.parent.parent], False))
        with patch.object(splash, "roles", return_value={"primary": role()}), \
                patch.object(install, "_write_agent") as written, self.assertRaisesRegex(splash.SplashError, "ailocal install"):
            splash.start()
        self.assertFalse(written.called)
        (agent := self.box / "agents" / f"{CYBER.label}.plist").parent.mkdir()
        agent.write_text("")
        with patch.object(splash, "roles", return_value={}), patch.object(install, "_bootout") as out, \
                contextlib.redirect_stdout(io.StringIO()):
            splash.start()
        self.assertEqual((out.call_args.args, agent.exists()), ((CYBER.label,), False))

        # The key reaches the server from the 0600 file and never the agent.
        env = self.box / "env"
        def run(text):
            env.write_text(text)
            return subprocess.run(["/bin/sh", "-c", splash.WRAPPER, str(env), "/usr/bin/printenv", splash.KEY],
                                  capture_output=True, text=True, env={})
        self.assertEqual(run(f"LITELLM_MASTER_KEY=x\n{splash.KEY}=abc\n").stdout, "abc\n")
        self.assertEqual(run("LITELLM_MASTER_KEY=x\n").returncode, 78)

    def test_a_live_server_is_kept_and_one_that_cannot_run_goes(self):
        def link(server):
            (server.home / "weights").mkdir(parents=True, exist_ok=True)
            return ["serve", server.name]
        self.patched(patch.object(splash, "_data", return_value=self.box / "state"),
                     patch.object(splash, "_runtimes", return_value=self.box / "runtimes"),
                     patch.object(splash, "settings", return_value=SECTION),
                     patch.object(splash, "roles", return_value={"primary": {**role(), "model": "m"}}),
                     patch.object(splash, "host_problem", return_value=None),
                     patch.object(splash, "verify", return_value=True),
                     patch.object(splash, "command", side_effect=link),
                     patch.object(splash, "wait_until", side_effect=lambda met, *_: met()),
                     patch.object(install, "LA_DIR", self.box / "agents"))
        (draft := splash._draft_dir()).mkdir(parents=True)
        (draft / "model.safetensors").write_text("")

        def start(up, health=200, key=200, busy=(), ollama=()):
            """Return what start did, its error and whose links stay."""
            did, up = [], set(up)
            def fetch(url, headers=None, payload=None, **_):
                if "/api/" in url:
                    did.append(f"unload {payload['model']}" if payload["keep_alive"] == 0 else "load")
                    return 200, b"{}"
                server = next(one for one in splash.SERVERS if url.startswith(one.url))
                if server.name not in up:
                    raise splash.Unreachable("refused")
                if url.endswith("/release"):
                    did.append(f"free {server.name}")
                    return (409 if server.name in busy else 200), b""
                return (health if url.endswith("/ready") else key), b""
            def write(label, argv, **_):
                did.append(f"launch {argv[-1]}")
                up.add(argv[-1])
            error = None
            with patch.object(splash, "http_fetch", side_effect=fetch), \
                    patch.object(splash.model_sources, "loaded", return_value=set(ollama)), \
                    patch.object(install, "_write_agent", side_effect=write), contextlib.redirect_stdout(io.StringIO()), \
                    patch.object(install, "agent_runs", side_effect=lambda label, argv: argv[-1] in up):
                try:
                    splash.start()
                except splash.SplashError as raised:
                    error = str(raised)
            return did, error, [one.name for one in splash.SERVERS if (one.home / "weights").exists()]
        both = ["cyber", "main"]
        self.assertEqual(start(both), ([], None, both))
        self.assertEqual(start([]), (["launch cyber", "free cyber", "launch main"], None, both), "one loads at a time")
        did, error, links = start(both, health=503)
        self.assertEqual((did, links), ([], both), "a restart would end the requests of a server short of memory")
        self.assertIn("not ready", error)
        did, error, links = start(["cyber"], busy=["cyber"])
        self.assertEqual((did, links), (["free cyber"], ["cyber"]), "the busy server stays")
        self.assertIn("run ailocal start when it has finished", error)
        with patch.object(policy, "effective_summary", return_value={"roles": {
                "primary": {"enabled": True, "engine": "splash", "model": "m"},
                "completion": {"enabled": True, "engine": "ollama", "model": "c"}}}):
            self.assertEqual(start(["cyber"], ollama=["m", "c"])[0], ["free cyber", "unload m", "launch main"])
        with patch.object(splash, "command", side_effect=splash.SplashError("Ollama does not answer")):
            did, error, links = start(both)
        self.assertEqual((did, links), ([], both), "a live server outlives a stopped Ollama")
        self.assertIn("Ollama does not answer", error)
        did, error, links = start(both, key=401)
        self.assertIn("answering 401 to its own key", error)
        self.assertEqual(links, [], "launchd would retry for ever")


if __name__ == "__main__":
    unittest_main()
