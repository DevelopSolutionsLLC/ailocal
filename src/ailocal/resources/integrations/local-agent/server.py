#!/usr/bin/env python3
"""Stdio MCP boundary that delegates a task to a local ailocal agent.

Drives claude-local/codex-local headless; the launcher injects proxy URL, key
and the isolated root, so no hosted cfg is touched. Modes, weakest first:
text, research, edit, full, capped by clients.toml `delegate_max_mode`. Argv
and reported capabilities share one table per CLI. No recursion (one shared
inference service); no credential or raw CLI diagnostic crosses the boundary.
"""
from __future__ import annotations

import contextlib
import base64
import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # anyio loads lazily, inside the MCP runtime only
    from anyio.abc import ByteSendStream

log = logging.getLogger('local-agent')

AGENTS = ('claude', 'codex')
DEFAULT_MODEL = os.environ.get('LOCAL_AGENT_DEFAULT_MODEL', 'ailocal-primary')
#: Enabled in the policy view but not an agent: fill-in-the-middle completion.
NOT_DELEGABLE = ('ailocal-completion',)
MAX_OUTPUT_CHARS = 60000
#: stdout held per child; Codex events are read per line, never accumulated.
STDOUT_LIMIT = 8 * 1024 * 1024
#: Grace for descendants holding stdout after the CLI exits, then kill.
DRAIN_GRACE = 2
#: TERM, then KILL, each bounded, so cleanup cannot outlive the call by more.
KILL_GRACE = 5
#: Group grace after TERM once the leader has already exited.
GROUP_GRACE = 1
GUIDE_TIMEOUT = 10
IMAGE_LIMIT = 5 * 1024 * 1024
IMAGE_COUNT = 4
IMAGE_PIXELS = 16_000_000
IMAGE_SIDE = 8192
BINDING_VERSION = 1
#: Inherited vars that reroute or re-auth a child off the proxy (provider and
#: AUTH_TOKEN outrank API_KEY, code.claude.com/docs/en/authentication), the
#: parent's CLAUDE_* session state, and its SSH agent.
_HOSTED_PREFIXES = ('ANTHROPIC_', 'CLAUDE_', 'OPENAI_', 'CODEX_')
_HOSTED_NAMES = ('AWS_BEARER_TOKEN_BEDROCK', 'CLAUDECODE')
#: The operator's SSH, GitHub and cloud access; only `full` keeps it. Whole
#: families are withheld: a list of credential words missed some.
_OPERATOR = re.compile(r'SSH_AUTH_SOCK|.*GITHUB.*|(.*_)?GH(E|CR)?_.*|(AWS|AZURE|GOOGLE|GEMINI)_.*', re.IGNORECASE)
DEPTH_VAR = 'LOCAL_AGENT_DEPTH'
#: Seconds. One request may take 900 s in the client and in the proxy.
DEFAULT_TIMEOUT = 1800
_UUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-'
                   r'[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')


class DelegateError(Exception):
    """Fixed error codes and public session IDs; never raw CLI diagnostics."""


class CompletedWithoutReply(DelegateError):
    """Native completion permits an explicit resume, never a success claim."""

    def __init__(self, agent: str, session_id: str) -> None:
        if agent not in AGENTS or not isinstance(session_id, str) or not _UUID.fullmatch(session_id):
            raise DelegateError('DELEGATE_FAILED: invalid completed session')
        self.session_id = str(uuid.UUID(session_id))
        super().__init__(f'DELEGATE_EMPTY: local {agent.capitalize()} run returned no answer')


def configure_logging(state: Path) -> None:
    """Log lifecycle and fatal exits to a state file and stderr, not stdout."""
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        state.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(state / 'server.log'))
    except OSError:
        pass
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True,
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')


def _child_env(agent: str, mode: str = 'text') -> dict[str, str]:
    """Return a child env aimed at the loopback proxy and its isolated root.

    Hosted routing and session vars are dropped; only full keeps the operator's.
    """
    # LOCAL_AGENT_KEY: a name no CLI scrubs; the child gets only its own cred.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(_HOSTED_PREFIXES + ('LOCAL_AGENT_',)) and k not in _HOSTED_NAMES
           and (mode == 'full' or not _OPERATOR.fullmatch(k))}
    env[DEPTH_VAR] = '1'
    base, key = os.environ.get('LOCAL_AGENT_BASE_URL'), os.environ.get('LOCAL_AGENT_KEY')
    if not base or not key:
        raise DelegateError('LOCAL_AGENT_NOT_PROVISIONED: run ailocal clients')
    if agent == 'claude':
        home = os.environ.get('LOCAL_AGENT_CLAUDE_HOME')
        if home:
            env['CLAUDE_CONFIG_DIR'] = home
        # claude-local's slots, timeout and context switches, from the launcher.
        try:
            launch = json.loads(os.environ.get('LOCAL_AGENT_CLAUDE_ENV') or '{}')
        except ValueError:
            launch = {}
        env.update({k: str(v) for k, v in launch.items() if isinstance(k, str)})
        env['ANTHROPIC_BASE_URL'] = base
        env['ANTHROPIC_API_KEY'] = key
        # No gateway discovery: --model passes any id through a custom base URL.
    else:
        home = os.environ.get('LOCAL_AGENT_CODEX_HOME')
        if home:
            env['CODEX_HOME'] = home
        env['OPENAI_BASE_URL'] = base.rstrip('/') + '/v1'
        env['OPENAI_API_KEY'] = key
    return env


#: Weakest first; a call may not exceed the operator's ceiling for its agent.
MODES = ('text', 'research', 'edit', 'full')

