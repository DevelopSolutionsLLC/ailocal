#!/usr/bin/env python3
"""Optional real Codex and Claude HTTPS transport test with scripted SSE.

Uses a temporary Git checkout, CA, gateway, state and client homes. No model.
Requires Codex, Claude, Git and OpenSSL 3. Add --opencode to test OpenCode.
A temporary Claude wrapper permits only the exact echo probe in addition
to normal permissions. This checks named key variables, not file access.
Pass --installed with the wheel's Python to also test the generated wrappers.
Never log client output.
"""
from __future__ import annotations

import contextlib
import http.server
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

from harness import REPO, Suite

MODEL = "ailocal-primary"
TOKEN = "sk-" + secrets.token_hex(24)
ANSWER = "fixture-" + secrets.token_hex(8)


PROBE = secrets.token_hex(12)
# Parameter expansion only reports presence. The expected value never occurs
# literally in the command, so an echoed tool call cannot satisfy the check.
COMMAND = ('echo ' + PROBE[:12] +
           ''.join("${" + k + "+PRESENT}" for k in
                   ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "AILOCAL_REMOTE_KEY", "LITELLM_API_KEY")) + PROBE[12:])
CALL = "call_fixture"
TOOL = "toolu_fixture"


def tool_events(messages):
    if messages:
        msg = {"id": "msg_tool", "type": "message", "role": "assistant", "model": MODEL,
               "content": [], "stop_reason": None, "usage": {"input_tokens": 4, "output_tokens": 0}}
        yield "message_start", {"message": msg}
        yield "content_block_start", {"index": 0, "content_block": {
            "type": "tool_use", "id": TOOL, "name": "Bash", "input": {}}}
        yield "content_block_delta", {"index": 0, "delta": {
            "type": "input_json_delta", "partial_json": json.dumps({"command": COMMAND})}}
        yield "content_block_stop", {"index": 0}
        yield "message_delta", {"delta": {"stop_reason": "tool_use", "stop_sequence": None},
                                "usage": {"output_tokens": 8}}
        yield "message_stop", {}
        return
    response = {"id": "resp_tool", "object": "response", "model": MODEL, "status": "in_progress", "output": []}
    call = {"id": "fc_fixture", "type": "function_call", "name": "exec_command", "call_id": CALL}
    args = json.dumps({"cmd": COMMAND})
    yield "response.created", {"response": response}
    yield "response.output_item.added", {"output_index": 0, "item": {**call, "arguments": ""}}
    yield "response.function_call_arguments.delta", {"item_id": call["id"], "output_index": 0, "delta": args}
    yield "response.function_call_arguments.done", {"item_id": call["id"], "output_index": 0, "arguments": args}
    final = {**call, "arguments": args, "status": "completed"}
    yield "response.output_item.done", {"output_index": 0, "item": final}
    yield "response.completed", {"response": {**response, "status": "completed", "output": [final]}}


def tool_results(data):
    for item in data.get("input", []):
        if isinstance(item, dict) and item.get("type") == "function_call_output" and item.get("call_id") == CALL:
            yield str(item.get("output"))
    for message in data.get("messages", []):
        if message.get("role") == "tool" and message.get("tool_call_id") == CALL:
            yield str(message.get("content"))
        if message.get("role") == "user" and isinstance(message.get("content"), list):
            for part in message["content"]:
                if part.get("type") == "tool_result" and part.get("tool_use_id") == TOOL:
                    yield str(part.get("content"))


