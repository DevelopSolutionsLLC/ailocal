#!/usr/bin/env python3
"""Test the model_room hook in the proxy image: one 35B model at a time.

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


class Splash(BaseHTTPRequestHandler):
    """Loads its model for a request; frees it on request unless it is busy."""

    def do_POST(self):
        me, seen = self.server, self.server.seen
        self.rfile.read(int(self.headers["Content-Length"]))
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
        time.sleep(0.05)
        me.busy -= 1
        self.reply(200, json.dumps({"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}).encode())

    def reply(self, code, body):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def ask_both(turns, hook=True, **answers):
    """Send requests at once; return most loaded, served and errors."""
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
        "model": "custom_openai/m", "api_base": base, "api_key": "key"}} for name, base in bases.items()], num_retries=0)

    async def run():
        names = ["cyber"] * turns if answers else ["main", "cyber"] * (turns // 2)
        return await asyncio.gather(*(calls.acompletion(
            model=f"ailocal-{name}", messages=[{"role": "user", "content": "x"}]) for name in names),
            return_exceptions=True)
    kept, litellm.callbacks, proxy_server.llm_router = litellm.callbacks, [room.ModelRoom()] if hook else [], calls
    try:
        out = asyncio.run(run())
    finally:
        litellm.callbacks = kept
    return seen["most"], seen["served"], [str(one) for one in out if isinstance(one, Exception)]


room.PAUSE_S, room.SENT_S, room.WAIT_S = 0.01, 0.2, 20
together, turns = ask_both(8, hook=False), ask_both(8)
check(together[0] == 2 and turns == (1, 8, []),
      "requests for both models at the same moment are all answered with one model in memory (#275)", (together, turns))
down, dead = ask_both(1, main="down"), ask_both(1, main=500)
room.WAIT_S = 0.1
busy, key = ask_both(1, main=409), ask_both(1, main=401)
check(down[1:] == dead[1:] == (1, []) and busy[1] == key[1] == 0
      and "ailocal-main is still answering" in busy[2][0] and "SPLASH_API_KEY" in key[2][0],
      "a server that is down or dead holds no room; one that stays busy or refuses the key fails the request with "
      "the reason", (down, dead, busy, key))

sys.exit(suite.report())