#: Per-mode rows that build argv, settings and reported capabilities.
#: Edit: allow rules + Bash sandbox (2.1.308 forces default permission
#: mode under the scrub); `--setting-sources user` skips project .mcp.json and
#: hooks; auto memory off (its path was mistaken for cwd). See
#: code.claude.com/docs/en/permission-modes, /en/sandboxing.
CLAUDE_PLAN = {
    'text': {'tools': '', 'mcp': 'none', 'sources': 'user', 'permission_mode': None,
             'sandbox': None, 'reads': 'none', 'writes': 'none', 'workdir': 'empty'},
    'research': {'tools': 'Read,Grep,Glob', 'mcp': 'research', 'sources': 'user',
                 'permission_mode': None, 'sandbox': None, 'reads': 'working directory',
                 'writes': 'none', 'workdir': 'cwd or empty'},
    'edit': {'tools': None, 'mcp': 'worker', 'sources': 'user', 'permission_mode': None,
             'allow_edits': True, 'sandbox': 'confined', 'reads': 'working directory',
             'writes': 'working directory', 'workdir': 'cwd'},
    'full': {'tools': None, 'mcp': 'worker and project', 'sources': None,
             'permission_mode': 'bypassPermissions', 'sandbox': 'off', 'reads': 'unrestricted',
             'writes': 'unrestricted', 'workdir': 'cwd'},
}
#: Research may call only this tool; a headless run would deny it otherwise.
RESEARCH_TOOL = 'mcp__research__search'
#: Edit/full keep worker MCP servers minus delegate, so no re-delegation.
CLAUDE_DENIED_TOOLS = {'research': ['Agent', 'mcp__agent__delegate'],
                       'edit': ['mcp__agent__delegate'], 'full': ['mcp__agent__delegate']}


def claude_settings(mode: str, guide: dict) -> dict:
    """Return the --settings object for a Claude child's selected alias.

    Settings `env` beats the process env, so limits go here: CLI settings
    outrank user settings (code.claude.com/docs/en/env-vars#precedence).
    """
    plan = CLAUDE_PLAN[mode]
    settings: dict[str, Any] = {'autoMemoryEnabled': False}
    sandbox: dict[str, object] = {'enabled': True, 'failIfUnavailable': True,
                                  'allowUnsandboxedCommands': False}
    if plan['sandbox'] == 'confined':
        settings['sandbox'] = sandbox
    elif plan['sandbox'] == 'off':
        settings['sandbox'] = {'enabled': False}
    settings['env'] = {'CLAUDE_CODE_MAX_OUTPUT_TOKENS': str(guide['max_output']),
                       'CLAUDE_CODE_MAX_CONTEXT_TOKENS': str(guide['context_input'])}
    if mode == 'full':
        # Unsandboxed: a read rule is theatre and a scrub breaks granted tokens.
        return settings
    # Scrub hides the proxy key from Bash, hooks and MCP; Claude keeps it.
    settings['env']['CLAUDE_CODE_SUBPROCESS_ENV_SCRUB'] = '1'
    # Sandboxed Bash could read the key file: credentials.files denies it, and
    # Read (outside the sandbox) needs a `//` rule (/en/sandboxing).
    denied = _denied_paths()
    permissions: dict[str, object] = {'deny': [f'Read(/{p})' for p in denied]}
    settings['permissions'] = permissions
    if plan['reads'] == 'working directory':
        # Read/Grep/Glob refuse paths outside cwd, symlinks followed.
        permissions['blockReadsOutsideWorkingDirectories'] = True
    if plan['sandbox'] == 'confined':
        # The block above covers sandboxed commands too and reopens git's files.
        sandbox['filesystem'] = {'allowRead': _existing(TOOLCHAINS)}
        sandbox['credentials'] = {'files': [{'path': p, 'mode': 'deny'} for p in denied]}
    return settings


def _existing(names: Sequence[str]) -> list[str]:
    return [str(p) for n in names if (p := Path.home() / n).exists()]


def _git_directory(cwd: str) -> list[str]:
    """Return the .git directory of a linked worktree, which lies outside it."""
    link = Path(cwd) / '.git'
    try:
        admin = Path(link.read_text().removeprefix('gitdir:').strip()).resolve(strict=True)
        # A worker can rewrite its .git file; git's own record must agree.
        if Path((admin / 'gitdir').read_text().strip()).resolve() != link.resolve():
            return []
        return [str(admin.parents[1])] if admin.parent.name == 'worktrees' else []
    except (OSError, ValueError, IndexError):
        return []


def _denied_paths() -> list[str]:
    """Return the key-bearing files the launcher names; never restated here."""
    try:
        paths = json.loads(os.environ.get('LOCAL_AGENT_DENY_READ') or '[]')
    except ValueError:
        paths = []
    return [p for p in paths if isinstance(p, str) and os.path.isabs(p)] if isinstance(paths, list) else []


def research_mcp_config() -> str:
    """Return the launcher's research registration: search, no synthesis."""
    try:
        entry = json.loads(os.environ.get('LOCAL_AGENT_RESEARCH_MCP') or 'null')
    except ValueError:
        entry = None
    if not isinstance(entry, dict) or entry.get('args') != ['mcp', 'research']:
        raise DelegateError('RESEARCH_UNAVAILABLE: run ailocal clients to provision the research server')
    return json.dumps({'mcpServers': {'research': entry}})


def _claude_argv(prompt: str, model: str, mode: str, resume: str | None, session: str,
                 settings: dict, cwd: str | None = None, images: bool = False) -> list[str]:
    plan = CLAUDE_PLAN[mode]
    # No one answers prompts; w/o this a model retried one denied Read 228
    # times (#39). Needs Claude Code 2.1.259 (/en/headless).
    argv = ['claude', '-p', prompt, '--model', model, '--output-format', 'json',
            '--settings', json.dumps(settings), '--permission-prompts', 'none']
    if images:
        del argv[2]
        argv[argv.index('--output-format') + 1] = 'stream-json'
        argv += ['--input-format', 'stream-json', '--verbose']
    # Assign a fresh run's id; a resumed run keeps its own.
    argv += ['--resume', resume] if resume else ['--session-id', session]
    if plan['sources']:
        argv += ['--setting-sources', plan['sources']]
    if plan['tools'] is not None:
        # Headless runs read-only tools unprompted; `--tools ""` disables all.
        argv += ['--tools', plan['tools']]
    if plan['mcp'] == 'none':
        # --strict-mcp-config with no --mcp-config loads no MCP server.
        argv += ['--strict-mcp-config']
    elif plan['mcp'] == 'research':
        argv += ['--strict-mcp-config', '--mcp-config', research_mcp_config(),
                 '--allowedTools', RESEARCH_TOOL]
    if plan['permission_mode']:
        argv += ['--permission-mode', plan['permission_mode']]
    if plan.get('allow_edits') and cwd:
        # Allow rules must match path and target, so name a symlinked cwd both
        # ways (/en/permissions#symlinks); `//` anchors an absolute path.
        roots = dict.fromkeys((os.path.abspath(cwd), os.path.realpath(cwd)))
        # The scrub turns sandbox auto-allow off, so a headless run would deny
        # every command. The sandbox confines Bash; it cannot be left.
        argv += ['--allowedTools', 'Bash', *(f'Edit(/{root}/**)' for root in roots)]
    if mode in CLAUDE_DENIED_TOOLS:
        argv += ['--disallowedTools', ','.join(CLAUDE_DENIED_TOOLS[mode])]
    return argv


