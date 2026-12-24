"""Set the proxy key that every client, and every Mac an owner runs, shares."""
from __future__ import annotations

import getpass
import re
import secrets
import sys

from . import environment, primitives
from .report import bad, dim, ok, step

USAGE = "usage: ailocal key set   (reads the key on stdin; never printed)"

#: LiteLLM requires the sk- prefix on a master key; 32 characters after it
#: keep a hand-made key as strong as the 48 hex characters ailocal generates.
KEY_FORM = re.compile(r"sk-[A-Za-z0-9_-]{32,200}")
NAME = "LITELLM_MASTER_KEY"


def _read() -> str:
    if sys.stdin.isatty():
        return getpass.getpass("  proxy key (sk-…): ").strip()
    return sys.stdin.readline().strip()


def _status(key: str) -> int:
    """Return the proxy's answer to a keyed request; liveliness needs no key."""
    from . import runtime
    try:
        return primitives.fetch(f"{runtime.proxy_url()}/v1/models",
                                headers={"Authorization": f"Bearer {key}"}, timeout=5)[0]
    except primitives.Unreachable:
        return 0


def cmd_set() -> int:
    """Store the key read on stdin as the master key and restart the proxy.

    One key the owner rotates by hand then serves several machines.
    """
    if NAME in environment.parse(environment.user_file()):
        bad(f"KEY_IN_USER_FILE: {NAME} in {environment.user_file()} would split the key "
            "(the shell launchers and checks read only the generated file); remove that line")
        return 1
    key = _read()
    if not KEY_FORM.fullmatch(key):
        bad("KEY_INVALID: expected sk- followed by 32 to 200 letters, digits, - or _; "
            "nothing was changed")
        return 1
    from . import runtime
    running = "ailocal-litellm" in runtime._running()
    previous = environment.parse(environment.generated_file()).get(NAME)
    if previous == key:
        # A rotation that failed left the key stored but not in use.
        if running and _status(key) != 200:
            bad("KEY_NOT_ACTIVE: the proxy does not accept this stored key; run `ailocal start`")
            return 1
        # The previous key is gone, so a key never issued stands in for it.
        if running and _status(f"sk-{secrets.token_hex(24)}") != 401:
            bad("KEY_NOT_ENFORCED: the proxy does not refuse an unknown key; run `ailocal start`")
            return 1
        ok("this key is already set; nothing changed")
        return 0
    environment.set_generated(NAME, key)
    ok(f"proxy key stored in {environment.generated_file()} (0600)")
    if running:
        step("Restarting the proxy with the new key")
        runtime.compose("up", "-d", "litellm")
        if not runtime.wait_ready(30):
            bad("LiteLLM did not become ready after 90s; check: docker logs ailocal-litellm")
            return 1
        if not primitives.wait_until(lambda: _status(key) == 200, 10, 1):
            bad("KEY_NOT_ACTIVE: the proxy does not accept the new key; check: docker logs ailocal-litellm")
            return 1
        if previous and _status(previous) != 401:
            bad("KEY_STILL_VALID: the proxy does not refuse the previous key; run `ailocal start`")
            return 1
        ok("the proxy accepts the new key" + ("; the old one is refused" if previous else ""))
    else:
        dim("the proxy is not running; the key applies on the next ailocal start")
    dim("VS Code keeps a pasted copy: Manage Language Models → ailocal → paste the new key")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["set"] and len(argv) == 1:
        return cmd_set()
    print(USAGE, file=sys.stderr)
    return 2
