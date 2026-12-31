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
SECTION = {"draft": {"repository": "o/d", "revision": "b" * 40}, "max_memory_gb": 36, "reserve_gb": 70,
           "idle_release": "6h"}


def role(**more):
    return {"role": "r", "active": "qwen4:35b-calibrated", "source": SOURCE, "context_input": 1000,
            "max_output": 100, "temperature": 0.7, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.0,
            "presence_penalty": 1.5, "engine": "splash", **more}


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
        self.assertIsNone(refusal(profile()))
        self.assertIsNone(refusal({"primary": role(engine="ollama"), "splash": {"left": "over"}}))
        for data, words in (
                (profile(primary=role(engine="mlx")), "engine must be one of"),
                (profile(fast=role(active="qwen4:9b")), "one model"),
                (profile(completion=role()), "autocomplete"),
                (profile(splash=None), "[splash] needs"),
                (profile(splash={**SECTION, "max_memory": 1}), "[splash] needs"),
                (profile(splash={**SECTION, "draft": {"repository": "o/d", "revision": "main"}}), "40-character"),
                (profile(splash={**SECTION, "reserve_gb": True}), "positive integer"),
                (profile(splash={**SECTION, "idle_release": "6 hours"}), "idle_release must be")):
            self.assertIn(words, refusal(data) or "accepted", data)

        chip = {"machdep.cpu.brand_string": "Apple M5 Max"}
        self.patched(patch.object(splash, "settings", return_value=SECTION),
                     patch.object(splash.platform, "machine", return_value="arm64"),
                     patch.object(splash, "command_output", side_effect=lambda *a, **k: chip[a[-1]]))
        self.assertIsNone(splash.host_problem(128, "0"))
        self.assertIn("= 122 GB; this Mac has 121 GB", splash.host_problem(121, "0"))
        for limit, words in (("120000", "is 120000"), ("", "is unreadable")):
            self.assertIn(words, splash.host_problem(128, limit))
        chip["machdep.cpu.brand_string"] = "Apple M2 Max"
        self.assertIn("M3 or newer", splash.host_problem(128, "0"))

    def test_the_proxy_sends_limits_sampling_and_no_unasked_thinking(self):
        def params(info):
            lines = generation.gen_role_block("primary", info).split("    model_info:")[0].splitlines()[3:]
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
        old = self.box / "state/splash/weights/old"
        old.mkdir(parents=True)
        os.link(blobs / "sha256-1", old / "model.gguf")
        for _ in range(2):      # A second start keeps the links.
            weights, projector = splash._link_weights("qwen4:35b-calibrated")
        self.assertEqual(weights.name, SOURCE["files"][0])
        self.assertTrue(weights.samefile(blobs / "sha256-1") and projector.samefile(blobs / "sha256-3"))
        self.assertTrue((weights.parent / SOURCE["files"][1]).samefile(blobs / "sha256-2"))
        self.assertEqual((old.exists(), (blobs / "sha256-1").read_text()), (False, "sha256:1"))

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
        (agent := self.box / "agents" / f"{splash.LABEL}.plist").parent.mkdir()
        agent.write_text("")
        with patch.object(splash, "roles", return_value={}), patch.object(install, "_bootout") as out, \
                contextlib.redirect_stdout(io.StringIO()):
            splash.start()
        self.assertEqual((out.call_args.args, agent.exists()), ((splash.LABEL,), False))

        # The key reaches the server from the 0600 file and never the agent.
        env = self.box / "env"
        def run(text):
            env.write_text(text)
            return subprocess.run(["/bin/sh", "-c", splash.WRAPPER, str(env), "/usr/bin/printenv", splash.KEY],
                                  capture_output=True, text=True, env={})
        self.assertEqual(run(f"LITELLM_MASTER_KEY=x\n{splash.KEY}=abc\n").stdout, "abc\n")
        self.assertEqual(run("LITELLM_MASTER_KEY=x\n").returncode, 78)

    def test_a_live_server_is_kept_and_one_that_cannot_run_goes(self):
        links = self.box / "state/weights"
        self.patched(patch.object(splash, "_data", return_value=self.box / "state"),
                     patch.object(splash, "_runtimes", return_value=self.box / "runtimes"),
                     patch.object(splash, "settings", return_value=SECTION),
                     patch.object(splash, "roles", return_value={"primary": role()}),
                     patch.object(splash, "host_problem", return_value=None),
                     patch.object(splash, "verify", return_value=True),
                     patch.object(splash, "command", side_effect=lambda: links.mkdir(parents=True, exist_ok=True) or ["serve"]),
                     patch.object(splash, "wait_until", side_effect=lambda met, *_: met()),
                     patch.object(install, "LA_DIR", self.box / "agents"))
        (draft := splash._draft_dir()).mkdir(parents=True)
        (draft / "model.safetensors").write_text("")

        def start(runs, answers, key=200, health=200):
            """Return whether it launched, the error and whether links stay."""
            def fetch(url, headers=None, **_):
                if not answers:
                    raise splash.Unreachable("refused")
                return (health if url.endswith("/ready") else key), b""
            with patch.object(splash, "http_fetch", side_effect=fetch), patch.object(install, "_write_agent") as written, \
                    patch.object(install, "agent_runs", return_value=runs), contextlib.redirect_stdout(io.StringIO()):
                try:
                    splash.start()
                except splash.SplashError as error:
                    return written.called, str(error).split(";")[0].split(":")[0], links.exists()
            return written.called, None, links.exists()
        self.assertEqual(start(True, True), (False, None, True))
        self.assertEqual(start(True, True, health=503), (False, "Splash runs but is not ready", True),
                         "a restart would end the requests of a server that is short of memory")
        self.assertEqual(start(True, True, key=401), (True, "Splash is answering 401 to its own key", False))
        self.assertEqual(start(False, False), (True, "Splash is not answering", False), "launchd would retry for ever")



if __name__ == "__main__":
    unittest_main()
