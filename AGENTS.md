# AGENTS.md

## Purpose

ailocal runs Claude Code, Codex CLI, OpenCode and VS Code Copilot Chat against models on Apple Silicon. A full install serves models through local Ollama, or on request through Splash and llama-server, behind a loopback LiteLLM proxy. Client-only mode connects to an existing HTTPS LiteLLM gateway without provisioning inference services. ailocal owns its runtime, routing and bundled integrations, not repository intelligence or agent definitions, and must stay usable on its own.

## Source of truth

| Path | Owns |
|---|---|
| `pyproject.toml` | packaging, dependencies, the `ailocal` console script |
| `src/ailocal/` | implementation |
| `src/ailocal/resources/profiles/<tier>.toml` | capability → model, context and output geometry, sampling |
| `profiles/<tier>.toml` → `model_guidance` | exact-backend prompting advice, limitations, sources and scoped evaluation evidence; shared by client context and MCP callers |
| `src/ailocal/resources/profiles/clients.toml` | which capability each client surface uses |
| `src/ailocal/resources/deploy/ollama/patch.toml` | exact native runtime source, reviewed patches and integrity pins; `version` changes whenever any pinned patch does, because an owned runtime directory is immutable and a revised patch under the same version fails verification instead of rebuilding |
| `src/ailocal/resources/` | shipped assets — `deploy/` and `clients/` are read IN PLACE from the package; only `profiles/` is copied out |
| `src/ailocal/policy.py` | the only reader of any of the above |
| `src/ailocal/remote.py` | client-only endpoint, protected connection and gateway metadata |
| `src/ailocal/remote_launch.py` | client-only launch of Codex and Claude, routed by arguments and environment |
| `src/ailocal/opencode.py` | the tested OpenCode release, its model limits, and the isolated client-only launch |
| `src/ailocal/opencode_setup.py` | install, upgrade, settings and removal of OpenCode on a full installation |

Two words, one meaning each: a **role** is a section of a profile (`[primary]`, `[fast]`, `[cyber]`, `[completion]`); a **capability** is the served alias of that role, `ailocal-<role>`, which clients and the proxy name. `ailocal install --profile <tier>` names the profile for a tier (`16gb`, `32gb`, `64gb`, `128gb`).

## Development

Cadence's shared policy (principal-engineer voice, evidence labels, version safety, the weekly audit) and its `repository-intelligence`, `tool-maintenance`, `security-review` and `work-tracking` skills apply; never copy their rules into shipped client instructions. Trace every change client → protocol → proxy → provider/tool, and keep deterministic checks apart from model-dependent evaluations.

