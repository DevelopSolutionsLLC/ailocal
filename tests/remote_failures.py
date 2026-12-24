#!/usr/bin/env python3
"""Fail closed on gateway, certificate and discovery errors offline."""
from __future__ import annotations

from contextlib import contextmanager
import http.server
import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import urllib.error
from unittest.mock import patch

from harness import Suite
from ailocal import remote

KEY = "sk-fixture"
PRIMARY = "ailocal-primary"
INFO = {"max_input_tokens": 100, "max_output_tokens": 20, "supports_function_calling": True}


def rejected(action, reason):
    try:
        action()
    except ValueError as exc:
        return str(exc) == reason
    return False


def certificate(root, *, expired=False):
    """Issue a localhost certificate; use fixed past dates for expiry."""
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=root, capture_output=True, timeout=15, check=True)

    root.mkdir()
    (root / "index").touch()
    (root / "serial").write_text("01\n")
    (root / "ca.cnf").write_text(
        "[ca]\ndefault_ca=fixture\n[fixture]\ndatabase=index\nserial=serial\n"
        "new_certs_dir=.\nprivate_key=key.pem\ndefault_md=sha256\npolicy=subject\n"
        "x509_extensions=extensions\n[subject]\ncommonName=supplied\n"
        "[extensions]\nsubjectAltName=DNS:localhost\nbasicConstraints=critical,CA:TRUE\n"
        "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n")
    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
            "-keyout", "key.pem", "-out", "request.pem")
    dates = ["-startdate", "200101000000Z", "-enddate", "200102000000Z"] if expired else ["-days", "1"]
    openssl("ca", "-batch", "-selfsign", "-config", "ca.cnf", "-notext", "-in", "request.pem",
            "-out", "cert.pem", *dates)
    return root / "cert.pem"


@contextmanager
def gateway(cert):
    class Handler(http.server.BaseHTTPRequestHandler):
        requests = []
        redirect = None
        forbidden = False
        aliases = [PRIMARY]

        def do_GET(self):
            self.requests.append(self.path)
            if self.headers.get("Authorization") != "Bearer " + KEY:
                self.send_error(401)
            elif self.path == "/model/info" and self.forbidden:
                self.send_error(403)
            elif self.path == "/v1/models" and self.redirect:
                self.send_response(self.redirect)
                self.send_header("Location", "/unexpected")
                self.end_headers()
            else:
                rows = ([{"id": alias} for alias in self.aliases] if self.path == "/v1/models"
                        else [{"model_name": PRIMARY, "model_info": INFO}])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"data": rows}).encode())

        def log_message(self, *args):
            pass

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, cert.with_name("key.pem"))
    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"https://localhost:{server.server_port}", Handler
        finally:
            server.shutdown()
            thread.join()


def main():
    suite = Suite("REMOTE GATEWAY FAILURES")
    with tempfile.TemporaryDirectory() as box:
        root = Path(box)
        state = root / "state"
        path = state / "remote/connection.json"
        ca = certificate(root / "trusted")
        expired = certificate(root / "expired", expired=True)
        empty = root / "empty.pem"
        empty.write_text("# José: no certificate here\n", encoding="utf-8")
        verification = "gateway TLS certificate verification failed"

        def refused(origin, bundle, reason):
            return (rejected(lambda: remote.prepare_connection(state, origin, KEY, ca_bundle=bundle), reason)
                    and not state.exists())

        with gateway(expired) as (origin, server):
            out_of_date = refused(origin, expired, verification) and not server.requests
        with gateway(ca) as (origin, server):
            untrusted = (refused(origin, None, verification)
                         and refused(origin.replace("localhost", "127.0.0.1"), ca, verification)
                         and refused(origin, empty, "gateway CA bundle cannot be loaded")
                         and refused(origin, root / "expired/index", "gateway CA bundle cannot be loaded")
                         and refused(origin, ca.with_name("key.pem"), "CA bundle must not contain private keys")
                         and not server.requests)
        suite.check(out_of_date and untrusted,
                    "an expired, unknown or mismatched certificate fails before any HTTP or write")

        with gateway(ca) as (origin, server):
            def setup(key=KEY):
                remote.prepare_connection(state, origin, key, ca_bundle=ca)

            # A proxy from the environment would see where the key goes.
            with patch.dict("os.environ", {"HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}):
                setup()
            original = path.read_bytes()
            redirects = []
            for code in (301, 302, 303, 307, 308):
                server.redirect = code
                server.requests.clear()
                redirects.append(rejected(setup, "gateway redirect refused")
                                 and server.requests == ["/v1/models"])
            server.redirect = None
            suite.check(all(redirects) and path.read_bytes() == original,
                        "no redirect target is contacted and the saved connection is unchanged")

            server.requests.clear()
            server.forbidden = True
            unauthorized = rejected(lambda: setup("sk-wrong"), "gateway rejected authentication")
            forbidden = rejected(setup, "gateway rejected authentication")
            server.forbidden = False
            suite.check(unauthorized and forbidden and path.read_bytes() == original
                        and server.requests == ["/v1/models", "/v1/models", "/model/info"],
                        "401 on aliases and 403 on geometry preserve the old key")

            server.aliases = ["ailocal-fast"]
            missing = rejected(setup, "gateway is missing primary model metadata")
            server.aliases = [PRIMARY, "ailocal-fast"]
            incomplete = rejected(setup, "gateway is missing model metadata")
            with patch("urllib.request.OpenerDirector.open") as request:
                request.side_effect = [TimeoutError(), urllib.error.URLError(TimeoutError())]
                timed_out = all(rejected(setup, "gateway connection timed out") for _ in range(2))
            suite.check(missing and incomplete and timed_out and path.read_bytes() == original,
                        "missing aliases, incomplete geometry and simulated timeouts preserve state")

            copy = path.with_name("ca.pem")
            trusted = ca.read_bytes()
            ca.write_bytes(expired.read_bytes())
            server.aliases = [PRIMARY]
            setup_again = remote.prepare_connection(state, origin, KEY)
            independent = copy.read_bytes() == trusted and PRIMARY in setup_again
            ca.write_bytes(trusted + certificate(root / "additional").read_bytes())
            setup()
            renewed = copy.read_bytes() == ca.read_bytes() and copy.stat().st_mode & 0o777 == 0o600
            copy.unlink()
            missing_copy = rejected(lambda: remote.prepare_connection(state, origin, KEY),
                                    f"{copy} is missing; repeat client-only setup with --ca-file")
            suite.check(independent and renewed and missing_copy,
                        "setup keeps its own CA copy, replaces it on request and never falls back to public trust",
                        f"{independent=} {renewed=} {missing_copy=}")
    return suite.report()


if __name__ == "__main__":
    raise SystemExit(main())
