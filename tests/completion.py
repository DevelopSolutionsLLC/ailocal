#!/usr/bin/env python3
"""Autocomplete on llama-server: role rules, proxy entry, runtime and agent.

Fixtures only: no download, no launchd call and no model.
"""
import contextlib, hashlib, io, json, tarfile, tempfile, unittest  # noqa: E401
from pathlib import Path
from unittest.mock import patch

from harness import unittest_main  # first: puts this checkout's src/ ahead of any installed ailocal
from ailocal import audit, completion, engine_runtime, environment, generation, install, model_sources, policy, runtime, splash

SOURCE = {"repository": "o/c", "revision": "c" * 40, "files": ["c.gguf"]}


def autocomplete(**more):
    return {"role": "r", "active": "qwen2.5-coder:3b-base", "engine": "llama-server", "context_input": 1000,
            "source": SOURCE, "max_output": 100,
            "temperature": 0.1, "top_p": 0.9, "top_k": 20, "repeat_penalty": 1.0, "keep_alive": "2h",
            "stop": ["<|x|>"], **more}


def refusal(name="completion", **more):
    """Return why a role is refused, or None."""
    data = {name: autocomplete(**more)}
    try:
        policy._validate_role(name, data[name])
        policy._validate_llama(data)
    except policy.ProfileError as error:
        return error.detail


