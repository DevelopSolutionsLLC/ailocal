#!/usr/bin/env python3
"""Exercise OpenCode isolation with a local executable stub and fixture key."""
from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from harness import REPO, Suite
from ailocal import generation, opencode, policy

ORIGIN = "https://proxy.example.test"
MODELS = {"ailocal-primary": {"max_input_tokens": 100, "max_output": 20,
                              "supports_function_calling": True}}
STUB = """#!PYTHON_FIXTURE
import json, os, sys
env = os.environ
if sys.argv[1:] == ["--version"]:
    assert "LITELLM_API_KEY" not in env
    print("opencode v2.6.1")
    sys.exit()
if sys.argv[1:] == ["--standalone", "auth", "import"]:
    data = json.load(sys.stdin)
    assert data[0]["value"]["key"] == "fixture-key"
    assert "LITELLM_API_KEY" not in env
    print("Imported 1 credential", file=sys.stderr)
    sys.exit()
assert sys.argv[1:] == ["--standalone", "run", "fixture"]
assert "LITELLM_API_KEY" not in env
assert "fixture-key" not in env["OPENCODE_CONFIG_CONTENT"]
assert env["NODE_EXTRA_CA_CERTS"].endswith("fixture.pem")
assert env["OPENCODE_CONFIG_PROJECT_DISABLE"] == "1"
assert env["OPENCODE_DISABLE_CLAUDE_CODE"] == env["OPENCODE_DISABLE_MODELS_FETCH"] == "1"
for name in ("OPENAI_API_KEY", "LITELLM_BASE_URL", "OPENCODE_SERVER_URL", "OPENCODE_CONFIG"):
    assert name not in env
for name in ("CONFIG", "DATA", "STATE", "CACHE"):
    assert "ailocal-opencode-" in env["XDG_" + name + "_HOME"]
assert json.loads(env["OPENCODE_CONFIG_CONTENT"])["model"] == "litellm/ailocal-primary"
sys.exit(17)
"""


# Writes what OpenCode would leave behind, then waits to be stopped.
SLEEPER = """#!PYTHON_FIXTURE
import os, signal, sys, time
if sys.argv[1:] == ["--version"]:
    print("2.6.1"); sys.exit()
if "import" in sys.argv:
    open(os.path.join(os.environ["XDG_DATA_HOME"] + ".db"), "w").write(sys.stdin.read())
    print("Imported 1 credential", file=sys.stderr); sys.exit()
def graceful(*_):
    time.sleep(0.5); print("finished", flush=True); sys.exit(9)
signal.signal(signal.SIGINT, graceful)
print(os.getpid(), flush=True)
time.sleep(30)
"""


