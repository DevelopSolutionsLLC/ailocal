#!/usr/bin/env python3
"""Test proxy hooks as the LiteLLM image loads them, inside the container.

Import, reasoning-effort transport, tool-result identity, loop guard. Via
tests/in-container.sh; reads /app only; fake Ollama on 127.0.0.1.
"""
import asyncio
import copy
import json
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from harness import Suite, load_module

HOOKS = "/app/config/hooks"
suite = Suite("gateway (in the proxy image)")
check = suite.check

# hooks import
# An unimportable callback kills boot; LiteLLM loads by path (hooks dir not on
# sys.path), so each import runs in a fresh isolated interpreter.
suite.section("HOOKS IMPORT (LiteLLM loader semantics)")
_LOADER = """
import importlib.util, sys
name = sys.argv[2]
spec = importlib.util.spec_from_file_location(name, f"{sys.argv[1]}/{name}.py")
mod = importlib.util.module_from_spec(spec)
sys.modules[name] = mod
spec.loader.exec_module(mod)
"""
failed = {}
for hook in ("reasoning_router", "reasoning_loop_guard", "startup", "repeat_notice", "tool_repair",
             "tool_gateway", "capability_registry", "request_guard", "model_room", "output_limit"):
    r = subprocess.run([sys.executable, "-I", "-c", _LOADER, HOOKS, hook],
                       capture_output=True, text=True, timeout=60, cwd="/")
    if r.returncode:
        failed[hook] = (r.stderr.strip().splitlines() or [""])[-1]
guard = load_module("request_guard", f"{HOOKS}/request_guard.py")
refused = {}
for body in ({"model": "ailocal-primary", "custom_llm_provider": "sap", "api_key": "{}"},
             {"model": "ailocal-primary", "api_key": "{}"}, {"model": "ailocal-primary"}):
    try:
        asyncio.run(guard.RequestGuard().async_pre_call_hook(None, None, body, "acompletion"))
        refused[len(body)] = None
    except Exception as e:   # fastapi.HTTPException
        refused[len(body)] = getattr(e, "status_code", type(e).__name__)
check(not failed and refused == {3: 400, 2: 400, 1: None},
      "every registered hook imports by path, as LiteLLM loads it (boot crash); a body naming "
      "custom_llm_provider or api_key is refused with 400 (GHSA-xxg4-3v2c-w2vc, #208)",
      (failed, refused))

cr = load_module("capability_registry", f"{HOOKS}/capability_registry.py")
router = load_module("reasoning_router", f"{HOOKS}/reasoning_router.py")

# reasoning effort and tool identity at the Ollama boundary
import litellm  # noqa: E402

suite.section("OLLAMA BOUNDARY (fake backend)")
captured = []


class Ollama(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        result = {}
        if self.path == "/api/chat":
            captured.append(body)
            result = {"model": body["model"], "message": {"role": "assistant", "content": "ok"},
                      "done": True, "done_reason": "stop", "prompt_eval_count": 1, "eval_count": 1}
        wire = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(wire)))
        self.end_headers()
        self.wfile.write(wire)

    def log_message(self, *args):
        pass


def send(data, responses=False):
    asyncio.run(router.ReasoningRouter().async_pre_call_hook(None, None, data, None))
    before = len(captured)
    kw = dict(model="ollama_chat/fixture-model", api_base=f"http://127.0.0.1:{server.server_port}", **data)
    if responses:
        litellm.responses(input="fixture", **kw)
    else:
        litellm.completion(messages=[{"role": "user", "content": "fixture"}], **kw)
    return captured[-1] if len(captured) == before + 1 else {"<not sent>": True}


