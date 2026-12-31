"""Pull the models an app needs by tag, so the app depends on ailocal alone."""
from __future__ import annotations

import re
import subprocess
import sys

from . import model_sources, policy
from .report import bad, ok, step

USAGE = "usage: ailocal models require TAG [--digest SHA256]"
TAG = re.compile(r"[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9._-]+)?")
DIGEST = re.compile(r"[0-9a-f]{64}")


def require(tag: str, digest: str | None) -> int:
    """Make `tag` present in the local Ollama; with `digest`, that exact build.

    Idempotent: a present model with the expected digest is not pulled again.
    A pull that leaves another digest fails rather than serve a different build.
    """
    if not policy.uses_ollama():
        bad(f"OLLAMA_OFF: {tag} needs Ollama, which AILOCAL_OLLAMA=off turns off on this Mac")
        return 1
    held = model_sources._digest(tag)
    if held and (digest is None or held == digest):
        ok(f"{tag} present ({held[:12]})")
        return 0
    step(f"Pulling {tag}" + (f" (expected {digest[:12]})" if digest else ""))
    if subprocess.run([policy.ollama_binary(), "pull", tag], timeout=7200).returncode:
        bad(f"MODEL_PULL_FAILED: ollama pull {tag} failed; nothing else was changed")
        return 1
    held = model_sources._digest(tag)
    if held is None:
        bad(f"MODEL_NOT_LISTED: {tag} is not in Ollama's list after the pull")
        return 1
    if digest is not None and held != digest:
        bad(f"MODEL_DIGEST_MISMATCH: {tag} is {held[:12]}, expected {digest[:12]}; "
            "the registry tag moved, so review the new build before requiring it")
        return 1
    if not model_sources.verify_load(tag):
        return 1
    ok(f"{tag} pulled and loads ({held[:12]})")
    return 0


def main(argv: list[str]) -> int:
    args = list(argv)
    digest = None
    if "--digest" in args:
        at = args.index("--digest")
        digest = args[at + 1].removeprefix("sha256:") if at + 1 < len(args) else ""
        del args[at:at + 2]
        if not DIGEST.fullmatch(digest):
            print("ailocal models: --digest takes 64 lower-case hex characters", file=sys.stderr)
            return 2
    if len(args) != 2 or args[0] != "require" or not TAG.fullmatch(args[1]):
        print(USAGE, file=sys.stderr)
        return 2
    return require(args[1], digest)
