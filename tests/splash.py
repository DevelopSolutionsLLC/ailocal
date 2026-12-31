#!/usr/bin/env python3
"""Splash: profile rules, proxy entries, stored weights, runtime and agents.

Fixtures only: no download, no launchd call and no model.
"""
import contextlib, hashlib, io, json, subprocess, tempfile, unittest  # noqa: E401
from pathlib import Path
from unittest.mock import patch

from harness import unittest_main  # first: puts this checkout's src/ ahead of any installed ailocal
from ailocal import engine_runtime, generation, install, model_sources, policy, splash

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
        bare = {key: SOURCE[key] for key in ("repository", "revision", "files")}
        self.assertIsNone(refusal(profile(primary=role(source=bare), fast=role(source=bare))))
        pulled = {"model": "hf.co/o/r:m.gguf", "sha256": "d" * 64, "renderer": "qwen4", "parser": "qwen4"}
        for data, words in (
                (profile(primary=role(engine="mlx")), "engine must be one of"),
                (profile(fast=role(active="qwen4:9b")), "one model"),
                (profile(completion=role()), "autocomplete"),
                (profile(cyber=role(source=pulled)), "cyber.source on Splash must name a repository"),
                (profile(primary=role(engine="ollama", source=bare)), "primary.source requires"),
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
        self.assertEqual((think["top_k"], think["repetition_penalty"]), ("20", "1.0"))
        self.assertFalse({"extra_body"} & (set(think) | set(plain)), "it would win over what a client sends")
        self.assertEqual((json.loads(think["allowed_openai_params"]), json.loads(think["additional_drop_params"])),
                         (["reasoning_effort"], ["think"]))
        self.assertEqual(json.loads(plain["chat_template_kwargs"]), {"enable_thinking": False})
        self.assertNotIn("chat_template_kwargs", think)
        self.assertLessEqual({"think", "thinking", "reasoning_effort"}, set(json.loads(plain["additional_drop_params"])))
        self.assertFalse({"num_ctx", "num_predict", "keep_alive", "think"} & (set(think) | set(plain)))
        self.assertEqual([params(role(), name)["api_base"].split(":")[-1] for name in ("primary", "fast", "cyber")],
                         ["11435/v1", "11435/v1", "11436/v1"])
        template = (policy.data_root() / "deploy/litellm/config.template.yaml").read_text()
        self.assertIn("      - custom_openai\n    search_tool_name", template, "a missing provider loses web search")

    def test_weights_are_stored_by_revision_and_linked_from_ollama(self):
        names = (*SOURCE["files"], "mmproj-F16.gguf")
        body = {name: name.encode() for name in names}
        digest = {name: hashlib.sha256(data).hexdigest() for name, data in body.items()}
        source = {**SOURCE, "files": list(names)}
        blobs = self.box / "ollama/blobs"
        blobs.mkdir(parents=True)
        held, damaged, absent = names
        (blobs / f"sha256-{digest[held]}").write_bytes(body[held])
        (blobs / f"sha256-{digest[damaged]}").write_bytes(b"x" * len(body[damaged]))
        listing = json.dumps({"sha": "a" * 40, "siblings": [
            {"rfilename": name, "size": len(data), "lfs": {"sha256": digest[name]}} for name, data in body.items()]})
        asked = []

        def download(url, timeout=0):
            asked.append(url.rpartition("/")[2])
            return contextlib.closing(io.BytesIO(body[asked[-1]]))
        self.patched(patch.object(policy, "ollama_model_store", return_value=self.box / "ollama"),
                     patch.object(policy, "weights_root", return_value=self.box / "weights"),
                     patch.object(policy, "state_root", return_value=self.box / "state"),
                     patch.object(model_sources, "http_fetch", return_value=(200, listing.encode())),
                     patch.object(model_sources.urllib.request, "urlopen", side_effect=download))
        with self.assertRaisesRegex(engine_runtime.EngineError, "run ailocal install"):
            splash._weights("m", source)
        (self.box / "weights/old").mkdir(parents=True)
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(2):      # A second install downloads nothing.
                model_sources.store(source)
        weights, projector = splash._weights("m", source)
        self.assertEqual((weights.name, projector and projector.name), (held, absent))
        self.assertTrue(weights.samefile(blobs / f"sha256-{digest[held]}"))
        self.assertEqual((asked, (weights.parent / damaged).read_bytes()), ([damaged, absent], body[damaged]))
        self.assertEqual((blobs / f"sha256-{digest[damaged]}").read_bytes()[:1], b"x", "Ollama's file is not written to")
        (self.box / "weights/.DS_Store").touch()
        self.assertEqual(model_sources.unused([source]), [self.box / "weights/old"])
        for blob in blobs.iterdir():
            blob.unlink()
        weights.unlink()
        with contextlib.redirect_stdout(io.StringIO()):
            model_sources.store(source)
        self.assertEqual(asked[2:], [held], "what the store still has is not fetched again")
        # The longest keep_alive of a server's roles counts.
        served = {"primary": {**role(keep_alive="90m", source=source), "model": "m", "total_context": 9},
                  "fast": {**role(keep_alive="1h", source=source), "model": "m", "total_context": 5}}
        with patch.object(splash, "roles", return_value=served), patch.object(splash, "settings", return_value=SECTION):
            argv = splash.command(MAIN)
            served["fast"]["keep_alive"] = -1
            pinned = splash.command(MAIN)
        after = {flag: argv[argv.index(flag) + 1] for flag in ("--port", "--max-context", "--idle-release")}
        self.assertEqual(after, {"--port": "11435", "--max-context": "9", "--idle-release": "90m"})
        self.assertEqual(pinned[-1], "off")

    def test_only_an_intact_runtime_starts_and_an_unused_server_goes(self):
        self.patched(patch.object(engine_runtime, "root_of", side_effect=lambda name: self.box / name),
                     patch.object(policy, "state_root", return_value=self.box / "state"),
                     patch.object(splash, "settings", return_value=SECTION),
                     patch.object(splash, "host_problem", return_value=None),
                     patch.object(install, "LA_DIR", self.box / "agents"))
        def runtime(name, sha256):
            root = self.box / "splash" / name
            (root / "__pycache__").mkdir(parents=True)
            (root / "__pycache__/engine.pyc").write_text("cached code")
            (root / "receipt.json").write_text(json.dumps(
                {"owner": "ailocal", "sha256": sha256, "files": engine_runtime.inventory(root)}))
            return root / "__pycache__/engine.pyc"
        pin, old, changed = splash.spec(), runtime("0.9", "d" * 64), runtime("0.8", "e" * 64)
        with patch.object(engine_runtime.urllib.request, "urlopen", return_value=io.BytesIO(b"another archive")), \
                self.assertRaisesRegex(engine_runtime.EngineError, "pinned checksum"):
            engine_runtime.install("Splash", pin, splash.runtime_dir(), splash._pinned)
        self.assertFalse(splash.runtime_dir().exists())
        cached = runtime(pin["version"], pin["sha256"])
        intact = splash.verify()
        cached.write_text("other")
        changed.write_text("other")
        self.assertEqual((intact, splash.verify()), (True, False), "Python runs the cached files of the archive")
        self.assertEqual((engine_runtime.prune("splash", splash.runtime_dir()), old.exists()), ([changed.parent.parent], False))
        with patch.object(splash, "roles", return_value={"primary": role()}), \
                patch.object(install, "_write_agent") as written, self.assertRaisesRegex(engine_runtime.EngineError, "ailocal install"):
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
            return subprocess.run(["/bin/sh", "-c", engine_runtime.wrapper("GIVEN"), str(env), "/usr/bin/printenv", "GIVEN"],
                                  capture_output=True, text=True, env={})
        self.assertEqual(run(f"LITELLM_MASTER_KEY=x\n{engine_runtime.KEY}=abc\n").stdout, "abc\n")
        self.assertEqual(run("LITELLM_MASTER_KEY=x\n").returncode, 78)

    def test_a_live_server_is_kept_and_one_that_cannot_run_goes(self):
        self.patched(patch.object(splash, "_data", return_value=self.box / "state"),
                     patch.object(engine_runtime, "root_of", side_effect=lambda name: self.box / name),
                     patch.object(splash, "settings", return_value=SECTION),
                     patch.object(splash, "roles", return_value={"primary": {**role(), "model": "m"}}),
                     patch.object(policy, "effective_summary", return_value={"roles": {}}),
                     patch.object(splash, "host_problem", return_value=None),
                     patch.object(splash, "verify", return_value=True),
                     patch.object(splash, "command", side_effect=lambda server: ["serve", server.name]),
                     patch.object(splash, "wait_until", side_effect=lambda met, *_: met()),
                     patch.object(install, "_bootout"),
                     patch.object(install, "LA_DIR", self.box / "agents"))
        agents = {server.name: self.box / "agents" / f"{server.label}.plist" for server in splash.SERVERS}
        (self.box / "agents").mkdir()
        (draft := splash._draft_dir()).mkdir(parents=True)
        (draft / "model.safetensors").write_text("")

        def start(up, ready=200, health=200, key=200, busy=(), ollama=(), same=True):
            """Return what start did, its error and who stays registered."""
            did, up = [], set(up)
            for agent in agents.values():
                agent.write_text("")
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
                return {"ready": ready, "health": health}.get(url.rpartition("/")[2], key), b""
            def write(label, argv, **_):
                did.append(f"launch {argv[-1]}")
                up.add(argv[-1])
            error = None
            with patch.object(splash, "http_fetch", side_effect=fetch), \
                    patch.object(splash.model_sources, "loaded", return_value=set(ollama)), \
                    patch.object(install, "_write_agent", side_effect=write), contextlib.redirect_stdout(io.StringIO()), \
                    patch.object(install, "agent_runs", side_effect=lambda label, argv: same and argv[-1] in up):
                try:
                    splash.start()
                except engine_runtime.EngineError as raised:
                    error = str(raised)
            return did, error, [name for name, agent in agents.items() if agent.exists()]
        both = ["cyber", "main"]
        (old := MAIN.home / "weights").mkdir(parents=True)
        start(["cyber"], busy=["cyber"])
        self.assertTrue(old.exists(), "a server of 0.24.0 that stays reloads from here")
        self.assertEqual(start(both), ([], None, both))
        self.assertFalse(old.exists())
        self.assertEqual(start([]), (["launch cyber", "free cyber", "launch main"], None, both), "one loads at a time")
        did, error, stay = start(both, ready=503)
        self.assertEqual((did, stay), ([], both), "a restart would end the requests of a server short of memory")
        self.assertIn("not ready", error)
        did, error, stay = start(both, ready=503, health=503)
        self.assertEqual((did, stay), ([], both), "a second engine would not fit beside one that cannot be ended")
        self.assertIn("restart this Mac", error)
        did, error, stay = start(both, ready=503, health=503, same=False)
        self.assertEqual((did, stay), ([], both), "nor with a changed command")
        self.assertIn("server is stuck", error)
        did, error, stay = start(["cyber"], busy=["cyber"])
        self.assertEqual((did, stay), (["free cyber"], ["cyber"]), "the busy server stays")
        self.assertIn("run ailocal start when it has finished", error)
        with patch.object(policy, "effective_summary", return_value={"roles": {
                "primary": {"enabled": True, "engine": "splash", "model": "m"},
                "completion": {"enabled": True, "engine": "ollama", "model": "c"}}}):
            self.assertEqual(start(["cyber"], ollama=["m", "c"])[0], ["free cyber", "unload m", "launch main"])
        with patch.object(splash, "command", side_effect=engine_runtime.EngineError("a file is missing")):
            did, error, stay = start(both)
        self.assertEqual((did, stay), ([], both), "a live server outlives a missing file")
        self.assertIn("a file is missing", error)
        did, error, stay = start(both, key=401)
        self.assertIn("answering 401 to its own key", error)
        self.assertEqual(stay, [], "launchd would retry for ever")


if __name__ == "__main__":
    unittest_main()