class Completion(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.box = Path(temp.name)

    def patched(self, *mocks):
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)

    def test_only_autocomplete_with_one_pinned_file_is_accepted(self):
        self.assertIsNone(refusal())
        for got, words in (
                (refusal("cyber"), "for autocomplete only"),
                (refusal(source={**SOURCE, "files": ["a.gguf", "b.gguf"]}), "one GGUF file"),
                (refusal(source={"model": "hf.co/o/c:c.gguf", "sha256": "d" * 64,
                                 "renderer": "r", "parser": "p"}), "one GGUF file"),
                (refusal(keep_alive="soon"), "completion.keep_alive")):
            self.assertIn(words, got or "accepted")

    def test_the_proxy_sends_the_prompt_unchanged_with_its_limits(self):
        lines = generation.gen_role_block("completion", autocomplete()).split("    model_info:")[0].splitlines()[3:]
        sent = {key.strip(): value.strip() for key, _, value in (line.partition(": ") for line in lines)}
        self.assertEqual((sent["model"], sent["api_base"].split(":")[-1], sent["max_tokens"], json.loads(sent["stop"])),
                         ("openai/qwen2.5-coder:3b-base", "11437/v1", "100", ["<|x|>"]),
                         "custom_openai would make the room hook free the large models")

    def test_the_server_runs_only_where_its_role_asks_for_it(self):
        def archive(build):
            """Return an archive of a server that names `build`."""
            packed, script = io.BytesIO(), f"#!/bin/sh\necho 'version: 1 (build {build}, commit x)' >&2\n".encode()
            with tarfile.open(fileobj=packed, mode="w:gz") as bundle:
                for name, data in (("llama-server", script), ("libllama.dylib", b"l"), ("ggml-rpc-server", b"r")):
                    (entry := tarfile.TarInfo(f"top/{name}")).size, entry.mode = len(data), 0o755
                    bundle.addfile(entry, io.BytesIO(data))
            return packed.getvalue()
        good, other = archive(7), archive(8)
        pin = {"version": "b7", "url": "https://x", "sha256": hashlib.sha256(good).hexdigest()}
        held = {**autocomplete(), "model": "c:3b", "enabled": True, "total_context": 1100}
        weights = self.box / "c.gguf"
        states, sent = ["not answering", "ready"], []
        self.patched(patch.object(engine_runtime, "root_of", side_effect=lambda name: self.box / name),
                     patch.object(completion, "spec", return_value=pin),
                     patch.object(completion.environment, "ensure_generated"),
                     patch.object(completion.environment, "generated_file", return_value=self.box / "env"),
                     patch.object(model_sources, "store"), patch.object(model_sources, "stored", return_value=[weights]),
                     patch.object(completion, "wait_until", side_effect=lambda met, *_: met() or met()),
                     patch.object(completion, "state", side_effect=lambda: states.pop(0) if len(states) > 1 else states[0]),
                     patch.object(install, "agent_runs", side_effect=lambda label, argv: argv in sent),
                     patch.object(install, "_write_agent", side_effect=lambda label, argv, **_: sent.append(argv)),
                     patch.object(install, "_bootout"), patch.object(install, "LA_DIR", self.box / "agents"))
        (agent := self.box / "agents" / f"{completion.LABEL}.plist").parent.mkdir()
        roles = {"completion": held}
        self.patched(patch.object(policy, "effective_summary", side_effect=lambda: {"roles": roles}))
        stdout = contextlib.redirect_stdout(io.StringIO())
        stdout.__enter__()
        self.addCleanup(stdout.__exit__, None, None, None)
        with self.assertRaisesRegex(engine_runtime.EngineError, "run ailocal install"):
            completion.start()
        with patch.object(engine_runtime.urllib.request, "urlopen", return_value=io.BytesIO(other)), \
                patch.dict(pin, sha256=hashlib.sha256(other).hexdigest()), \
                self.assertRaisesRegex(engine_runtime.EngineError, "not the pinned release"):
            completion.install()
        with patch.object(engine_runtime.urllib.request, "urlopen", return_value=io.BytesIO(good)):
            completion.install()
        self.assertEqual(sorted(path.name for path in completion.runtime_dir().iterdir()),
                         ["libllama.dylib", "llama-server", "receipt.json"], "the other programs are not kept")
        states[:] = ["not answering", "ready"]
        for _ in range(2):      # A second start keeps the server.
            completion.start()
        after = {flag: sent[0][sent[0].index(flag) + 1] for flag in (
            "--host", "--port", "--model", "--ctx-size", "--sleep-idle-seconds")}
        self.assertEqual((len(sent), after), (1, {"--host": "127.0.0.1", "--port": "11437", "--model": str(weights),
                                                  "--ctx-size": "1100", "--sleep-idle-seconds": "7200"}))
        agent.write_text("")
        states[:], sent[:] = ["answering 401 to its own key"], []
        with self.assertRaisesRegex(engine_runtime.EngineError, "401"):
            completion.start()
        self.assertFalse(agent.exists(), "launchd would retry for ever")
        agent.write_text("")
        held["engine"] = "ollama"
        completion.start()
        completion.install()
        self.assertEqual((agent.exists(), (self.box / "llama").exists()), (False, False))

    def test_ollama_is_off_only_on_request_and_not_while_a_role_needs_it(self):
        setting, roles = {}, {"primary": {"enabled": True, "engine": "splash"}, "fast": {"enabled": False, "engine": "ollama"},
                              "completion": {"enabled": True, "engine": "ollama"}}
        self.patched(patch.object(environment, "value", side_effect=lambda name: setting.get(name, "")),
                     patch.object(policy, "effective_summary", return_value={"roles": roles}))
        self.assertTrue(policy.uses_ollama())
        policy.require_ollama_for_its_roles()
        setting["AILOCAL_OLLAMA"] = "false"
        with self.assertRaisesRegex(SystemExit, "takes on or off"):
            policy.uses_ollama()
        setting["AILOCAL_OLLAMA"] = "off"
        with self.assertRaisesRegex(SystemExit, "Ollama serves completion:"):
            policy.require_ollama_for_its_roles()
        with self.assertRaisesRegex(SystemExit, "nothing was changed"), patch.object(runtime, "proxy_url"):
            install.cmd_install(["--ollama-patch", policy.ollama_patch_spec()["id"]])
        roles["completion"]["engine"] = "llama-server"
        policy.require_ollama_for_its_roles()
        with patch.object(splash, "install", side_effect=engine_runtime.EngineError("disk full")), \
                patch.object(completion, "install") as other, patch.object(policy, "weights_root", return_value=self.box), \
                patch.object(runtime, "start_engines", return_value=["Splash is not serving"]):
            self.assertEqual(install._install_engines(), ["disk full", "Splash is not serving"])
        self.assertTrue(other.called, "a failed engine must not keep the other from its new command")
        live = {"ollama": None, "images": {}}
        self.assertFalse([pin.name for pin in audit.pins(lambda: live) if "ollama" in pin.name])
        out = io.StringIO()
        with patch.object(runtime.subprocess, "run"), patch.object(runtime, "env_file", return_value=Path(__file__)), \
                patch.object(runtime, "_get", side_effect=AssertionError("asked Ollama")), contextlib.redirect_stdout(out):
            runtime.subprocess.run.return_value.returncode = 0
            runtime._preflight()
        self.assertIn("turned off", out.getvalue())


if __name__ == "__main__":
    unittest_main()
