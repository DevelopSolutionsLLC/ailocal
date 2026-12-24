"""The single public command surface.

Dispatch and help render from one table, so the two cannot drift.
"""
from __future__ import annotations

import io
import contextlib
import fcntl
import json
import os
import sys
from collections.abc import Iterator

from . import __version__


@contextlib.contextmanager
def _lifecycle_lock() -> Iterator[None]:
    """Hold the lock so two lifecycle commands cannot race over services."""
    from . import policy
    root = policy.state_root()
    root.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(root / "lifecycle.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another ailocal lifecycle command is running. "
                             "Let it finish, then retry.") from None
        yield
    finally:
        os.close(descriptor)


#: command -> (implementing module, fixed args prepended to argv)
COMMANDS: dict[str, tuple[str, tuple]] = {
    "install":        ("ailocal.install", ("install",)),
    "status":         ("ailocal.runtime", ("status",)),
    "check":          ("ailocal.checks.run", ("check",)),
    "update":         ("ailocal.update", ()),
    "audit":          ("ailocal.audit", ()),

    "start":          ("ailocal.runtime", ("start",)),
    "stop":           ("ailocal.runtime", ("stop",)),
    "teardown":       ("ailocal.runtime", ("teardown",)),
    "bind":           ("ailocal.runtime", ("bind",)),
    "docker":         ("ailocal.docker_desktop", ()),
    "clients":        ("ailocal.clients", ()),
    "launch":         ("ailocal.remote_commands", ()),
    "mcp":            ("ailocal.mcp", ()),
    "key":            ("ailocal.keys", ()),
    "models":         ("ailocal.models", ()),
}

#: Answered here so no command mistakes --help for a request; `install` and
#: `check` own theirs (only checks/run.py may name the metered search flag).
USAGE: dict[str, str] = {
    "status":   "usage: ailocal status [--dashboard|--table|--models]",
    "update":   "usage: ailocal update [--upstream-only] [--json]",
    "audit":    "usage: ailocal audit [--json]",
    "start":    "usage: ailocal start [--no-wait]",
    "stop":     "usage: ailocal stop [--volumes]",
    "teardown": "usage: ailocal teardown [--images]",
    "bind":     "usage: ailocal bind [lan|local|<private ipv4 of this machine>|status]",
    "docker":   "usage: ailocal docker [check|apply [--yes]|restore]",
    "clients":  "usage: ailocal clients [vscode|codex|claude|opencode|all ...] [--dry-run|--remove]",
    "launch":   "usage: ailocal launch codex|claude|opencode [client arguments]",
    "mcp":      "usage: ailocal mcp research [--enable-answer]",
    "key":      "usage: ailocal key set   (reads the key on stdin; never printed)",
    "models":   "usage: ailocal models require TAG [--digest SHA256]",
}

#: Help layout: every dispatchable command appears exactly once (gate-asserted).
GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("bootstrap the stack",        ("install",)),
    ("inspect",                    ("status", "check", "update", "audit")),
    ("lifecycle",                  ("start", "stop", "bind")),
    ("Docker Desktop settings",    ("docker",)),
    ("point a client at it",       ("clients", "launch")),
    ("share it: one key, app models", ("key", "models")),
    ("bundled research tools",     ("mcp",)),
    ("remove it",                  ("teardown",)),
    ("the active profile",         ("profile",)),
)


def _usage() -> str:
    rows = []
    for heading, names in GROUPS:
        rows.append((" | ".join(names), heading))
    width = max(len(left) for left, _ in rows) + 2
    return "\n".join([f"ailocal {__version__} — local model runtime", ""]
                     + [f"  {left:<{width}}{heading}" for left, heading in rows]
                     + ["", "  --version".ljust(width + 2) + "the installed version"])