#: Codex has no research mode (read-only sandbox still runs model code).
#: Other modes are permission profiles, not `sandbox_mode`.
CODEX_PLAN = {
    'text': {'profile': ':read-only', 'reads': 'working directory', 'writes': 'none',
             'workdir': 'empty'},
    'edit': {'profile': ':workspace', 'reads': 'working directory',
             'writes': 'working directory and temp directories', 'workdir': 'cwd'},
    'full': {'profile': ':danger-full-access', 'reads': 'unrestricted', 'writes': 'unrestricted',
             'workdir': 'cwd'},
}
#: Toolchains in the home folder that commands may read. Never add a parent
#: that also holds credentials, such as ~/.cargo, ~/.config or uv's folder.
TOOLCHAINS = ('.local/bin', '.local/lib', '.local/share/uv/python', '.local/share/uv/tools', '.pyenv', '.nvm', '.volta', '.rustup',
              '.cargo/bin', '.cargo/registry', 'go/pkg/mod', 'Library/Application Support/pipx/venvs')
#: Git settings; the credential files beside them stay unreadable.
GIT_FILES = ('.gitconfig', '.config/git/config', '.config/git/ignore', '.config/git/attributes')
#: The per-run profile name; defined on the command line, never in a file.
CODEX_PROFILE = 'ailocal-delegate'


def codex_permissions(mode: str, cwd: str) -> list[str]:
    """Return -c overrides selecting this mode's permission profile.

    Codex 0.165.0 `--sandbox read-only` let a shell read the key file; a deny
    profile blocks it, and --sandbox would drop the profile, so never pass it.
    The home folder is closed as a whole: an uncensored model refused ~/.ssh
    went on to read a key from a dot-folder that no list named (#257).
    """
    base = CODEX_PLAN[mode]['profile']
    if base == ':danger-full-access':
        return ['-c', f'default_permissions="{base}"']
    # A deeper path overrides the folder that holds it.
    access = {str(Path.home()): 'deny', '/Users': 'deny', '/Volumes': 'deny',
              **dict.fromkeys(_existing(TOOLCHAINS + GIT_FILES) + _git_directory(cwd), 'read'),
              cwd: 'read' if base == ':read-only' else 'write', **dict.fromkeys(_denied_paths(), 'deny')}
    profile = {'extends': json.dumps(base),
               'filesystem': '{' + ','.join(f'{json.dumps(p)}="{a}"' for p, a in access.items()) + '}'}
    table = '{' + ','.join(f'{k}={v}' for k, v in profile.items()) + '}'
    return ['-c', f'default_permissions="{CODEX_PROFILE}"', '-c', f'permissions.{CODEX_PROFILE}={table}']


def _codex_argv(prompt: str, model: str, mode: str, cwd: str, resume: str | None, out_file: str,
                images: Sequence[dict[str, Any]] = ()) -> list[str]:
    common = ['--model', model, '--json', '--skip-git-repo-check', '-o', out_file,
              '-c', 'mcp_servers.agent.disabled_tools=["delegate"]',
              # exec never prompts; stated so a profile cannot make a run wait.
              '-c', 'approval_policy="never"', *codex_permissions(mode, cwd)]
    for image in images:
        common += ['--image', image['path']]
    if mode != 'full':
        # Exclude *KEY*/*SECRET*/*TOKEN* from spawned shells; full keeps them.
        common += ['-c', 'shell_environment_policy.ignore_default_excludes=false',
                   # A search query is a way out for text the worker has read.
                   '-c', 'mcp_servers.research.enabled=false']
    if resume:
        # `exec resume` has no -C (0.165.0); the process cwd is the start dir.
        return ['codex', 'exec', 'resume', *common, '--', resume, prompt]
    return ['codex', 'exec', *common, '-C', cwd, '--', prompt]


def capabilities(agent: str, mode: str) -> dict[str, Any]:
    """Return what the child was given, from the rows that built its argv."""
    full = mode == 'full'
    env = ('parent environment minus hosted routing and session variables' if full else
           'hosted routing, session variables and SSH agent removed; '
           + ('credentials scrubbed from subprocesses' if agent == 'claude'
              else 'KEY/SECRET/TOKEN variables withheld from commands'))
    denied = [] if full else _denied_paths()
    if agent == 'claude':
        plan = CLAUDE_PLAN[mode]
        tools = {'': [], None: 'all'}.get(plan['tools'], plan['tools'].split(',') if plan['tools'] else [])
        servers = {'none': [], 'research': ['research (search only)'],
                   'worker': 'worker root user scope (delegate removed)',
                   'worker and project': 'worker root and project (delegate removed)'}[plan['mcp']]
        hooks = 'worker root' if plan['sources'] == 'user' else 'worker root and project'
        sandbox = {None: 'none (no command tools)', 'confined': 'Bash in the OS sandbox, writes confined',
                   'off': 'off'}[plan['sandbox']]
        permission = plan['permission_mode'] or 'default (headless denies prompts)'
        if plan.get('allow_edits'):
            permission += '; file edits allowed under the working directory, sandboxed Bash allowed'
        elif plan['mcp'] == 'research':
            permission += '; research search allowed'
        return {'built_in_tools': tools, 'mcp_servers': servers, 'hooks': hooks,
                'settings_sources': plan['sources'] or 'user, project, local',
                'permission_mode': permission,
                'sandbox': sandbox, 'reads': plan['reads'], 'writes': plan['writes'],
                'denied_reads': denied, 'working_directory': plan['workdir'], 'env_policy': env}
    plan = CODEX_PLAN[mode]
    return {'built_in_tools': 'all (Codex has no tool-free mode)',
            'mcp_servers': 'worker root (delegate disabled)' if full else 'worker root (delegate and research disabled)',
            'hooks': 'worker root',
            'sandbox': f'permission profile extending {plan["profile"]}' if not full else 'off',
            'reads': plan['reads'], 'writes': plan['writes'], 'denied_reads': denied,
            'working_directory': plan['workdir'], 'env_policy': env}


#: git resolves every folder above a linked worktree's .git; Codex's profile
#: closes those (measured on 0.180.0), Claude's sandbox does not.
NO_GIT = ('\nThis is a linked git worktree, where git cannot run in your sandbox. Do not try '
          'it; say so if the task needs it.')