server = HTTPServer(("127.0.0.1", 0), Ollama)
threading.Thread(target=server.serve_forever, daemon=True).start()
try:
    want = {"none": False, "minimal": "low", "low": "low", "medium": "medium", "high": "high",
            "xhigh": "xhigh", "xhigh + think:false": False, "responses none": False, "responses xhigh": "xhigh"}
    got = {e: send({"reasoning_effort": e}).get("think") for e in ("none", "minimal", "low", "medium", "high", "xhigh")}
    got["xhigh + think:false"] = send({"reasoning_effort": "xhigh", "think": False}).get("think")
    got["responses none"] = send({"reasoning": {"effort": "none"}}, True).get("think")
    got["responses xhigh"] = send({"reasoning": {"effort": "xhigh"}}, True).get("think")
    check(got == want, "reasoning effort reaches Ollama as think on both routes; explicit think:false wins",
          str(got))

    # #84: Gemma4Renderer names a tool result by tool_name or call id; LiteLLM
    # 1.106.5 sent neither, so the model read "response:unknown".
    load_module("startup", f"{HOOKS}/startup.py")  # tool-identity patch
    loop = [{"role": "user", "content": "read both"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "call_a", "type": "function", "function": {"name": "Read", "arguments": '{"path": "a"}'}},
                {"id": "call_b", "type": "function", "function": {"name": "Grep", "arguments": '{"q": "b"}'}}]},
            {"role": "tool", "tool_call_id": "call_b", "content": "B"},
            {"role": "tool", "tool_call_id": "call_a", "content": "A"},
            {"role": "tool", "tool_call_id": "call_orphan", "content": "orphan"}]
    before = len(captured)
    litellm.completion(model="ollama_chat/fixture-model", api_base=f"http://127.0.0.1:{server.server_port}",
                       messages=loop)
    sent = captured[-1]["messages"] if len(captured) == before + 1 else []
    names = [m.get("tool_name") for m in sent[2:]]
    check(names == ["Grep", "Read", None],
          "tool results reach Ollama named by call id, out of order; an unmatched id stays unnamed (#84)",
          str(names))

    # #272: a repeated call with an unchanged result is marked, nothing else is.
    cleared = load_module("repeat_notice", f"{HOOKS}/repeat_notice.py").CLEARED
    # The first import patched LiteLLM; its globals hold the threshold in use.
    notice = litellm.OllamaChatConfig.transform_request.__globals__

    def results(*steps, model="qwen4:35b-calibrated", said=(), split=False):
        """Send steps: (call, result) pairs, a user text or a message.

        `said` maps a step to the text beside its calls; `split` sends one
        assistant message per call; a result of None is never sent.
        """
        messages = [{"role": "user", "content": "go"}]
        for n, step in enumerate(steps):
            if isinstance(step, (str, dict)):
                messages.append(step if isinstance(step, dict) else {"role": "user", "content": step})
                continue
            calls = [{"id": f"call_{n}_{i}", "type": "function", "function": {"name": "run", "arguments": json.dumps({"c": call})}}
                     for i, (call, _) in enumerate(step)]
            messages += [{"role": "assistant", "content": dict(said).get(n, ""), "tool_calls": part}
                         for part in ([[c] for c in calls] if split else [calls])]
            messages += [{"role": "tool", "tool_call_id": f"call_{n}_{i}", "content": out} for i, (_, out) in enumerate(step) if out is not None]
        given = copy.deepcopy(messages)
        litellm.completion(model=f"ollama_chat/{model}", api_base=f"http://127.0.0.1:{server.server_port}", messages=messages)
        return captured[-1]["messages"] if messages == given else ["the caller's messages changed"]

    def counts(*steps, **kw):
        """Return the run count each result was marked with, 0 for none."""
        marks = [re.search(r"\[Notice: .* run (\d+) times", m["content"]) for m in results(*steps, **kw) if m["role"] == "tool"]
        return [int(m[1]) if m else 0 for m in marks]

    test, edit, same = [("test", "1 failed")], [("edit", "ok")], [("ls", "a"), ("pwd", "/")]
    # #278: a wait or a requested number of runs goes out as it is.
    patience = counts(*[test] * 19), counts(*[test] * 20)
    patient = patience == ([0] * 19, [0, 20]) and "work is still running" in notice["NOTICE"]
    notice["MIN_RUNS"] = 2      # The cases below are about what counts as a repeat.
    got = {"repeat": counts(test, test, test), "cycle of two": counts(test, edit, test, edit, test),
           "edit between": counts(test, edit, test), "result changed": counts(test, [("test", "ok")]),
           "user message between": counts(test, "again", test), "parallel calls": counts(same, same),
           "half of a parallel step": counts(same, same[:1]), "other backend": counts(test, test, model="gemma4:26b"),
           "a second loop": counts(test, test, test, edit, edit), "new text": counts(test, test, test, said={1: "why?"}), "said before": counts(test, test, test, said={0: "x", 1: "x"}),
           "cleared by the client": counts(*[[("poll", cleared)]] * 3),
           "interrupted call": counts([("test", None)], "again", test, test)}
    looped, after = results(test, test, test), results(test, test, test, edit, test)
    split = results(same, same, same, split=True)
    remark = {"role": "assistant", "content": "Let me look again."}
    remarks = [m["content"] for m in results(test, remark, test, remark, test) if m["role"] == "assistant"]
    called = [c["id"] for m in split for c in m.get("tool_calls") or []]
    answered = [m["tool_call_id"] for m in split if m["role"] == "tool" and m.get("tool_name") == "run"]
    check(got == {"repeat": [0, 3], "cycle of two": [0, 0, 0, 2], "edit between": [0, 0, 0], "result changed": [0, 0],
                  "user message between": [0, 0], "parallel calls": [0, 0, 0, 2], "half of a parallel step": [0, 0, 0],
                  "other backend": [0, 0], "a second loop": [0, 3, 0, 2], "new text": [0, 2, 3], "said before": [0, 3], "cleared by the client": [0, 0, 0],
                  "interrupted call": [0, 2]}
          and patient and len(looped) == 5 and looped[:3] == results(test) and after[:5] == looped and len(after) == 9
          and called == answered == ["call_0_0", "call_0_1", "call_2_0", "call_2_1"]
          and remarks == ["", remark["content"], remark["content"], ""],
          "a Qwen4 backend gets many equal tool steps as the first and the last run, marked with the count, fewer than 20 as they are "
          "(#278), and loses no text or result; new work, a changed result or a user message resets it; a later turn sends "
          "the same bytes first (#272)",
          f"{patience} {got} {after} {called} {answered} {remarks}")
