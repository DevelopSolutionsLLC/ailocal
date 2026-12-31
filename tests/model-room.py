#!/usr/bin/env python3
"""Test what the proxy does for Splash, in its image: room and output limit.

Via tests/in-container.sh; two fake Splash servers on 127.0.0.1.
"""
import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import litellm
from harness import Suite, load_module
from litellm.proxy import proxy_server

suite = Suite("model room (in the proxy image)")
check = suite.check
room = load_module("model_room", "/app/config/hooks/model_room.py")
limit = load_module("output_limit", "/app/config/hooks/output_limit.py")


class Splash(BaseHTTPRequestHandler):
    """Loads its model for a request; frees it on request unless it is busy."""

    def do_POST(self):
        me, seen = self.server, self.server.seen
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/memory/release"):
            code = me.answer or (409 if me.busy else 200)
            if self.headers["Authorization"] != "Bearer key":
                code = 401
            if code == 200:
                seen["loaded"].discard(me.server_port)
            return self.reply(code, b"{}")
        time.sleep(0.05)        # Upload and tokenizing, before Splash is busy.
        me.busy += 1
        seen["loaded"].add(me.server_port)
        seen["most"] = max(seen["most"], len(seen["loaded"]))
        seen["served"] += 1
        seen["limit"] = body.get("max_completion_tokens", body.get("max_tokens"))
        time.sleep(0.05)
        me.busy -= 1
        self.reply(200, json.dumps({"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [
            {"index": 0, "finish_reason": "stop", "text": "ok", "message": {"role": "assistant", "content": "ok"}}]}).encode())

    def reply(self, code, body):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def ask_both(turns, hook=True, text=False, **answers):
    """Send requests at once; return most loaded, served and errors.

    With `answers` every request is for cyber, and a busy main gets free after
    them: one more request then has to be served.
    """
    seen, pair = {"loaded": set(), "most": 0, "served": 0}, {}
    for name in ("main", "cyber"):
        pair[name] = ThreadingHTTPServer(("127.0.0.1", 0), Splash)
        pair[name].seen, pair[name].busy, pair[name].answer = seen, 0, answers.get(name)
        threading.Thread(target=pair[name].serve_forever, daemon=True).start()
    bases = {name: f"http://127.0.0.1:{one.server_port}/v1" for name, one in pair.items()}
    if answers.get("main") == "down":
        pair["main"].shutdown()
        pair["main"].server_close()
    calls = litellm.Router(model_list=[{"model_name": f"ailocal-{name}", "litellm_params": {
        "model": "custom_openai/m", "api_base": base, "api_key": "key"}} for name, base in bases.items()], num_retries=0, allowed_fails=2, cooldown_time=30)

    async def run():
        names = ["cyber"] * turns if answers else ["main", "cyber"] * (turns // 2)
        def ask(name):
            if text:
                return calls.atext_completion(model=f"ailocal-{name}", prompt="x")
            return calls.acompletion(model=f"ailocal-{name}", messages=[{"role": "user", "content": "x"}])
        out = await asyncio.gather(*map(ask, names), return_exceptions=True)
        if answers.get("main") == 409:
            pair["main"].answer = None
            await ask("cyber")
        return out
    kept, litellm.callbacks, proxy_server.llm_router = litellm.callbacks, [room.ModelRoom()] if hook else [], calls
    try:
        out = asyncio.run(run())
    finally:
        litellm.callbacks = kept
    return seen["most"], seen["served"], [str(one) for one in out if isinstance(one, Exception)]


room.PAUSE_S, room.SENT_S, room.WAIT_S = 0.01, 0.2, 20
together, turns, texts = ask_both(8, hook=False), ask_both(8), ask_both(8, text=True)
check(together[0] == 2 and turns == texts == (1, 8, []),
      "chat and text requests for both models at once are all answered with one model in memory (#275)",
      (together, turns, texts))
down, dead = ask_both(1, main="down"), ask_both(1, main=500)
room.WAIT_S = 0.1
key = ask_both(1, main=401)
room.WAIT_S, began = 0.6, time.monotonic()
busy = ask_both(4, main=409)
waited = time.monotonic() - began
check(down[1:] == dead[1:] == (1, []) and key[1] == 0 and busy[1] == 1 and len(busy[2]) == 4
      and "ailocal-main is still answering" in busy[2][0] and "SPLASH_API_KEY" in key[2][0],
      "a server that is down or dead holds no room; one that stays busy or refuses the key fails the request with "
      "the reason", (down, dead, busy, key))
check(0.6 < waited < 1.4, "requests that wait in line share one limit; the next one is served at once", waited)



def limits_sent(*requests):
    """Return the max_tokens that reaches Splash for each (method, body)."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Splash)
    server.seen, server.busy, server.answer = {"loaded": set(), "most": 0, "served": 0}, 0, None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    calls = litellm.Router(num_retries=0, model_list=[{"model_name": "m", "model_info": {"max_output_tokens": 100}, "litellm_params": {
        "model": "custom_openai/m", "api_base": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "key", "max_tokens": 100}}])

    async def run():
        for method, body in requests:
            await getattr(calls, method)(model="m", **body)
            yield server.seen["limit"]

    async def collect():
        return [one async for one in run()]
    kept, litellm.callbacks = litellm.callbacks, [limit.OutputLimit()]
    try:
        return asyncio.run(collect())
    finally:
        litellm.callbacks = kept


chat, much = {"messages": [{"role": "user", "content": "x"}]}, {"max_tokens": 9000}
extra = [{**chat, "extra_body": body} for body in (much, {"max_completion_tokens": 9000}, {"max_tokens": 7})]
odd = [{**chat, "max_tokens": value} for value in (-1, "50")]
other = limits_sent(*(("acompletion", body) for body in extra + odd))
got = limits_sent(("acompletion", chat), ("acompletion", {**chat, "max_tokens": 7}), ("acompletion", {**chat, "max_completion_tokens": 7}),
                  ("acompletion", {**chat, **much}), ("aanthropic_messages", {**chat, **much}),
                  ("aresponses", {"input": "x", "max_output_tokens": 9000}), ("atext_completion", {"prompt": "x", **much}))
check(got == [100, 7, 7, 100, 100, 100, 100] and other == [100, 100, 7, 100, 100],
      "a client's output limit counts below the role's and never above it, on every request format (#282)", (got, other))

sys.exit(suite.report())