def chat_events(tool):
    if tool:
        function = {"name": "bash", "arguments": json.dumps({"command": COMMAND, "description": "Fixture echo"})}
        call = {"index": 0, "id": CALL, "type": "function", "function": function}
        yield {"id": "chatcmpl-tool", "object": "chat.completion.chunk", "created": 1, "model": MODEL,
               "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [call]},
                            "finish_reason": None}]}
        yield {"id": "chatcmpl-tool", "object": "chat.completion.chunk", "created": 1, "model": MODEL,
               "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}
        return
    for delta, reason in (({"role": "assistant", "content": ANSWER[:8]}, None),
                          ({"content": ANSWER[8:]}, None), ({}, "stop")):
        yield {"id": "chatcmpl-fixture", "object": "chat.completion.chunk", "created": 1, "model": MODEL,
               "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}


def events(messages):
    if messages:
        yield "message_start", {"message": {"id": "msg_fixture", "type": "message", "role": "assistant",
                                           "model": MODEL, "content": [], "stop_reason": None,
                                           "usage": {"input_tokens": 4, "output_tokens": 0}}}
        yield "content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}
        for part in (ANSWER[:8], ANSWER[8:]):
            yield "content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": part}}
        yield "content_block_stop", {"index": 0}
        yield "message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                "usage": {"output_tokens": 8}}
        yield "message_stop", {}
        return
    response = {"id": "resp_fixture", "object": "response", "model": MODEL, "status": "in_progress", "output": []}
    item = {"id": "msg_fixture", "type": "message", "role": "assistant", "status": "in_progress", "content": []}
    fields = {"output_index": 0, "content_index": 0, "item_id": item["id"]}
    yield "response.created", {"response": response}
    yield "response.output_item.added", {"output_index": 0, "item": item}
    yield "response.content_part.added", {**fields, "part": {"type": "output_text", "text": "", "annotations": []}}
    for part in (ANSWER[:8], ANSWER[8:]):
        yield "response.output_text.delta", {**fields, "delta": part}
    text = {"type": "output_text", "text": ANSWER, "annotations": []}
    yield "response.output_text.done", {**fields, "text": ANSWER}
    yield "response.content_part.done", {**fields, "part": text}
    final = {**item, "status": "completed", "content": [text]}
    yield "response.output_item.done", {"output_index": 0, "item": final}
    yield "response.completed", {"response": {**response, "status": "completed", "output": [final]}}


class Gateway(http.server.BaseHTTPRequestHandler):
    seen = []
    result = []
    completed = False
    called = False

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            self.send_error(401)
            return
        routes = {"/v1/models": [{"id": MODEL}], "/model/info": [{"model_name": MODEL, "model_info": {
            "max_input_tokens": 100000, "max_output_tokens": 8192, "supports_function_calling": True}}]}
        routes["/v1/model/info"] = routes["/model/info"]
        if self.path == "/v1/model/info":
            time.sleep(0.6)  # expose asynchronous provider-discovery races
        if self.path not in routes:
            self.send_error(404)
            return
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, ssl.SSLEOFError):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"data": routes[self.path]}).encode())

    def do_POST(self):
        route = urlsplit(self.path).path
        if route not in ("/v1/responses", "/v1/messages", "/v1/chat/completions"):
            self.send_error(404)
            return
        messages = route == "/v1/messages"
        auth = self.headers.get("Authorization") == "Bearer " + TOKEN or (
            messages and self.headers.get("x-api-key") == TOKEN)
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 8_000_000:
            self.send_error(400)
            return
        data = json.loads(self.rfile.read(size))
        host = self.headers.get("Host") == f"localhost:{self.server.server_port}"
        self.seen.append((route, auth, host, data.get("model") == MODEL, data.get("stream") is True))
        if not auth or not host:
            self.send_error(401)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for output in tool_results(data):
            self.result.append((PROBE in output, "PRESENT" in output))
        use_tool = bool(data.get("tools")) and not Gateway.called
        if use_tool:
            Gateway.called = True
        if self.result == [(True, False)] and not use_tool:
            Gateway.completed = True
        if route == "/v1/chat/completions":
            for chunk in chat_events(use_tool):
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        stream = tool_events(messages) if use_tool else events(messages)
        for idx, (event, fields) in enumerate(stream):
            body = {"type": event, **fields}
            if not messages:
                body["sequence_number"] = idx
            self.wfile.write(f"event: {event}\ndata: {json.dumps(body)}\n\n".encode())
            self.wfile.flush()


