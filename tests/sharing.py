#!/usr/bin/env python3
"""Test sharing models: one owner-set key, /ollama, app models (#180).

Scratch roots only; nothing starts a container, pulls or touches the live stack.
"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402

from ailocal import environment, generation, keys, model_sources, models, runtime  # noqa: E402

suite = Suite("SHARED KEY AND APP MODELS")
check = suite.check
KEY = "sk-" + "A1b2_C3d-" * 4


@contextlib.contextmanager
def roots(stdin: str = ""):
    out = io.StringIO()
    with tempfile.TemporaryDirectory() as box, \
            patch.dict(os.environ, {"AILOCAL_STATE": f"{box}/state", "AILOCAL_CONFIG": f"{box}/config"}), \
            patch.object(sys, "stdin", io.StringIO(stdin)), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        yield out


def key_set() -> None:
    suite.section("ailocal key set")
    def proxy(*accepted: str):
        def answer(url: str, *, headers: dict, timeout: float) -> tuple[int, bytes]:
            return (200 if headers["Authorization"].removeprefix("Bearer ") in accepted else 401), b""
        return patch.object(keys.primitives, "fetch", side_effect=answer)

    with roots(KEY + "\n") as out, patch.object(runtime, "_running", return_value=["ailocal-litellm"]), \
            patch.object(runtime, "compose") as compose, patch.object(runtime, "wait_ready", return_value=True), \
            patch.object(keys.primitives.time, "sleep"):
        before = environment.ensure_generated()
        # A proxy that is alive but kept its old key must not report success.
        unproven = []
        for accepted in ((), (KEY, before["LITELLM_MASTER_KEY"])):
            with proxy(*accepted):
                unproven.append(keys.main(["set"]))
                if not accepted:   # repeating a failed rotation still fails
                    sys.stdin.seek(0)
                    unproven.append(keys.main(["set"]))
            environment.set_generated("LITELLM_MASTER_KEY", before["LITELLM_MASTER_KEY"])
            sys.stdin.seek(0)
        compose.reset_mock()
        with proxy(KEY):
            code = keys.main(["set"])
        after = environment.parse(environment.generated_file())
        mode = environment.generated_file().stat().st_mode & 0o777
        sys.stdin.seek(0)
        with proxy(KEY):
            again = keys.main(["set"])
    check(unproven == [1, 1, 1] and code == 0 and after["LITELLM_MASTER_KEY"] == KEY and again == 0
          and after["SEARXNG_SECRET"] == before["SEARXNG_SECRET"] and mode == 0o600
          and compose.call_count == 1 and compose.call_args.args == ("up", "-d", "litellm")
          and KEY not in out.getvalue(),
          "a key on stdin becomes the master key in the 0600 generated file, the other secret is kept, "
          "the running proxy is recreated once and must accept the new key and refuse the old, a repeat is a "
          "no-op, and the key is never printed",
          out.getvalue())

    refused = []
    for bad_key in ("sk-short", "nosk-" + "a" * 40, "sk-" + "a" * 31 + "!", "user-file"):
        with roots(KEY + "\n" if bad_key == "user-file" else bad_key + "\n") as out, \
                patch.object(runtime, "_running", return_value=[]):
            held = environment.ensure_generated()["LITELLM_MASTER_KEY"]
            if bad_key == "user-file":
                environment.ensure_user()
                with environment.user_file().open("a") as fh:
                    fh.write("LITELLM_MASTER_KEY=sk-elsewhere\n")
            code = keys.main(["set"])
            kept = environment.parse(environment.generated_file())["LITELLM_MASTER_KEY"] == held
        refused.append((code, kept, "KEY_IN_USER_FILE" if bad_key == "user-file" else "KEY_INVALID",
                        out.getvalue()))
    check(all(code == 1 and kept and reason in text for code, kept, reason, text in refused),
          "a malformed key, or a master key in .env.local (which the launchers ignore), is refused "
          "and the held key is unchanged", repr(refused))


def passthrough() -> None:
    suite.section("/ollama pass-through")
    with roots():
        block = generation.gen_ollama_block()
        with patch.dict(os.environ, {"OLLAMA_URL": "http://10.0.0.5:11434/"}):
            moved = generation.gen_ollama_block()
    template = generation.LITELLM_TEMPLATE.read_text()
    paths = [line.split(": ", 1)[1] for line in block.splitlines() if "- path:" in line]
    check(paths == [f"/ollama/api/{n}" for n, _ in generation.OLLAMA_ROUTES]
          and block.count("auth: true") == len(paths)
          and not any(p.endswith(("pull", "delete", "create", "copy", "push")) for p in paths)
          and "target: http://host.docker.internal:11434/api/chat" in block
          and "target: http://10.0.0.5:11434/api/chat" in moved
          and template.index(generation.OP_BEGIN) > template.index("general_settings:"),
          "only inference and read routes pass through, each keyed, to the Ollama URL compose uses, "
          "under general_settings", block)


def require() -> None:
    suite.section("ailocal models require")
    held = "a" * 64
    ok = subprocess.CompletedProcess([], 0)
    with roots() as out, patch.object(model_sources, "_digest", side_effect=[held, held, None, held]), \
            patch.object(subprocess, "run", return_value=ok) as run, \
            patch.object(model_sources, "verify_load", return_value=True):
        present = models.main(["require", "app:7b"])
        pinned = models.main(["require", "app:7b", "--digest", "sha256:" + held])
        pulled = models.main(["require", "app:7b"])
    check((present, pinned, pulled) == (0, 0, 0) and run.call_count == 1
          and run.call_args.args[0][-2:] == ["pull", "app:7b"],
          "a present model, or one with the expected digest, is not pulled again; an absent one is "
          "pulled by tag and load-checked", out.getvalue())

    with roots() as out, patch.object(model_sources, "_digest", side_effect=[None, "b" * 64]), \
            patch.object(subprocess, "run", return_value=ok), \
            patch.object(model_sources, "verify_load") as load:
        moved = models.main(["require", "app:7b", "--digest", held])
        malformed = [models.main(a) for a in (["require"], ["require", "App Model"], ["pull", "x"],
                                              ["require", "x", "--digest", "abc"])]
    check(moved == 1 and "MODEL_DIGEST_MISMATCH" in out.getvalue() and not load.called
          and malformed == [2, 2, 2, 2],
          "a pull that leaves another digest fails before the model is used; malformed arguments "
          "are refused with usage", out.getvalue())


if __name__ == "__main__":
    for section in (key_set, passthrough, require):
        try:
            section()
        except Exception as exc:  # noqa: BLE001 - one broken section must not hide the others
            suite.error(f"{section.__name__} section raised", exc)
    sys.exit(suite.report())
