#!/usr/bin/env python3
"""Validate gateway origins, keys, records and client routing (offline)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import tomllib
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal import remote  # noqa: E402

ORIGIN = "https://gateway.test"
PRIMARY = {"max_input_tokens": 100, "max_output_tokens": 20, "supports_function_calling": True}


def rejected(action, *args, **kwargs) -> bool:
    try:
        action(*args, **kwargs)
    except (ValueError, OSError):
        return True
    return False


def records(suite: Suite) -> None:
    with tempfile.TemporaryDirectory(prefix="ailocal-remote-") as box, \
            patch.object(remote, "discover_gateway", return_value={"ailocal-primary": PRIMARY}):
        state = Path(box) / "state"
        path = remote.connection_path(state)
        remote.prepare_connection(state, ORIGIN + "/v1", "sk-fixture")
        private = path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
        remote.prepare_connection(state, ORIGIN, "sk-rotated")
        rotated = remote.read_record(path)["key"] == "sk-rotated"
        moved = rejected(remote.prepare_connection, state, "https://other.test", "sk-fixture")
        good = path.read_bytes()
        refused = {}
        for name, text in {"duplicate field": good.replace(b'{"version"', b'{"key": "sk-other", "version"'),
                           "no CA flag": good.replace(b'"private_ca": false, ', b''),
                           "plain HTTP": good.replace(b"https://", b"http://"), "empty": b""}.items():
            path.write_bytes(text)
            refused[name] = rejected(remote.read_record, path)
        path.write_bytes(good)
        path.chmod(0o644)
        refused["readable by others"] = rejected(remote.read_record, path)
        path.unlink()
        os.mkfifo(path, 0o600)
        refused["FIFO"] = rejected(remote.read_record, path)
        path.unlink()
        (path.parent / "real").write_bytes(good)
        path.symlink_to("real")
        refused["symlink"] = rejected(remote.read_record, path)
        path.unlink()
        path.write_bytes(good)
        path.chmod(0o600)
        path.parent.chmod(0o755)
        refused["open directory"] = rejected(remote.read_record, path)
        suite.check(private and rotated and moved and all(refused.values()),
                    "the record is private, bound to one origin, and refused when altered or exposed",
                    f"{private=} {rotated=} {moved=} {refused}")


def routing(suite: Suite) -> None:
    aliases = ["ailocal-primary", "ailocal-fast"]
    fast = {**PRIMARY, "max_input_tokens": 80, "max_output_tokens": 10}
    rows = [{"model_name": "ailocal-primary", "model_info": PRIMARY}, {"model_name": "ailocal-fast", "model_info": fast}]
    models = remote.advertised_geometry(aliases, {"data": rows})
    repeated = rejected(remote.advertised_geometry, aliases, {"data": rows * 2})
    peers = []
    for model, label, second in (("ollama_chat/qwen4:35b", None, fast), ("ollama_chat/qwen4:35b", "Qwen 4 35B", fast),
                                 ("openai/Some-Model", "two\nlines", PRIMARY)):
        served = [{**row, "model_info": info | {"display_name": label}, "litellm_params": {"model": model}}
                  for row, info in zip(rows, (PRIMARY, second))]
        with patch.object(remote, "_documents", return_value=(aliases, {"data": [None, {"model_name": []}, *served]})):
            peers.append({name: entry.get("label") for name, entry in remote.discover_peer(ORIGIN, "sk-x").items()})
    # The last gateway names nothing usable and copies the primary as fast.
    named = peers == [dict.fromkeys(aliases, "qwen4:35b"), dict.fromkeys(aliases, "Qwen 4 35B"), {"ailocal-primary": None}]
    arguments = remote.codex_arguments(ORIGIN, models)
    # Codex parses each override as TOML, so the test does too.
    codex = tomllib.loads("\n".join(arguments[1::2]))
    provider = codex["model_providers"]["ailocal"]
    environment = remote.claude_environment(ORIGIN, "sk-fixture", models)
    settings = remote.claude_settings(models)
    suite.check(named and set(arguments[::2]) == {"-c"} and codex["model_provider"] == "ailocal"
                and codex["openai_base_url"] == provider["base_url"] == ORIGIN + "/v1"
                and provider["env_key"] == "AILOCAL_REMOTE_KEY"
                and codex["shell_environment_policy"] == {"ignore_default_excludes": False,
                                                          "filters": {"AILOCAL_REMOTE_KEY": "exclude"}}
                and environment["ANTHROPIC_BASE_URL"] == ORIGIN
                and [row["model"] for row in settings["modelPicker"]["options"]] == aliases
                and "sk-fixture" not in json.dumps([arguments, settings]),
                "both clients are routed by arguments that hold no key", f"{arguments} {settings}")
    suite.check(repeated and codex["model_context_window"] == 100
                and environment["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "100"
                and environment["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "20" and environment["API_TIMEOUT_MS"] == "900000"
                and environment["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1",
                "limits come from the launch default, not from a smaller role")


def main() -> int:
    suite = Suite("REMOTE GATEWAY CONNECTION")
    valid = {
        "https://AI.example.net:4443/v1/": "https://ai.example.net:4443",
        "https://ai.example.net:443/": "https://ai.example.net",
        "https://[2001:db8::1]:4443/v1": "https://[2001:db8::1]:4443",
        "https://192.0.2.10": "https://192.0.2.10",
    }
    invalid = ("http://ai.example.net", "https://user@ai.example.net", "https://ai.example.net?",
               "https://ai.example.net/#x", "https://ai.example.net/v1/v1", "https://ai.example.net:0",
               "https://ai.example.net:99999", "https://[::1]ignored", "https://ai.example.net:",
               "https://ai.example.net\\@evil.example", "https://bad host", "https://faß.de", "https://a\u200bb.com",
               "https://127.1", "https://0177.0.0.1", "https://0x7f000001", "https://2130706433")
    suite.check(all(remote.gateway_origin(k) == v for k, v in valid.items())
                and all(rejected(remote.gateway_origin, item) for item in invalid),
                "HTTPS origins normalize without admitting userinfo, paths or ambiguous authorities")
    suite.check(remote.validate_key("sk-fixture") == "sk-fixture"
                and all(rejected(remote.validate_key, key) for key in ("", "has space", "line\nbreak", "\x00", "x" * 4097)),
                "keys are bounded and cannot inject transport headers")
    records(suite)
    routing(suite)
    return suite.report()


if __name__ == "__main__":
    sys.exit(main())