def scoped_prompt(prompt: str, cwd: str, mode: str = 'edit', agent: str = 'claude') -> str:
    """Prefix the prompt w/ its cwd and confinement.

    A 9B child otherwise resolved files against its config root (0/3 vs 3/3).
    """
    bound = {'edit': '; you cannot write outside it', 'research': '; you can read only inside it'}.get(mode, '')
    context = ('\nThe client already loaded its instruction files. Use the supplied instructions '
               'and task context; do not reread the client configuration directory to discover '
               'your task. Read the task files in this working directory instead.'
               if mode in ('edit', 'research') else '')
    if agent == 'codex' and mode != 'full' and _git_directory(cwd):
        context += NO_GIT
    return f'Working directory: {cwd}\nResolve every relative path against it{bound}.{context}\n\n{prompt}'


#: Research results are search snippets, not pages the model read.
RESEARCH_CONTRACT = ('Use the search tool for anything outside the working directory. Attribute '
                     'each claim to the result it came from, as a search snippet; do not say you '
                     'read or opened a page.')


def research_prompt(prompt: str, cwd: str | None) -> str:
    body = f'{RESEARCH_CONTRACT}\n\n{prompt}'
    return scoped_prompt(body, cwd, 'research') if cwd else body


def empty_workdir() -> str:
    """Return the fixed, cleared dir where text (and cwd-less research) runs.

    Fixed so resume finds its sessions (both CLIs key them by cwd).
    """
    state = os.environ.get('LOCAL_AGENT_STATE')
    root = Path(state) / 'empty' if state else Path(tempfile.gettempdir()) / 'local-agent-empty'
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for entry in root.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                entry.unlink()
    return str(root)


#: Modes each worker CLI offers.
AGENT_MODES = {'claude': tuple(CLAUDE_PLAN), 'codex': tuple(CODEX_PLAN)}


def resolve_mode(mode: str | None, tools: bool | None) -> str:
    """Reconcile the legacy `tools` flag with `mode`; refuse a contradiction.

    Neither or tools=false → text; tools=true → edit. tools=false agrees only
    with text, tools=true with edit or full.
    """
    if mode is None:
        return 'edit' if tools else 'text'
    if mode not in MODES:
        raise DelegateError(f'UNKNOWN_MODE: choose one of {", ".join(MODES)}')
    if tools is not None and mode not in (('edit', 'full') if tools else ('text',)):
        raise DelegateError('CONFLICTING_MODE: tools contradicts mode; pass mode alone')
    return mode


def supported_mode(mode: str, agent: str) -> None:
    if mode not in AGENT_MODES[agent]:
        raise DelegateError(f'UNSUPPORTED_MODE: {agent} offers {", ".join(AGENT_MODES[agent])}; '
                            'Codex has no read-only research mode because its sandbox still runs code')


def permit_mode(mode: str, agent: str, ceilings: dict) -> None:
    ceiling = ceilings.get(agent, 'edit')
    if ceiling not in MODES or MODES.index(mode) > MODES.index(ceiling):
        raise DelegateError(f'MODE_NOT_PERMITTED: {agent} delegation is limited to {ceiling} '
                            f'by {agent}.delegate_max_mode in the operator\'s clients.toml')


#: Process groups of children still running, for the signal handler.
_ACTIVE: set[int] = set()
#: Claude Code stops a stdio server with SIGINT, SIGTERM 100 ms later and
#: SIGKILL 400 ms after that (code.claude.com/docs/en/mcp); kill inside it.
SHUTDOWN_GRACE = 0.3