def interrupted(root, number, group):
    """Signal a running launcher; return its status, child and leftovers."""
    script = ("import sys; from ailocal import opencode; opencode._managed_paths = lambda: (); "
              f"sys.exit(opencode.launch({ORIGIN!r}, 'fixture-key', {MODELS!r}, ['run', 'x']))")
    temporary = root / f"tmp-{number}"
    temporary.mkdir()
    env = {"HOME": os.environ["HOME"], "PATH": f"{root}:/usr/bin:/bin", "TMPDIR": str(temporary),
           "PYTHONPATH": str(REPO / "src"), "AILOCAL_RUNTIMES": str(root / "runtimes")}
    with subprocess.Popen([sys.executable, "-P", "-c", script], env=env, cwd=root, text=True, start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        child = int(process.stdout.readline())
        held = any("fixture-key" in path.read_text() for path in temporary.rglob("*.db"))
        time.sleep(0.2)
        (os.killpg if group else os.kill)(process.pid, number)
        out, err = process.communicate(timeout=20)
    try:
        os.kill(child, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    return process.returncode, out.strip(), "Traceback" in err, held, alive, list(temporary.iterdir())


def rejected(call):
    try:
        call()
    except ValueError:
        return True
    return False


def main():
    suite = Suite("OPENCODE NATIVE LITELLM")
    document = opencode.config(ORIGIN + "/v1", MODELS)
    provider = document["providers"]["litellm"]
    suite.check(document["experimental"] == {"litellm": True}
                and provider["package"] == "@opencode/ai/providers/openai-compatible"
                and provider["settings"] == {"baseURL": ORIGIN + "/v1"}
                and provider["models"]["ailocal-primary"]["limit"] == {"context": 120, "input": 100, "output": 20}
                and provider["models"]["ailocal-completion"]["disabled"] and document["agents"] == {}
                and opencode.config(ORIGIN, {**MODELS, "ailocal-fast": MODELS["ailocal-primary"]})["agents"]
                == {"title": {"model": "litellm/ailocal-fast"}}
                and document["policies"] == [
                    {"action": "provider.use", "resource": "*", "effect": "deny"},
                    {"action": "provider.use", "resource": "litellm", "effect": "allow"}],
                "verified limits, titles on the fast role and only the native LiteLLM provider")
    refused = (rejected(lambda: opencode.config("http://gateway", MODELS))
                and rejected(lambda: opencode.config(ORIGIN, {}))
                and rejected(lambda: opencode.config(ORIGIN, {"ailocal-primary": {}}))
                and rejected(lambda: opencode.launch(ORIGIN, "fixture-key", MODELS, ["--server", ORIGIN])))
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        repo = root / "repo"
        child = repo / "child"
        child.mkdir(parents=True)
        (repo / ".git").mkdir()
        (repo / "AGENTS.md").write_text("root instructions")
        (child / "CLAUDE.md").write_text("child instructions")
        (child / "AGENTS.md").symlink_to("CLAUDE.md")
        instructions = opencode._instructions(child)
        binary = root / "opencode"
        binary.write_text(STUB.replace("PYTHON_FIXTURE", sys.executable))
        binary.chmod(0o700)
        ca = root / "fixture.pem"
        ca.touch()
        with patch.dict(os.environ, {"PATH": folder, "AILOCAL_RUNTIMES": str(root / "runtimes"), "OPENCODE_CONFIG": "foreign",
                                     "OPENAI_API_KEY": "hosted", "LITELLM_BASE_URL": "foreign",
                                     "OPENCODE_SERVER_URL": "foreign"}), \
                patch.object(opencode, "_managed_paths", return_value=(root / "managed",)):
            run = lambda: opencode.launch(ORIGIN, "fixture-key", MODELS, ["run", "fixture"], ca_bundle=ca)
            suite.check(run() == 17 and os.environ["OPENAI_API_KEY"] == "hosted"
                        and instructions == [str(repo / "AGENTS.md"), str(child / "AGENTS.md")],
                        "stub sees isolated roots, scoped CA and credential, propagates exit status")
            (root / "managed").touch()
            managed = rejected(run)
            (root / "managed").unlink()
            binary.write_text("#!/bin/sh\necho 1.19.6\n")
            suite.check(refused and managed and rejected(run),
                        "plaintext origins, missing limits, shared servers, managed settings and other versions are refused")
        binary.write_text(SLEEPER.replace("PYTHON_FIXTURE", sys.executable))
        ends = {number: interrupted(root, number, group) for number, group in (
            (signal.SIGTERM, False), (signal.SIGHUP, False), (signal.SIGQUIT, False), (signal.SIGINT, True))}
        suite.check(ends == {signal.SIGTERM: (143, "", False, True, False, []),
                             signal.SIGHUP: (129, "", False, True, False, []),
                             signal.SIGQUIT: (131, "", False, True, False, []),
                             signal.SIGINT: (9, "finished", False, True, False, [])},
                    "a closed terminal or a kill ends the client and deletes the key; Ctrl-C is the client's", repr(ends))
    profile = {"primary": {"active": "qwen4:35b", "context_input": 100, "max_output": 20},
               "completion": {"active": "x:1b", "context_input": 10, "max_output": 5}}
    with patch.object(policy, "active_tier", return_value="64gb"), \
            patch.object(generation, "load_models_yaml", return_value=profile):
        entries = opencode.model_entries(opencode.local_models())
    suite.check(entries == {"ailocal-primary": {"limit": {"context": 120, "input": 100, "output": 20},
                                                "capabilities": {"tools": True}, "name": "ailocal-primary · qwen4:35b"}},
                "a full install offers the active profile's chat roles with their models' names and limits", repr(entries))
    return suite.report()


if __name__ == "__main__":
    sys.exit(main())
