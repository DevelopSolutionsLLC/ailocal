#!/usr/bin/env python3
"""Local credentials stay on the configured loopback endpoint."""
from __future__ import annotations

import http.server
import os
import threading
from unittest.mock import patch

from harness import Suite
from ailocal import runtime
from ailocal.checks import services

suite = Suite("LOCAL ENDPOINT BOUNDARY")


def main() -> int:
    with patch.dict(os.environ, {"AILOCAL_LITELLM_PORT": "4999",
                                "AILOCAL_PROXY": "http://127.0.0.1:4999"}, clear=True):
        custom = runtime.proxy_url() == "http://127.0.0.1:4999"
    rejects = []
    for values in ({"AILOCAL_PROXY": "http://example.test:4000"},
                   {"AILOCAL_PROXY": "http://127.0.0.1:4999"},
                   {"AILOCAL_LITELLM_PORT": "0"},
                   {"AILOCAL_BASE_URL": "http://example.test:4000"}):
        with patch.dict(os.environ, values, clear=True):
            try:
                runtime.proxy_url()
            except SystemExit:
                rejects.append(True)
            else:
                rejects.append(False)
    suite.check(custom and all(rejects), "custom local ports work and unsafe or inconsistent endpoints are refused")
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/redirected")
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        try:
            services.http_json(f"http://127.0.0.1:{server.server_port}/first", token="fixture-secret")
        except services.Unreachable:
            rejected = True
        else:
            rejected = False
        suite.check(rejected and seen == ["/first"], "authenticated checks refuse redirects without contacting target")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    return suite.report()


if __name__ == "__main__":
    raise SystemExit(main())