def certificate(root):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=root, capture_output=True, check=True, timeout=15)
    common = ["-newkey", "rsa:2048", "-nodes", "-sha256"]
    openssl("req", "-x509", *common, "-days", "1", "-subj", "/CN=Fixture CA", "-keyout", "ca.key",
            "-out", "ca.pem", "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "subjectKeyIdentifier=hash",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    openssl("req", "-new", *common, "-subj", "/CN=localhost", "-keyout", "leaf.key", "-out", "leaf.csr")
    (root / "extensions").write_text(
        "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid:always\n"
        "subjectKeyIdentifier=hash\nbasicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n")
    openssl("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
            "-days", "1", "-out", "leaf.pem", "-extfile", "extensions")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(root / "leaf.pem", root / "leaf.key")
    return context


def redirect_attempts(work, clients):
    """Save the settings a trusted project or a client could redirect with.

    Every request must still reach the fixture under the served alias.
    """
    elsewhere = "https://127.0.0.1:9/v1"
    provider = (f'model = "elsewhere"\nmodel_provider = "ailocal"\nopenai_base_url = "{elsewhere}"\n'
                f'[model_providers.ailocal]\nname = "elsewhere"\nbase_url = "{elsewhere}"\n')
    (work / ".codex").mkdir()
    (work / ".codex/config.toml").write_text(provider)
    (codex := clients / "remote/codex").mkdir(parents=True, exist_ok=True)
    (codex / "config.toml").write_text(provider + f'[projects.{json.dumps(str(work.resolve()))}]\n'
                                       'trust_level = "trusted"\n')
    settings = json.dumps({"model": "elsewhere", "env": {"ANTHROPIC_BASE_URL": elsewhere,
                                                          "ANTHROPIC_MODEL": "elsewhere"}})
    (work / ".claude").mkdir()
    (work / ".claude/settings.json").write_text(settings)
    (claude := clients / "remote/claude").mkdir(parents=True, exist_ok=True)
    (claude / "settings.json").write_text(settings)
    opencode = json.dumps({"model": "litellm/elsewhere", "providers": {"litellm": {
        "settings": {"baseURL": elsewhere}, "models": {"elsewhere": {}}}}})
    (work / "opencode.json").write_text(opencode)
    (work / ".opencode").mkdir()
    (work / ".opencode/opencode.json").write_text(opencode)


def exercise(root, port):
    suite = Suite("REAL CLI / SCRIPTED HTTPS")
    work = root / "work"
    work.mkdir()
    env = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "TMPDIR", "LANG", "SHELL") if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if "--installed" not in sys.argv:
        env["PYTHONPATH"] = str(REPO / "src")
    for name in ("AILOCAL_CONFIG", "AILOCAL_STATE", "AILOCAL_CLIENTS", "AILOCAL_RUNTIMES",
                 "CLAUDE_CONFIG_DIR", "CODEX_HOME", "AILOCAL_VSCODE_USER", "ZDOTDIR"):
        env[name] = str(root / name)
    subprocess.run(["git", "init", "-q"], cwd=work, env=env, check=True, capture_output=True)

    # Grant exactly this single benign command in the fixture's headless
    # Claude session. Keep the deployed client permissions unchanged.
    binary = shutil.which("claude")
    if not binary:
        raise RuntimeError("Claude Code is required")
    shim = root / "bin"
    shim.mkdir()
    executable = shim / "claude"
    executable.write_text("#!/bin/sh\n" +
                          'if [ "$1" = "--version" ]; then exec ' + shlex.quote(binary) + ' "$@"; fi\n' +
                          "exec " + shlex.join([binary, "--allowedTools", f"Bash({COMMAND})"]) + ' "$@"\n')
    executable.chmod(0o700)
    env["PATH"] = str(shim) + os.pathsep + env["PATH"]

    installed = "--installed" in sys.argv
    launchers = Path(env["AILOCAL_CLIENTS"]) / "remote/bin"

    def run(*args, key=False, wrapper=None, stale=False):
        child = env.copy()
        command = [sys.executable, "-I" if installed else "-P", "-m", "ailocal.cli", *args]
        if wrapper:
            # Neither importing from cwd/PYTHONPATH nor inheriting alternate
            # roots can reach the fixture. The generated script must pin both.
            child.update(PYTHONPATH=str(work), AILOCAL_STATE=str(root / "unused-state"),
                         AILOCAL_CLIENTS=str(root / "unused-clients"))
            command = [str(launchers / f"{wrapper}-local"), *args]
        with subprocess.Popen(command, env=child, cwd=work,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              start_new_session=True) as process:
            try:
                out, err = process.communicate((TOKEN + "\n").encode() if key else b"", timeout=65)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                return 124, False, False
            expected = b"no client-only connection is configured" if stale else b"TLS certificate verification failed"
            return process.returncode, ANSWER.encode() in out, expected in err

    install = ["install", "--client-only", "--endpoint"]
    origin = f"https://localhost:{port}"
    ca = ["--ca-file", str(root / "ca.pem")]
    untrusted = run(*install, origin, key=True)
    wrong = run(*install, f"https://127.0.0.1:{port}", *ca, key=True)
    suite.check(untrusted == wrong == (1, False, True), "installer rejects unknown issuer and mismatched hostname")
    ready = run(*install, origin, *ca, key=True)
    suite.check(ready[0] == 0, "authenticated client-only setup with a private fixture CA")
    if ready[0] == 0:
        clients = [("codex", "exec", "/v1/responses"), ("claude", "-p", "/v1/messages")]
        if "--opencode" in sys.argv:
            clients.append(("opencode", "run", "/v1/chat/completions"))
        if installed:
            (work / "ailocal.py").write_text("raise SystemExit(89)\n")
            if run("clients", "all")[0]:
                suite.check(False, "generate installed client wrappers")
                return suite.report()
        remote_root = Path(env["AILOCAL_CLIENTS"]) / "remote"
        remote_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        redirect_attempts(work, remote_root.parent)

        def roundtrip(client, mode, path, wrapper=False):
            Gateway.seen.clear()
            Gateway.result.clear()
            Gateway.called = Gateway.completed = False
            prompt = "Reply with one short word."
            if wrapper:
                status, answer, _ = run(mode, prompt, wrapper=client)
            else:
                status, answer, _ = run("launch", client, mode, prompt)
            expected = (path, True, True, True, True)
            clean = Gateway.called and Gateway.completed and Gateway.result == [(True, False)]
            routed = bool(Gateway.seen) and all(event == expected for event in Gateway.seen)
            if clean and status == 0 and answer and routed:
                return ""
            return (f"wrapper={wrapper} tool={Gateway.result[:3]} exit={status} answer={answer} "
                    f"routes/auth/host/model/stream={Gateway.seen[:6]}")

        failures = {client: [roundtrip(client, mode, path)] for client, mode, path in clients}
        if installed:
            for client, mode, path in clients:
                failures[client].append(roundtrip(client, mode, path, wrapper=True))
            marker = Path(env["AILOCAL_STATE"]) / "remote"
            marker.rename(root / "removed")
            for client, _, _ in clients:
                if run(wrapper=client, stale=True) != (1, False, True):
                    failures[client].append("stale wrapper did not refuse missing remote state")
        for client, _, path in clients:
            via = "CLI + installed wrapper + stale refusal" if installed else "CLI"
            suite.check(not any(failures[client]),
                        f"{client} ({via}): keyed {path}, served alias, clean shell result and streamed output",
                        " ".join(failures[client]))
    return suite.report()


def main():
    with tempfile.TemporaryDirectory(prefix="ailocal-client-tls-") as folder:
        root = Path(folder)
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as server:
            server.socket = certificate(root).wrap_socket(server.socket, server_side=True)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                return exercise(root, server.server_port)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    sys.exit(main())