finally:
    server.shutdown()
    server.server_close()

# reasoning loop guard (#68, #69)
suite.section("REASONING LOOP GUARD")
guard_mod = load_module("reasoning_loop_guard", f"{HOOKS}/reasoning_loop_guard.py")
gemma = cr.Registry()
gemma.backends["primary"] = "gemma4:26b-qat-mtp"
LIMIT = gemma.loop_guard_limit("ailocal-primary") or 0

REQ = {"model": "ailocal-primary", "stream": True, "tools": [{"type": "function", "name": "exec"}],
       "reasoning": {"effort": "medium"}, "litellm_logging_obj": object(), "litellm_call_id": "x",
       "input": [{"type": "message", "role": "user", "content": "q"},
                 {"type": "reasoning", "summary": [{"type": "summary_text", "text": "t"}]},
                 {"type": "function_call", "name": "exec", "arguments": "{}", "call_id": "c"},
                 {"type": "function_call_output", "call_id": "c", "output": "o"}]}


def think(n):
    return {"type": "response.reasoning_summary_text.delta", "delta": "x" * n}


START = [{"type": "response.created"},
         {"type": "response.output_item.added", "item": {"type": "reasoning"}}]
ANSWER = [{"type": "response.output_item.added", "item": {"type": "message"}},
          {"type": "response.output_text.delta", "delta": "done"}, {"type": "response.completed"}]
RETRY_EVENTS = [{"type": "response.created", "retry": True}, {"type": "response.completed", "retry": True}]


async def _aiter(items):
    for i in items:
        yield i


def run_guard(registry, request, events):
    sent = []

    async def retry(data):
        sent.append(data)
        return _aiter(RETRY_EVENTS)

    guard = guard_mod.ReasoningLoopGuard(registry=registry, retry=retry)

    async def collect():
        return [e async for e in guard.async_post_call_streaming_iterator_hook(None, _aiter(events), request)]
    return asyncio.run(collect()), sent


looping = START + [think(LIMIT // 2), think(LIMIT // 2), think(10)] + ANSWER
out, sent = run_guard(gemma, REQ, looping)
r = sent[0] if sent else {}
loop_retried = (LIMIT > 0 and out == RETRY_EVENTS and len(sent) == 1
                and [i["type"] for i in r.get("input", [])] == ["message", "function_call", "function_call_output"]
                and "litellm_logging_obj" not in r and len(REQ["input"]) == 4)
fresh = dict(REQ, input=[i for i in REQ["input"] if i["type"] != "reasoning"])
out, sent = run_guard(gemma, fresh, START + [think(100), {"type": "response.completed"}])
check(loop_retried and out == RETRY_EVENTS and len(sent) == 1,
      "a gemma4 reasoning loop past the limit is retried once without replayed reasoning (#68), and a reasoning-only "
      "completion (dropped tool call) once unchanged; only the retry reaches the client (#69)",
      f"loop retried: {loop_retried}; reasoning-only: {len(sent)} retries, {out == RETRY_EVENTS}")

sys.exit(suite.report())
