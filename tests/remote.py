#!/usr/bin/env python3
"""Validate remote gateway origins before credentials are used (offline)."""
from __future__ import annotations

import http.server
import io
import os
import ssl
import subprocess
import threading
import tomllib
import urllib.error
from unittest.mock import patch
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import Suite  # noqa: E402
from ailocal.remote import advertised_geometry, claude_config, codex_config, discover_geometry, discover_models, prepare_connection, read_record, gateway_origin, read_connection, validate_key, write_connection  # noqa: E402

suite = Suite("REMOTE GATEWAY ORIGINS")


def tls_fixture() -> bool:
    """Exercise local HTTPS trust and host verification with a fixture key."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Authorization") != "Bearer sk-fixture":
                self.send_response(401)
                self.end_headers()
                return
            if self.path not in ("/v1/models", "/model/info"):
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            if self.path == "/model/info":
                self.wfile.write(b'{"data":[{"model_name":"ailocal-primary","model_info":'
                                 b'{"max_input_tokens":100,"max_output_tokens":20,'
                                 b'"supports_function_calling":true}}]}')
            else:
                self.wfile.write(b'{"data":[{"id":"ailocal-primary"}]}')

        def log_message(self, format, *args):  # noqa: A002, ANN001, ANN002, ANN202
            pass

    with tempfile.TemporaryDirectory(prefix="ailocal-remote-tls-") as box:
        cert, key = Path(box) / "cert.pem", Path(box) / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
                        "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            port = server.server_port
            good = discover_models(f"https://localhost:{port}", "sk-fixture", ca_bundle=cert)
            metadata = discover_geometry(f"https://localhost:{port}", "sk-fixture", good, ca_bundle=cert)
            rejected = 0
            for origin, ca in ((f"https://localhost:{port}", None), (f"https://127.0.0.1:{port}", cert)):
                try:
                    discover_models(origin, "sk-fixture", ca_bundle=ca)
                except ValueError as error:
                    rejected += str(error) == "gateway TLS certificate verification failed"
            state = Path(box) / "state"
            prepared = prepare_connection(state, f"https://localhost:{port}", "sk-fixture", ca_bundle=cert)
            record = read_record(state / "remote" / "connection.json")
            saved = record["ca_bundle"] == str(cert.resolve()) and prepared == record["models"]
            try:
                prepare_connection(state, f"https://localhost:{port}", "sk-wrong", ca_bundle=cert)
            except ValueError:
                preserved = read_record(state / "remote" / "connection.json") == record
            else:
                preserved = False
            try:
                discover_models(f"https://localhost:{port}", "sk-wrong", ca_bundle=cert)
            except ValueError as error:
                denied = str(error) == "gateway rejected authentication"
            else:
                denied = False
            return (good == ["ailocal-primary"] and metadata["ailocal-primary"]["total_context"] == 120
                    and rejected == 2 and denied and saved and preserved)
        finally:
            server.shutdown()
            worker.join()
            server.server_close()


def main() -> None:
    valid = {
        "https://AI.example.net:4443/v1/": "https://ai.example.net:4443",
        "https://ai.example.net:443/": "https://ai.example.net",
        "https://[2001:db8::1]:4443/v1": "https://[2001:db8::1]:4443",
        "https://192.0.2.10": "https://192.0.2.10",
    }
    invalid = ("http://ai.example.net", "https://user@ai.example.net", "https://ai.example.net?",
               "https://ai.example.net/#x", "https://ai.example.net/v1/v1", "https://ai.example.net:0",
               "https://ai.example.net:99999", "https://[::1]ignored", "https://ai.example.net:", "https://ai.example.net\\@evil.example", "https://bad host", "https://faß.de", "https://a\u200bb.com",
               "https://127.1", "https://0177.0.0.1", "https://0x7f000001", "https://2130706433")
    rejected = []
    for item in invalid:
        try:
            gateway_origin(item)
        except ValueError:
            rejected.append(item)
    suite.check(all(gateway_origin(k) == v for k, v in valid.items()) and len(rejected) == len(invalid),
                "HTTPS origins normalize without admitting userinfo, paths or ambiguous authorities")
    bad_keys = ("", "has space", "line\nbreak", "\x00", "x" * 4097)
    key_rejections = 0
    for key in bad_keys:
        try:
            validate_key(key)
        except ValueError:
            key_rejections += 1
    suite.check(validate_key("sk-fixture") == "sk-fixture" and key_rejections == len(bad_keys),
                "proxy keys are bounded and cannot inject transport headers")
    with tempfile.TemporaryDirectory(prefix="ailocal-remote-") as box:
        path = Path(box) / "private" / "connection.json"
        write_connection(path, "https://example.test/v1", "sk-fixture")
        stored = read_connection(path) == ("https://example.test", "sk-fixture")
        private = path.stat().st_mode & 0o777 == 0o600
        write_connection(path, "https://example.test", "sk-rotated")
        rotated = read_connection(path)[1] == "sk-rotated"
        try:
            write_connection(path, "https://other.test", "sk-fixture")
        except ValueError:
            rejected_change = True
        else:
            rejected_change = False
        preserved = read_connection(path) == ("https://example.test", "sk-rotated")
        path.chmod(0o644)
        try:
            read_connection(path)
        except ValueError:
            rejected_mode = True
        else:
            rejected_mode = False
        suite.check(stored and private and rotated and rejected_change and rejected_mode and preserved,
                    "credential stays private, rotates only for the same origin and rejects unsafe permissions")
    with tempfile.TemporaryDirectory(prefix="ailocal-remote-") as box:
        directory = Path(box) / "private"
        directory.mkdir(mode=0o700)
        fifo = directory / "fifo"
        os.mkfifo(fifo)
        link = directory / "link"
        link.symlink_to(fifo)
        duplicate = directory / "duplicate"
        duplicate.write_text('{"version":1,"origin":"https://example.test","origin":"https://other.test","key":"sk-fixture"}')
        duplicate.chmod(0o600)
        rejected = []
        for candidate in (fifo, link, duplicate):
            try:
                read_connection(candidate)
            except (ValueError, OSError):
                rejected.append(candidate.name)
        directory.chmod(0o755)
        try:
            read_connection(duplicate)
        except ValueError:
            rejected.append("directory")
        suite.check(len(rejected) == 4, "rejects FIFOs, symlinks, duplicate fields and insecure directories")
    class FixtureOpener:
        def open(self, request, timeout):
            assert request.full_url == "https://gateway.test/v1/models" and timeout == 10
            return io.BytesIO(b'{"data":[{"id":"ailocal-primary"}]}')

    with patch("urllib.request.build_opener", return_value=FixtureOpener()):
        aliases = discover_models("https://gateway.test/v1", "sk-fixture")
    with patch("urllib.request.build_opener") as opener:
        opener.return_value.open.side_effect = urllib.error.HTTPError("https://gateway.test", 302, "", {}, None)
        try:
            discover_models("https://gateway.test", "sk-fixture")
        except ValueError as error:
            refused = str(error) == "gateway redirect refused"
        else:
            refused = False
    metadata = {"data": [{"model_name": "ailocal-primary", "model_info": {
        "max_input_tokens": 100, "max_output_tokens": 20, "supports_function_calling": True}}]}
    geometry = advertised_geometry(aliases, metadata)
    try:
        advertised_geometry(aliases, {"data": metadata["data"] * 2})
    except ValueError:
        duplicate_rejected = True
    else:
        duplicate_rejected = False
    codex = tomllib.loads(codex_config("https://gateway.test/v1", geometry))
    claude = claude_config(geometry)
    multiple = {**geometry, "ailocal-fast": {"max_input_tokens": 80, "max_output": 10}}
    safe_windows = (tomllib.loads(codex_config("https://gateway.test", multiple))["model_context_window"] == 80
                    and claude_config(multiple)["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "10")
    rendered = (codex["openai_base_url"] == codex["model_providers"]["ailocal"]["base_url"]
                == "https://gateway.test/v1" and claude["modelPicker"]["options"][0]["model"] == "ailocal-primary")
    suite.check(aliases == ["ailocal-primary"] and refused and tls_fixture() and rendered and safe_windows
                and geometry["ailocal-primary"]["total_context"] == 120 and duplicate_rejected,
                "model discovery refuses redirects and verifies trust and hostname (local TLS fixture)")
    sys.exit(suite.report())


if __name__ == "__main__":
    main()