#: Scalars print bare for `$(...)`; failures print the CODE to stderr, exit ≠ 0.
#: `role --field` is a stable query interface for client tooling.
def _profile(argv: list[str]) -> int:
    from . import policy as P
    query = argv[0] if argv else ""
    rest = argv[1:]

    def opt(name: str) -> str | None:
        return rest[rest.index(name) + 1] if name in rest else None

    try:
        if query == "guide":
            from . import guidance
            return guidance.main(rest)
        if query == "use":
            from . import install
            if not rest:
                print("usage: ailocal profile use <tier>", file=sys.stderr)
                return 2
            install.select_tier(rest[0], assume_yes=False)
            from . import generation
            return generation.main([])
        if query == "state-root":
            print(P.state_root())
        elif query == "config-root":
            print(P.config_root())
        elif query == "data-root":
            print(P.data_root())
        elif query == "active-profile-path":
            print(P.active_profile_path())
        elif query == "active-tier":
            print(P.active_tier())
        elif query == "role":
            tier = opt("--tier")
            cfg = P.resolve_role(tier, rest[0]) if tier else P.effective_role(rest[0])
            field = opt("--field")
            if field is None:
                print(json.dumps(cfg, indent=1, sort_keys=True))
            elif field not in cfg:
                print(f"{P.ROLE_CONFIG_INVALID}: no field {field!r}", file=sys.stderr)
                return 2
            else:
                # Never print "None" into a shell variable.
                print("" if cfg[field] is None else cfg[field])
        elif query == "profile-summary":
            tier = opt("--tier")
            print(json.dumps(P.profile_summary(tier) if tier
                             else P.effective_summary(), indent=1, sort_keys=True))
        elif query == "validate":
            P.effective_summary()
            print(f"ok: {P.active_tier()} active; profile policy is valid")
        else:
            print("usage: ailocal profile <use TIER|active-tier|state-root|"
                  "config-root|data-root|active-profile-path|"
                  "role NAME [--field F] [--tier T]|"
                  "profile-summary [--tier T]|guide [MODEL] [--tier T] [--json]|validate>", file=sys.stderr)
            return 2
    except P.ProfileError as e:
        print(f"{e.code}: {e.detail}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv.pop(0) if argv else "help"
    # Children write straight to the fd; line-buffer so a saved log keeps order.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)

    if cmd in ("help", "-h", "--help"):
        print(_usage())
        return 0

    # Bare, so `$(ailocal --version)` is the version and nothing else.
    if cmd in ("--version", "-V", "version"):
        print(__version__)
        return 0

    if cmd == "clients" and any(arg.startswith("-") and arg not in {"--dry-run", "--remove", "-h", "--help"}
                                for arg in argv):
        print("ailocal: invalid clients arguments", file=sys.stderr)
        return 1

    docker_arguments = ([], ["check"], ["apply"], ["apply", "--yes"], ["restore"], ["-h"], ["--help"])
    if cmd == "docker" and argv not in docker_arguments:
        print("ailocal: invalid docker arguments", file=sys.stderr)
        return 1
    if cmd == "bind" and (len(argv) > 1 or any(arg.startswith("-") and arg not in ("-h", "--help") for arg in argv)):
        print("ailocal: invalid bind arguments", file=sys.stderr)
        return 1

    lifecycle_options = {"start": {"--no-wait"}, "stop": {"--volumes"}, "teardown": {"--images"}}
    if cmd in lifecycle_options and any(arg not in lifecycle_options[cmd] | {"-h", "--help"} for arg in argv):
        print(f"ailocal: invalid {cmd} arguments", file=sys.stderr)
        return 1

    launching = cmd in ("launch", "launch-remote")   # arguments belong to the client
    dry_flags = [] if launching else [arg for arg in argv if arg == "--dry-run" or arg.startswith("--dry-run=")]
    if dry_flags and (cmd not in ("install", "clients") or any(arg != "--dry-run" for arg in dry_flags)):
        print("ailocal: unsupported or malformed --dry-run", file=sys.stderr)
        return 1

    if cmd == "install" and "--dry-run" in argv and "--client-only" not in argv:
        print("ailocal: --dry-run is available only with --client-only", file=sys.stderr)
        return 1

    # Remote setup never enters the local install or service lifecycle.
    remote_options = ("--client-only", "--endpoint", "--ca-file")
    if cmd == "install" and any(arg == option or arg.startswith(option + "=")
                                for arg in argv for option in remote_options):
        from . import remote_install
        lock = contextlib.nullcontext() if {"--dry-run", "-h", "--help"}.intersection(argv) else _lifecycle_lock()
        with lock:
            return remote_install.main(argv)

    from . import policy
    marker = policy.state_root() / "remote"
    remote_mode = marker.exists() or marker.is_symlink()
    if cmd == "clients" and not remote_mode and "--remove" in argv and any(not arg.startswith("-") for arg in argv):
        print("ailocal: local clients --remove removes all clients; do not specify targets", file=sys.stderr)
        return 1
    if launching or remote_mode:
        if not remote_mode:
            if argv[:1] in (["-h"], ["--help"]):
                print("usage: ailocal launch opencode [run 'prompt']")
                return 0
            if cmd == "launch" and argv[:1] == ["opencode"]:
                from . import opencode
                try:
                    return opencode.launch_local(argv[1:])
                except (ValueError, policy.ProfileError) as error:
                    print(f"ailocal: {error}", file=sys.stderr)
                    return 1
                except (OSError, UnicodeError):
                    print("ailocal: OpenCode or local configuration is unavailable", file=sys.stderr)
                    return 1
            print("ailocal: no client-only connection is configured", file=sys.stderr)
            return 1
        if {"-h", "--help"}.intersection(argv[:1] if launching else argv):
            usage = {"check": "usage: ailocal check",
                     "status": "usage: ailocal status",
                     "clients": "usage: ailocal clients [codex|claude|opencode|all ...] [--dry-run|--remove]",
                     "teardown": "usage: ailocal teardown",
                     "launch": "usage: ailocal launch codex|claude|opencode [client arguments]"}
            if cmd in usage:
                print(usage[cmd])
                return 0
        from . import remote_commands
        try:
            if launching:
                return remote_commands.launch(argv)
            if cmd in ("check", "status") and not argv:
                return remote_commands.check()
            if cmd == "clients":
                with (_lifecycle_lock() if "--dry-run" not in argv else contextlib.nullcontext()):
                    if not marker.exists() or marker.is_symlink():
                        raise ValueError("client-only state is unavailable")
                    return remote_commands.clients(argv)
            if cmd == "teardown":
                with _lifecycle_lock():
                    if not marker.exists() or marker.is_symlink():
                        raise ValueError("client-only state is unavailable")
                    return remote_commands.teardown(argv)
            print(f"ailocal: {cmd} is unavailable in client-only mode", file=sys.stderr)
            return 1
        except ValueError as error:
            print(f"ailocal: {error}", file=sys.stderr)
            return 1
        except (OSError, UnicodeError) as error:
            print(f"ailocal: cannot use the client-only connection: {error}", file=sys.stderr)
            return 1

    # Containers and launchd agents are machine-wide: without this, a repeated
    # client-only teardown would remove the full install's services.
    if cmd == "teardown" and not policy.has_local_install(policy.state_root()):
        print(f"ailocal: {policy.state_root()} holds no full install; nothing was removed. "
              "If you deleted that directory, run `ailocal start` first", file=sys.stderr)
        return 1

    if cmd == "profile":
        if argv[:1] == ["use"]:
            with _lifecycle_lock():
                if marker.exists() or marker.is_symlink():
                    print("ailocal: profile use is unavailable in client-only mode", file=sys.stderr)
                    return 1
                return _profile(argv)
        return _profile(argv)

    if cmd not in COMMANDS:
        print(f"ailocal: unknown command '{cmd}' — run 'ailocal help'",
              file=sys.stderr)
        return 1

    if cmd in USAGE and {"-h", "--help"} & set(argv):
        print(USAGE[cmd])
        return 0

    if cmd == "install" and not {"-h", "--help"}.intersection(argv):
        from . import install
        install.validate_install_args(argv)

    # In-process: one dispatch mechanism, no second interpreter to choose.
    import importlib

    from . import policy as P
    module, fixed = COMMANDS[cmd]
    with (_lifecycle_lock() if cmd in ("install", "start", "stop", "teardown", "key", "clients", "bind",
                                        "docker", "models")
          and not {"-h", "--help", "--dry-run"}.intersection(argv)
          else contextlib.nullcontext()):
        try:
            if marker.exists() or marker.is_symlink():
                print(f"ailocal: {cmd} is unavailable in client-only mode", file=sys.stderr)
                return 1
            return importlib.import_module(module).main([str(a) for a in [*fixed, *argv]])
        except P.ProfileError as e:
            # Fail-closed profile → code and fix, never a traceback (#101).
            print(f"  ✗ {e.code}: {e.detail}", file=sys.stderr)
            return 2


if __name__ == "__main__":
    sys.exit(main())
