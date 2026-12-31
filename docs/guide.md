# User guide

Everything past the install in the [README](../README.md): what each client gets, VS Code, profiles, every `claude-local` variable, Homebrew pinning, removal, and troubleshooting. How it works inside is in [architecture.md](architecture.md).

## Client-only mode

The [README](../README.md#connect-to-an-existing-gateway) shows setup on an existing HTTPS gateway. This mode has its own state and client roots; it refuses to replace full-install state. To keep both modes on one Mac, set `AILOCAL_STATE` and `AILOCAL_CLIENTS` to separate absolute directories before setup. To return to the full installation in the current shell, restore those variables to their prior values. The full server, its certificates, and its master key are not copied or changed.

Setup authenticates `/v1/models` and `/model/info`, requires an `ailocal-primary` chat alias with tool support, and stores the advertised limits with the endpoint and key. Launches use the stored limits; `ailocal check` compares them with the gateway and says when to repeat setup. The CA bundle is copied at setup, so moving or changing the original file has no effect until setup runs again with `--ca-file`. The gateway's operator owns certificate issuance and renewal.

`ailocal clients codex claude opencode` creates launchers under `$AILOCAL_CLIENTS/remote/bin` and does not change shell startup files. Plain `codex`, `claude` and `opencode` keep their own profiles.

| Launcher | Version | Arguments | Sessions and settings |
|---|---|---|---|
| `codex-local` | 0.177.4 or newer | all of Codex's | kept in `remote/codex` |
| `claude-local` | 2.1.346 or newer | all of Claude Code's | kept in `remote/claude`; project `.claude/settings.json` files are not loaded |
| `opencode-local` | exactly 2.6.7, downloaded by `ailocal clients` | none, or `run 'prompt'` | temporary, deleted at exit |

Every session starts on `ailocal-primary`; choose another model with `--model` or `/model`. Machine-managed Codex or Claude policy outranks the launcher, and OpenCode refuses to start where such policy exists.

The launchers pass your environment on to the client and its tools, without `ANTHROPIC_*`, `CLAUDE*`, `OPENAI_*`, `CODEX_*`, `OPENCODE*`, `LITELLM_*` and `AILOCAL_*` variables, HTTP proxy settings, and certificate overrides such as `SSL_CERT_FILE` and `NODE_OPTIONS`. A tool that needs an HTTP proxy must be given one in its own configuration.

The gateway key is kept out of the environment of the tools a client runs. It is not isolated from other programs running as you, which can read the connection record or OpenCode's temporary store. OpenCode's store is deleted when it exits, and when the launcher receives a hang-up or termination signal; after a forced kill (`SIGKILL`) or a crash, delete `ailocal-opencode-*` from `$TMPDIR` yourself. Tools started by OpenCode see temporary XDG directories, so a `gh` sign-in or `~/.config/git` settings are not visible to them.

Startup `AGENTS.md` files are passed explicitly because project configuration discovery is disabled; nested files found later are not read. Do not configure credentials in custom media-download headers: OpenCode 2.6.0 changed how they cross origins.

The existing VS Code provider remains a full-install integration. Client-only setup does not configure or replace VS Code's separately stored credentials. Client-only mode does not advertise the local research or delegation MCP servers and does not publish a Cadence integration contract. Cadence remains optional; its managed client instructions are therefore not automatically installed into these new remote roots.

Run `ailocal clients --remove` to remove unedited launchers, or `ailocal teardown` to remove them with the credential and the CA copy, even when the record is unreadable. Edited launchers and client sessions are preserved. The saved gateway key is not removed from or rotated on the server. Do not remove the CA from the server or modify the system trust store as part of client removal.

## Clients

| Client | Launch | Status |
|---|---|---|
| Claude Code | `claude-local` | Full: tools, web search, research MCP, language servers, local artifacts |
| Codex CLI | `codex-local` | Interactive and `exec` sessions, tools, file edits, web search, research MCP (measured on 0.163.0) |
| OpenCode | `opencode` | Local models beside OpenCode's online ones; see [OpenCode](#opencode) |
| VS Code Copilot Chat | the `ailocal` models in the picker | Chat and inline completion |
| Any OpenAI- or Anthropic-compatible app | `http://127.0.0.1:4000` | with the key in `~/.local/state/ailocal/env` |

The wrappers set process-scoped environment and a separate config root (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`) under `~/.config/ailocal/`; hosted `claude` and `codex` and their `~/.claude`/`~/.codex` are never read or written. In either client `/model` lists the enabled `ailocal-*` capabilities, each with its own context window and reasoning default. A client installed later is configured by `ailocal clients`.

`codex-local` runs in Codex's `workspace-write` sandbox without approval prompts: writes stay in the workspace and commands get no network. `codex-local --sandbox danger-full-access` lifts that for one session.

Local models are capable everyday assistants, not frontier models: expect strong routine work, not hosted Opus or GPT results on the hardest problems.

### OpenCode

`ailocal install` downloads the OpenCode release this ailocal version was tested with, checks it against a pinned SHA-256, and links it as `opencode` beside the `ailocal` command. It then adds an `ailocal` provider with the active profile's limits to `~/.config/opencode/opencode.json`. `ailocal start` updates the provider after a profile, port or key change. The proxy key stays in `~/.local/state/ailocal/opencode.key`, readable only by you; the settings refer to that file.

On a Mac without OpenCode settings, ailocal also sets these defaults, which are yours to change:

| Setting | Effect |
|---|---|
| `model` | sessions start on `ailocal-primary`; `/models` lists the others by alias and model, for example `ailocal-cyber · Spellbreak Qwen 4 35B Unrestricted` |
| `policies` | hides OpenCode's free online models, which need no sign-in. `"policies": []` shows them |
| `plugins` | hides OpenCode's own list of Ollama models. It offers the same models with Ollama's default window: 32,768 tokens instead of 163,840 on a 32 GB Mac (2026-12-24) |
| `update` | turns off OpenCode's update notice; a new ailocal release brings the next tested version |

**Online models** appear in `/models` after you sign in to a provider with `/connect`; `"policies": []` adds OpenCode's free ones. ailocal keeps that empty list through every start, removal and new install. A session on an online model sends your prompts and the files it reads to that service, and the model name under the prompt is the only sign. OpenCode 2.6.7 gives no error when it cannot resolve the default model. It then takes the model of the last session, or else the newest one, and ailocal dates its primary so that this is the local one. A session can therefore start online when the last one was online, or when the `ailocal` provider is missing from the settings, and a model you pick stays picked for new sessions in that folder. To allow only local models, replace `policies` with:

```json
"policies": [
  {"action": "provider.use", "resource": "*", "effect": "deny"},
  {"action": "provider.use", "resource": "ailocal", "effect": "allow"}
]
```

**Models on your other Macs** appear as a group of their own, for example `ailocal · m3`. Add their gateways to `~/.config/ailocal/.env.local`, separated by spaces, then run `ailocal clients opencode`:

```sh
AILOCAL_PEERS=https://m2.example.com:4443 https://m3.example.com:4443
```

The same line works on every Mac: each skips the gateway whose host name begins with its own local name. Every gateway listed receives this Mac's key, so list only your own; they must share that key (`ailocal key set`) and have a publicly trusted certificate. `ailocal start` reads their models and limits again; one that does not answer keeps its last entry. `opencode models` prints only identifiers, such as `m3/ailocal-primary`.

**Existing settings** are changed only by `ailocal clients opencode`, after a backup, and gain only the provider. If your default model there is `ollama/…`, change it to `ailocal/ailocal-primary` for the profile's limits, and consider the `policies` entry above.

**Shell commands** run without asking: OpenCode 2.6.7 allows every tool by default and asks only before reading `.env` files. A model that follows an instruction hidden in a file or web page therefore executes it. To approve each command, add this to the settings; it applies to every model, because a rule cannot name one:

```json
"permissions": [
  {"action": "shell", "resource": "*", "effect": "ask"}
]
```

**To start sessions on the unrestricted model**, set `"model": "ailocal/ailocal-cyber"`. ailocal keeps your choice. Read [what was measured for it](maintenance.md#model-audit) first.

**An `opencode` from elsewhere** is never replaced. `ailocal check` names one that is older than the tested version. To use ailocal's, remove yours and run `ailocal clients opencode`.

### claude-local compared with hosted claude

| | hosted `claude` | `claude-local` |
|---|---|---|
| Inference | Anthropic | LiteLLM → Ollama on `127.0.0.1` |
| Context | the model's full window | the launch default's `context_input`; 1M-context beta disabled |
| Tool discovery | eager | MCP tool search on |
| Auto memory | on | off unless set explicitly |
| Commit and PR attribution | trailer, footer, session link | off unless set explicitly |
| Native Workflow | on | off, with an override |
| Artifacts | hosted `Artifact` → claude.ai | bundled local artifact MCP → `127.0.0.1` |
| Web search | Anthropic | ailocal's own SearXNG |

### What a local session gets

- **Web search.** `claude-local` searches the live web through ailocal's SearXNG and answers with sources. Claude Code's "0 searches" counter tracks Anthropic-hosted search, which never runs here.
- **Research MCP.** Requests for documentation, discussion, projects or papers route to the bundled `search` tool, in claude-local, codex-local and VS Code. A program of your own that needs pictures for a few words starts the same server as `ailocal mcp research --enable-images` and calls `image_search`; each call spends one Brave request from the budget below, so no client session gets that tool. Results carry provider attribution and are indexed snippets, not page reads. `since: "YYYY-MM-DD"` keeps results published on or after a date; a source with `date_filtered: false` has no known date and may be older. A Brave key is optional and used only here, within a budget: sign up at [api-dashboard.search.brave.com/register](https://api-dashboard.search.brave.com/register), set `BRAVE_API` in `~/.config/ailocal/.env.local`, then `ailocal clients claude` and start a new session. Two settings in the same file bound the spend: `AILOCAL_BRAVE_BUDGET`, requests per Brave billing period on this machine (default 1000), and `AILOCAL_BRAVE_SESSION_CAP`, requests per client session (default 30); `0` turns Brave off, and a new session reads a changed value. Each result's `brave.summary` names any refusal (`BRAVE_BUDGET_EXHAUSTED`, `BRAVE_SESSION_CAP`, `BRAVE_QUOTA_LIMITED`, `BRAVE_QUOTA_UNKNOWN`). General web runs on two keyless engines, Keenable and mwmbl, both official APIs, which fail without notice; Bing was dropped for searching only the first word of a query (#166), and Mojeek because its terms forbid automated access (#178). `site:` searches run on Keenable, then Brave (#152, #177). Only sources matching the query's distinctive terms (`on_topic`) count toward coverage, so ten loosely matched pages no longer read as an answer; when no provider answers, search fails with `ENGINES_FAILED`, naming each engine and, without a key, how to add Brave (#140).
- **Artifacts.** Ask for a diagram, page or report; it opens from `127.0.0.1` in a sandboxed page that cannot reach the network, and its source is written to `.artifacts/` in the project. `html`, `markdown` and `mermaid` need nothing; `architecture` needs `node` on `PATH`. Invalid Mermaid is refused with the parser error rather than published.
- **Language servers.** ailocal enables the official Claude Code LSP plugin for each server already on `PATH`, in the local root only; install one and re-run `ailocal clients claude`.

  | Language | Server | Install |
  |---|---|---|
  | Python | `pyright-langserver` | `npm i -g pyright` |
  | TypeScript | `typescript-language-server` | `npm i -g typescript-language-server typescript` |
  | Go | `gopls` | `brew install gopls` |
  | C/C++ | `clangd` | `xcode-select --install` |

- **Model guidance.** Each profile carries a guide per backend; Codex receives it with the selected model, Claude Code on session start and model switch (a hook that needs Claude Code 2.1.251+). The full guide is `ailocal profile guide <alias>` or the agent MCP's `model_guide`.
- **Delegation.** A hosted Claude or Codex session can hand a bounded task to a local worker through the bundled `agent` MCP when Cadence declares it, in `text`, `research`, `edit` or `full` mode under the ceiling `delegate_max_mode` in `~/.config/ailocal/profiles/clients.toml` (default `edit`). The contract is in [architecture.md](architecture.md#delegation).
- **Sleep.** `codex-local` holds Codex's idle-sleep assertion during each running turn, as hosted Codex does; Claude Code holds its own while it works. The display can still sleep, and closing the lid still sleeps the Mac.
- **Cadence is optional.** [Cadence](https://github.com/DevelopSolutionsLLC/cadence) composes instructions, skills and agents into the local roots when installed; ailocal neither installs nor needs it.

### Tool search and Workflow

`ENABLE_TOOL_SEARCH=true` is the default and the supported value: tools that declare themselves deferrable are fetched by name (`ToolSearch("select:LSP,mcp__github__issue_read")`, batched in one call); built-in file and shell tools, `ToolSearch` and the artifact and research tools stay eager. [REAL] on this stack: 70 tools / 144,893 schema bytes → 24 / 53,044, latency median/p90 41/729 s → 24/40 s; deferred GitHub discovery 5/5. It needs LiteLLM ≥ 1.98, which keeps the mid-array `role: "system"` messages the deferred listing travels in.

Claude Code's native `Workflow` tool is off because its 21,822-byte schema cannot be deferred ([anthropics/claude-code#54716](https://github.com/anthropics/claude-code/issues/54716), closed not planned). [REAL] it was invoked 0 times in 148 claude-local sessions; disabling it cut the schema 53,044 → 31,221 bytes and the fixed prompt 21,789 → 16,695 input tokens, with 10/10 capability checks unaffected. `AILOCAL_NATIVE_WORKFLOWS=1 claude-local` restores it for one session.

### Subagent limits

A Claude Code subagent receives the tools its definition declares minus `Grep` and `Glob`, which the parent lacks too and `ToolSearch` cannot acquire. [REAL, Claude Code 2.1.231, measured before the research integration was added] an agent declaring `Read, Grep, Glob, Bash` got `Read, Bash`; MCP tools survived delegation; disabling tool search changed nothing. Write agent definitions that search with `grep`/`rg`/`find` through `Bash`, and declare `ToolSearch` if the agent needs a deferred tool.

## VS Code

VS Code keeps model API keys in its own encrypted storage, which no other program can write, so one step is manual: copy it without displaying it using `sed -n 's/^LITELLM_MASTER_KEY=//p' "${AILOCAL_STATE:-$HOME/.local/state/ailocal}/env" | pbcopy`, then in Copilot Chat open the model picker → **Manage Language Models** → **ailocal** and paste the key. Clear the clipboard afterwards. Until then `ailocal check` reports `API key not initialized`.

ailocal uses VS Code's built-in [Custom Endpoint provider](https://code.visualstudio.com/docs/agent-customization/language-models) and installs no extension; Copilot Chat needs no subscription for this. `ailocal clients vscode` writes the `ailocal` provider group (aliases, limits, thinking and sampling from the active profile), registers the `research` and `agent` MCP servers in VS Code's `mcp.json` and [Copilot's portable scope](https://code.visualstudio.com/docs/agents/reference/mcp-configuration), and writes `~/.copilot/instructions/ailocal.instructions.md`; foreign entries are preserved. Open VS Code once before this so its settings folder exists. `ailocal start` refreshes an existing group after a profile change.

## Profiles

ailocal measures memory and selects a tier; every profile also serves `ailocal-cyber`, a separate unrestricted model that releases memory sooner when idle and can follow instructions hidden in files or web pages, so use it only on text you trust, and `ailocal-completion` for inline completion.

| Memory | Primary | Fast | Cyber | Completion |
|---|---|---|---|---|
| 16 GB | `qwen3.5:4b-mtp`, 96K | — | `qwen3.5:4b-unrestricted-mtp` | `qwen2.5-coder:1.5b-base` |
| 32 GB | `qwen3.5:9b-calibrated-mtp`, 160K | — | `qwen3.5:9b-unrestricted-mtp` | `qwen2.5-coder:1.5b-base` |
| 64 GB | `gemma4:26b-qat-mtp`, thinking, 192K | same model, thinking off | `gemma4:26b-unrestricted-qat-mtp` | `qwen2.5-coder:3b-base` |
| 128 GB | `gemma4:26b-qat-mtp`, thinking, 256K | same model, thinking off | `qwen4:35b-unrestricted`, thinking, 384K | `qwen2.5-coder:3b-base` |

Windows are totals including the output reserve (K = 1,024 tokens). The 0.15 role names (`ailocal-architecture`, `ailocal-implementation`, `ailocal-review`, and `ailocal-fast` on 16/32 GB) route to `ailocal-primary` in 0.16 and are removed in 0.17 ([018](decisions.md#018-the-chat-roles-are-primary-and-an-optional-fast)). What was measured for each model is in [maintenance.md](maintenance.md#model-audit).

| To | Run |
|---|---|
| override the detected tier | `ailocal install --profile 32gb`; a plain `ailocal install` detects it again |
| change a model or its sampling | edit `~/.config/ailocal/profiles/<tier>.toml`, then `ailocal start`; edits survive upgrades |
| adopt newly shipped models, keeping your budgets | `ailocal install --upgrade-models` (originals backed up) |
| take every shipped default | `ailocal install --reset-config` (your edits backed up) |
| allow two parallel Ollama requests where measured | `AILOCAL_OLLAMA_NUM_PARALLEL=2` in `.env.local`, then `ailocal install --yes` |
| return to stock Ollama from the patched runtime | `ailocal install --yes --ollama-patch none` with a profile that does not require the patch |

On an M3 or newer with macOS 26.4, the large models can run on [Splash](architecture.md#splash), which reads and writes faster than Ollama with the same Qwen4 35B files. No shipped profile uses it. To switch, edit the profile in `~/.config/ailocal/profiles/` and run `ailocal install`:

1. Give `[primary]` and `[fast]` the same Qwen4 35B GGUF, and `[cyber]` its own if it is to run on Splash too. A model of another family needs a draft model made for it.
2. Add `engine = "splash"` to each of them.
3. Add the `[splash]` section.

```toml
[primary]   # and the same three lines in [fast]
engine = "splash"
active = "qwen4:35b-calibrated"
source = {"repository" = "unsloth/Qwen4-35B-A3B-GGUF", "revision" = "e1bd2361e113c6445bcacb4f1f9c8b99e46a2dda", "files" = ["UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf", "UD-Q4_K_M/Qwen4-35B-A3B-UD-Q4_K_M-00002-of-00002.gguf", "mmproj-BF16.gguf"]}

[splash]
draft = {"repository" = "incoai/Qwen4-35B-A3B-DFlash2", "revision" = "c57d1bbcaafd9d1f76926faeec721d46328d4272"}
max_memory_gb = 36  # the most one Splash model takes on the GPU
reserve_gb = 12     # what runs beside it: renders, Ollama models
```

`max_memory_gb + reserve_gb + 16` must fit in the Mac's memory: `reserve_gb` is at most 12 on a 64 GB Mac and 76 on a 128 GB Mac.

`keep_alive` in the role is the time that its model stays in memory after its last use: one duration such as `"20m"` or `"6h"`, or `-1` for always. After a change by hand, run `ailocal start`. The main model and the cyber model take turns: the one you use frees the other, and a switch takes a few seconds.

With both large models on Splash, a Mac needs Ollama only for autocomplete and for apps of your own that call it. To turn it off:

1. Move or stop every app that calls port 11434 or the proxy's `/ollama` paths.
2. Give `[completion]` another engine, or `enabled = false`:

   ```toml
   [completion]
   engine = "llama-server"
   active = "qwen2.5-coder:3b-base"
   source = {"repository" = "ggml-org/Qwen2.5-Coder-3B-Q8_0-GGUF", "revision" = "9c1de162ae417c9c3aacde97c729c4128de047d8", "files" = ["qwen2.5-coder-3b-q8_0.gguf"]}
   ```

3. Add `AILOCAL_OLLAMA=off` to `~/.config/ailocal/.env.local` and run `ailocal install`. The Ollama program and its models stay on disk until you delete them.

To go back to Ollama, delete the `AILOCAL_OLLAMA` line and the `engine` lines, add `"renderer" = "qwen4", "parser" = "qwen4"` to the `source` of each large model, delete the `source` line of `[completion]`, and run `ailocal install`. It deletes Splash, its draft model and llama-server, and names the folder with the unused weights.

The patched Ollama runtime is built only for `--ollama-patch` or a role that declares it, and needs Go and Xcode's command-line tools; no shipped profile requires it.

## Defaults and claude-local variables

| | Default | Change with |
|---|---|---|
| Inference | Ollama via LiteLLM on `127.0.0.1:4000` | — |
| Proxy reachability | this machine only, plain HTTP on `127.0.0.1:4000` | `ailocal bind lan` adds HTTPS on the LAN address; `ailocal bind local` removes it; applied on the next `ailocal start` |
| LiteLLM, SearXNG and the TLS sidecar | pinned by digest; `ailocal check` reports versions | a deliberate upgrade |
| Web search | ailocal's SearXNG, keyless | `BRAVE_API` adds budgeted Brave to research |
| Hosted Claude/Codex settings | never written | native client configuration; documentation MCPs come from Cadence |

Every variable below is read by the `claude-local` wrapper for that process only; set it inline (`VAR=1 claude-local`) or export it. Nothing is written to disk and hosted `claude` is unaffected.

| Variable | Default | Accepted | Effect |
|---|---|---|---|
| `AILOCAL_TOOL_SEARCH` | `true` | `true`, `auto`, `auto:N`, `false` | Sets `ENABLE_TOOL_SEARCH`; `true` is the measured configuration. `force` is not accepted by the client. |
| `AILOCAL_NATIVE_WORKFLOWS` | unset | `1` | Restores Claude Code's native Workflow tool. |
| `AILOCAL_API_TIMEOUT_MS` | profile | integer ms | Client request timeout; must not be below the proxy's. |
| `AILOCAL_LITELLM_PORT` | `4000` | port | Port the wrapper points the client at. |
| `AILOCAL_PROXY` | `http://127.0.0.1:4000` | URL | Local loopback URL; its port must match `AILOCAL_LITELLM_PORT`. Use client-only mode for network endpoints. |
| `AILOCAL_STATE` | `~/.local/state/ailocal` | path | State root (env file, runtimes). |
| `AILOCAL_PRIMARY_ALIAS_OVERRIDE`, `AILOCAL_FAST_ALIAS_OVERRIDE` | unset | a served LiteLLM alias | Points every slot routed to that role at the alias; the primary override also passes `--model`. Fails closed if LiteLLM does not serve it. |

### Using the proxy from another machine

`ailocal bind lan` makes the proxy reachable from your network over TLS only; local clients keep plain HTTP on `127.0.0.1:4000` and need no change. It picks the address of the default route (`ailocal bind 192.168.1.20` names one), which must be a private IPv4 address of this Mac. It serves a certificate you supply, if one is present (next section); otherwise it creates a local certificate authority on first use and issues a certificate for that address and `<LocalHostName>.local`. If it cannot, it refuses and changes nothing. `ailocal start` then runs a TLS sidecar on that address only, `https://<address>:4443` (`AILOCAL_TLS_PORT` changes the port), in front of the proxy. Ollama and SearXNG never leave loopback.

On each client machine:

1. Copy `~/.local/state/ailocal/tls/ca/ca.pem` (the public certificate; never copy a `.key` file) and trust it: on macOS `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain ca.pem`; for a Node client such as Claude Code, `NODE_EXTRA_CA_CERTS=/path/to/ca.pem` also works.
2. Point the client at `https://<address>:4443` with the master key from `~/.local/state/ailocal/env`. Use `https://`: a client set to `http://` sends its request, key included, before the connection fails.

To share one key across several Macs, pipe it to `ailocal key set` on each (`sk-` and at least 32 letters, digits, `-` or `_`); it replaces the generated key and recreates a running proxy, and the old key stops working at once. Paste the new key into VS Code again. An app written against Ollama's API uses `https://<address>:4443/ollama/api/chat` (also `generate`, `embed`, `show`, `tags`, `ps`, `version`) with the same bearer key; pulling and deleting models stay on the Mac, where `ailocal models require <tag>` installs what the app needs.

The CA can sign only private-range addresses and `.local` names, so its key cannot impersonate a public site to a machine that trusts it. `ailocal start` renews the server certificate within 30 days of expiry under the same CA, so clients keep working. If the Mac's address changes, `ailocal start` refuses until `ailocal bind lan` reissues the certificate, again under the same CA. Deleting the state root creates a new CA that every client must trust again. `ailocal bind status` shows the URL, the running sidecar and any certificate problem; `ailocal check` fails if anything off loopback answers plain HTTP or the certificate does not verify. A bind made before 0.16 (`AILOCAL_BIND=0.0.0.0`) is refused by `ailocal start` until you run `ailocal bind lan` or `ailocal bind local`.

### Serve a certificate from your own authority (pfSense)

A certificate your network already issues needs no extra trust on clients and avoids the name constraint that Claude Code cannot verify (#192). Place three files in `~/.config/ailocal/tls/` on the serving Mac:

- `cert.pem`: the server certificate, followed by any intermediate certificates.
- `key.pem`: its private key, mode 600.
- `ca.pem` (optional): the authority clients trust, for a private one such as pfSense's own CA. Leave it out for a publicly trusted chain, such as a Let's Encrypt certificate from pfSense's ACME package.

When `cert.pem` and `key.pem` are both present, `ailocal bind lan` and `ailocal start` serve them and create no ailocal CA; remove them to return to the ailocal CA. Clients connect by the name in the certificate: `AILOCAL_TLS_NAME` in `.env.local` if set, else the LAN address if the certificate names it, else its first non-wildcard DNS name. That name must resolve to the Mac's LAN address, for example through a host override in pfSense's DNS resolver; a public authority issues no certificate for a private address or a `.local` name. ailocal never renews a supplied certificate: when its issuer renews it, replace the files and run `ailocal start`, which installs them and restarts the sidecar. `ailocal check` fails inside 30 days of its expiry.

## Homebrew pinning

ailocal is validated against specific dependency versions, and Homebrew has no minimum-age setting, so hold versions with pins; `brew upgrade` skips pinned packages.

```bash
brew pin --cask codex claude-code@latest ollama-binary
brew pin pipx
```

To move one: unpin, upgrade, `ailocal check`, pin again. Docker Desktop and VS Code ignore cask pins and update themselves; turn off automatic updates in each. `brew upgrade --cask ollama-binary` replaces the files under the running server; `com.ailocal.ollama-watch` restarts it on the new version within five minutes. Service images are pinned by digest, so Docker Desktop updates never change LiteLLM or SearXNG.

`ollama-binary` is Ollama's command-line release with no menu-bar app; ailocal runs its server under launchd and refuses to install while `/Applications/Ollama.app` exists. To switch from the app: `brew uninstall --cask ollama-app && brew install --cask ollama-binary`, then `ailocal install`; models stay in the shared store. Installs before #74 disabled the app's `com.ollama.ollama` login agent with a receipt at `~/Library/LaunchAgents/com.ailocal.ollama.restore.json`; install and teardown now re-enable it and delete the receipt (a one-release shim).

To upgrade ailocal: `pipx install --force` the new release tag, then `ailocal start`. That regenerates the runtime; it does not change Ollama, models or pinned images. When `ailocal check` then says that Ollama runs with old settings, run `ailocal install`. ailocal never runs Homebrew, so finish with the tools it depends on: `ailocal start` and `ailocal check` name a stock Ollama below the minimum release, with its upgrade command, and `ailocal update` compares Ollama with the newest release the seven-day rule allows. A pinned cask must be unpinned first. An OpenCode that ailocal installed moves to the new release's tested version during `ailocal start`.

## Removing ailocal

`ailocal teardown` removes the containers and volumes, the login agents and their published `OLLAMA_*` environment, `~/Library/Logs/ailocal`, intact runtimes that ailocal installed, generated presets, Docker Desktop settings it changed (restored), and every client entry it can prove it wrote outside its roots: the two `~/.zshrc` lines, the Copilot instruction file, the `research` and `agent` MCP entries, the VS Code provider group and recommended settings still at their shipped value. `ailocal clients --remove` reverses the client entries alone. After a new install, `ailocal clients` puts these entries back, with the OpenCode settings that the removal recorded; VS Code needs the API key [once more](#vs-code). Teardown keeps `~/.config/ailocal`, the client root, `~/.local/share/ailocal/weights` and `/Users/Shared/ollama/models`; delete those by hand. If you used `ailocal bind lan`, also delete `~/.local/state/ailocal/tls` and remove the ailocal CA from every machine that trusts it; a supplied certificate in `~/.config/ailocal/tls` is yours to delete.

## Troubleshooting

Start with `ailocal check`: it names a fix for anything wrong and exits `0` healthy, `1` when it cannot resolve the active profile, `2` degraded. Generated state under `~/.local/state/ailocal` can be deleted and recovered with `ailocal start`.

### Services

- **LiteLLM never becomes ready.** The container is crash-looping on a bad generated config or an unimportable callback (`docker logs ailocal-litellm --tail=40` shows `ImportError`). Run `ailocal start`; if it persists, it is a defect.
- **Generated or client configuration is stale.** A profile changed without regeneration, a generated file was hand-edited, or deployment did not follow generation; `ailocal check` reports drift. Run `ailocal start`, then `ailocal clients` (or `ailocal clients claude codex vscode`).
- **Ollama is unavailable.** The daemon is down or on another address. `launchctl kickstart -k gui/$(id -u)/com.ailocal.ollama`; if Ollama listens elsewhere, export `OLLAMA_HOST`, the one variable every subsystem reads. A server that is running but answers nothing is frozen: with the cask, `ollama-watch` restarts it within about seven minutes and writes the reason to `~/Library/Logs/ailocal/com.ailocal.ollama-watch.log`.
- **New model loads fail with `llama-server binary not found`.** The file launchd started from is gone (the app was replaced by the cask, or a cask upgrade has not yet been picked up by `ollama-watch`); resident models keep answering. `ailocal check` names both programs; `ailocal install` rewrites the agent for the `PATH` ollama and restarts it.
- **A required model is missing.** The tier changed or a pull failed; `ailocal check` names it. Run `ailocal install`.
- **Search returns nothing.** SearXNG is not running; `ailocal check` reports `searxng` (reachable), `searxng-query` (one keyless arXiv search) and `brave-key` (configuration only, no Brave query). Run `ailocal start`. No Brave key is a supported configuration.
- **State-root permissions are wrong.** Expect `0700` on `~/.local/state/ailocal` and `0600` on `searxng/settings.yml` and the Brave ledger; `chmod` them before using search.
- **A SearXNG bot-detection line at startup** is expected on a single-user instance.

### Requests

- **A request is rejected for exceeding the context window.** The prompt exceeds the alias's `max_input_tokens`; rejecting is correct, silent truncation is not. Use the larger-admission capability (`ailocal-fast` on 64/128 GB) or raise `context_input` in the profile within what memory holds, then `ailocal start`.
- **A long-context request seems hung.** Cold prefill can take minutes on large windows; flat memory and swap with the model resident mean it is working. Client and proxy share a 900 s timeout. If every turn is slow, not just the first, the KV prefix cache is not being reused: `python3 tests/measure_cache.py --tail 20` (passive) or `--quick` (active) from a checkout. [REAL] a healthy warm turn re-prefills a few dozen tokens (~99.8% reuse, `qwen3.5:4b`, 16 GB). On 16 GB, background requests can evict the single slot; that is a memory limit.
- **Claude Code reports an API error after a long request.** The client gave up first (`grep -a "client closing the connection" ~/.ollama/logs/server.log`). `ailocal start && ailocal clients` redeploys the wrapper, which matches `API_TIMEOUT_MS` to the proxy.
- **Codex produces content but the turn never completes.** Check the backend first: `ailocal check` must show Ollama responding and every capability serving, then `codex-local exec --skip-git-repo-check --ephemeral --json "Reply with exactly PONG."` must reach `turn.completed`. [REAL 2026-10-18, LiteLLM 1.106.0, Codex 0.163.0] `exec` and interactive turns with search, tools and file writes completed. On LiteLLM 1.103+ streamed web search depends on `tool_repair` ([BerriAI/litellm#42770](https://github.com/BerriAI/litellm/issues/42770)); check upstream before patching locally.
- **A thinking-mode turn ends with no reply.** A Qwen3.5 thinking session finishes a tool loop with reasoning and no answer, or a delegation returns `DELEGATE_EMPTY`. Cause and fix: [016](decisions.md#016-qwen-tool-loop-history-keeps-the-thinking-mode-signature); [REAL] stock 13/16 runs ended empty, patched 16/16 replied; a live Qwen3.5 loop on the 0.40.15 base is [UNVERIFIED]. The shipped 16/32 GB primaries run thinking off. Request a follow-up (`resume=<id>`) or use a non-thinking role; ailocal never switches model or mode itself.
- **The context is unexpectedly large.** `AILOCAL_TOOL_SEARCH=false` or `AILOCAL_NATIVE_WORKFLOWS=1` exported in your shell: together ~114K schema bytes against 31K with the defaults.

### Clients

- **Codex asks "Hooks need review" on every launch.** Before 0.13.0 regeneration dropped Codex's trust record; trust the scratchpad hook once ("Trust all and continue" or `/hooks`). A changed hook definition needs review again by Codex's design.
- **Claude Code shows "0 searches" although search worked.** Cosmetic: the counter tracks Anthropic-hosted search. `docker logs ailocal-litellm 2>&1 | grep -c searxng-search` confirms retrieval.
- **VS Code is configured but not answering.** The key was never pasted, the group is stale, or VS Code predates the Custom Endpoint provider. `ailocal clients vscode`, reload the window; `ailocal check` reports a stale group and a missing key separately.
- **The VS Code reply area is cramped.** VS Code 1.132's agent-sessions panel, not ailocal: set `"chat.viewSessions.enabled": false`.
- **The artifact tool is missing.** `ailocal check | grep artifact`; `ailocal clients claude` provisions and registers it, preserving other servers. If the check passes, the model did not route to it: ask explicitly ("publish an artifact showing …").
- **Only the `architecture` artifact format fails.** It needs Node: `brew install node`.
- **The artifact preview will not open.** The preview server exits 30 minutes after last use; republish from the source in `.artifacts/`. A blocked request in the page's console is the `connect-src 'none'` boundary working.
- **ToolSearch cannot find a GitHub or LSP tool.** They are deferred: request them by exact name. If a name does not resolve, check the server is registered and LiteLLM is ≥ 1.98. `Grep`/`Glob` cannot be acquired; use `rg`/`find` through `Bash`.
- **`/workflows` does nothing.** Native Workflow is off by default; `AILOCAL_NATIVE_WORKFLOWS=1 claude-local`.
- **An editable install raises `ModuleNotFoundError: ailocal`.** Either the `.pth` file is flagged `hidden` (`ls -lO .venv/lib/*/site-packages/*.pth`), which CPython skips: run with `PYTHONPATH=<repo>/src`; or `pyvenv.cfg` names an upgraded-away Python: recreate the venv.

The 128 GB profile uses the primary and fast models of the 64 GB profile and is only partly measured on 128 GB hardware; treat its numbers as provisional.