Before changing dependencies, install behaviour, skills or MCP integration, read [maintenance](docs/maintenance.md#keeping-the-stack-current); weekly maintenance starts there with `cadence doctor`. An old workaround is a hypothesis to revalidate against current upstream releases and issues, not a permanent limitation.

Every image is pinned by digest and every model source by the SHA-256 of its weight blob, and the gate fails on drift; a native recipe's unpinned projector and metadata layers are the limit that remains ([architecture](docs/architecture.md#model-artifacts)). The audit each component needs and the version policy are in [architecture](docs/architecture.md#supply-chain).

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
```

The gate imports `ailocal`, so run it from that venv. `pipx install -e .` additionally puts the command on PATH. `pip install -e .` leaves `build/` and `src/ailocal.egg-info/` behind, ignored; `rm -rf build src/ailocal.egg-info` removes them, and the gate's root check ignores neither tracked residue nor an untracked file.

## Validate

```sh
ailocal check                  # the whole installation, one report
python3 tests/gate.py          # the regression gate
python3 tests/gate.py --full   # adds the client compatibility matrix; required before a release
```

The gate runs one suite per area — `policy`, `clients`, `install`, `audit`, `imagescan`, `ollama-patch`, `splash`, `completion`, `gateway`, `gateway-impl` and `model-room` (inside the proxy image), `guidance`, `research`, `artifacts`, `checks`, `tls`, `local_endpoint`, `remote`, `remote_failures`, `remote_install`, `remote_launch`, `remote_cli`, `opencode`, `measurement-contracts` — then the repository invariants. Each suite runs alone as `python3 tests/<name>.py`.

To test against scratch roots, set `AILOCAL_CONFIG`, `AILOCAL_CLIENTS`, `AILOCAL_STATE`, `AILOCAL_RUNTIMES`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `AILOCAL_VSCODE_USER`. Never point `HOME` elsewhere: a real CLI then looks for a login keychain there and macOS shows a dialog.

The gate refuses to run when the installed package or the generated files are stale, because the suites would then test code `ailocal start` never executes. Reinstall and start first.

ShellCheck is required and runs at `warning` severity; the gate fails without it (`brew install shellcheck`). `.zsh` is covered by `zsh -n` instead — ShellCheck does not implement zsh.

Pyright is required and runs in its default `standard` mode; the gate fails without it (`npm i -g pyright`, or point `AILOCAL_PYRIGHT` at one). `src` is checked against the venv running the gate and each bundled integration against its own provisioned runtime, with `tests/pyright-integrations.json`; the LiteLLM hooks import litellm from the proxy image, so only their missing-import reports are off (`[tool.pyright]` in `pyproject.toml`).

These suites are deliberately OUT of the gate because they take minutes, not seconds:

```sh
python3 tests/installed-runtime.py           # proves the wheel needs no checkout
python3 tests/measure_geometry.py [--quick]    # re-measures the numbers profiles cite
python3 tests/measure_cache.py [--quick|--tail N]  # is the KV prefix cache being reused?
./tests/artifact-routing.sh [runs]             # does a real model CALL the artifact tool?
```

When each out-of-gate suite must run, and how to read it, is in [docs/maintenance.md](docs/maintenance.md#out-of-gate-suites). Mermaid publishing is validated in-process; see [docs/architecture.md](docs/architecture.md#mermaid-validation).

## Install and runtime ordering

`deploy/` and `clients/` are read straight from the package, so editing them takes effect on the next `ailocal start`. Editing `profiles/` under `src/` changes only the SHIPPED DEFAULT; the live policy is the copy in the config root, which `ailocal install` preserves once you have edited it. `ailocal install --reset-config` takes the shipped defaults anyway, backing your versions up first — which is how you pick up a changed default after editing a profile by hand.

The runtime executes the INSTALLED package, so after changing anything under `src/ailocal/`:

```sh
pipx install --force .   # then
ailocal start
```

Both halves are required, in that order. `ailocal start` regenerates from the installed package, so starting first reverts the change; the gate refuses to run on this condition. A reinstall replaces the `deploy/litellm` directory bind-mounted into the container, which keeps the old inode and serves an empty mount while still reporting healthy, so `ailocal start` must follow to recreate it. `ailocal check` reports both states. Running the generator from the checkout (`PYTHONPATH=src python -m ailocal.generation`) is a check, not a fix.

## Generated state

FIVE roots. Each has ONE owner and ONE lifecycle, and `policy.py` is the only place any is resolved. Two default to the same directory; that does not make them the same root. The optional patched native runtime is installed software, not disposable generated state.

| Root | Override | Owner | Lifecycle |
|---|---|---|---|
| the package's `resources/` | `AILOCAL_DATA` | the distribution | immutable — Compose mounts it `:ro` |
| `~/.config/ailocal` | `AILOCAL_CONFIG` | **the operator** — `profiles/`, `.env.local` | preserved; a shipped default is replaced only while it still matches the digest recorded at install |
| `~/.config/ailocal` | `AILOCAL_CLIENTS` | **ailocal** — generated client config | disposable; rewritten on every `ailocal start` |
| `~/.local/state/ailocal` | `AILOCAL_STATE` | ailocal | disposable; between a removal and the next `ailocal clients`, `opencode-removed.json` holds the OpenCode settings to put back |
| `~/.local/share/ailocal/runtimes` | `AILOCAL_RUNTIMES` | ailocal | immutable versioned installs; teardown removes intact owned payloads and preserves modified/foreign files. The tested OpenCode is in `opencode/` beside it, and Splash, its draft model and llama-server are in `splash/`, `splash-draft/` and `llama/`. `weights/` holds the model files of roles that Ollama does not serve; nothing deletes them |

An override of the policy root must move policy and nothing else. Authored policy and generated client config share a directory and must never share a resolver.

Generated files are written straight into the home their consumer reads — no staging tree, no deploy-time copy. Each carries a `Generated by ailocal. Do not edit.` header naming its source. Deleting the state and client roots and re-running `ailocal start` must fully recover; deleting `profiles/` or `.env.local` does not, because those are authored.

For a full install, `ailocal start` is the only thing that regenerates, always before containers start, never against a mounted asset while the stack runs. Client-only setup and launch use separate connection and client roots and never start local services.

## The repository root

Only `src/`, `tests/`, `docs/` and project metadata. No generated artifact is ever tracked. A generated file at the root means a root has lost its owner — fix the resolver, not `.gitignore`.

## Invariants

- Never hand-edit or commit a generated file. Edit the profile.
- Chat backends follow the model-format rule in [docs/maintenance.md](docs/maintenance.md#model-format): originals, calibrated/QAT builds or MLX quantized on the Mac from pinned originals; MLX where a recorded same-model comparison on the same Mac proves it, GGUF otherwise.
- Every model selection is one structured Ollama identity, `<family>:<size>[-unrestricted][-calibrated][-it][-base][-qat][-mtp]`, never `:latest`, never a repository URL and never a quantization token (the source hash pins that); a library tag whose own name carries one is imported natively under the structured name, and every native import drops the pull's own manifest so `ollama list` shows one name per selection. `policy.selection_name_error` owns the rule; `tests/policy.py` enforces it ([architecture](docs/architecture.md#model-names)).
- One capability is one `model_list` entry named `ailocal-<capability>`, never a raw model tag.
- Geometry is derived, never restated: `num_ctx = context_input + max_output`, `num_predict = max_output`, `max_input_tokens = context_input`.
- Claude Code's process-wide context and output variables are projected from the launch-default role. They cannot describe the smaller background slots; `settings.json` lists those limits rather than implying parity.
- ailocal stores no conversation history and never summarises or rewrites a client's history. One exception, in the request to the model only: when a backend named in the registry's `repeat_notice` has repeated a tool call, or a cycle of calls, 20 times with nothing new in between, it gets the first run and the last, marked with the count, and every step whose text was not said before. Delegation stores only session identity and permission bindings; native clients own transcripts. See [architecture](docs/architecture.md#context-and-compaction).
- ailocal provisions inference and bundled runtime integrations inside roots it owns, plus its explicitly configured VS Code/Copilot provider, its OpenCode provider, one more per gateway in `AILOCAL_PEERS`, and bundled MCP entries. It creates `~/.config/opencode/opencode.json` when OpenCode has no settings, and changes existing ones only on `ailocal clients opencode`. It never writes hosted Claude or Codex roots. Public documentation MCPs are Cadence's, which registers them in hosted and local roots alike.
- ailocal installs no language server. It enables the official plugin for a server already on PATH, in its own root only.
- Codex research MCP dispatch is measured on Codex 0.163.0 through the local proxy. Other MCP servers require their own evidence before registration.
- Python is standard library only.
- Full-install ports bind `127.0.0.1`; the one exception is the TLS sidecar on the private address `ailocal bind` validated ([019](docs/decisions.md#019-off-loopback-the-proxy-is-reached-only-through-a-tls-sidecar)). Plain HTTP never leaves loopback. Never commit secrets.

## Change discipline

Edit the canonical source, never a derived file. Run the smallest relevant check, then `python3 tests/gate.py` before committing. Update `README.md` only when public behaviour changes.

Commits carry one identity — the configured human author — with no assistant attribution trailers or session identifiers. Never push without asking.

Releases follow [maintenance](docs/maintenance.md#releasing): from v0.9.0 the published interface is a contract, and a tag lands only on a commit whose built artifact was tested.

## Markdown formatting

Write Markdown for rendered readers, not 80-column terminals. One paragraph per source line; do not hard-wrap prose. Wrap code, commands, tables and lists only where their syntax requires it.
