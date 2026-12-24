"""Set up only a private gateway connection, without local runtime setup."""
from __future__ import annotations

import argparse
import getpass
from pathlib import Path
import sys
from typing import NoReturn
import warnings

from . import policy, remote


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse echoes unexpected values, including accidental CLI secrets.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid client-only arguments. Supply the key on stdin.\n")


def _arguments(argv: list[str]) -> argparse.Namespace:
    parser = _Parser(prog="ailocal install", allow_abbrev=False,
                     description="Verify and save an HTTPS gateway. Read the key on stdin or at a hidden prompt.")
    parser.add_argument("--client-only", required=True, action="count")
    parser.add_argument("--endpoint", required=True, action="append", metavar="HTTPS_ORIGIN")
    parser.add_argument("--ca-file", action="append", type=Path, metavar="PEM")
    parser.add_argument("--dry-run", action="count", default=0)
    args = parser.parse_args(argv)
    if args.client_only != 1 or len(args.endpoint) != 1 or len(args.ca_file or []) > 1 or args.dry_run > 1:
        parser.error("repeated option")
    return args


def _read_key() -> str:
    """Fail closed if the terminal cannot hide input."""
    if sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("Gateway key: ")
    return sys.stdin.readline(4099).rstrip("\r\n")


def _preflight(state: Path, origin: str, ca: Path | None) -> tuple[Path | None, str | None]:
    """Reject mode changes before prompting, including in a dry run."""
    for marker in ("env", "active-profile", "install-manifest.json", "litellm"):
        candidate = state / marker
        if candidate.exists() or candidate.is_symlink():
            raise ValueError("local installation state exists; use separate client-only roots")
    expected_digest = None
    directory = state / "remote"
    if directory.is_symlink():
        raise ValueError("remote state must not be a symlink")
    connection = directory / "connection.json"
    if connection.exists() or connection.is_symlink():
        record = remote.read_record(connection)
        if record["origin"] != origin:
            raise ValueError("saved credential is bound to another gateway")
        if ca is None and record.get("ca_bundle"):
            ca = Path(record["ca_bundle"])
            expected_digest = record.get("ca_sha256")
    if ca is not None and not ca.is_file():
        raise ValueError("CA bundle must be a regular file")
    return ca, expected_digest


def main(argv: list[str]) -> int:
    """Handle install --client-only with the CLI lifecycle lock on writes."""
    args = _arguments(argv)
    try:
        origin = remote.gateway_origin(args.endpoint[0])
        state = policy.state_root()
        ca, expected_digest = _preflight(state, origin, args.ca_file[0] if args.ca_file else None)
        if args.dry_run:
            print(f"Would verify {origin} and save a private client-only connection. No requests or writes.")
            return 0
        key = _read_key()
        models = remote.prepare_connection(state, origin, key, ca_bundle=ca, expected_ca_sha256=expected_digest)
    except (EOFError, getpass.GetPassWarning):
        print("Could not read a hidden gateway key. Supply it on stdin.", file=sys.stderr)
        return 1
    except (OSError, UnicodeError):
        print("Cannot read input or access the gateway connection or CA file.", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Client-only installation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Verified {len(models)} chat model(s) at {origin}. Saved the private client-only connection.")
    return 0
