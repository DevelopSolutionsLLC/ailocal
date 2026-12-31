# Architecture

How a request moves through the running system, what an install writes, and what is protected. The repository map, root ownership and engineering invariants are in [AGENTS.md](../AGENTS.md); the decisions behind this design are in [decisions.md](decisions.md).

## Client-only connections

Client-only mode keeps one private record, `state/remote/connection.json`: the gateway's HTTPS origin, its key, and the model limits it advertised at setup. A private CA is copied beside it as `ca.pem`. Setup and `ailocal check` verify the certificate and host name, refuse redirects and environment proxies, and read `/v1/models` and `/model/info`. This path provisions no inference service and makes no audit claim about the gateway.

A launch reads the record and requests nothing. Codex gets its routing as `-c` overrides and Claude Code as environment variables plus `--settings`, both of which outrank project files and anything the client saved, so ailocal writes no configuration into their roots. Both replace the launcher process. OpenCode runs under the launcher, which deletes its temporary credential store when it ends. Every client keeps the caller's environment except provider routing, provider credentials, proxies and trust overrides. Client-only mode publishes no Cadence contract and leaves VS Code's provider untouched.

## Overview

Ollama serves the models on the host GPU. LiteLLM fronts them on `127.0.0.1:4000` as an OpenAI- and Anthropic-compatible proxy exposing **capabilities** (`ailocal-primary`, `ailocal-fast`, `ailocal-cyber`, `ailocal-completion`), never model tags. `fast` is the primary with thinking off, declared only where the primary thinks; a client surface naming it on another tier resolves to `primary` through `policy.resolve_capability()` ([018](decisions.md#018-the-chat-roles-are-primary-and-an-optional-fast)). A hardware profile decides which model answers each capability, and every client configuration is generated from that one decision.

```
authored profiles + client policy + templates
                    ↓
              policy.py                one reader, fails closed
                    ↓
             generation                the only generator, one staged transaction:
                    ↓                  stage → validate → back up → replace → roll back on failure
             $AILOCAL_STATE            outside the checkout
                    ↓
      Compose mounts        client deployment
                    ↓                     ↓
      LiteLLM · SearXNG      Claude · Codex · VS Code
```

Inference always goes through LiteLLM; there is no direct-Ollama path for an agent or subagent. LiteLLM maps each alias to its backend and filters tool schemas before the backend sees them ([004](decisions.md#004-tool-gateway-and-task-classification)). Hosted clients never route through it ([008](decisions.md#008-local-and-hosted-models-side-by-side)).

## Environment

```
~/.local/state/ailocal/env    ailocal's, generated    LITELLM_MASTER_KEY, SEARXNG_SECRET, SPLASH_API_KEY
        +
~/.config/ailocal/.env.local  yours                   provider keys, overrides — WINS
```

Every consumer loads them in that order. ailocal never rotates a key; `ailocal key set` replaces the master key with one the owner supplies ([022](decisions.md#022-machines-share-an-owner-set-key-apps-reach-ollama-only-through-the-proxy)). `AILOCAL_BIND` in `.env.local` is where the proxy is reachable (`ailocal bind lan|local|<ipv4>`; `127.0.0.1` when unset): any other value is the LAN address of the TLS sidecar, on `AILOCAL_TLS_PORT` (default 4443), while the proxy itself stays on loopback ([019](decisions.md#019-off-loopback-the-proxy-is-reached-only-through-a-tls-sidecar)).

## What an install writes

Nothing outside this list is created. Shipped `deploy/` and `clients/` trees are read in place from the installed package.

| Path | Writer | Contract |
|---|---|---|
| `~/.config/ailocal/profiles/*.toml` | `install` | The only copied resource. Replaced only while it still matches the digest recorded at install; edits are preserved, deletions stay deleted, unshipped files are retired. |
| `~/.config/ailocal/.env.local` | `install` | Created empty if absent; afterwards only the `AILOCAL_OLLAMA_PATCH` key is written, after a successful activation. Mode 0600. |
| `$AILOCAL_STATE/env` | `install` | Generated secrets, 0600; regenerated only when absent, because the key is embedded in every client config. |
| `$AILOCAL_STATE/install-manifest.json` | `install` | Digests of what was shipped, which makes edit-preserving upgrades possible. |
| `$AILOCAL_STATE/active-profile` | `install` | The selected tier; sole writer `select_tier()`. |
| `$AILOCAL_STATE/litellm/`, `litellm-config.sha` | `generation`, `start` | Proxy config, bind-mounted read-only; restart fingerprint. |
| `$AILOCAL_STATE/searxng/settings.yml` | `start` | Rendered from the shipped template; may carry the GitHub search token; 0600. |
| `$AILOCAL_STATE/tls/ca/`, `tls/server/` | `bind`, `start` | Only off loopback: the local CA and the sidecar's server pair; keys 0600, directories 0700; only `server/` is mounted. |
| `$AILOCAL_STATE/model-sources/imports.json` | `install` | Receipts binding each `name:tag` to its pinned source and the manifest Ollama created; a changed pin or manifest means re-import. |
| `$AILOCAL_STATE/local-agent/` | agent MCP | Empty working directory for `text`/`research` delegations and session bindings (no transcripts), 0700. |
| `$AILOCAL_STATE/local-research/` | research MCP | Bounded SQLite caches and the Brave ledger. |
| `~/.config/ailocal/` client files (`$AILOCAL_CLIENTS`) | `start` | Disposable, rewritten every start: `integration-contract.json`, `configure.zsh`, hooks, `claude/` (settings, seeded `.claude.json`, managed `agents/`, `commands/`, `references/`), `codex/` (`config.toml`, `model_catalog.json`, `skills/`). `claude/plugins/` and `claude/backups/` are written by the `claude` binary, not ailocal. Neither root carries `CLAUDE.md`/`AGENTS.md`: Cadence composes those. |
| `~/Library/LaunchAgents/com.ailocal.{ollama,ollama-env,ollama-watch}.plist` | `install` | The server runs the `ollama` on `PATH` (the cask symlink), so an upgrade relinks it; `ollama-watch` restarts the server when the executable is no longer the link target (on change and every five minutes), and when it answers none of six version requests within ten seconds each (every five minutes). A frozen server is ended with `SIGQUIT`, so its error log holds a goroutine dump. Logs in `~/Library/Logs/ailocal/`. |
| `~/Library/LaunchAgents/com.ailocal.{splash-main,splash-cyber,completion}.plist` | `install`, `start` | Only for roles on another engine; `ailocal stop` removes them. |
| `~/.local/share/ailocal/weights/<revision>/` | `install` | The model files of those roles. No command deletes them. |
| `/Users/Shared/ollama/models` | `install` | Shared model store, group-writable + setgid; an existing `~/.ollama/models` is moved here before `OLLAMA_MODELS` is repointed. |
| `~/.zshrc` | `clients` | Two marker-commented lines (`# ailocal-configure`, `# ailocal-finalize`) after a timestamped backup (newest 3 kept). |
| `~/.copilot/instructions/ailocal.instructions.md`, `~/.copilot/mcp-config.json`, VS Code `User/mcp.json`, `chatLanguageModels.json`, `settings.json` | `clients vscode`, `start` | The Copilot instruction file; `research` and `agent` MCP entries (absolute launcher path, foreign entries preserved); the native `customendpoint` group `ailocal`, refreshed by `start` only if it exists. The API key is not written: it lives in VS Code SecretStorage. |

Codex's `config.toml` is co-owned: regeneration preserves trust records, `[hooks.state.*]`, `[projects.*]` and foreign MCP tables. ailocal writes no hosted Claude or Codex root; public documentation MCPs and hosted delegation (`local-agent`) are Cadence's. `lsp_baseline()` enables the official LSP plugin for each server already on `PATH`, in the local Claude root only.

## Containers

| Container | Mount | Access |
|---|---|---|
| LiteLLM | `<package>/resources/deploy/litellm → /app/config` | read-only: hooks, registry, config template |
| LiteLLM | `$AILOCAL_STATE/litellm → /app/generated` | read-only: the config it loads (`--config /app/generated/config.yaml`) |
| LiteLLM | `$AILOCAL_STATE/captures → /app/captures` | the only writable path |
| SearXNG | rendered `settings.yml → /etc/searxng/settings.yml` | read-only |
| SearXNG | `<package>/resources/deploy/searxng/limiter.toml` | read-only |
| TLS sidecar (off loopback only) | `$AILOCAL_STATE/tls/server → /tls` | read-only: the server certificate and key, never the CA key |

Generation completes before `docker compose up`; nothing regenerates a mounted asset while the stack runs. Callback modules are named by absolute path because LiteLLM resolves them relative to the config file. Profiles, client templates and the repository are not mounted. Ollama runs on the host at `OLLAMA_HOST`.

## Splash

A role with `engine = "splash"` is served by [Splash](https://github.com/incoai/splash) instead of Ollama ([028](decisions.md#028-splash-can-serve-the-large-models-of-a-large-mac)). `splash.py` owns all of it: the release pinned in `deploy/splash/runtime.toml`, the draft model pinned in the profile, the launchd agents and their key. Clients still call the proxy on port 4000.

- One server holds one model. `primary` and `fast` share the server on `127.0.0.1:11435` (`com.ailocal.splash-main`) and must name one model; `cyber` has its own on `127.0.0.1:11436` (`com.ailocal.splash-cyber`). `completion` runs on Ollama or on [llama-server](#autocomplete-without-ollama).
- One model is in memory at a time. Before a request goes to one server, the proxy hook `model_room` asks the other to free its weights. An idle server does so at once and keeps its prompt cache; its next request loads the weights again. A busy one refuses, so the request waits in line for up to 240 seconds in all and then fails with a message that names the busy model. A client that calls a Splash port directly goes around this.
- After a login both servers load their model until the first request or until `cyber` is idle for its `keep_alive`. On a 64 GB Mac that left 12% of the memory free, without swapping.
- `keep_alive` means the same as on Ollama: the time that a model stays in memory after its last use. The longest value of a server's roles counts.
- The weights are in ailocal's own store, `~/.local/share/ailocal/weights/<revision>`. `ailocal install` checks each file against the hash of the pinned commit when it stores it, not again later; to replace a damaged one, delete its revision folder and run install. A file that Ollama's store already has is hard-linked and takes no more disk space; the others are downloaded. The store outlives a stop, a teardown and Ollama itself; install names a folder that no role uses and deletes none. A model that moves to Splash leaves Ollama's memory when its server starts.
- `ailocal start` keeps a server that already runs the right command. It stops one that is dead, not one that works.
- Splash restarts an engine that is silent for 30 seconds, and launchd restarts a server that has ended. Nothing restarts a server whose own process hangs: `ailocal check` reports it as not answering, and `ailocal start` replaces it.
- A client's sampling values and output limit count, except that the hook `output_limit` holds the limit to the role's `max_output`. Thinking uses the limit up first, so a small `max_tokens` on `primary` can end before the answer begins.
- A server also writes its prompt cache to the disk, up to 32 GiB in unlisted temporary files, encrypted with a key that only its memory holds. The cache outlives an unload of the model, not a restart of the server.
- The key is generated into `$AILOCAL_STATE/env` (0600). The agent reads it there at launch, because a launch agent's file is readable by every user.
- `splash.max_memory_gb + splash.reserve_gb + 16` must fit in the Mac's memory. The reserve is for what runs at the same time: renders and the Ollama models that stay loaded. ailocal cannot see those, so a reserve that is too small passes the check and the Mac swaps.
- Nothing falls back to Ollama. When Splash does not run, its aliases answer with an error, and `ailocal check` says why.
- The proxy names it `custom_openai`: with LiteLLM 1.114.2 the `openai` and `hosted_vllm` providers send some requests without the role's output limit, and `hosted_vllm` loses "thinking off" (2026-12-31).
- The repeat notice works on requests to Ollama only.

### Autocomplete without Ollama

`[completion]` with `engine = "llama-server"` runs on llama.cpp's server (`completion.py`), because Splash has no autocomplete and Ollama would otherwise run for this one small model. The release is pinned in `deploy/llama/runtime.toml`; of its archive only the server, its libraries and the license are kept. The launchd agent `com.ailocal.completion` listens on `127.0.0.1:11437` with the same key as Splash and frees the model after `keep_alive`. The proxy names it `openai`, since the `model_room` hook takes every `custom_openai` entry for a Splash server and would free the large models. For one fill-in-the-middle prompt it wrote the same 32 tokens as Ollama (2026-12-31).

### A Mac without Ollama

`AILOCAL_OLLAMA=off` in `.env.local` turns Ollama off for ailocal ([029](decisions.md#029-a-mac-can-run-without-ollama)). Every enabled role must then name another engine, or install and start refuse. `ailocal install` removes the three Ollama agents and their published environment; `check`, `audit` and `update` no longer ask for Ollama, and the proxy's `/ollama` paths are gone. The Ollama program and its models stay on disk.

## Geometry

**Admission is bounded by memory, up to the backend's native window; compaction is the client's latency budget, never a geometry input.**

- The native window caps everything: the 64/128 GB Gemma 4 26B and 16/32 GB Qwen3.5 4B/9B backends report 262144 tokens; Qwen4 35B, the 128 GB Cyber backend, reports 1048576. No role totals more than its backend reports.
- Primary totals 98304 / 163840 / 196608 / 262144 tokens for 16/32/64/128 GB. The 16/32 GB totals are memory bounds estimated from mapped weights plus KV on the 128 GB host (#93). Cyber uses the same total per tier with its own output reserve, except on 128 GB, where it totals 393216: the largest window tested, which loads beside the completion and embedding models; Ollama may drop the primary from memory for it (#248).
- `OLLAMA_NUM_PARALLEL` multiplies memory: Ollama allocates the declared window once per slot. Before a load it compares its own prediction with free system memory, which can evict an idle model well below the GPU limit.
- llama-server keeps the state of earlier prompts in main memory, up to 8 GiB by default, so that a conversation continues without reading it all again. On a 32 GB Mac this cache reached 8,189 MiB beside a 19 GB model and macOS swapped 8 GB ([REAL] 2026-12-31, Ollama 0.40.26). The Ollama service of the 16 and 32 GB profiles therefore gets `LLAMA_ARG_CACHE_RAM=2048` and `LLAMA_ARG_CTX_CHECKPOINTS=4` (#286). llama-server does not keep a conversation whose state exceeds the limit: it reads that one again from the start after another request came between, or after a change before its fourth newest checkpoint.
- Roles sharing a backend share its window and differ only in output reserve: `context_input = total − max_output`. Primary reserves 16384 on 16/32 GB and 32768 on 64/128 GB; `fast` reserves 8192.
- `num_ctx = context_input + max_output`, `num_predict = max_output`, `max_input_tokens = context_input`, all derived by `policy.geometry()`.
- Shipped chat defaults use GGUF MTP, eager context allocation and q8_0 KV. Cyber is a separate model, so residency must hold both backends; Ollama can evict an idle model, and Cyber's shorter `keep_alive` releases it sooner. Physical 16/32/128 GB fit and simultaneous filled-window residency are [UNVERIFIED].
- Cold prefill grows with depth; the declared window is an admission budget, not a latency guarantee.

The engines enforce context differently: the MLX runner per request, llama.cpp at load, truncating an over-long prompt from the front with HTTP 200. LiteLLM's `max_input_tokens` is the only layer that fails loudly for a role on Ollama. Splash and llama-server refuse a prompt past their window themselves, so LiteLLM, which can only estimate a Qwen token count, lets a prompt up to twice the limit through to them. Engine behaviour is recorded in `resources/deploy/litellm/registry.yaml`.

## Model names

Every selection is `<family>:<size>[-unrestricted][-calibrated][-it][-base][-qat][-mtp]`: lowercase family, never a repository URL, never `:latest`, variant tokens in that order and at most once. A quantization token never appears; the `source` hash pins the quantization. A library tag whose name carries one (`qwen3.5:4b-mtp-q4_K_M`) is imported natively under the structured name (`qwen3.5:4b-mtp`) and the pull's own manifest is dropped, so `ollama list` shows one name per selection and `model_guidance` is keyed by the same name. `policy.selection_name_error` owns the rule; `load_profile` fails closed with `PROFILE_SCHEMA_INVALID`; `ailocal install` drops a trailing quantization token from a 0.15 operator profile first (`install.migrate_selection_names`, #101).

## Context and compaction

ailocal owns the numbers, not the conversation: it stores no history, never summarises and never rewrites a client's history. The one exception is a tool loop: when a Qwen4 backend has run a call, or a cycle of calls, 20 times with the same results and nothing new in between, `hooks/repeat_notice.py` sends it the first run and the last one, marked with the count, and keeps every step whose text was not said before. The client's own history is unchanged, and the evidence is in `registry.yaml`. Each client compacts at its own default point below admission:

| Client | ailocal declares | Client default | Source |
|---|---|---|---|
| Claude Code | `CLAUDE_CODE_MAX_CONTEXT_TOKENS = context_input` and `CLAUDE_CODE_MAX_OUTPUT_TOKENS = max_output` of the launch-default role | compacts at window − min(max output, 20000) − 13000 | [REAL] Claude Code 2.1.310 binary |
| Codex | `context_window = max_context_window = context_input` per catalog entry | 90% of `context_window` when `auto_compact_token_limit` is unset | [REAL] Codex 0.163.0 source |
| VS Code Copilot Chat | `maxInputTokens = context_input`, `maxOutputTokens = max_output` | summarises at a fraction of `maxInputTokens` | [REAL] Copilot Chat 0.71.0 bundle |

Claude Code gets `context_input`, not the total, because it reserves at most 20000 output tokens: the total on a 262144-token tier with 32768 output would put its trigger 232 tokens under admission. Its variables are process-wide, so `settings.json` lists the smaller background slots they cannot describe. `PreCompact`/`PostCompact` hooks only log to `$AILOCAL_STATE/compaction.jsonl`. A `[compaction]` profile section is retired and ignored. Revalidate Codex's rule on each Codex upgrade.

Claude Code's `/model` is the generated `modelPicker` with `replaceBuiltInOptions: true`: each enabled capability once, in `policy.ROLES` order. `policy.capability_description()` renders `<role> — <model name>, <N>K ctx` for the picker, the Codex catalog, LiteLLM and VS Code.

## Delegation

The bundled `agent` MCP (`ailocal mcp agent`) lets a hosted Claude or Codex session run one bounded task on `claude-local` or `codex-local`. Contract ([015](decisions.md#015-delegation-binds-session-authority-and-takes-explicit-images)):

- **Modes.** `text` (default; Claude has no tools and no MCP, Codex keeps read-only commands and the worker root's MCP servers in an empty directory), `research` (Claude only: `Read`/`Grep`/`Glob` inside `cwd` plus `search`), `edit` (edits files in `cwd` and runs commands in a sandbox that writes only there), `full` (no sandbox, parent environment). The ceiling is `delegate_max_mode` under `[claude]`/`[codex]` in `clients.toml`, default `edit`, read per call; a call above it fails with `MODE_NOT_PERMITTED`, with no fallback. Codex refuses `research`.
- **Working directory.** `text`, and `research` without `cwd`, run in `$AILOCAL_STATE/local-agent/empty`. `edit`/`full` need an existing absolute `cwd`. Below `full`, Claude runs with `--setting-sources user`, so project settings, hooks, `.mcp.json` and `CLAUDE.md` do not load.
- **Confinement.** Hosted-session variables are dropped, and below `full` so are `SSH_AUTH_SOCK` and every GitHub, AWS, Azure and Google variable; and Codex's commands never see the proxy key. Below `full`, commands cannot read the home folder except the working directory, git's settings, a linked worktree's `.git` and the toolchains in `TOOLCHAINS`; ailocal's key files are also denied by name. In a linked worktree git runs for Claude workers only: Codex's sandbox also closes the folders above `.git`, which git must resolve, so a Codex worker is told not to use it ([REAL] 2026-12-30, Codex 0.180.0). A denylist did not hold: refused `~/.ssh`, an uncensored model read a key from another dot-folder (2026-12-28). `cwd` cannot be the home folder or a folder above it, and Codex workers below `full` have no `research` server, because a search query can carry out text they read. Files outside home folders, such as `/etc` and `/opt`, stay readable. A child cannot delegate, and `delegate` from a local launcher is refused.
- **Model.** `model` must be an enabled chat alias, default `ailocal-primary`; the child gets that alias's limits.
- **Resume.** A `session_id` is bound to worker, mode, model, directory and execution policy; conflicts, changed policy, unknown sessions and concurrent resumes are refused.
- **Images.** `image_paths`: up to four PNG/JPEG inside `cwd` (5 MiB, 8192 px per side, 16 Mpx), when the backend's guide declares images.
- **Outcomes.** Each result carries a `capabilities` block built from the table that builds the argv. Failed, cancelled, timed-out and empty runs are errors; `DELEGATE_EMPTY` carries a `resume` ID. ailocal never retries. Timeout, cancellation, disconnect and SIGINT/SIGTERM kill the child's process group. A hosted Codex parent needs `tool_timeout_sec` ≥ 3660 on its `local-agent` entry. Delegated Claude reports `permission_denials` ([017](decisions.md#017-local-client-roots-publish-an-instruction-budget-delegated-denials-are-reported)).

## Local research

`resources/integrations/local-research/` runs the official MCP SDK in its own state-root venv ([011](decisions.md#011-the-artifact-capability-ships-inside-ailocal), [014](decisions.md#014-local-research-owns-its-evidence-boundary-and-the-only-brave-path)) and imports no ailocal code. It is registered in claude-local (via `claude mcp add-json` in the local root), codex-local and VS Code's user `mcp.json`. [REAL] Codex 0.163.0 completed `research.search` through the local proxy on 2026-10-18.

- **Search** plans bounded SearXNG requests per preset, filters by engine attribution and DNS site scope, merges duplicates, marks each source `on_topic` by query-term overlap (only those count toward coverage), and reports coverage, attempts, fallbacks and provider failures. Brave is called only from here, behind `brave-ledger.sqlite3`.
- **Dates.** Each source carries `published`, the date its engine reported, or null. With `since` ([024](decisions.md#024-a-research-date-floor-is-applied-per-engine-and-reported)), an engine whose SearXNG `/config` entry reports `time_range_support` receives the narrowest `time_range` that reaches the date, Brave receives `freshness=<since>to<today>`, and every dated result is checked again: one dated earlier is dropped, an undated one is kept with `date_filtered: false`. Each attempt's `since.engines` says `native`, `post_filtered` or `unsupported`; the response's `since` object totals them and `SINCE_NOT_APPLIED` warns when a source was not checked. Dates are compared as UTC calendar days.
- **Image search.** `image_search(query, count?)` asks Brave's image index for up to 200 pictures in one request and returns each result's title, page address, picture address and the size Brave reports; it downloads no picture and leaves out Brave's thumbnails. Every call is one request in `brave-ledger.sqlite3`, under the same budget and session cap as `search` ([014](decisions.md#014-local-research-owns-its-evidence-boundary-and-the-only-brave-path)), and an error names its code with the `brave.summary` line: a refusal before sending counts nothing, while a request whose answer was lost, invalid or late stays counted and the error says so. A result is dropped when its page or picture address is longer than 2,048 characters, is not HTTP(S) or carries credentials; a side that is no integer from 1 to 100,000 is null; results past 100,000 characters of one answer are left out with a `RESULTS_LEFT_OUT` warning. No keyless provider stands in, so the tool exists only in a server started as `ailocal mcp research --enable-images`: the registered research sessions never list it. Only the results that are passed on are cached, for 15 minutes like searches. [REAL] two requests on 2026-12-31 returned 20 results each, 39 of 40 with a size.
- **Fetching** checks every resolved address and redirect, pins connections to validated public addresses, verifies TLS hostnames, refuses URL credentials and ignores ambient proxies; HTML/plain text only.
- **Limits.** 10 results, 4 pages, 1 MiB per response, 8,000 characters per page, 24,000 evidence characters, 800 output tokens, 120 s per call.
- **Cache.** Searches 15 minutes, pages 30 minutes, 64 MiB cap; credentials, conversations and answers are never stored. An expired entry is no longer served; it is deleted, and overwritten in the file, when it is next read or at the next cache write of any session.
- **Synthesis** (`answer`) uses `ailocal-fast` with no tools, history or hosted fallback, and is off in the default claude-local registration.

`tests/research.py` covers contracts with staged backends; `tests/measure_research.py` is an opt-in live measurement.

## Mermaid validation

`publish()` parses every Mermaid diagram with the real grammar (`mermaid_validate.py`: headless Chrome over the vendored `mermaid.min.js`, ~1.7 s per diagram, a throwaway `--user-data-dir`). VALID publishes; INVALID is refused with the parser message returned to the model; UNAVAILABLE (no browser, launch failure, timeout) is also refused, because reporting an unchecked diagram as published is the original defect. `html`, `architecture` and fence-free Markdown never start a validator. `test_mermaid_validate.py` (core) asserts the state machine through the `runner` seam; `test_mermaid_grammar.py` (full) is the grammar corpus.

## Extension points

| Add | Do |
|---|---|
| a model | edit the role's `active` in `profiles/<tier>.toml`, then `ailocal install` |
| a profile | create `profiles/<tier>.toml` and add it to `policy.TIERS`; thresholds are in `install.py` |
| a capability | add the role to the profiles and `policy.ROLES`, map client surfaces in `clients.toml` |
| a client template | author under `resources/clients/<client>/`, render from the generator, deploy from `clients.py`; never write output beside the template |
| a bundled integration | `resources/integrations/<name>/` with provenance and licences, provisioned from `clients.py` into the state root, checked in `src/ailocal/checks/`; it runs with its own interpreter, so `dependencies = []` holds |

## Security

The threat model is a single developer workstation: it protects against accidental exposure and disclosure, not against a local attacker who already has the user's account.

### Trust boundaries

| Boundary | Protection |
|---|---|
| Host ↔ network | Every port binds `127.0.0.1`. Only `ailocal bind lan` (or a private address) adds a listener off loopback: the TLS sidecar in front of the proxy, the one service that authenticates, with a certificate the operator supplies or, without one, from ailocal's name-constrained CA. A bind that cannot be served over verified TLS is refused, and `ailocal check` fails any off-loopback listener that answers plain HTTP ([019](decisions.md#019-off-loopback-the-proxy-is-reached-only-through-a-tls-sidecar)). Ollama and SearXNG never leave loopback. |
| Client ↔ proxy | One shared key, `LITELLM_MASTER_KEY`; unauthenticated requests are rejected. |
| Proxy ↔ SearXNG | Internal Compose network only. |
| Proxy ↔ Ollama | Host loopback; Ollama has no authentication and must not be exposed. |
| Repository ↔ runtime | Generated state lives outside the checkout, so a secret cannot be committed. |
| Artifact page ↔ network | Sandboxed iframe under `connect-src 'none'`; the preview server has no write endpoint. |

### Secrets and permissions

| Secret or path | Lives in | Protection |
|---|---|---|
| `LITELLM_MASTER_KEY`, `SEARXNG_SECRET` | `$AILOCAL_STATE/env` | generated, 0600 |
| `BRAVE_API` | `.env.local` (optional) | passed only to the research process, which removes it from its environment and sends it only to Brave; never rendered, logged or stored in the ledger |
| `GITHUB_SEARCH_TOKEN` | `.env.local` (optional) | fine-grained, read-only, public-repository PAT with an expiry; never the `gh` token |
| rendered SearXNG settings | `$AILOCAL_STATE/searxng/settings.yml` | 0600; the tracked template carries only the `__GITHUB_SEARCH_TOKEN__` placeholder, because SearXNG supports no `${VAR}` substitution |
| `$AILOCAL_STATE`, `active-profile` | state root | 0700, 0600 |
| `/tmp/ailocal-scratchpad-<uid>/` | scratchpad hook | 0700; a symlinked or foreign-owned base is refused for a fresh `mktemp` directory |
| LAN CA and server keys | `$AILOCAL_STATE/tls/{ca,server}/*.key` | 0600 in 0700 directories, created 0600 before `openssl` writes them; never printed; `ailocal check` fails another mode |

No secret appears in the generation manifest, generated artifacts, logs or captured evidence, which redacts key-shaped content. `ailocal check` reports a secret file readable by other users. A tracked file is authored source or a template, never a runtime artifact, so generation cannot dirty the tree.

### Supply chain

- **Images** are pinned by digest in the [LiteLLM](../src/ailocal/resources/deploy/litellm/compose.yaml), [SearXNG](../src/ailocal/resources/deploy/searxng/compose.yaml) and [TLS sidecar](../src/ailocal/resources/deploy/tls/compose.yaml) Compose files (the only place the digests live). `ailocal check` verifies the running image is the declared one, loopback binding, and the publisher signature where one exists (needs `cosign`), and that trivy is installed. Upgrading an image means a new digest, a rescan, the full gate and a served-alias geometry check; a tag bump without a digest change is not an upgrade.
- **`ailocal audit`** checks every pin, the Ollama base actually running, and every Go module and the Go standard library linked into the daemon on :11434, read from the build info its binary embeds (#199), against live advisories. It needs a network, so it is outside `ailocal check` and the gate. Images map to their publisher's GitHub repository explicitly; an unmapped image is unverified. Each running image's layers are scanned with trivy (`imagescan.py`) into an `image-layers` result beside the image's pin: high and critical findings with a fixed package are raised, the rest counted, and no scan is ever read as clean ([020](decisions.md#020-ailocal-audit-scans-running-image-layers-with-trivy)); trivy is required, and `ailocal check` fails without it. Each run is recorded under the state root and published through the integration contract for `cadence audit --local`. The record (schema 4) also lists, under `interpreters`, the `python3 --version` of each running image declared in `IMAGE_INTERPRETERS`, which Cadence audits as CPython against that image: the LiteLLM image installs its own interpreter, so only promoting a new image changes it (#125). `ailocal update` names the running image's interpreter and a candidate's when that image is already pulled; it never pulls one to find out.
- **Go reachability.** Run govulncheck in source mode on the pinned tree (`GOENV=off go run golang.org/x/vuln/cmd/govulncheck@<version> ./...`). Binary mode over-reports on Ollama's stripped binary: on 2026-11-05 it listed twelve advisories against stock 0.40.14, while source mode found GO-2026-6860, GO-2026-6866 (`x/net/html`) and GO-2026-5932 (`x/crypto/openpgp`) required but not imported (#83); on 2026-11-16 stock 0.40.15 gave the same three (#127). `ailocal audit` matches by module version, so a linked-module finding says the module is in the binary, not that its code is reached, and it still reports GO-2026-5932; there is no disposition mechanism, so record the source-mode result in the issue and do not raise a pin to quiet an unreachable finding.
- **Patched Ollama builds** drop every Go checksum-database exemption (`GONOSUMDB`, `GOPRIVATE`, `GOINSECURE`, `GOFLAGS`, …) and set `GOENV=off`; every Mach-O file copied into the payload must pass `codesign --verify --strict` against Ollama's team `3MU9H2V9Y9`.
- **Auditing a component** (every tool ailocal installs, bundles or relies on, transitive dependencies included): inventory actual versions and digests; check advisories and fixed ranges; scan inventories and images against a current database; review provenance, permissions and network exposure; record date, commands, database freshness and gaps in the issue; resolve or disposition every finding before promotion. An unavailable scan stays unverified; a clean scan is not proof of absence.

### Version policy

Every path that chooses an upstream version (the Ollama base, the LiteLLM image, the Go toolchain) applies one rule, implemented once in [`version_policy.py`](../src/ailocal/version_policy.py):

- Adopt the newest stable release whose publisher record (GitHub `published_at`) is at least seven full days old. "N releases behind" is not the rule: on 2026-11-02 it proposed go1.27.1 over go1.27.3, with 14 standard-library advisories open.
- A younger release qualifies only when it fixes an advisory affecting the declared version; if advisories cannot be read, none qualifies.
- An unsupported line is never adopted or kept. For Go, supported means the newest point release of one of the two lines go.dev lists; the build refuses any other toolchain and refuses to guess when go.dev is unreachable.

The age is the defence against a compromised release, usually withdrawn within days (LiteLLM 1.107.0, 2026-10-22). `ailocal update` reports the candidate per component and flags a declared version newer than it. SearXNG publishes no versioned releases and stays on a reviewed digest.

### Model artifacts

The [source importer](../src/ailocal/model_sources.py) uses native Ollama pull/create; it never executes downloaded repository Python, install scripts or pickle checkpoints. Native recipes bind the target weight SHA-256 and any declared draft and projector SHA-256, require the built-in renderer/parser, and record the resulting manifest digest; a declared projector is pulled as its own tag, checked, and attached by digest, because a publisher's pull can attach a different one (#87). Verification reads only Ollama's leading asset header and requires the first `FROM` to be the target (fixed 2026-10-27: the former verifier searched the whole Modelfile, so a publisher-controlled template could impersonate a reviewed asset; [APPROX] reproduced with a simulated daemon response, no malicious model demonstrated).

Remaining limits: library tags are mutable, and recipes pin the main weights and declared heads, not every metadata layer, so an upstream change to an unpinned layer is detected only after import by the receipt. Unrestricted cyber weights are third-party derivatives (`localslm` on 16/32 GB, `HauhauCS` on 64 GB, `spellbreak` on 128 GB); publisher model cards and refusal counts are claims, not certification. Hashes establish byte identity, not absence of backdoors; GGUF still enters native parsers, which were not fuzzed. A successful empty-message load is a compatibility check, not a malware scan.

### Reporting

Report a vulnerability privately to the maintainer, not in a public issue. Commit attribution is a convention stated in [AGENTS.md](../AGENTS.md#change-discipline); the product installs no Git hook.