def _signal_group(pgid: int, sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _shutdown(signum: int, frame: FrameType | None) -> None:
    """Kill every live child group, then exit; children miss the host signal."""
    for pgid in list(_ACTIVE):
        _signal_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + SHUTDOWN_GRACE
    while time.monotonic() < deadline and any(_group_alive(p) for p in _ACTIVE):
        time.sleep(0.02)
    for pgid in list(_ACTIVE):
        _signal_group(pgid, signal.SIGKILL)
    os._exit(128 + signum)


async def _reap(proc: Any) -> None:
    """TERM then KILL the whole group, each wait bounded, on every exit."""
    import anyio
    _signal_group(proc.pid, signal.SIGTERM)
    with anyio.move_on_after(KILL_GRACE):
        await proc.wait()
    # Leader already gone on a normal exit: give descendants their own grace.
    with anyio.move_on_after(GROUP_GRACE):
        while _group_alive(proc.pid):
            await anyio.sleep(0.05)
    _signal_group(proc.pid, signal.SIGKILL)
    with anyio.move_on_after(KILL_GRACE):
        await proc.aclose()
    _ACTIVE.discard(proc.pid)


async def _run(argv: list[str], env: dict[str, str], cwd: str | None,
               on_line: Callable[[bytes | bytearray], None] | None = None,
               input_data: bytes | None = None) -> tuple[int, bytes]:
    """Run one owned CLI in its own process group; return (exit code, stdout).

    Every exit runs the same shielded cleanup; the caller bounds wall time.
    With on_line, lines go out one by one (over STDOUT_LIMIT skipped); else
    over STDOUT_LIMIT fails. stderr is discarded: it can quote the env.
    """
    import anyio
    try:
        # stdin is our JSON-RPC pipe; both CLIs would read it as prompt input.
        proc = await anyio.open_process(argv, stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                                        stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, cwd=cwd, env=env,
                                        start_new_session=True)
    except FileNotFoundError:
        raise DelegateError(f'AGENT_CLI_MISSING: {argv[0]} is not installed') from None
    _ACTIVE.add(proc.pid)
    # PIPE above guarantees both streams; this narrows them for the checker.
    assert proc.stdout is not None and proc.stderr is not None
    stdout, stderr, stdin = proc.stdout, proc.stderr, proc.stdin
    out, overflow, drained = bytearray(), False, anyio.Event()

    async def feed(stdin: ByteSendStream, data: bytes) -> None:
        try:
            await stdin.send(data)
        except (anyio.BrokenResourceError, anyio.ClosedResourceError):
            pass  # Exit/result decides failure, not a pipe diagnostic.
        finally:
            await stdin.aclose()

    async def pump() -> None:
        nonlocal overflow
        skipping = False
        try:
            async for chunk in stdout:
                if on_line is None:
                    out.extend(chunk)
                    if len(out) > STDOUT_LIMIT:
                        overflow = True
                        _signal_group(proc.pid, signal.SIGKILL)
                        return
                    continue
                if skipping:
                    cut = chunk.find(b'\n')
                    if cut < 0:
                        continue
                    chunk, skipping = chunk[cut + 1:], False
                out.extend(chunk)
                *lines, rest = out.split(b'\n')
                for line in lines:
                    on_line(line)
                out[:] = rest
                if len(out) > STDOUT_LIMIT:
                    out.clear()
                    skipping = True
        finally:
            drained.set()

    async def discard() -> None:
        async for _ in stderr:
            pass

    code: int | None = None
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(pump)
            tasks.start_soon(discard)
            if input_data is not None and stdin is not None:
                tasks.start_soon(feed, stdin, input_data)
            code = await proc.wait()
            with anyio.move_on_after(DRAIN_GRACE):
                await drained.wait()
            tasks.cancel_scope.cancel()
    finally:
        with anyio.CancelScope(shield=True):
            await _reap(proc)
    if code is None:  # a task group may swallow a cancellation before wait()
        raise DelegateError('DELEGATE_FAILED: the local run was cancelled before it exited')
    if overflow:
        raise DelegateError('DELEGATE_OUTPUT_LIMIT: the local run produced more output than this tool returns')
    if on_line is not None and out:
        on_line(bytes(out))
    return code, bytes(out)


async def model_guides() -> dict:
    """Return the public policy view, re-read per call so it is never stale."""
    import anyio
    try:
        with anyio.fail_after(GUIDE_TIMEOUT):
            code, out = await _run(['ailocal', 'profile', 'guide', '--json'], dict(os.environ), None)
        guides = json.loads(out)
        if code or not isinstance(guides.get('models'), dict):
            raise ValueError
    except (DelegateError, TimeoutError, OSError, ValueError, AttributeError):
        raise DelegateError('MODEL_GUIDANCE_UNAVAILABLE: check ailocal profile policy') from None
    return guides


async def mode_ceilings() -> dict:
    """Return per-worker mode ceilings, re-read per call; fails closed."""
    import anyio
    try:
        with anyio.fail_after(GUIDE_TIMEOUT):
            code, out = await _run(['ailocal', 'mcp', 'agent-policy'], dict(os.environ), None)
        ceilings = json.loads(out)['ceilings']
        if code or not isinstance(ceilings, dict):
            raise ValueError
    except (DelegateError, TimeoutError, OSError, ValueError, KeyError, TypeError):
        raise DelegateError('AGENT_POLICY_UNAVAILABLE: check delegate_max_mode in clients.toml') from None
    return ceilings


def selected_guide(guides: dict, model: str) -> dict:
    """Refuse before launch what the active policy serves not as an agent."""
    if model in NOT_DELEGABLE:
        raise DelegateError(f'MODEL_NOT_DELEGABLE: {model} serves code completion, not agents')
    guide = guides['models'].get(model)
    if not isinstance(guide, dict):
        raise DelegateError('UNKNOWN_MODEL: use an enabled ailocal alias listed by model_guide')
    return guide


def private_directory(name: str) -> Path:
    state = os.environ.get('LOCAL_AGENT_STATE')
    if not state or not Path(state).is_absolute():
        raise DelegateError('LOCAL_AGENT_NOT_PROVISIONED: run ailocal clients')
    root = Path(state) / name
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink():
        raise DelegateError('LOCAL_AGENT_STATE_INVALID: restore the owned local-agent state directory')
    root.chmod(0o700)
    return root


def canonical_cwd(cwd: str | None) -> str | None:
    if cwd is None:
        return None
    try:
        path = Path(cwd)
        if not path.is_absolute() or not path.is_dir():
            raise ValueError
        path, home = path.resolve(strict=True), Path.home().resolve()
    except (OSError, ValueError, RuntimeError):
        raise DelegateError('INVALID_CWD: cwd must be an existing absolute directory') from None
    if path == home or path in home.parents:
        raise DelegateError('INVALID_CWD: the home folder holds credentials; name a project folder in it')
    return str(path)


def session_binding(session: str | None, agent: str, model: str, mode: str, scope: str | None,
                    cwd: str, guides: dict, guide: dict) -> dict:
    identity = {k: guide.get(k) for k in ('model', 'source', 'context_input', 'max_output',
                                         'reasoning', 'sampling', 'input_modalities')}
    identity['tier'] = guides.get('tier')
    home = os.environ.get(f'LOCAL_AGENT_{agent.upper()}_HOME')
    return {'version': BINDING_VERSION, 'session_id': session, 'agent': agent, 'mode': mode,
            'model': model, 'scope': scope, 'cwd': cwd,
            'worker_home': str(Path(home).resolve()) if home else None,
            'policy': hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()}


def load_binding(session: str) -> dict:
    try:
        fd = os.open(private_directory('sessions') / f'{session}.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd) as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError
            text = handle.read(16385)
        if len(text) > 16384:
            raise ValueError
        binding = json.loads(text)
        if (not isinstance(binding, dict)
                or set(binding) != {'version', 'session_id', 'agent', 'mode', 'model', 'scope', 'cwd', 'worker_home', 'policy'}
                or binding.get('version') != BINDING_VERSION
                or binding.get('session_id') != session or binding.get('agent') not in AGENTS
                or binding.get('mode') not in MODES
                or not isinstance(binding.get('model'), str)
                or not isinstance(binding.get('cwd'), str) or not os.path.isabs(binding['cwd'])
                or not isinstance(binding.get('policy'), str)
                or not re.fullmatch('[a-f0-9]{64}', binding['policy'])
                or any(binding.get(k) is not None and (not isinstance(binding[k], str)
                       or not os.path.isabs(binding[k])) for k in ('scope', 'worker_home'))):
            raise ValueError
        return binding
    except FileNotFoundError:
        raise DelegateError('SESSION_NOT_MANAGED: start a new delegation; this session has no binding') from None
    except (OSError, ValueError, TypeError):
        raise DelegateError('SESSION_INVALID: session binding is unreadable or unsupported; start a new delegation') from None


def save_binding(binding: dict) -> None:
    root = private_directory('sessions')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=root, prefix='.binding-', delete=False) as handle:
            temporary = handle.name
            json.dump(binding, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, root / f'{binding["session_id"]}.json')
    except OSError:
        raise DelegateError('SESSION_BINDING_FAILED: could not record the local session binding') from None
    finally:
        if temporary:
            with contextlib.suppress(OSError):
                os.unlink(temporary)


def bound_arguments(binding: dict, agent: str | None, model: str | None, mode: str | None,
                    tools: bool | None, cwd: str | None) -> tuple[str, str, str, str | None]:
    """Return bound args: an ID-only resume inherits; changes keep scope."""
    effective = (binding['agent'] if agent is None else agent,
                 binding['model'] if model is None else model,
                 binding['mode'] if mode is None and tools is None else resolve_mode(mode, tools),
                 binding['scope'] if cwd is None else canonical_cwd(cwd))
    if effective != (binding['agent'], binding['model'], binding['mode'], binding['scope']):
        raise DelegateError('SESSION_MISMATCH: keep the original agent, model, mode and cwd; start a new delegation to change them')
    return effective


@contextlib.contextmanager
def session_lock(session: str) -> Iterator[None]:
    """Lock a native session so concurrent resumes cannot interleave writes."""
    root = private_directory('sessions')
    fd = os.open(root / f'{session}.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DelegateError('SESSION_BUSY: that local session is already running') from None
        yield


def image_bytes(path: str, scope: str) -> bytes:
    """Read once through a no-symlink directory walk; the worker gets a copy."""
    try:
        if not Path(path).is_absolute():
            raise ValueError
        source = Path(path).resolve(strict=True)
        relative = source.relative_to(scope)
        if not relative.parts or any(p in ('.', '..') for p in relative.parts):
            raise ValueError
        with contextlib.ExitStack() as held:
            directory = os.open(scope, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            held.callback(os.close, directory)
            for part in relative.parts[:-1]:
                directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                held.callback(os.close, directory)
            fd = os.open(relative.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            handle = held.enter_context(os.fdopen(fd, 'rb'))
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ValueError
            for denied in _denied_paths():
                with contextlib.suppress(FileNotFoundError):
                    key = os.stat(denied)
                    if (info.st_dev, info.st_ino) == (key.st_dev, key.st_ino):
                        raise ValueError
            if info.st_size > IMAGE_LIMIT:
                raise DelegateError('IMAGE_LIMIT: each image must be at most 5 MiB')
            data = handle.read(IMAGE_LIMIT + 1)
            if len(data) > IMAGE_LIMIT:
                raise DelegateError('IMAGE_LIMIT: each image must be at most 5 MiB')
            return data
    except (OSError, ValueError, RuntimeError):
        raise DelegateError('IMAGE_PATH_INVALID: use regular image files inside cwd; symlink escapes and credential files are denied') from None


@contextlib.asynccontextmanager
async def prepared_images(paths: Sequence[str] | None, scope: str | None,
                          guide: dict) -> AsyncIterator[list[dict[str, Any]]]:
    """Bound explicit attachments, without granting the model file tools."""
    if not paths:
        yield []
        return
    if 'image' not in guide.get('input_modalities', ['text']):
        raise DelegateError('IMAGES_UNSUPPORTED: this backend has no qualified image input')
    if len(paths) > IMAGE_COUNT:
        raise DelegateError('IMAGE_LIMIT: supply at most four images')
    if scope is None:
        raise DelegateError('IMAGE_CWD_REQUIRED: supply cwd to scope image_paths, including in text mode')
    import anyio
    with tempfile.TemporaryDirectory(prefix='call-', dir=private_directory('attachments')) as tmp:
        images = []
        for index, path in enumerate(paths):
            data = image_bytes(path, scope)
            if data.startswith(b'\x89PNG\r\n\x1a\n'):
                kind, mime = 'png', 'image/png'
            elif data.startswith(b'\xff\xd8\xff'):
                kind, mime = 'jpeg', 'image/jpeg'
            else:
                raise DelegateError('IMAGE_INVALID: supply a valid PNG or JPEG')
            target = Path(tmp) / f'{index}.{kind}'
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
            try:
                with anyio.fail_after(10):
                    code, out = await _run(['/usr/bin/sips', '-g', 'format', '-g', 'pixelWidth',
                                             '-g', 'pixelHeight', str(target)], {'PATH': '/usr/bin:/bin'}, tmp)
                fields = dict(re.findall(r'^\s*(format|pixelWidth|pixelHeight):\s*(\S+)', out.decode(), re.M))
                width, height = int(fields['pixelWidth']), int(fields['pixelHeight'])
                if code or fields['format'] != kind or width <= 0 or height <= 0:
                    raise ValueError
            except (DelegateError, TimeoutError, ValueError, KeyError, UnicodeError):
                raise DelegateError('IMAGE_INVALID: native image validation failed') from None
            if max(width, height) > IMAGE_SIDE or width * height > IMAGE_PIXELS:
                raise DelegateError('IMAGE_LIMIT: images must fit 8192 pixels per side and 16 million pixels total')
            # Metadata can survive corrupt pixels: decode once dimensions are
            # bounded, then deliver the original bytes unconverted.
            try:
                with anyio.fail_after(10):
                    code, _ = await _run(['/usr/bin/sips', '-s', 'format', 'png', str(target),
                                           '--out', str(Path(tmp) / 'decoded.png')], {'PATH': '/usr/bin:/bin'}, tmp)
                if code:
                    raise ValueError
            except (DelegateError, TimeoutError, ValueError):
                raise DelegateError('IMAGE_INVALID: native image decoding failed') from None
            images.append({'path': str(target), 'mime_type': mime, 'data': data})
        yield images


def _clip(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text, False
    return text[:MAX_OUTPUT_CHARS], True


async def delegate_claude(prompt: str, model: str, mode: str, cwd: str, resume: str | None,
                          guide: dict, images: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    session = resume or str(uuid.uuid4())
    argv = _claude_argv(prompt, model, mode, resume, session, claude_settings(mode, guide), cwd, bool(images))
    if images:
        content = [{'type': 'text', 'text': prompt}] + [
            {'type': 'image', 'source': {'type': 'base64', 'media_type': image['mime_type'],
                                       'data': base64.b64encode(image['data']).decode('ascii')}} for image in images]
        message = {'type': 'user', 'message': {'role': 'user', 'content': content},
                   'parent_tool_use_id': None, 'session_id': session}
        terminal = []

        def on_event(line: bytes | bytearray) -> None:
            try:
                event = json.loads(line)
                if isinstance(event, dict) and event.get('type') == 'result':
                    terminal[:] = [event]
            except ValueError:
                pass

        code, _ = await _run(argv, _child_env('claude', mode), cwd, on_event,
                             input_data=(json.dumps(message) + '\n').encode())
        out = json.dumps(terminal[-1] if terminal else {}).encode()
    else:
        code, out = await _run(argv, _child_env('claude', mode), cwd)
    payload: dict = {}
    try:
        payload = json.loads(out)
        text = payload.get('result', '')
        failed = bool(payload.get('is_error')) or payload.get('session_id') != session
        subtype = str(payload.get('subtype') or '')
    except (ValueError, AttributeError):
        text, failed, subtype = '', True, ''
    if failed or code != 0:
        # Report the fixed-vocabulary subtype, never the text (may quote env).
        # 2.1.308 reports an API error as is_error w/ subtype "success".
        reason = (subtype if subtype != 'success' and re.fullmatch(r'[a-z_]{1,40}', subtype)
                  else 'did not complete')
        raise DelegateError(f'DELEGATE_FAILED: local Claude run {reason}')
    if not isinstance(text, str) or not text.strip():
        if (payload.get('type') == 'result' and subtype == 'success'
                and payload.get('is_error') is False):
            raise CompletedWithoutReply('claude', session)
        raise DelegateError('DELEGATE_EMPTY: local Claude run returned no answer')
    clipped, truncated = _clip(text)
    return {'agent': 'claude', 'model': model, 'mode': mode, 'session_id': session,
            'output': clipped, 'truncated': truncated,
            'permission_denials': _permission_denials(payload),
            'capabilities': {**capabilities('claude', mode), 'working_directory': cwd}}


def _permission_denials(payload: dict) -> list[dict[str, str]]:
    """Return tool calls Claude Code refused, from its result message.

    Denied runs still exit 0 as success (anthropics/claude-code#76867), so the
    caller sees refusals beside any claim of success. Targets clipped only.
    """
    out = []
    for entry in payload.get('permission_denials') or ():
        if not isinstance(entry, dict):
            continue
        tool_input = entry.get('tool_input')
        if not isinstance(tool_input, dict):
            tool_input = {}
        target = next((tool_input[k] for k in ('file_path', 'path', 'command', 'pattern', 'url')
                       if isinstance(tool_input.get(k), str)), '')
        out.append({'tool': str(entry.get('tool_name') or '')[:64], 'target': target[:200]})
    return out


async def delegate_codex(prompt: str, model: str, mode: str, cwd: str, resume: str | None,
                         guide: dict, images: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    # Codex limits come from its catalog entry for `model`; guide is not needed.
    events = {'thread': None, 'completed': False, 'failed': False}

    def on_event(line: bytes | bytearray) -> None:
        # learn.chatgpt.com/docs/non-interactive-mode
        try:
            event = json.loads(line)
        except ValueError:
            return
        kind = event.get('type') if isinstance(event, dict) else None
        if kind == 'thread.started' and events['thread'] is None:
            thread = event.get('thread_id')
            if isinstance(thread, str) and _UUID.fullmatch(thread):
                events['thread'] = thread
        elif kind == 'turn.completed':
            events['completed'] = True
        elif kind == 'turn.failed':
            events['failed'] = True

    with tempfile.NamedTemporaryFile('r', suffix='.txt', delete=False) as handle:
        out_file = handle.name
    try:
        code, _ = await _run(_codex_argv(prompt, model, mode, cwd, resume, out_file, images),
                             _child_env('codex', mode), cwd, on_event)
        if (code != 0 or events['failed'] or not events['completed'] or not events['thread']
                or (resume and events['thread'].lower() != resume)):
            # A last message written before a failure is not a completed answer.
            raise DelegateError('DELEGATE_FAILED: local Codex run did not complete')
        try:
            with open(out_file, encoding='utf-8', errors='replace') as reply:
                text = reply.read(MAX_OUTPUT_CHARS + 1)
        except OSError:
            text = ''
    finally:
        try:
            os.unlink(out_file)
        except OSError:
            pass
    if not text.strip():
        raise CompletedWithoutReply('codex', events['thread'])
    clipped, truncated = _clip(text)
    return {'agent': 'codex', 'model': model, 'mode': mode, 'session_id': events['thread'] or resume,
            'output': clipped, 'truncated': truncated, 'capabilities': {**capabilities('codex', mode), 'working_directory': cwd}}


DELEGATE_DESCRIPTION = (
    'Delegate a task to a local ailocal agent (claude-local or codex-local, a full native '
    'CLI agent) running on a local model, and return its reply. model must be an enabled '
    'alias listed by model_guide. mode: "text" (the default) cannot edit files and runs in '
    'an empty directory -- Claude with no tools, Codex in a read-only sandbox that can still '
    'read files and run commands; "research" (Claude only) reads files inside cwd, if given, '
    'and searches the web, returning attributed search snippets, with no write or command '
    'tools; "edit" edits and runs commands sandboxed and confined to cwd; "full" runs '
    'without a sandbox or permission prompts, with the parent environment, and only where '
    'the operator allowed it (MODE_NOT_PERMITTED otherwise). edit and full need an existing '
    'absolute cwd. Below full, the project\'s own Claude settings, hooks and .mcp.json are '
    'not loaded, so put what the task needs in the prompt. tools=true is the older spelling '
    'of mode="edit". The result\'s capabilities field states what the child was given. A '
    'Claude result lists permission_denials, the tool calls Claude Code refused; a reply '
    'claiming success beside refused writes is not evidence the task was done. Pass '
    'the returned session_id back as resume to continue that local session. If a native turn '
    'completed without a final reply, DELEGATE_EMPTY remains an error but includes resume=UUID; '
    'use that bound ID for an explicit follow-up. No retry or task-success claim is automatic. Omitted options '
    'inherit its bound agent, model, mode and cwd; conflicting options or a changed profile '
    'are refused. Sessions created before binding support must start fresh. '
    'image_paths optionally attaches up to four local PNG/JPEG files (5 MiB each, 8192 pixels '
    'per side, 16 million pixels each) inside an explicitly supplied cwd, including text '
    'mode, whose worker still runs in an empty directory. No tools are enabled by images. '
    'Parent conversation images are not forwarded automatically; supply local file paths.')


def build_mcp() -> Any:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations

    app = MCPServer(name='local-agent', instructions=(
        'Before delegating to a local model, call model_guide for its ailocal alias. '
        'It returns the active memory tier, limits, prompting advice and measured weaknesses '
        'from the same profiles direct local clients use. Give the child a bounded task, '
        'relevant code, exact acceptance criteria and the actual failure from a test when repairing. '
        'Do not treat guidance or a small perfect score as a guarantee of correctness. '
        'This server delegates a task to a local ailocal agent and returns its '
        'text. Prefer it when a prompt should be answered by a local model rather '
        'than by you. Use the weakest mode that does the task: '
        'text by default, research when Claude must search the web or read files in cwd, '
        'edit with the working directory as cwd when it must edit files or run commands, '
        'full only when it needs access a sandbox blocks (docker, git over SSH, package '
        'installs). Put the needed code in the prompt: in text mode Claude cannot read files.'))

    @app.tool(name='model_guide', description=(
        'Read local model prompting guidance, limits and evaluation caveats before choosing '
        'or delegating to a model. Omit model to list all aliases in the active memory profile. '
        'No inference, model loading, network calls or edits.'),
        annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                    open_world_hint=False),
        meta={'anthropic/alwaysLoad': True})
    async def model_guide(model: str | None = None) -> dict[str, Any]:
        try:
            guides = await model_guides()
        except DelegateError as error:
            raise ToolError(str(error)) from None
        if model is not None:
            if model not in guides['models']:
                raise ToolError('MODEL_GUIDANCE_UNKNOWN_MODEL: use an active ailocal alias')
            guides['models'] = {model: guides['models'][model]}
        return guides

    # No destructive hint: per-tool annotation, and edit/full modes edit files.
    @app.tool(name='delegate', description=DELEGATE_DESCRIPTION,
              annotations=ToolAnnotations(open_world_hint=True))
    async def delegate(prompt: str, agent: str | None = None, model: str | None = None,
                       mode: str | None = None, tools: bool | None = None,
                       cwd: str | None = None, resume: str | None = None,
                       timeout: int = DEFAULT_TIMEOUT, image_paths: list[str] | None = None) -> dict[str, Any]:
        import anyio
        try:
            if agent is not None and agent not in AGENTS:
                raise DelegateError(f'UNKNOWN_AGENT: choose one of {", ".join(AGENTS)}')
            if os.environ.get(DEPTH_VAR):
                raise DelegateError('RECURSIVE_DELEGATION: already running as a local delegate')
            if os.environ.get('LOCAL_AGENT_CALLER') == 'local':
                raise DelegateError('LOCAL_DELEGATION_DISABLED: use this local session directly; model_guide remains available')
            # Codex also resolves a thread NAME; accept only ids we returned.
            if resume is not None and not _UUID.fullmatch(resume):
                raise DelegateError('INVALID_SESSION: resume takes a session_id returned by delegate')
            resume = str(uuid.UUID(resume)) if resume else None
            timeout = max(10, min(int(timeout), 3600))
            with contextlib.ExitStack() as held:
                if resume:
                    held.enter_context(session_lock(resume))
                    binding = load_binding(resume)
                    agent, model, mode, cwd = bound_arguments(binding, agent, model, mode, tools, cwd)
                else:
                    binding = None
                    agent, model, mode = agent or 'claude', model or DEFAULT_MODEL, resolve_mode(mode, tools)
                    cwd = canonical_cwd(cwd)
                supported_mode(mode, agent)
                if mode in ('edit', 'full') and cwd is None:
                    raise DelegateError(f'INVALID_CWD: {mode} mode requires an existing absolute cwd')
                scope = canonical_cwd(cwd)
                cwd = str(Path(empty_workdir()).resolve()) if mode == 'text' or scope is None else scope
                if mode in ('edit', 'full'):
                    prompt = scoped_prompt(prompt, cwd, mode, agent)
                elif mode == 'research':
                    prompt = research_prompt(prompt, scope)
                runner = delegate_claude if agent == 'claude' else delegate_codex
                # Deadline covers lookup, startup, run; cleanup has KILL_GRACE.
                with anyio.fail_after(timeout):
                    # Text is always permitted; anything stronger is checked
                    # against the operator's current ceiling for this agent.
                    if mode != 'text':
                        permit_mode(mode, agent, await mode_ceilings())
                    guides = await model_guides()
                    if binding and model not in guides['models']:
                        raise DelegateError('SESSION_POLICY_CHANGED: the model is no longer enabled; start a new delegation')
                    guide = selected_guide(guides, model)
                    expected = session_binding(resume, agent, model, mode, scope, cwd, guides, guide)
                    if binding and binding != expected:
                        raise DelegateError('SESSION_POLICY_CHANGED: the worker root or model policy changed; start a new delegation')
                    try:
                        async with prepared_images(image_paths, scope, guide) as images:
                            result = await runner(prompt, model, mode, cwd, resume, guide, images)
                    except CompletedWithoutReply as error:
                        # Bind only verified completion/identity; no reply.
                        save_binding(session_binding(error.session_id, agent, model, mode,
                                                     scope, cwd, guides, guide))
                        raise DelegateError(str(error) + '; resume=' + error.session_id
                                            + ' for an explicit follow-up; task success is unverified') from None
                    session = result['session_id']
                    if not isinstance(session, str) or not _UUID.fullmatch(session):
                        raise DelegateError('DELEGATE_FAILED: local run did not return a valid session')
                    session = result['session_id'] = str(uuid.UUID(session))
                    save_binding(session_binding(session, agent, model, mode, scope, cwd, guides, guide))
                    result['capabilities'].update({'input_modalities': guide.get('input_modalities', ['text']),
                                                   'images_supplied': len(image_paths or [])})
                    return result
        except DelegateError as error:
            raise ToolError(str(error)) from None
        except TimeoutError:
            raise ToolError(f'DELEGATE_TIMEOUT: no reply within {timeout}s; the run was stopped'
                            + ('. Edits it made stay in cwd: read the diff before a retry'
                               if mode in ('edit', 'full') else '')) from None
        except Exception:
            raise ToolError('DELEGATE_FAILED: check local agent runtime and retry') from None

    return app


def main() -> None:
    configure_logging(Path(os.environ.get('LOCAL_AGENT_STATE', '.')))
    log.info('local-agent starting (default model=%s)', DEFAULT_MODEL)
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, _shutdown)
    try:
        build_mcp().run()
    except BaseException:
        log.exception('local-agent exited abnormally')
        raise


if __name__ == '__main__':
    main()
