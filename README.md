# ailocal

Run Claude Code, Codex CLI and VS Code Copilot Chat against local models on your Mac. ailocal serves models through Ollama behind an OpenAI- and Anthropic-compatible proxy on `127.0.0.1:4000`, picks models that fit your memory, verifies every download against a pinned hash, and configures each supported client it finds. Nothing leaves your machine unless the agent searches the web or a public documentation service.

**Full-install requirements:** macOS on Apple Silicon, 16 GB unified memory, [Homebrew](https://brew.sh). Allow 10–55 GB for models, depending on tier. Client-only mode does not install or size local models.

## Connect to an existing gateway

Client-only mode is introduced in the unreleased v0.18.0 worktree; the published v0.17.4 install command below does not provide it. Install a built v0.18.0 wheel into a separate virtual environment before using these commands.

Client-only mode configures a Mac to use an existing HTTPS LiteLLM gateway without installing Docker, Ollama, models, or a local proxy. The gateway must advertise `ailocal-primary` and its model geometry through `/v1/models` and `/model/info`. Use a DNS name covered by the server certificate. A pfSense-issued public CA bundle can be supplied with `--ca-file`; no system trust changes are needed.

```bash
# Use separate roots when this Mac already has a full local installation.
export AILOCAL_STATE="$HOME/.local/state/ailocal-client"
export AILOCAL_CLIENTS="$HOME/.config/ailocal-client"
ailocal install --client-only --endpoint https://ai.example.net:4443 --ca-file /path/to/public-ca.pem
ailocal clients codex claude opencode
ailocal check
export PATH="$AILOCAL_CLIENTS/remote/bin:$PATH"
command codex-local
command claude-local
command opencode-local
```

Omit `--ca-file` when the gateway certificate verifies with the client runtime's default trust. Setup reads the gateway key at a hidden prompt or from stdin; do not put it in command arguments. Re-run setup with the key to rotate it. A changed CA bundle requires explicitly selecting the bundle again. `command` bypasses existing same-named shell functions on a Mac that also has local launchers. `ailocal teardown` removes the client-only credential and unmodified owned files; existing local services are not touched. See the [client-only guide](docs/guide.md#client-only-mode) for version boundaries and migration details.

## Install

```bash
brew install --cask docker-desktop ollama-binary     # open Docker Desktop once afterwards
brew install pipx ripgrep trivy cosign                # cosign is recommended, the rest required
brew install --cask claude-code codex visual-studio-code   # any you want; open VS Code once
pipx install git+https://github.com/DevelopSolutionsLLC/ailocal.git@v0.17.4
ailocal install
ailocal check                                        # success: CHECK: OK on the last line
```

`ailocal install` asks before touching client configuration, is safe to re-run, and refuses while `/Applications/Ollama.app` exists. Optional language servers for Claude Code are in the [guide](docs/guide.md#what-a-local-session-gets).

## Use

```bash
claude-local        # Claude Code against your local models (open a new terminal first)
codex-local         # Codex CLI against your local models
opencode-local      # OpenCode against your local models
```

**VS Code** keeps API keys where no other program can write them, so paste the key once:

1. `sed -n 's/^LITELLM_MASTER_KEY=//p' "${AILOCAL_STATE:-$HOME/.local/state/ailocal}/env" | pbcopy`
2. In Copilot Chat: model picker → **Manage Language Models** → **ailocal**.
3. Paste the key; the `ailocal-*` models appear immediately. Clear the clipboard when finished.

| Command | Does |
|---|---|
| `ailocal install` | set up or repair everything; `--upgrade-models` adopts new shipped models, `--reset-config` takes all shipped defaults |
| `ailocal start` / `stop` | bring the models and proxy up or down |
| `ailocal status` | what is loaded now |
| `ailocal check` | verify the whole installation end to end |
| `ailocal clients` | configure clients installed later; `--remove` reverses it |
| `ailocal profile use <tier>` | override the detected tier, then `ailocal start` |
| `ailocal bind lan` / `local` | expose the proxy on the LAN over TLS only, or not (default `local`) |
| `ailocal key set` | set the master key from stdin, to share one key across Macs |
| `ailocal models require <tag>` | pull a model an app needs; `--digest` pins its build |
| `ailocal docker check` / `apply` / `restore` | compare or apply ailocal's Docker Desktop settings |
| `ailocal update --json` / `ailocal audit` | newer pinned-image candidates / advisories against the pins |
| `ailocal teardown` | remove ailocal, keeping models and profiles |

| Memory | Main model | Context window | Models on disk |
|---|---|---|---|
| 16 GB | `qwen3.5:4b-mtp` | 96K | ~10 GB |
| 32 GB | `qwen3.5:9b-calibrated-mtp` | 160K | ~15 GB |
| 64 GB | `gemma4:26b-qat-mtp` | 192K | ~37 GB |
| 128 GB | `gemma4:26b-qat-mtp` | 256K | ~37 GB |

## Documentation

- [docs/guide.md](docs/guide.md): clients, VS Code, profiles, variables, pinning, removal, troubleshooting
- [docs/architecture.md](docs/architecture.md): how it works, what an install writes, security
- [docs/maintenance.md](docs/maintenance.md): keeping the stack current, model rules, the model audit, releasing
- [docs/decisions.md](docs/decisions.md): the design decisions and the alternatives rejected
- [AGENTS.md](AGENTS.md): developing ailocal · [CHANGELOG.md](CHANGELOG.md): what changed

## License

Apache-2.0, see [LICENSE](LICENSE). Maintained by Victor T. Chevalier for DevelopSolutions, LLC.
