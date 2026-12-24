"""Start Codex, Claude Code or OpenCode against the saved network gateway."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

from . import policy, remote

#: Oldest versions whose routing and key handling passed the client fixture.
MINIMUM = {"claude": (2, 1, 346), "codex": (0, 177, 4)}


def _require_version(name: str, env: dict[str, str]) -> None:
    try:
        result = subprocess.run([name, "--version"], env=env, capture_output=True,
                                text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        raise ValueError(f"{name} is not on PATH or does not run") from None
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", result.stdout) if result.returncode == 0 else None
    if found is None or tuple(map(int, found.groups())) < MINIMUM[name]:
        raise ValueError(f"{name} {'.'.join(map(str, MINIMUM[name]))} or newer is required; "
                         f"found {found.group() if found else 'no version'}")


def launch(name: str, argv: list[str]) -> int:
    """Run a client with the gateway fixed by arguments and environment.

    Codex and Claude replace this process, so signals and the exit status are
    their own. Nothing is requested from the gateway: `ailocal check` compares.
    """
    state = policy.state_root()
    record = remote.read_record(remote.connection_path(state))
    ca = remote.ca_file(state, record)
    origin, key, models = record["origin"], record["key"], record["models"]
    if name == "opencode":
        from . import opencode
        return opencode.launch(origin, key, models, argv, ca_bundle=ca)
    env = remote.client_environment()
    _require_version(name, env)
    root = remote.private_directory(policy.deployed_client_root() / "remote", create=True).absolute() / name
    root.mkdir(mode=0o700, exist_ok=True)
    if name == "codex":
        env.update(CODEX_HOME=str(root), AILOCAL_REMOTE_KEY=key)
        command = [name, *remote.codex_arguments(origin, models), *argv]
    else:
        env.update(remote.claude_environment(origin, key, models), CLAUDE_CONFIG_DIR=str(root))
        # Without it the first session asks for a hosted sign-in.
        if not (seen := root / ".claude.json").exists():
            seen.write_text('{"hasCompletedOnboarding": true}\n')
        command = [name, "--setting-sources", "user", "--strict-mcp-config",
                   "--settings", json.dumps(remote.claude_settings(models)), *argv]
    if ca is not None:
        env["CODEX_CA_CERTIFICATE" if name == "codex" else "NODE_EXTRA_CA_CERTS"] = str(ca)
    sys.stdout.flush()
    os.execvpe(name, command, env)
