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


def main(argv: list[str]) -> int:
    """Handle install --client-only with the CLI lifecycle lock on writes."""
    args = _arguments(argv)
    try:
        origin = remote.gateway_origin(args.endpoint[0])
        state = policy.state_root()
        ca = args.ca_file[0] if args.ca_file else None
        # Before the prompt, so nobody types a key that cannot be saved.
        remote.check_state(state, origin)
        if ca is not None and not ca.is_file():
            raise ValueError("CA bundle must be a regular file")
        if args.dry_run:
            print(f"Would verify {origin} and save a private client-only connection. No requests or writes.")
            return 0
        key = _read_key()
        models = remote.prepare_connection(state, origin, key, ca_bundle=ca)
    except (EOFError, getpass.GetPassWarning):
        print("Could not read a hidden gateway key. Supply it on stdin.", file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as exc:
        print(f"Cannot read input, the gateway connection or the CA file: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Client-only installation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Verified {len(models)} chat model(s) at {origin}. Saved the private client-only connection.")
    return 0
