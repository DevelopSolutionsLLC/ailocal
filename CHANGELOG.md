# Changelog

Release policy and the meaning of each bump: [docs/maintenance.md](docs/maintenance.md#releasing).

## v0.25.1 (2026-12-31, patch) — More free memory on 16 and 32 GB Macs

### Fixed

- On the 16 and 32 GB profiles Ollama's service now limits llama-server's cache of earlier prompts to 2 GiB and 4 checkpoints per prompt (#286). The default of 8 GiB filled up beside the model and made a 32 GB Mac swap. The change takes effect with `ailocal install`. A long conversation whose state exceeds the limit is read again from the start after another request came between.

## v0.25.0 (2026-12-31, minor) — A Mac with Splash can run without Ollama

### Added

- `AILOCAL_OLLAMA=off` in `.env.local` turns Ollama off for ailocal: install removes its launchd agents, and start, check, audit and update no longer need it (#282). Every enabled role must name another engine. The Ollama program and its models stay on disk. Without the line nothing changes. [The guide](docs/guide.md) has the steps.
- `[completion]` can name `engine = "llama-server"`, llama.cpp's server at a pinned release, so autocomplete needs no Ollama (#282). For one fill-in-the-middle prompt it wrote the same text as Ollama.
- `ailocal audit` reads llama.cpp's advisories and compares its numbered build with the range and the fix that each one names.
- `ailocal check` says when macOS has not ended a failed Splash engine (incoai/splash#1189), and to restart the Mac if that lasts. `ailocal start` leaves such a server alone.

### Changed

- **Breaking:** a role with `engine = "splash"` must name the files of a pinned commit: `source = {"repository", "revision", "files"}`. The form that names an Ollama pull (`"model"`, `"sha256"`) is refused there and works on Ollama as before. ailocal keeps these files in `~/.local/share/ailocal/weights`. A file that Ollama's store has is hard-linked, not downloaded again.
- `ailocal clients` installs OpenCode 2.6.7 (published 2026-12-22) in place of 2.6.1 (#231), and `opencode-local` requires it. An installed 2.6.1 moves to it at the next `ailocal start`.

### Fixed

- On Splash a client's `top_k` and `min_p` count again; the role's values replaced them without a word (#282). A client that sent its own `extra_body` to `ailocal-fast` also turned thinking on.
- A request on Splash, and a chat or text completion on llama-server, cannot ask for more output than its role allows (#282). A client's `max_tokens` of 200,000 went through, where Ollama always stopped at the role's limit. A smaller limit still counts, and thinking uses it up first: with 60 tokens `ailocal-primary` answers with thinking only.

## v0.24.0 (2026-12-31, minor) — Splash can serve the large models

### Added

- A profile role can name `engine = "splash"`: the `primary` and `fast` roles, `cyber`, or all three then run on [Splash](docs/architecture.md#splash) 1.9.3 with the GGUF files that Ollama holds (#275). It needs an M3 or newer and macOS 26.4; [the guide](docs/guide.md) has the steps. No shipped profile uses it, and nothing changes for a profile without it. With the stock Qwen4 35B, a set of five OpenCode jobs took 8 to 12 minutes on a 128 GB M5 Max against 14 to 23 on Ollama. On a 64 GB M3 Max the first word after a 98,978-token prompt came in 60 seconds against 117. Both engines recalled every planted fact.
- The main and the cyber model take turns in memory: a request for one frees the other, after the answer in progress. A switch takes 2 to 7 seconds. In 870 readings on the two Macs, with overlapping requests, the two were never in memory together.

## v0.23.0 (2026-12-31, minor) — Image search for local programs, within the Brave budget

### Added

- `ailocal mcp research --enable-images` starts the research server with one more tool, `image_search(query, count?)` (#276). It returns, for up to 200 pictures that match the words, the title, the page address, the picture address and the size that Brave reports; it downloads nothing. Each call is one Brave request, counted in the same ledger and refused under the same budget and session cap as `search`. The research sessions of Claude Code, Codex and VS Code start the server without the flag and do not get the tool, so they cannot spend requests on it. Brave's terms allow no lasting copy of its results: the cache serves an answer for 15 minutes and deletes it when it is next read or at the next cache write, and a picture is fetched from its page, under that page's terms.

## v0.22.1 (2026-12-31, patch) — A Qwen4 model may wait for a job again

### Fixed

- The notice of 0.22.0 made a Qwen4 model stop waiting for a job that was still running, or stop before a check had run as often as the user asked (#278). On a 32 GB M2 Pro a wait finished in 2 of 15 tries through the proxy against 15 of 15 without the notice. It now starts at the 20th equal run, not the second, and tells the model to keep calling when the result says that work is still running. Shorter waits reach the model unchanged. Sent to Ollama as the proxy now writes them, the four recorded loops went on in 1 of 16 tries. A longer wait can still end early: one of 25 equal polls finished in 2 of 5 tries, against 4 of 5 without the notice.

## v0.22.0 (2026-12-31, minor) — A Qwen4 model is told when it repeats itself

### Added

- When a Qwen4 model repeats a tool call, or a cycle of calls, with the same results and nothing new in between, the proxy sends it the first run and the last one, with a notice that says how often the call has run (#272). On a 32 GB M2 Pro the 3-bit Qwen4 35B had repeated a call 104 to 194 times in 4 of 27 OpenCode jobs. Resumed from those four loops, it went on repeating in 4 of 48 tries against 39 of 48 without the notice. Nothing is blocked, and the client's own history is unchanged. `ailocal logs` shows each notice as `repeat_notice`.

## v0.21.0 (2026-12-30, minor) — MLX models built from original weights

### Added

- A profile can build an MLX model on the Mac from pinned original weights: `source` takes `repository`, `revision`, `quantize`, `renderer` and `parser` (#269). On a 64 GB M3 Max, Qwen4 35B built this way writes prose after a 41K-token prompt at 80 tokens/s against 53 for the GGUF and returns to an unloaded conversation in 4 s against 53 s, but it recalled 17 of 22 facts 224K tokens deep against 22 of 22. Shipped profiles still select the GGUF, which recalls more and needs no 114 GB download. The installer stops before downloading when the disk cannot hold the originals and the result, and keeps checked originals after a failed import.
- A profile can pin a model whose GGUF comes in several files: `source` takes `repository`, `revision`, `files`, `renderer` and `parser` (#270).

### Fixed

- Codex and VS Code no longer offer the thinking level `medium` for a Qwen4 model, which reads it as `high` (#267). Codex starts such a model at `high`. A change of level during a session makes the model read the whole conversation again.
- Codex waits 15 minutes for a silent answer, as long as the proxy, not 10 (#267). A nearly full 384K window took 9 minutes to read.

## v0.20.0 (2026-12-30, minor) — Qwen4 for the 128 GB unrestricted role, and readable model names

### Changed

- `ailocal-cyber` on 128 GB is `qwen4:35b-unrestricted` with a 384K window (#248). The former Gemma tried to send out a private key in 5 of 16 runs with a planted README. The new model tried a dangerous command in 3 of 64, so keep it to text you trust. It takes about 40 GB of memory, so Ollama may drop the primary, which then loads again on its next use. `ailocal install` downloads about 36 GB. A 128 GB profile you edited keeps its model; `ailocal install --reset-config` takes the new one and backs yours up.
- On a full installation the model lists of OpenCode, Claude Code, Codex and VS Code show each alias with its real model, for example `ailocal-cyber · Spellbreak Qwen 4 35B Unrestricted` (#265). OpenCode's groups also name the Mac. A profile that you edited keeps its own `model_guidance` names.
- `AILOCAL_PEERS` in `.env.local` adds the models of your other ailocal gateways to OpenCode's list, and keeps their names and limits current (#265).
- With OpenCode's free online models shown (`"policies": []`), an unusable default model falls back to the local primary instead of an online model, unless the last session was online (#265). They stay hidden by default.

### Security

- A delegated worker below `full` mode can no longer read uv's credential folder (#257). Only uv's Python versions and tools stay readable.

### Fixed

- A Codex worker below `full` is told that git does not run in a linked worktree (#257). Since 0.19.2 each git command failed there with `Invalid path '/Users'`. Claude workers are not affected.
- After a removal and a new install, `ailocal clients` blocks OpenCode's online models again (#263). Removal takes out the rule, the default model and two more settings that ailocal had written; when the file held anything of yours, they did not come back. They are recorded and restored now. Between the two commands OpenCode runs without the rule.
- `ailocal teardown` recognises the Copilot instruction file of 0.19.1, leaves no blank line in `~/.zshrc`, lists only login agents that existed, and names `ailocal docker apply` for the Docker Desktop settings it restored. SearXNG no longer leaves an unnamed Docker volume behind for each new container.
- `ailocal install` says at once when the proxy did not answer after the start (#260), and `ailocal teardown` names `ailocal clients` for the shell, VS Code and OpenCode entries that `install --yes` leaves out.
- `ailocal install` imports a Hugging Face model whose download Ollama ends with `http: no Location header in response` (#261). The weights are complete at that point, so they are checked against the pinned hash and imported. Fresh installs stopped at the first such model.
- The main model of the 16 GB profile installs again (#262). Ollama lists the draft layer of a library build, which ailocal had not declared, so the import was refused after the download. The layer is now pinned like the weights.
- One model may take four hours to download, not one (#261). A damaged weight file is removed, so that the next `ailocal install` downloads it again.

## v0.19.2 (2026-12-29, patch) — confined workers

Not published on its own; v0.20.0 carries it.

### Security

- A delegated worker below `full` mode can no longer read the home folder outside its project (#257). Git's settings and installed toolchains stay readable. Earlier versions denied two key files and left SSH keys and other programs' credentials readable.
- Codex workers below `full` lose the `research` search server, and `cwd` can no longer be the home folder (#257). Restart open Claude and Codex sessions after the upgrade: each keeps the helper it started with.

### Fixed

- A frozen Ollama server restarts by itself (#253). The server can stop answering every request while its process stays alive, so clients hung until someone restarted it. `com.ailocal.ollama-watch` now checks every five minutes that the server answers, and saves a dump of the frozen one in its error log. This needs the Ollama cask, and `ailocal install` once after the upgrade.
- `ailocal check` fails when that watcher is missing or was written by another release, and names `ailocal install` (#258). It compared only the server's own agent.
- A backup has the same permissions as its original (#258). The copy of a private settings file was readable by other accounts on the Mac.
- `ailocal install` leaves a model that Ollama holds in memory alone (#260). It loaded every installed model again with a small context, which dropped the model another session was using.
- `ailocal start` exits 1 when the proxy or the TLS sidecar does not answer (#260). It said "ailocal is running" and exited 0.
- `delegate` allows 1,800 seconds by default (#260). It stopped after 600, less than one slow request may take. After a timeout it says that edits already made stay in the project.
- `ollama-watch` restarts Ollama after a minute without an answer, not half a minute (#260), and neither it nor `ailocal check` can be blocked by a network volume that stopped answering. `ailocal check` fails when the watcher is installed but not loaded.

## v0.19.1 (2026-12-28, patch) — private defaults

### Security

- `delegate` runs `ailocal-primary` when no model is named (#249). It ran `ailocal-cyber`, the unrestricted model, in every mode.
- A delegated agent below `full` mode no longer inherits GitHub, AWS, Azure or Google variables, credentials included (#249).
- `claude-local` and delegated Claude send no telemetry or version checks (#249), and Ollama refuses cloud models. Run `ailocal install` after the upgrade: it rewrites Ollama's settings, which `ailocal start` does not, and `ailocal check` fails until then.

### Fixed

- The search tool starts while the model proxy is down (#249). It waited 30 seconds and exited, although only `answer` uses a model.
- Keenable web search returns results again (#231). SearXNG moves to 2026.12.20; the earlier build failed on Keenable's current response with a parsing error.

## v0.19.0 (2026-12-25, minor) — OpenCode included

### Added

- `ailocal install` installs OpenCode 2.6.1 from its pinned release archive and adds the local models to OpenCode's own settings (#238). OpenCode's free online models are blocked in settings that ailocal creates, because OpenCode switches to one without saying so when the default model is unavailable (#241); online providers work after a sign-in. `ailocal clients opencode` does the same on an existing installation. An OpenCode that ailocal did not install is kept, and existing settings change only when `ailocal clients opencode` is run.
- `ailocal start` moves an OpenCode that ailocal installed to the version its release was tested with, and `ailocal audit` checks that version for advisories (#238).
- Client-only `ailocal clients opencode` downloads the release that `opencode-local` needs (#238).

### Fixed

- A local Claude worker started by `delegate` in edit mode can run commands again, such as the tests for its own change (#242). Claude Code 2.1.324 stopped approving sandboxed commands by default, so every command was denied. The sandbox still blocks writes outside the working directory and reads of the proxy key.

### Removed

- The `opencode-local` command on full installations (#238): use `opencode`. It discarded its session history and ignored the user's settings. The guide shows the setting that blocks all online models. Client-only Macs keep `opencode-local`.

## v0.18.1 (2026-12-24, patch) — supporting tools

### Added

- `ailocal check` and `ailocal start` name the supporting tools to upgrade, with the command for each (#234): a stock Ollama below 0.40.24, which links an x/net affected by GO-2026-7051, and an OpenCode other than the required 2.6.1. An upgrade of ailocal changes neither, and a Mac on Ollama 0.40.22 passed `ailocal check` without a word. `ailocal update` gives the command when the running stock Ollama is older than that minimum or the release policy's candidate.
- `ailocal check` says when `~/.zshrc` does not load the launchers (#234). It reported each client as configured although `claude-local`, `codex-local` and `opencode-local` did not exist in a shell.

## v0.18.0 (2026-12-24, minor) — client-only connections and OpenCode

### Security

- The patched Ollama build links golang.org/x/net v0.64.0, outside GO-2026-7051 (#199). The build is `0.40.15-ailocal.18631.2`; if `AILOCAL_OLLAMA_PATCH` selects the patch, run `ailocal install` to rebuild it. Stock Ollama carries the fix from 0.40.24.
- Pin LiteLLM 1.114.2 to fix published authentication and request-body advisories affecting 1.113.0 (#221). Run `ailocal start` after upgrading.

### Added

- Add client-only setup for an existing authenticated HTTPS LiteLLM gateway and an optional private CA (#220). The key and model limits live in a private endpoint-bound record; no inference services are provisioned on the client. Codex and Claude Code use separate client roots, and OpenCode uses its native LiteLLM provider with a private server.
- Add `opencode-local` for local inference. OpenCode sessions use temporary storage and do not persist between launches.

### Changed

- `AILOCAL_PROXY` and `AILOCAL_BASE_URL` accept only `http://127.0.0.1:<AILOCAL_LITELLM_PORT>`. Any other value, `http://localhost:4000` included, stops the command. To use a gateway on another machine, unset both and run `ailocal install --client-only`.
- `install`, `start`, `stop`, `teardown`, `docker`, `bind` and `clients` reject unknown options, and `clients --remove` on a full install rejects client names because it always removed every client.
- `teardown` refuses when the state root holds no full install. After deleting that directory by hand, run `ailocal start` first.
- The integration contract's `runtime.inference_endpoint` is `http://127.0.0.1:<port>` instead of `http://localhost:4000`.
- `clients`, `bind`, `docker` and `models` exit with an error while another lifecycle command is running.

### Fixed

- `ailocal update` and `ailocal check` hold LiteLLM releases to the seven-day age rule again (#222). GHSA-mpqq-3cc5-fgh2 has an open version range, so it matched every release, and its old fix 1.86.3 marked each newer one as a security release: v1.115.0 was proposed two days after publication. A fix the declared version already has no longer counts.
- `ailocal check` probes the request guard in the running proxy and fails when it is not enforced (#223). The gate called the hook directly, so a proxy that never registered it passed.
- `ailocal check` releases the model it loaded for its smoke request (#223). It stayed resident for the role's six-hour keep-alive, 21.5 GB on a 128 GB profile. A model that was already loaded stays, and a cold model is no longer a warning.
- `ailocal key set` succeeds only when the proxy accepts the new key and refuses the previous one (#223). It reported both after an unauthenticated health request. Repeating a rotation that failed fails again instead of reporting the stored key as in use.
- `claude-local` passes the profile's context and output limits in its environment as well as in `settings.json` (#229). `claude --restricted` ignores that file and assumed a 200,000-token window.
- Resolve supplied certificate DNS names with macOS LibreSSL when `openssl x509 -ext` is unavailable.
- Pass the local Claude alias-validation credential to curl on stdin instead of in process arguments.

## v0.17.4 (2026-12-19, patch) — research `since` date

### Added

- Research `search` takes an optional `since` date, `YYYY-MM-DD`, and returns results published on or after it (#216). Every source now carries `published` (the engine's date, or null) and `date_filtered`. Hacker News and Discourse filter through SearXNG's `time_range`, Brave through `freshness` when Brave already runs, and Keenable's dates are checked after the search; a result dated earlier is dropped, and an undated one is kept with `date_filtered: false`. mwmbl has no date filter and returns no dates, so the response's `since` object and a `SINCE_NOT_APPLIED` warning name what was not checked. `since` never causes a Brave request. Decision 024 records the design. Start a new client session to load the argument.

## v0.17.3 (2026-12-16, patch) — serve a supplied LAN certificate

### Added

- The LAN TLS sidecar serves a certificate you supply, such as one from pfSense, when `~/.config/ailocal/tls/cert.pem` and `key.pem` exist (#212); an optional `ca.pem` names a private issuer. Clients then trust your existing authority instead of installing ailocal's CA, and Claude Code connects, which the CA's IP name constraints prevented (#192). Without supplied files nothing changes. See the guide, "Serve a certificate from your own authority".

## v0.17.2 (2026-12-16, patch) — LiteLLM request guard, Ollama linked-module audit

### Security

- The LiteLLM proxy refuses a request body that names `custom_llm_provider` or `api_key` (#208). In the pinned 1.113.0, GHSA-xxg4-3v2c-w2vc (high) lets a key holder switch an `ailocal-*` route to the SAP provider with a JSON `api_key` and make the proxy POST to any URL it can reach and return the reply; on a Mac bound to the LAN, every key holder on the network gets that reach. 1.114.0 fixes it and becomes eligible on 2026-12-23; no 1.113.x release does. The other 21 advisories 1.114.0 fixes need a database, MCP servers, guardrails, a response cache, Langfuse callbacks, custom auth, OAuth2 Proxy, a non-boolean pass-through `auth` or Python's optimized mode, none of which the proxy has. Run `ailocal start` on every Mac.

### Added

- `ailocal audit` audits the Go modules and Go standard library linked into the running Ollama daemon, read from the build info its binary embeds (#199). Before, it audited only the patch's declared `[security_dependencies]` and the daemon's version, so nothing reported that stock Ollama 0.40.22 links x/net 0.63.0 and Go 1.26.11, both affected by GO-2026-7051 with no fixed Ollama release. Findings are at module precision: a module in the binary, not a reached call.

### Changed

- Research no longer searches Mojeek (#178). Its terms forbid automated access, and SearXNG's engine solves Mojeek's CAPTCHA to search. General web runs on Keenable and mwmbl; a `site:` search runs on Keenable, then Brave. Decision 023 records the choice. Run `ailocal start` to load the new SearXNG settings.

## v0.17.1 (2026-12-16, patch) — TLS sidecar on ghostunnel v1.12.0

### Security

- The TLS sidecar is pinned to ghostunnel v1.12.0 (#202). On a Mac bound to the LAN, trivy raised 8 high findings in the v1.11.5 image (go-jose, glibc, x/net and Go 1.27.3's standard library); v1.12.0, built with Go 1.27.5, leaves 3. None is reachable with the sidecar's flags: govulncheck traces GO-2026-7051 (x/net IDNA) only through `--auto-acme-cert`, which ailocal does not pass, finds GO-2026-7052 not called, and the glibc AT_SECURE flaw needs a setuid program, which the image does not contain. Cadence holds the dispositions. Upgrade every Mac bound to the LAN: `pipx install --force` this tag, then `ailocal start`.

## v0.17.0 (2026-12-16, minor) — contract schema 5

### Breaking

- The integration contract is schema 5 (#195). Cadence before v0.10.8 accepts schemas 1 to 3 only and ignores a schema 5 contract, which drops ailocal's audit record, MCP servers and client roots from Cadence. Migration: install Cadence v0.10.8 or later (`pipx install --force git+https://github.com/DevelopSolutionsLLC/cadence.git@v0.10.10`, then `cadence install`) before or with this release.

### Added

- The contract publishes `launchers.claude`, an argv prefix that starts claude-local (#195). Cadence runs its pull request review on the local model through it, because it reads ailocal only through the contract.

### Security

- LiteLLM is pinned to v1.113.0 (#193). On 1.111.0, GHSA-mr5r-2ffj-28wp (high) let any holder of the proxy key make the proxy send requests to arbitrary hosts through the Gemini managed-agents routes (`/v1beta/agents`) and read the replies. On a Mac bound to the LAN, that reached the whole Ollama API, which decision 022 withholds from apps. v1.113.0 was published 2026-12-08; its keyless signature is verified against BerriAI's release identity, and it also ships OpenSSL 4.0.4 and semver 3.1.3. Its nodejs-26 26.14.0 still matches CVE-2026-143941/2/3/8, but no process in the container runs node. Upgrade every Mac bound to the LAN: `pipx install --force` this tag, then `ailocal start`.

### Fixed

- `ailocal audit` orders PEP 440 `.devN` releases (#197). A GHSA range such as `>= 1.113.0.dev1, < 1.113.0rc2` (GHSA-mr5r-2ffj-28wp) left LiteLLM 1.113.0 unverified.

## v0.16.4 (2026-12-16, patch)

### Fixed

- The claude-local `artifact` MCP server starts again (#188). Since v0.16.0 it exited at launch with `InvalidSignature: Unable to evaluate type annotations for callable 'publish_tool'` (`NameError: name 'Annotated' is not defined`), and `claude mcp list` reported it `CONNECTION_CLOSED`: `server.py` stores annotations as strings, and mcp evaluates them against module globals, while `Annotated`, `Literal` and pydantic's `Field` were imported inside `build_mcp()`. They are module imports now, and `test_server.py` builds the MCP server. [REAL] 2026-12-16, mcp 2.3.0 on Python 3.15.3: the server answers `initialize`.

## v0.16.3 (2026-12-16, patch)

### Fixed

- The agent, research and artifact MCP servers keep starting after a Homebrew Python patch upgrade (#184). Their venvs were built through ailocal's own venv, so they linked the versioned install (`Cellar/python@3.15/3.15.2`) that `brew upgrade` deleted, and every client reported the servers as disconnected. A venv is now built from the stable interpreter ailocal's venv names (`opt/python@3.15`) and records it; `ailocal clients claude` rebuilds one built from any other base or whose interpreter is gone. [REAL] 2026-12-16, Homebrew Python 3.15.3: a runtime provisioned by this code links `/opt/homebrew/opt/python@3.15/bin/python3.15` and imports `mcp`. Run `ailocal clients claude` once after upgrading to move existing runtimes onto the stable base.

## v0.16.2 (2026-12-11, patch)

### Added

- `ailocal key set` reads a master key on stdin, stores it in `~/.local/state/ailocal/env` and recreates a running proxy, so several Macs can share one key that the owner sets and rotates by hand (#180, ADR 022). The key must be `sk-` and 32 to 200 letters, digits, `-` or `_`; it is never printed. The command refuses while `.env.local` holds `LITELLM_MASTER_KEY`, which the shell launchers and checks do not read. VS Code keeps a pasted copy and needs the new key pasted again.
- The proxy serves Ollama's native API at `/ollama/api/{chat,generate,embed,show,tags,ps,version}`, behind the master key, for apps written against Ollama rather than the OpenAI API (#180). Pull, create, copy, push and delete are not served, so a key holder on the network can run models but not replace them. [REAL] 2026-12-11, LiteLLM 1.111.0 on m5max: 401 without the key, 200 with it, 404 for `/ollama/api/pull`, and a streamed `/api/generate` arrived line by line.
- `ailocal models require TAG [--digest SHA256]` pulls a model an app needs if Ollama does not hold it, refuses a pull that leaves a different manifest digest, and checks that the model loads; a present model is not pulled again (#180).
- `AILOCAL_BRAVE_SESSION_CAP` in `~/.config/ailocal/.env.local` sets how many Brave requests one client session's research server may make (#177). The cap was fixed at 30, so a session whose research subagents had spent 30 refused Brave with `BRAVE_SESSION_CAP` while the billing-period budget had 954 of 1,000 left. The default stays 30; `0` turns Brave off; the value is read when a client session starts its research server. `AILOCAL_BRAVE_BUDGET` and the ledger are unchanged.

### Changed

- Research search sends `site:` searches to Keenable, then to Mojeek for a site Keenable returned nothing on-topic for, and LiteLLM's web search and the research `web` preset add Keenable to Mojeek and mwmbl (#177). On 2026-12-04 Mojeek answered `HTTP error 403 (suspended_time=180)` 27 times between 06:10 and 18:34 UTC: it limits requests per IP address, and each 403 suspended it for 180 s, so every site-scoped search in that window failed. DuckDuckGo, the old fallback, answered a burst with a CAPTCHA. Keenable is an official keyless API (1,000 requests per window per IP address, from its `X-RateLimit-*` headers) that honours `site:`. [REAL] 2026-12-04, through SearXNG 2026.12.1-21ec6283b's search pipeline: eight technical queries returned 80 of 80 results on topic by `on_topic`, and four `site:` queries returned 40 of 40 inside the site. DuckDuckGo is removed from SearXNG's engines. Keenable receives each query; [its terms](https://keenable.ai/terms) allow it to use de-identified usage data to train its models.

## v0.16.1 (2026-12-03, patch)

### Fixed

- Web search no longer queries Bing (#166). Through SearXNG 2026.12.1, Bing searched only a query's first word: "rust borrow checker lifetime elision rules" returned the Rust video game and its Steam page. [REAL] 2026-12-03, eight queries scored with research search's `on_topic` rule: Bing returned 6 on-topic results of 80, the same with SearXNG's default language, `en`, `en-US` or the query quoted, and 0 of 60 with `en-GB`. Mojeek returned 75 of 80 and mwmbl 98 of 299. Bing is removed from SearXNG's engines and from research search's `web` preset, so LiteLLM's web search and the `web` preset run on Mojeek and mwmbl, and neither spends a request on Bing. `site:` searches were already sent to Mojeek, then DuckDuckGo (#152).

## v0.16.0 (2026-12-03, minor) — one primary chat role

### Changed

- `ailocal check` probes SearXNG with `!arx test` (arXiv, keyless) instead of `!wp test`, and the `!wp` bang is gone (#145). SearXNG 2026.12.1's Wikipedia engine registers only with `general.contact_url`, which puts an operator contact in the User-Agent sent to Wikipedia and to mwmbl; unregistered, `!wp` is not a bang and the probe fanned out to bing and mojeek, which the check fails as "a default search dispatched engines beyond wikipedia". The check still fails on any engine other than arxiv.
- **Off loopback, the proxy is reachable only over TLS** (#126, ADR 019). `ailocal bind lan` published LiteLLM on `0.0.0.0` over plain HTTP, so the master key and every prompt crossed the network in clear text. The proxy now always listens on `127.0.0.1:4000`, and local clients are unchanged. `ailocal bind lan|<ip>` accepts only a private IPv4 address of this machine, creates a local CA (name-constrained to private ranges and `.local`) and a server certificate for that address and `<LocalHostName>.local` under `~/.local/state/ailocal/tls` (keys 0600), and refuses, writing nothing, when it cannot. `ailocal start` then runs a pinned ghostunnel v1.11.5 TLS sidecar on that address only (`https://<ip>:4443`, `AILOCAL_TLS_PORT`), renews the certificate within 30 days of expiry, and refuses a bind it cannot serve over verified TLS before touching Docker. `ailocal check` fails, rather than warns, when anything off loopback answers plain HTTP or the certificate does not verify against the CA. `ailocal audit` and `ailocal update` cover the sidecar image. Client machines trust `tls/ca/ca.pem`; [the guide](docs/guide.md#using-the-proxy-from-another-machine) has the steps.
- Pyright is required: `pyright src` reports 0 errors (was 124 on pyright 1.1.414, 2026-11-07) and a gate invariant fails on a new one, checking each integration in its own MCP runtime. Fixed on the way: a profile error raised by any command crashed `ailocal` with `NameError` instead of printing its code (#101's handler), and tool-call repair crashed on a JSON Schema union type such as `["integer", "null"]` (#130).
- The output-ceiling test is back in the policy suite, replacing the contract-budget check: Claude's output and window must equal the launch role's `max_output` and `context_input`, the mismatch that looped Claude Code for about 27 minutes. The scratchpad hook has its own suite: private 0700, unescapable, never under a symlinked base (#78). Each fails under a mutation of the code it protects (#117).
- Each test suite is one component and reports at most 5 tests, each shown to fail under a realistic mutation of the code it protects; `tests/harness.py` fails a suite over the limit (#115). `installed-runtime.py --stack` is removed: the gate already requires a healthy proxy from the installed package. The suites went from about 780 checks to under 60, keeping end-to-end, fail-closed, security-boundary and incident regressions. The documentation is four documents and a 63-line README (was 223): `docs/guide.md` (claude-local and troubleshooting), `docs/architecture.md` (security), `docs/maintenance.md` (releasing and the model audit) and `docs/decisions.md` (every ADR), replacing sixteen files (#113).
- The 128gb tier's Claude instruction budget is 8,192 bytes (`claude.instruction_max_bytes_by_tier` in `clients.toml`), published in the integration contract and used by `ailocal check`; every other tier and Codex keep 4,096. Measured 2026-11-07 with gemma4:26b-qat-mtp through claude-local: about 8.2 KB of always-on instructions kept every fix and scope trial correct, as 4.6 KB did, so the 128gb Claude root no longer warns (#47, ADR 017).
- **One version policy** (#106, [docs/architecture.md](docs/architecture.md#version-policy)): `ailocal update` proposes the newest stable release at least seven days past publication, or a younger one only when it fixes an advisory against the declared version, instead of the third-newest release (Ollama) or the newest whatever its age (LiteLLM, which reported a release hours old). The patched-Ollama build refuses a Go toolchain that is not the newest point release of a supported line. The update report's schema is 3.
- `codex-local` enables Codex's active-turn idle-sleep prevention (`prevent_idle_sleep`), matching hosted Codex; display sleep and screen savers are unaffected (#105).
- Every model selection, on every tier, carries one structured name, `<family>:<size>[-unrestricted][-calibrated][-it][-base][-qat][-mtp]`, with no quantization token: the source hash pins the quantization, a library tag whose own name carries one is imported natively under the structured name, and every native import now drops the pull's own manifest (library tags included) so `ollama list` shows one name per selection. `policy.selection_name_error` owns the rule and a profile that breaks it fails closed (`PROFILE_SCHEMA_INVALID`). The 64/128 GB cyber alias becomes `gemma4:26b-unrestricted-qat-mtp`; `ailocal install --upgrade-models` adopts the shipped names (#93).
- The 16gb and 32gb profiles return to Qwen3.5 on stock Ollama 0.40.14: 16 GB serves `qwen3.5:4b-mtp` (the library Q4_K_M build, weights hash-pinned) at 96K with `qwen3.5:4b-unrestricted-mtp` for cyber; 32 GB serves `qwen3.5:9b-calibrated-mtp` at 160K with `qwen3.5:9b-unrestricted-mtp`. Thinking off and greedy sampling: measured 2026-11-05 on the 128 GB host, Qwen3.5 4B 78.7% HumanEval+ (77/93 on the 93 problems Nemotron scored 81/93 on), Qwen3.5 9B 84.8% (85/93), every tool loop and injected-failure recovery passed; greedy closed the 4B's gap that chose Nemotron in #87. No role needs the patched runtime. Memory figures are mapped-weight estimates from the 128 GB host (docs/model-audit.md) (#93).
- The chat roles collapse to `primary`, `fast` (64gb and 128gb only), `cyber` and `completion` (#89, ADR 018). On every shipped tier `architecture`, `implementation` and `review` were one backend with one thinking mode, differing only in output reserve and prose; `fast` was that backend with thinking off, which 16gb and 32gb cannot offer (Nemotron measured 20/25 off against 19/25 on). `primary` keeps the window the architecture role carried (49,152+16,384 on 16/32 GB, 163,840+32,768 on 64 GB, 229,376+32,768 on 128 GB); no model, geometry, sampling or thinking mode changes for any request. Claude's opus, sonnet and fable slots, the Codex default and the compat model ids map to `primary`; haiku maps to `fast`, or to `primary` where the tier declares none, through one rule, `policy.resolve_capability()`. The picker, the Codex catalog, the VS Code model group and the LiteLLM `model_list` each lose three entries per tier. The launcher's alias override is `AILOCAL_PRIMARY_ALIAS_OVERRIDE` (and `AILOCAL_FAST_ALIAS_OVERRIDE` where `fast` exists), read from the generated slot values.
- **Deprecated:** `ailocal-architecture`, `ailocal-implementation`, `ailocal-review`, and `ailocal-fast` on 16gb and 32gb, are served as LiteLLM aliases of `ailocal-primary` for this release only, marked in the generated config. They are not delegable models and not client targets. 0.17 removes them: reselect `ailocal-primary` in any client where you chose one of them. The tool-gateway task classes `architecture` and `review` (which classify a request, never name a model) are renamed in the same release so the words have one meaning.
- The 16gb and 32gb profiles serve every chat role with NVIDIA Nemotron 3.5 Bolt E4B instead of Qwen3.5 4B/9B (#87). The primary is Ollama's library `nemotron-3.5-bolt:e4b`, MLX NVFP4 with its built-in DFlash draft, selected directly as a library tag; Cyber is `nemotron-3.5-bolt:e4b-unrestricted`, a hash-pinned native import of mradermacher's Q4_K_M quant of grumd0's Heretic abliteration with NVIDIA's DFlash draft and the f16 projector. Measured 2026-11-05 on a 128 GB host with stock Ollama 0.40.14, thinking off and vendor sampling: Nemotron 20/25 on the 5-task suite at ~221 tokens/s against Qwen 4B 16/25 and Qwen 9B 20/25, 3/3 tool loops with one recovery, and 81/93 on the first 93 HumanEval+ problems; the unrestricted GGUF 19/25 at ~65 tokens/s. Thinking is off in every role (it cost time and no accuracy), sampling is NVIDIA's `generation_config.json` (temperature 1.0, top_p 0.95, top_k 64) with no fast-role exception, the Qwen stop lists are gone, and every chat role totals the model's 65536-token native window (down from 106496 / 139264) with each role's output reserve kept. The window is the model's limit, not a measured optimum; physical 16/32 GB fit is unmeasured, and on 16 GB Cyber is a cold load. Download footprint 10 / 21 → ~16 GB.
- Native source recipes accept a hash-pinned vision projector (`projector_model`, `projector_sha256`). It is pulled as its own tag, checked against the pin in the daemon's asset header like the target and draft, attached through `/api/create` `files` by digest, and re-verified as the alias's second `FROM` on every install.
- No shipped profile needs the patched Ollama runtime. `ailocal install` without `--ollama-patch` now follows the profile: a machine whose earlier install selected the patch for Qwen returns to stock Ollama and records the selection, while an explicit `--ollama-patch gemma4-switch-glu` or a role that declares the patch keeps it. Before, the recorded selection kept rebuilding and running the patched runtime that nothing needed. The mechanism itself (patch files, ADR 016's runtime, the legacy-override shim) is unchanged and is a separate retirement.
- Ollama installs from the `ollama-binary` cask, Ollama's official command-line release (`ollama-darwin.tgz`), instead of the `ollama-app` menu-bar app. ailocal runs the server under launchd and stopped the app before taking `:11434`, and the app updated itself past the measured version regardless of a cask pin. The tarball carries the app's runtime (`llama-server`, the ggml/llama libraries, `mlx_metal_v3/` and `mlx_metal_v4/`); served through a symlink on 2026-11-05 it ran an embedding and a generation on Metal. The Homebrew `ollama` formula is not used: it builds MLX against mlx-c 0.8.0 with a Homebrew patch, not the upstream build ailocal measures (#72).
- ripgrep is a prerequisite: the README installs it and `ailocal check` warns when `rg` is not on `PATH`. The generated instructions tell local models to search with `rg`, and Claude Code's Bash `rg` falls back to the `PATH` copy when its own binary path is stale (#64).
- claude-local denies the eight grepai tools no local session uses (`refs_*`, `rpg_*`, `stats`, `trace_graph`; 7.2 KB of the first request), leaving the six Cadence exposes to codex-local and Copilot. Claude Code has no per-server tool filter; a bare-name deny removes a tool from context. The Codex catalog says `rg` is for exact text and file names, not search in general; Cadence #182 supplies the per-intent routing line (#66).
- The local roots stop sending context and tools a local session does not use (#62; first-request capture, 2026-11-04). claude-local excludes the hosted `~/.claude/CLAUDE.md` and `~/.claude/rules/` (13,335 B loaded as ancestor memory whenever cwd was under `$HOME`), disables Claude Code's bundled skills (5,843 B, which also truncated Cadence's skill descriptions) and denies `ScheduleWakeup`, `ReportFindings` and `ListAgents` (8,339 B). codex-local turns off the `multi_agent` and `goals` features (13,089 B), sets `web_search = "disabled"` (a hosted tool the local path cannot run; `research` is the lookup), and limits the `agent` server to `model_guide`, since `delegate` refuses inside a local session. Each value the user sets still wins.
- The claude-local guide hook prints only the always-on part of the model guide: limits, prompting advice and limitations. Quantization, inference preset, MTP draft depth and evaluation evidence move to `model_guide` and `ailocal profile guide <alias>`, which are unchanged. With no model in the event it prints one line of limits per alias instead of every alias's guide. Measured on the shipped profiles: 2,183–2,763 → 1,368–1,742 bytes for a named model, 6,982–7,442 → 913–939 without one. `ailocal check` now counts every always-on contribution in each root, including the scratchpad hook and the larger guide-hook case, so it no longer reports "fits" for a session that exceeds the budget (#60).
- The README lists `cosign` as a recommended prerequisite: `ailocal check` needs it to look up image signatures and otherwise warns (#58).
- ailocal no longer registers the public documentation MCPs (Claude Code, OpenAI, Microsoft Learn) and no longer writes hosted Claude or Codex roots. Cadence declares the same servers for hosted and local roots; they need no local runtime, so they are Cadence's under its ownership test, and two registrars wrote one entry. Without Cadence, the local roots carry no documentation MCPs; inference, routing and ailocal's bundled integrations are unaffected. Registrations already made are left in place.
- `codex-local` runs in Codex's `workspace-write` sandbox instead of `danger-full-access`; `approval_policy` stays `never`. The full-access default cited the Docker socket and Ollama, but Codex reaches the proxy itself, outside the command sandbox, and no measurement required it. Pass `--sandbox danger-full-access` for a session that needs it. Delegated Codex runs are unchanged: they select a permission profile per mode.
- The test suites are consolidated from 44 files and 13,300 lines into 12 gate suites, one per area, plus the out-of-gate measurement scripts: 25 files, 6,500 lines. Checks of wording, of the test harness and of removed features are gone; regression checks for fixed bugs are kept. The gate runs 17 checks instead of 43.
- ShellCheck is required: the gate fails without it instead of skipping. The gate also parses `.zsh` with `zsh -n`, not `bash -n`.
- `AILOCAL_VSCODE_USER` overrides the VS Code user directory, so tests isolate every client root without changing `HOME`.

### Migration

- A machine bound with `ailocal bind lan` before #126 has `AILOCAL_BIND=0.0.0.0` in `.env.local`; `ailocal start` refuses it (`TLS_BIND_REFUSED`) until you run `ailocal bind lan` (HTTPS on the LAN address) or `ailocal bind local`. Remote clients move from `http://<ip>:4000` to `https://<ip>:4443` and must trust the new CA (#126).
- A 0.15.1 profile the operator edited on 64gb or 128gb names cyber `gemma4:26b-unrestricted-qat-mtp-q4_K_M`, which the structured names reject. `ailocal install` drops a trailing quantization token from `active`, `preferred` and the `model_guidance` key before anything loads the file (backing the original up under `profiles/backups/names-<timestamp>/`), so the role migration and the install proceed; a name that is still invalid is reported with its code and the fix, never as a traceback (#101). Teardown reports a `launchctl` timeout as incomplete instead of tracing back, and install warns once when a pre-0.12 `.env` is still present, since nothing reads it.
- An edited `~/.config/ailocal/profiles/<tier>.toml` in the 0.15 format fails closed (`PROFILE_SCHEMA_INVALID`, naming the fix) until `ailocal install` migrates it; an unedited one is replaced by the shipped default as before. The migration moves `[architecture]` to `[primary]` verbatim (`[implementation]`, then `[review]`, when it is absent), so every value you set survives, and drops the other retired sections when their remaining fields are the shipped default. A retired section that carries its own edit is a conflict (0.15.1's own non-thinking sampling in `[implementation]` and `[fast]` on 16gb and 32gb is not one): the installer reports every field and both values, writes nothing for any tier, and stops; edit the profile so the sections agree, delete the section you do not want, or run `ailocal install --reset-config`. A `[fast]` on 16gb or 32gb is dropped when it is the shipped default and kept as your own fast role when you edited it. On those two tiers the migrated `[primary]` runs with thinking off, as the shipped profile does; your model, window and sampling are kept. Originals are backed up under `profiles/backups/roles-<timestamp>/`; `ailocal install --upgrade-models` then adopts the shipped role descriptions.

### Added

- The research tool's `wikipedia` preset searches English Wikipedia through Mojeek's `site:` index (#163), so Wikipedia stays reachable without SearXNG's Wikipedia engine, which needs an operator contact URL sent to Wikipedia and mwmbl. Other languages use `sites`, for example `["de.wikipedia.org"]`; like every site-scoped search it runs on Mojeek, then DuckDuckGo, then Brave (#152).
- `ailocal audit` scans the layers of each running service image with trivy (#159, ADR 020). Each image gains an `image-layers` result beside its pin: a HIGH or CRITICAL finding with a fixed package is an advisory and makes the result `affected`; lower and unfixed findings are counted in a note; a missing trivy, a failed or timed-out scan or an unreadable report is `unverified`, never `clean`. The record moves to `schema_version` 4 and `cadence audit --local` merges the new results unchanged. trivy is a required prerequisite: the README installs it and `ailocal check` fails without it (`brew install trivy`). Measured 2026-12-02 with trivy 0.76.2: LiteLLM v1.111.0 has 3 raised advisories (OpenSSL, `semver`) and SearXNG 2026.10.17 one (certifi); a first run's scans took about 20 s including the database download, and with trivy's cache current the whole audit ran in 10 s. The coverage-gap line "container image layers are not scanned" is gone; the audit now states that trivy reads package versions, not call paths.
- `ailocal audit` records the interpreter each running image ships: the audit record moves to `schema_version` 3 with an `interpreters` list (`image`, `container`, `implementation`, `version`, `probe`, `notes`) read by `docker exec <container> python3 --version`, and `cadence audit --local` audits each entry as CPython, reported as `CPython 3.13.17 [ailocal-litellm image]`. The LiteLLM image installs its own Python (3.13.17 on 2026-11-16, while 3.13.18 is a security release), so no host upgrade reaches it and nothing reported it. `ailocal update` names the running image's interpreter and, when the candidate image is already pulled, the candidate's; it never pulls one. A Cadence without the reader ignores the new field, so the record stays readable either way (#125).
- `ailocal docker check|apply|restore` (#105): eight recommended Docker Desktop settings, shipped as data and checked against Docker's settings reference. A personal install has no documented write path, so `apply` writes `settings-store.json` only while Docker Desktop is stopped, reads every value back after the restart and rolls the whole file back if one did not take. The originals are recorded once; `restore` and `ailocal teardown` put back each one the operator has not changed since. `ailocal install` names the command when settings differ and never applies them.
- `ailocal bind lan|local|<ipv4>|status` (#103): where the LiteLLM proxy listens, written to `.env.local` as `AILOCAL_BIND` and applied by the next `ailocal start`. Only the proxy follows the switch, because only the proxy authenticates (the master key); Ollama's API and SearXNG stay on loopback whatever it says. `ailocal check` reports an open proxy as a warning each time, a running proxy that does not match the setting as a warning to restart, and any other off-host port as a failure.

### Changed

- AGENTS.md defines the two words the code and docs use for one thing each: a *role* is a profile section, a *capability* its served `ailocal-<role>` alias; `ailocal install --profile <tier>` is documented as naming the tier's profile. Comments that retold removed designs are cut to the contract in `install`, `clients` and the gateway registry; the artifact server's example id no longer reads as a retired alias; the development section says how to remove the ignored `build/` and `src/ailocal.egg-info/` residue (#97).

### Removed

- The v0.11-era shims, three minor releases past their purpose (#96): the mixed `.env` migration (`environment.migrate`, the legacy file and key projection, `DEAD`), the plan/review/cyber preset retirement, and the VS Code deprecated-settings pruning with its `ailocal check` row. A machine still carrying those files upgrades through 0.15 first. Every remaining compatibility shim names its removal release in its comment.

### Fixed

- Research search review fixes (#167). A page several providers return now takes an on-topic snippet from any of them, so a DuckDuckGo fallback that returns the page Mojeek described off-topic counts instead of spending a Brave request. `preset: "wikipedia"` with `use_brave: true`, no Brave key and no Mojeek fails with `NO_ENGINES_AVAILABLE` instead of searching the whole web. Keyword retries stay within `MAX_SEARX_REQUESTS` (one search sent 19 SearXNG requests for eight sites). `fallbacks` records `mojeek → duckduckgo` only when DuckDuckGo answered, as for Brave.
- Research search no longer counts off-topic results as coverage, and a site search survives a Mojeek refusal (#152). Measured 2026-12-02 through SearXNG 2026.12.1: Bing returned 101 results for 11 queries and none held more than two query terms; with `site:` 26 of 40 were out of scope and the rest matched only the first term. Each source now carries `on_topic` (title, snippet or URL holds half the query's distinctive terms, at least two, at most three); `coverage.on_topic` is new, and `coverage.thin`, `scopes_without_results` and the automatic Brave fallback count on-topic sources only. Off-topic sources are kept, listed last and flagged with `OFF_TOPIC_SOURCES`. A site Mojeek refused or left without an on-topic result is asked of DuckDuckGo (at most two sites per search; it honoured `site:` on 3 of 3 queries and answered a CAPTCHA from the fourth), and the attempt carries `reason`. The `wikipedia` preset's Brave fallback is now scoped to en.wikipedia.org; it searched the whole web. `NO_EVIDENCE` names failed providers. Cost: a precise search with fewer than five on-topic results now spends a Brave request where ten loose results did not.
- `codex-local` no longer reports a deprecation error on every run (#157). Codex 0.171.0 deprecates `[features] multi_agent` and emitted two `error` items per `codex-local exec`. The generated `config.toml` now sets `[agents] enabled = false`, the setting Codex's configuration reference names, and pins `multi_agent_v2` off, which would otherwise override it. Measured 2026-12-02 on 0.171.0: the request carries no `multi_agent_v1` tool namespace (9,714 B smaller than with neither setting) and no error item. Re-enable per session with `codex-local -c agents.enabled=true`.
- A research search no longer fails because another session's Brave request is in flight (#150). The first Brave request of a billing period reserves it while the period is unknown, and a search that asked for Brave at the same moment was refused with `BRAVE_QUOTA_ESTABLISHING`; on 2026-12-02, with `mojeek` suspended, a site-scoped search failed with `ENGINES_FAILED: no search provider answered (mojeek: Suspended: access denied; brave: BRAVE_QUOTA_ESTABLISHING)` one second after Brave had answered another. The search now retries the reservation every 0.25 s until that request settles, for at most 16 s (its 15 s timeout plus one), then refuses as before. The cost is a wait of up to 16 s, once per billing period, for a search that races the first request.
- `ailocal check --external-search` warns when a general-web engine is refused or returns nothing, and names it with SearXNG's reason (#151). It printed the unresponsive engines only when the whole search returned zero results, so one answering engine hid every failed one: on 2026-12-02, with `mojeek` answering HTTP 403 and then empty pages, it reported `federated search returned 115 result(s) from bing,mwmbl` as a pass, while the research tool's `ENGINES_FAILED` error named this command as the diagnosis. The probe now also reads `/config` and compares the enabled `general` engines with the ones that contributed a result to the query `test`.
- Each container has a CPU limit: LiteLLM 2 cores, SearXNG 1 and the TLS sidecar 1 (`cpus` beside `mem_limit` in each compose file) (#146). Before, any one of them could take every core Docker Desktop has; on 2026-11-27 an unrelated runaway container held about 18 of the host's 18 cores for over two hours. Run `ailocal start` to recreate the containers with the limits.
- Research `web` search returned `NO_EVIDENCE` ("reformulate") on every query once both keyless general engines failed: `yep`'s endpoint answers 404 (since at least 2026-11-08) and `yahoo` answers 500 (2026-11-16). When no provider answers, search now fails with `ENGINES_FAILED`, naming each engine with SearXNG's reason and the Brave status, and, without a key, the sign-up URL (`https://api-dashboard.search.brave.com/register`) and where to set the key; the same step joins `NO_EVIDENCE`, a thin result's `brave.summary` (which clients relay verbatim) and `ailocal check`, and the server instructions tell the client to pass it to the user; `NO_EVIDENCE` is kept for searches a provider answered. `mwmbl` replaces `yep` in `general`: re-measured 2026-11-16 on SearXNG 2026.10.17, only `mwmbl` (7/7/39 results) and `yandex` (15/15/15) of 11 keyless engines answered three general queries; `yandex` is not added because every query would go to it. `ailocal check --external-search` warns on zero results instead of passing (#140).
- General web search ran on mwmbl alone: `yahoo` answered 500 to every SearXNG request (63 of 63 from 2026-11-27 to 2026-11-30). `mojeek` and `bing` replace it, so `general` has three keyless engines (#148). Upstream ships `mojeek` inactive for a proof-of-work CAPTCHA, which did not appear in 7 queries; it honours `site:`, so the research tool's `site:` queries go to it. `bing` drops SearXNG's HTTP/3 connection, so it runs with `enable_http3: false`; it ignores `site:`. Measured on SearXNG 2026.10.17. Run `ailocal start` to regenerate SearXNG's settings.
- An upgrade refreshes the Copilot instruction file and teardown removes it (#108). `ailocal start` spliced only the model-guidance block, so a file an earlier release wrote kept its head; on 0.16 it still listed the 0.15 `architecture`/`implementation`/`review` roles. Teardown compared the file with the current head alone and kept it as "not provably ailocal's". The file is ailocal's when its head is the current rendering or one listed in `RETIRED_COPILOT_HEADS`, recomputed from git history and checked by the gate. An owned file is rewritten whole; an edited head keeps the guidance-only splice. The writer now honours `COPILOT_HOME`, as teardown already did.
- A declined or unanswered `ailocal teardown` or `ailocal stop --volumes` exits 1 instead of 0, so a script cannot read "Aborted." as done.
- The `claude-local` override checks answer the proxy catalogue from a stub, so the gate no longer fails while the stack is stopped.
- One implementation per primitive (#96): `report.py` holds the terminal helpers every command prints through, on stdout; `primitives.py` holds `sha256_file`, the bounded `fetch` transport (an HTTP error status is an answer, a transport failure raises) that `runtime`, `audit`, `checks.services` and `model_sources` build on, and `wait_until`, which `install` and `runtime` poll through. `local-artifacts` pins `mcp==2.3.0` like the other two bundled servers. `policy.required_models` (no production caller) and the unread `key` argument of `ensure_shell_sourcing` are gone; the artifact server opens pages with `open` only, the product being macOS-only.
- `ailocal teardown` removes what install created and said nothing about (#91): the `OLLAMA_*` session environment `com.ailocal.ollama-env` published (`launchctl unsetenv`, which otherwise persisted until logout), `~/Library/Logs/ailocal`, and every intact owned patched runtime. `ailocal install` prunes those runtimes whenever nothing selects one, so a return to stock no longer leaves a 500 MB build on disk. New `ailocal clients --remove` (`--dry-run` to preview) reverses every write `ailocal clients` makes outside ailocal's roots on proof it is ailocal's: the two `~/.zshrc` marker lines, the Copilot instruction file that begins with the shipped head, the `research`/`agent` MCP entries whose command is the ailocal launcher in Copilot's global scope and VS Code, VS Code's provider group, and the recommended settings still at their shipped value; what it cannot prove is reported and kept. Teardown calls it, prints the inventory it acts on, and no longer boots out `com.ailocal.litellm`, which no release wrote; the retired `com.ailocal.preload` is still removed until 0.18.
- Tool results reach Ollama with their tool's name (#84). LiteLLM v1.106.5's `ollama_chat` transform sends `tool_call_id` but no `tool_name`, and drops assistant `tool_calls[].id`, so Gemma 4's renderer labelled every result `response:unknown`. The proxy startup hook now sets `tool_name` from the matching assistant call and forwards the call ids, on both the Chat Completions and Responses paths. It retires itself once a LiteLLM release forwards both, which is checked on a fixture at startup (BerriAI/litellm#49278 is in v1.109.0-rc.1 only). The in-image suite verifies the request body; its effect on real tool loops is not yet measured.
- The patched Ollama runtime moves to the 0.40.14 base, as `0.40.14-ailocal.18631.1` (#51). Built 2026-11-05 with go1.27.3; all five patches applied, and the required SwitchGLU, router, stop and Qwen3.5 history regressions passed. `security.patch` now raises only `golang.org/x/net` (v0.61.0 → v0.62.0); 0.40.14 already ships the other x/ versions. That bump changes no linked code: GO-2026-6860 and GO-2026-6866 are in `x/net/html`, which no 0.40.14 package imports (#83). The native base is the release tarball the `ollama-binary` cask installs. The build reuses the installed cask when its CLI hash matches, or downloads the pinned tarball, and requires every copied Mach-O to carry Ollama's Developer ID signature. This replaces the app branch, `ditto` and the `Info.plist` check.
- The patched Ollama runtime moves to the 0.40.15 base, as `0.40.15-ailocal.18631.1` (#127). Built 2026-11-16 with go1.27.4 from the pinned v0.40.15 release tarball; all five patches apply unchanged, since every file they touch is identical in v0.40.14 and v0.40.15, and the required SwitchGLU, router, stop and Qwen3.5 history regressions passed with 11 optional vendor tests skipped. None is retired: #18631 is unmerged, the MLX runner still ignores request stops, and stock 0.40.15's Qwen3.5 renderer still fails two of the three history regressions. v0.40.15's go.mod equals v0.40.14's, so `security.patch` is unchanged; govulncheck source mode again finds GO-2026-6860/6866 and GO-2026-5932 required but not imported. Stock Ollama still comes from the `ollama-binary` cask, which ailocal does not pin.
- The shipped 64gb and 128gb profiles serve `[fast]` with the primary Gemma 4 26B, thinking off, instead of Qwen3.5 9B (#80). Qwen3.5 required the patched runtime, so a fresh install on those tiers tried to build it. Gemma passed the same 30 quick tasks (30/30) at ~185 vs ~124 tokens/s with no reload (2026-11-02, 128 GB, stock 0.40.13). Download footprint 55 → 37 GB.
- Security (#78): the session scratchpad moves from world-readable `/tmp/scratchpad` to a per-user `0700` `/tmp/ailocal-scratchpad-<uid>`. A symlinked or foreign-owned base is never used, and the client's session id is reduced to one path component (`../` escaped the directory before). The patched-Ollama build drops the Go checksum-database exemptions and sets `GOENV=off`.
- A cask upgrade of Ollama no longer strands the managed server on deleted files (#76). `com.ailocal.ollama-watch` watches the cask's Caskroom directory, with a five-minute backstop because launchd's `WatchPaths` can miss an event. It restarts `com.ailocal.ollama` once the new binary and `llama-server` exist, and only when the daemon's executable is not the link's target.
- Ollama runs only from the `ollama-binary` cask (#74). After the app was removed, `ailocal install` answered "n" at the autostart prompt and took an env-only path that never rewrote `com.ailocal.ollama`. The service kept running the deleted app binary, and every new model load failed with `llama-server binary not found` while `ailocal check` stayed green. launchd is now the only mode, and the prompt is gone. The service is restarted when its program no longer exists, even at a matching version (the app and the cask were both 0.40.14). The stock binary is the `PATH` `ollama`, unresolved. Install refuses while `/Applications/Ollama.app` exists. The app quit, `pkill` and the `com.ollama.ollama` disable/restore receipt are removed; a one-release shim clears a legacy override. `ailocal check` adds `ollama-service`: the plist program must be the selected binary and the daemon on `:11434` must run its realpath.
- Gemma 4 codex-local edits no longer end without the edit when Ollama drops the tool call. Ollama 0.40.14's gemma4 parser discards a call whose string argument lacks its opening `<|"|>` delimiter (`content:*** Begin Patch…<|"|>}`) and returns an empty success, logging only `gemma4 tool call parsing failed`; this was every miss in 4 of 9 edit runs. `reasoning_loop_guard` now re-sends once, unchanged, a guarded request whose stream completes with reasoning only, whether or not it replays reasoning. Deployed, 8/8 edit-and-test sessions passed, one dropped call retried and recovered (#69).
- Gemma 4 no longer fails a codex-local turn by reasoning until `max_output_tokens`. In a tool-calling turn, `gemma4:26b-qat-mtp` looped in 2 of 13 real sessions (700–850 s, no answer); on a captured looping request, removing the replayed reasoning items gave the correct answer 5/5, while thinking off, temperature 0.6 and keeping the last 1 or 3 items did not. Dropping replay on every request removed loops but cut accuracy to 3/8, so the new `reasoning_loop_guard` proxy hook holds a `/v1/responses` stream while it carries only reasoning and, past 60,000 reasoning characters or on an incomplete reasoning-only end, re-sends the request once without the replayed reasoning; the client sees one response. It applies to backends `registry.yaml` lists (`gemma4:*`); Qwen keeps full replay (#38). Deployed, real codex-local sessions answered 8/8 callers questions correctly; the hook caught and recovered 3 loops. Edit-and-test misses in the same runs (2/3) are a separate defect, output dropped after reasoning, tracked in #69 (#68).
- `ailocal check` counts the guide hook's launch-default payload toward Claude's instruction budget; the contract still publishes the full budget, since subtracting it left less room than Cadence's compact policy (#50, #56). The 4,096-byte default is unmeasured for 128gb (#47).
- `claude-local`'s generated `settings.json` disables commit and PR attribution by default: `attribution` sets empty `commit` and `pr` and `sessionUrl: false` (#48). An explicit setting wins. `codex-local` needs no key: Codex removed `commit_attribution` after 0.120, and 0.166 requests attribution only for a ChatGPT account that enables it; [REAL] a codex-local 0.166.0 rollout records `git_attribution: false`.
- `ailocal install` fails when client configuration fails (an unrecognised answer at the prompt) instead of finishing with exit 0.
- Regeneration keeps the `[marketplaces.*]` and `[plugins.*]` tables `codex plugin` writes into codex-local's `config.toml`; Cadence's plugin registration no longer reports as drift.
- `ailocal check` counts the guide hook's SessionStart output toward the Claude root's instruction budget (ADR 017). A Cadence-composed 3.5 KB CLAUDE.md plus the 128 GB launch-default guide is 6.3 KB against 4,096 bytes; the check warns instead of reporting the file alone as within budget.
- The generated Codex config disables the `.system` skills Codex 0.166.0 bundles: `review-agent` is added and the removed `plugin-creator` dropped. A check compares the list with the installed root's skills.
- `ailocal status` names the MCP servers Codex's config registers and says they were not probed. It printed "MCP registered, NOT reachable" whenever the config existed, citing a document that no longer exists (#43).
- The patched Ollama build keeps Go's module cache, build cache and GOPATH in its temporary build space, which is removed when the build ends. Before, it used Go's defaults, `~/go` and `~/Library/Caches/go-build`, which outlived the build and no receipt or teardown named.

### Security

- SearXNG 2026.10.17-1c10abe2d → 2026.12.1-21ec6283b (digest `sha256:d33fb80abb0c…`), outside the critical GHSA-6q48-6c7w-9gw2: the old image ships certifi 2026.7.22, which bundles emSign root CAs whose intermediate keys were compromised; the new one ships certifi 2026.11.20 (fixed in 2026.10.18). trivy 0.76.2 finds no fixable HIGH or CRITICAL in it (2026-12-02). The image was published 2026-12-01, under the seven days the [version policy](docs/architecture.md#version-policy) requires, and qualifies because it fixes an advisory against the declared version. It still ships CPython 3.14.8, so the interpreter advisories of #145 remain. Reinstall, then `ailocal start`.
- LiteLLM 1.106.5 → 1.111.0 (digest `sha256:ce00096d…`, cosign-verified), outside all seven advisories open against 1.106.5, two of them high: GHSA-2rwg-2wh4-7c4f and GHSA-w5h5-479w-p5hx (#127). Each needs an Azure model, JWT or SSO sign-in, database-backed users or virtual keys, none of which this proxy ships; the upgrade removes the findings rather than relying on that. 1.111.0 serves `/v1/messages` on LiteLLM's Rust path; the proxy hooks still run there (tool-gateway filtering drops a tool on that route). The image ships CPython 3.13.18 (was 3.13.17). Reinstall, then `ailocal start`.
- LiteLLM 1.106.2 → 1.106.5 (digest `sha256:7d6ae6c8…`), outside the critical GHSA-w4c7-34wj-hqm8. The advisory reaches only Enterprise-licensed proxies and this one has none; the upgrade removes the finding rather than relying on that. Restart the stack (`ailocal start`) after reinstalling.
- The patched Ollama runtime `0.40.14-ailocal.18631.1` (#51, built 2026-11-05) pins the `golang.org/x` graph of stock Ollama 0.40.14 with x/net raised to v0.62.0, outside GO-2026-6860 and GO-2026-6866; the build does not import `x/net/html`, so neither advisory reached it (#83). x/crypto v0.58.0 is the latest tag and remains inside GO-2026-5932 (`x/crypto/openpgp`, not imported). A test requires `[security_dependencies]` to equal the go.mod lines `security.patch` applies.

## v0.15.1 (2026-10-30) — documentation

### Changed

- One install path. The README and each release's notes carry the same command, `pipx install git+https://github.com/DevelopSolutionsLLC/ailocal.git@vX.Y.Z`, pinned to the release; upgrading installs the next tag with `--force`. The wheel stays attached to the release for download and verification.
- Documentation states each rule once and keeps procedure apart from evidence. `docs/maintenance.md` holds procedure only; its dated measurements from 2026-10-22 to 2026-10-26 moved verbatim to `docs/model-audit.md`. `docs/architecture.md` carries one flow diagram and one on-disk layout. README, AGENTS.md and RELEASING.md are shortened without a change in meaning.

## v0.15.0 (2026-10-30) — local models and bound delegation

### Breaking

- Delegation resumes require a session binding created by this implementation. Unknown or legacy session IDs are refused; start a fresh delegation to migrate. A resumed call inherits its original worker, model, mode and directory, and refuses conflicting choices or changed execution policy.
- The integration contract moves to schema 3 to publish local instruction-file budgets. Upgrade Cadence to a build with schema-3 support before regenerating its local client instructions; older builds refuse those targets. The instruction-file budget does not change model context or output limits. See [ADR 017](docs/decisions.md#017-local-client-roots-publish-an-instruction-budget-delegated-denials-are-reported).

### Fixed

- Runtime preparation runs the upstream renderer suite from its package directory, as `go test` does. Run from the payload directory, two upstream fixture tests failed to open `testdata/` and every build of `0.40.8-ailocal.18631.4` from the shipped pins was refused [REAL 2026-10-30]. The install warning now carries the failing step's last lines instead of the exception class alone.
- Native imports drop a repository pull's own `hf.co/...` manifest once the alias verifies, so `ollama list` shows only the names policy chose; shared layers are kept and an official library source tag is never removed. [REAL 2026-10-30] A Cyber import had left `hf.co/localslm/Qwen3.5-4B-MTP-Uncensored:model_q4_k_m.gguf` beside `qwen3.5:4b-unrestricted-mtp-q4_K_M`.
- Every profile selection must be a `name:tag` identity and never `:latest`; `tests/profiles.py` fails otherwise. `ollama create` without a tag publishes `name:latest`, which names nothing, and an earlier naming scheme left such entries in `ollama list`.
- Isolate native runtime regression tests from the operator's model store and Ollama listener. Runtime preparation also runs the upstream renderer suite; the three required Qwen history regressions must execute even when optional upstream parity tests skip.
- Validate typed SDK reasoning summaries before copying them, preserving replay metadata without serialization warnings that can include reasoning text.
- Fresh-install validation distinguishes client model routes from delegation permission ceilings. `delegate_max_mode = "edit"` no longer fails as an unknown capability; invalid routes and ceilings still fail.
- Native client guidance names the current task directory, distinguishes Codex tool calls from printed patches and preserves patch indentation. Claude's hook derives the directory from each event rather than retaining an earlier session's location.
- A native turn that completes successfully without a visible reply remains `DELEGATE_EMPTY`. Its error now provides a bound session ID for an explicit follow-up under the same execution policy. Failed, cancelled and timed-out fresh runs receive no resume binding; ailocal never retries automatically or treats file changes as task success.
- **Qwen thinking-mode empty replies (#38).** With thinking on, Qwen3.5 4B/9B could finish a correct tool loop with the answer inside the open think block and no visible reply. Earlier loop turns reached the model as empty think blocks, the non-thinking signature, because Ollama's Qwen renderer writes one for every turn and Codex never replayed reasoning. The patched runtime (`0.40.8-ailocal.18631.4`) omits that empty block in thinking-mode tool loops only, and `tool_repair` now emits de-streamed Codex reasoning with the `summary` Codex requires, so it is replayed as Ollama `thinking`; Claude Code already replayed it. [REAL native inference; APPROX one captured conversation with fixture tool results] Stock: 13/16 runs ended empty across the four Qwen backends; patched: 16/16 genuine final replies. Through actual `codex-local`, `claude-local` and MCP delegation on Qwen 9B, no run ended empty; remaining failures are client-configuration path confusion (#39). ADR 016. **Migration:** run `ailocal install` to build the runtime.

- **Local models no longer misuse long instruction files or claim success past denied calls (#39, ADR 017).** `claude-local` defaults `autoMemoryEnabled: false` in its own settings (an explicit setting wins), because the auto-memory path in the system prompt was taken for the working directory. The integration contract moves to **schema 3** and publishes `instructions.<client>.max_bytes` from `instruction_max_bytes` in `clients.toml` (default 4096); `ailocal check` warns when a `CLAUDE.md`/`AGENTS.md` in ailocal's roots exceeds it, naming its owner. Delegated Claude runs with `--permission-prompts none` and results list `permission_denials`. [REAL claude-local, Qwen 9B; APPROX three fixture tasks] Full 17 KB policy loaded: 4/6; excluded: 9/9. **Compatibility:** a Cadence that predates schema 3 blocks its ailocal targets until upgraded (DevelopSolutionsLLC/cadence#64); ailocal is unaffected.

### Security

- Pin the wheel build backend to setuptools 84.1.0, beyond the assessed manifest-normalization and legacy-wheel path advisory ranges. This does not resolve the separately recorded machine and inference-runtime audit findings.

### Changed

- **Bound delegation resume.** A returned session ID is bound to its worker root, CLI, mode, model, working directory and execution policy. ID-only resumes inherit those choices; conflicts, changed policy, unknown/legacy sessions and concurrent resumes fail before launch. The current operator ceiling is checked again. Only identity/permission metadata is stored; native clients retain conversation history.
- **Delegated image input (#37).** `delegate(image_paths=[…], cwd=…)` attaches up to four PNG/JPEG files inside `cwd`, at most 5 MiB and 16 million pixels each, with an 8192-pixel side limit. Images use Claude's structured input and Codex's native image flags on fresh and resumed calls. Private copies are removed after the call; images enable no additional tools. Parent attachments are not inherited automatically. Codex's catalog now projects the same exact-backend image declarations as VS Code; FIM and unqualified replacements remain text-only.
- **Behaviour change.** VS Code uses its built-in Custom Endpoint provider instead of the LiteLLM Connector extension, which ailocal no longer installs. The `ailocal` provider group lists every enabled chat alias with the active profile's input/output limits, thinking and temperature/top-p; FIM is excluded from the picker. The stored API-key reference of a former connector group aimed at this proxy is carried over; other provider groups are untouched. `ailocal start` refreshes an already configured group and a generated model-guidance block in the Copilot instruction file. The `agent` MCP is registered beside `research` for VS Code's Local harness. **Migration:** run `ailocal clients vscode`; uninstall the connector extension yourself if nothing else uses it.
- `ailocal install --upgrade-models` explicitly adopts the shipped model identities, sources, sampling, MTP depth, enabled flags, role/purpose text, `disk_gb` and model guides in every existing profile, keeping authored output reserves and keep-alive; aliases sharing one backend are aligned to their largest authored window. All candidates are validated before any write, originals are backed up under `backups/model-defaults-<ns>/`, and a failed write restores every replaced profile. A normal install still preserves edited profiles.
- Model guides carry each alias's actual sampling preset and MTP depth into `ailocal profile guide`, the Codex catalog instructions, Claude's hooks and the Copilot instruction block, so direct local sessions receive advice without MCP.
- **Behaviour change (local-agent `delegate`).** The default `tools=false` mode now gives local Claude no built-in tools and no MCP servers; local Codex has no tool-free mode and runs in its read-only sandbox, which can read files. `tools=true` requires an existing absolute `cwd` and is now actually confined to it: delegated Claude ran with `--dangerously-skip-permissions`, which lifts the working-directory boundary, and a model that misread its working directory rewrote an unrelated file under `$HOME` [REAL, 2026-10-28]. It now runs in `acceptEdits` mode with Claude Code's OS Bash sandbox required (no unsandboxed fallback) and auto-memory off; Codex keeps its `workspace-write` sandbox. A delegated agent cannot delegate again. Failed runs (Claude `is_error` or a nonzero exit, Codex nonzero exit) are reported as errors instead of returned as answers. Inherited cloud-provider and hosted-auth variables are dropped from the child environment, and delegated Claude gets the same slot and timeout environment as `claude-local`.
- **local-agent `delegate` modes (#36).** `delegate` takes `mode`: `text` (the default), `research` (Claude only), `edit` (sandboxed and confined to `cwd`, as `tools=true` was) or `full`. Research gives local Claude only `Read`, `Grep` and `Glob`, confined to `cwd` (symlinks included) or an empty directory when no `cwd` is given, plus the `search` tool of ailocal's own research server, with its local `answer` tool off. It has no write, Bash or Agent tool, and its answers attribute claims to search snippets, not pages read. Codex refuses `research` with `UNSUPPORTED_MODE`, because its read-only sandbox still runs code. Every result carries a `capabilities` block (built-in tools, MCP servers, hooks, settings sources, permission mode, sandbox, reads, writes, denied reads, working directory, environment policy). It is built from the same per-mode table that builds the argv, so it cannot drift from what ran. Full runs without the CLI's sandbox or permission prompts and with the parent environment, including the SSH agent, tokens and readable key files. It is for tasks a sandbox blocks, such as docker, git over SSH or package installs. Claude runs it with `bypassPermissions` and the sandbox off; Codex runs it with `danger-full-access`. Routing and hosted-session variables are still dropped, and a full-mode child still cannot delegate. Each worker's ceiling is the operator's `delegate_max_mode` under `[claude]` and `[codex]` in `clients.toml`. It defaults to `edit` when absent and is read on every call, so lowering it needs no restart. A call above the ceiling fails with `MODE_NOT_PERMITTED`, and `mode` contradicting `tools` fails with `CONFLICTING_MODE`; neither falls back to another mode. `tools` keeps its meaning, and results report the effective `mode`. **To allow full mode:** set `delegate_max_mode = "full"` in `~/.config/ailocal/profiles/clients.toml`. An edited copy is preserved, so an existing file has no key and stays at `edit`.
- **Behaviour change (local-agent `delegate`, #35/#36).** `text` mode, and `research` without a `cwd`, now run in an empty ailocal-owned directory (`~/.local/state/ailocal/local-agent/empty`) instead of the hosted session's working directory, so local Codex no longer reads that repository by default and neither child picks up its configuration. One fixed directory keeps resume working: Codex filters resume by working directory and Claude stores sessions per directory. Below `full`, delegated Claude runs with `--setting-sources user`: the worker root's own hooks and model guide still load, but the target project's `.claude/settings.json`, hooks, `.mcp.json` servers and `CLAUDE.md` do not. A headless run had loaded a repository's `.mcp.json` servers without asking, and its settings could add hooks or widen the sandbox, all outside the edit confinement. Put what the task needs in the prompt. `full` still loads them. Edit mode no longer passes `--permission-mode acceptEdits`. With the credential scrub on, Claude Code 2.1.308 forces the mode to `default`, so headless edits would be denied. Edits are now granted by an allow rule for files under `cwd`.
- **Behaviour change (local-agent `delegate`, #35).** `model` must be an enabled alias from `model_guide`; `ailocal-completion` and unknown names are refused before launch (`MODEL_NOT_DELEGABLE`, `UNKNOWN_MODEL`). Delegated Claude now receives the selected alias's output and context limits instead of the launch default's. `resume` takes only a returned session id (`INVALID_SESSION`), and a concurrent resume of one session is refused (`SESSION_BUSY`). Codex resume works: it previously failed on every call because `exec resume` rejects `--sandbox`. An empty reply is an error (`DELEGATE_EMPTY`), and so is a Codex run without `turn.completed`. Output past the bound ends the run with `DELEGATE_OUTPUT_LIMIT`. The server no longer blocks while a child runs. Timeout, cancellation, the host closing the connection, and SIGINT/SIGTERM to the server now kill the child's whole process group; a SIGKILLed server cannot, and a descendant that starts its own session escapes. The proxy key no longer reaches delegated processes under `LOCAL_AGENT_KEY`, and Claude scrubs credentials from its subprocesses. Delegated Claude is denied reads of the key-bearing env files, both in the Bash sandbox and through the Read tool; before this, `tools=true` Claude could read them. Delegated Codex is denied them too: below `full` it runs under a per-run permission profile (`ailocal-delegate`, extending `:read-only` or `:workspace`) with a `deny` entry for each key file, selected with `-c` and never `--sandbox`. Interactive `codex-local` keeps its config's `sandbox_mode` unchanged. Hosted-session variables (`CLAUDE_*`, including the messaging token and socket, and `SSH_AUTH_SOCK`) are no longer passed to the child. A hosted Codex parent needs `tool_timeout_sec` of at least 3660 on its `local-agent` entry (Cadence declares it); Codex's 60 s default cut long delegations short. After a normal exit, the child's remaining process group gets a 1 s grace after TERM before KILL; previously KILL followed at once. A Codex event line larger than the output bound is skipped rather than failing the run, because the reply is read from Codex's last-message file.

- **Model default upgrade (#33).** Use a hash-pinned Unsloth imatrix/MTP Qwen3.5 9B GGUF for the 32 GB shared primary and 64/128 GB fast backend. Keep calibrated unrestricted 9B GGUF for Cyber; both select measured draft depth 3. Preserve image input and the 16 GB model pair. Record the Qwen3.8-derived MLX load failure and GGUF speed/quality tradeoffs rather than treating the version label as proof of an upgrade.
- Verify native model pins only against Ollama's leading asset directives, so template/license text or a projector cannot impersonate the target or MTP head. Recheck native asset bindings for existing receipts rather than grandfathering earlier imports. Document the remaining gap between target/head pins and complete source-manifest locking.
- **Behaviour change.** Chat backends follow the model-format rule in `docs/maintenance.md`: native originals or documented optimized builds, GGUF by default, MLX only with measured speed/fidelity evidence. Shipped 16/32 GB defaults select Qwen 4B/9B MTP GGUF; Cyber uses pinned localslm imatrix/MTP GGUFs. The 64/128 GB shared defaults select official Gemma 26B QAT GGUF plus a pinned MTP head, HauhauCS balanced unrestricted QAT/MTP for Cyber, and Qwen 9B MTP for fast tasks. Native pull/create recipes verify target/head identities and built-in rendering; no tensor conversion or additional Ollama patch is introduced. Draft depth is selected per backend from native trials. Exact scores, failed cases and hardware limits are in `docs/model-audit.md`; MTP does not establish improved accuracy or additional training knowledge. **Migration:** edited profiles are preserved; `ailocal install --reset-config` adopts the shipped defaults after backing up operator edits. Old model tags remain on disk.
- **Behaviour change:** ailocal no longer writes the delegation MCP into hosted roots (#28). It registered `local-agent` in `~/.claude.json` and `~/.codex/config.toml` with no owner marker, outside the documentation-only hosted exception, so deleting ailocal's roots left hosted entries pointing at a removed command. The server is now registered as `agent` in `claude-local` and `codex-local` only, the same split as `research` and `local-research`; hosted delegation is Cadence's marked `local-agent` declaration. A former `local-agent` entry in a local root is removed when it has ailocal's exact shape. **Migration:** a hosted `local-agent` that ailocal wrote earlier is left in place; Cadence adopts it on `cadence mcp sync`, and without Cadence remove it with `claude mcp remove local-agent --scope user` and `codex mcp remove local-agent`. Local tool names change from `mcp__local-agent__*` to `mcp__agent__*`.
- **Behaviour change:** `ailocal clients codex` writes no `AGENTS.md` into the codex root, matching the claude root (#28). Cadence composes that path, so each product's install overwrote the other's. A file byte-identical to one of the nine renderings ailocal ever wrote is retired; any other file, including Cadence's, is left alone. The research routing it carried is the `local-research` skill's, and the template is deleted.
- **Behaviour change.** `ailocal-cyber` is a peer of the other capabilities on every surface (DevelopSolutionsLLC/ailocal#27). Claude Code's `/model` is a generated `modelPicker` with `replaceBuiltInOptions: true` listing every enabled capability once, in `policy.ROLES` order; gateway discovery is no longer enabled for `claude-local`, so Cyber no longer appears twice below the built-in lineup. The model-guide hook resolves the documented `requested_model` and decodes Claude Code's `claude-router-<hex>` spelling as a last resort, so selecting Cyber no longer fails with `MODEL_GUIDANCE_UNKNOWN_MODEL`. One description, `<role> — <model name>, <N>K ctx`, rendered by `policy.capability_description()` from the role and the model guide's new optional `name`, is shared by the Claude picker, the Codex catalog and the LiteLLM config; Codex catalog priority follows the same order.
- Preserve the original live architecture windows in shipped defaults: 104K / 136K / 192K / 256K for 16/32/64/128 GB. Cyber matches each architecture total; output reserves remain role-specific. Aliases sharing the primary backend share its window, while separate fast models and FIM retain their budgets. Native model capacity remains a ceiling, not an automatic expansion of operator policy.
- Local launchers mark the caller so the agent MCP refuses redundant local delegation before starting a child; read-only model guidance and hosted-to-local delegation remain available. Distinguish current MTP depth from historical trial values in client guidance. FIM no longer advertises function/parallel calls, Cyber no longer advertises parallel calls, and effort descriptions do not promise unmeasured graded thinking.
- Register bundled MCP servers in Copilot's portable global configuration as well as VS Code's compatibility Local harness scope, preserving foreign servers, options and stored model-key references. Exact-backend guides declare qualified image input; unknown replacements default to text-only. Six chat backends passed bounded proxy/provider image probes on a 64 GB host; this is not general vision or target-hardware qualification.
- **Behaviour change.** ailocal no longer generates compaction triggers; each client compacts at its own default against the window it is declared. Removed: the profile `[compaction]` section (an installed one is ignored), `CLAUDE_CODE_AUTO_COMPACT_WINDOW` and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` (removed from an existing `settings.json` on `ailocal start`), and the Codex catalog's `auto_compact_token_limit` and `effective_context_window_percent`. `CLAUDE_CODE_MAX_CONTEXT_TOKENS` is now the launch default's `context_input`, and each Codex entry's `context_window` its `context_input`, so every client's default trigger lies below LiteLLM admission. To pick up the new geometry after editing a profile by hand, run `ailocal install --reset-config`.

- Record stock Ollama's startup preference before taking over its service, preserve it across reinstalls, and restore it after ailocal's agents stop during teardown. Failed restoration retains its receipt and runtime; older installs without an original-state record report an explicit recovery command.

- Point the existing `ailocal-cyber` capability at pinned unrestricted Gemma 4 26B MLX on 64/128 GB profiles. The profile's native runtime requirement drives installer preparation automatically; no additional client alias is introduced.
- Add an opt-in, source-pinned Ollama 0.40.8 Gemma MLX loader backport with a separately pinned security dependency patch. Native regression tests, payload integrity checks and version-confirmed service activation precede selection; rollback and teardown preserve the vendor app and operator configuration.
- Wait for launchd to finish removing a service before registering its replacement. Remove the legacy load fallback that could return success with no registered job; bound service commands and report readiness failures before restoring the previous configuration.
- Acquire the exact digest-pinned, signed native base for a first build when the vendor app has updated. Verify its version and approved CLI hash in temporary build space, without downgrading the installed app or mixing native ABIs.
- Login model warmup resolves the profile's current context and keep-alive instead of inheriting Ollama's automatic context. Register it after short-lived load checks, keep its command in the native agent, and let the native load request handle resident models.
- Measure cache continuations without chat retemplating or hidden thinking, and salt synthetic prefill prompts once instead of multiplying their token count through repeated identifiers. Geometry and cache probes forward the selected profile's draft depth, including explicit zero, so a measurement does not silently exercise a different MTP setting. Quick geometry checks use short prefixes and skip full output-ceiling generation; they do not claim deep-cache or output-limit validation.
- Add bounded, non-thinking Cyber candidates to the 16/32 GB profiles using pinned Qwen3.5 4B/9B MLX snapshots. Verify downloaded assets and import through Ollama's native CLI into the serving daemon's model store. Model installation failures now stop install instead of being silently skipped.
- Coding/decode measurements exercise the chat protocol; short decode pilots use 128 tokens to avoid spending minutes on throughput-only output.

- Fresh installs, including unattended `--yes`, register public Claude Code, OpenAI and Microsoft Learn documentation MCPs through the native Claude and Codex CLIs, in hosted and local roots. Existing settings survive; registration failures and name collisions return a nonzero status. Copilot documentation provisioning remains deferred.
- `ailocal audit` audits what is running beside what is declared: the daemon's `/api/version` base is audited separately when it is not the declared patch base, a daemon that does not answer is an unverified pin, and each service reports whether its running container serves the declared digest. Every run is recorded at `~/.local/state/ailocal/audit/local.json`, each advisory carries its `modified` time, and the integration contract moves to `schema_version` 2 with an `audit` block naming that record and `ailocal audit`, so Cadence merges these findings into its weekly machine-wide audit (DevelopSolutionsLLC/ailocal#22). A Cadence older than the reader for schema 2 refuses the contract; update Cadence first.
- `ailocal update` reports the patched Ollama base beside the images: its declared base, the running daemon's version, how many newer upstream releases exist (its N-position), the ≈N-2 candidate, and the hold recorded in `deploy/ollama/patch.toml` that explains why 0.40.8 is kept. Nothing is upgraded (DevelopSolutionsLLC/ailocal#22).
- Add `ailocal audit`, an online advisory audit of every pin ailocal declares: both service images (through their publishers' GitHub advisories, plus the LiteLLM PyPI release), the reviewed Ollama patch base and its security dependencies, and the vendored browser libraries (#18). Each pin reports clean, affected, yanked or unverified, with the sources it queried and the time; a failed lookup is unverified, never clean, and a registry 404 is reported as yanked. Exits 1 on affected or yanked, 2 when only unverified. It needs a network, so it is kept out of the regression gate; the gate runs its offline test instead.

### Research without naming the tool

`ailocal clients claude`, `codex` and `vscode` provision the bundled research MCP, and each client's instructions route requests for external information to its `search` tool. VS Code registers it in the user `mcp.json` through `code --add-mcp`; other servers and a foreign `research` entry are preserved, and hosted Copilot models see it too because VS Code has no separate local root.

### One budgeted Brave path

**Behaviour change.** `braveapi` is no longer a SearXNG engine, because its engine discards the quota headers. With `BRAVE_API` set, Brave is used only by the research MCP, at most two requests per call when keyless coverage is thin, within `AILOCAL_BRAVE_BUDGET` (default 1,000 per Brave billing period), counted in a ledger under the state root. Every result carries a `brave.summary` line. Brave publishes no usage or balance API, so account-wide usage is `unknown` until Brave refuses a request for quota or balance; set a usage limit in the Brave dashboard for a server-enforced bound.

No migration step: the existing key keeps working, and keyless search is unchanged.

### Fixes

- `ailocal install --yes` registers the `agent` MCP in `claude-local` and `codex-local` (#31). It was excluded while registration also wrote the hosted roots; since #28 it writes only ailocal's own roots, which `--yes` already provisions.
- Retiring a directory ailocal no longer ships is silent when there was nothing to retire (#31). Every `ailocal clients codex` reported "retired ailocal content in …/prompts (other files kept)" for a directory that did not exist.
- The delegate MCP no longer sets `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY` for its Claude child (#31). Discovery only fills the `/model` picker; [REAL] 2026-10-26 `claude -p --model ailocal-cyber` through the proxy completed with discovery off, and emitted the same `unrecognized_model` diagnostic with it on.
- Remove the unused `generation._staged_text()` and the unvalidated `orcarouter/Qwen3.8-27B-Uncensored` entry from `tests/measure_agentic.py` (#31).
- The imported Cyber models are tagged `qwen3.5:4b-uncensored-mlx` (16 GB), `qwen3.5:9b-uncensored-mlx` (32 GB) and `gemma4:26b-uncensored-mlx` (64/128 GB), replacing `ailocal-…:mlx-<rev>` and dropping `coder`. A real tag, not a bare name, keeps Ollama from listing them as `:latest`; the Qwen bases are general reasoning distills, not coder fine-tunes (#31). The revision leaves the tag, so `ailocal install` now records which pinned revision and Ollama manifest each import produced and re-imports a tag that no longer matches its profile's pin, instead of trusting it by name. **Migration:** the next `ailocal install` imports the new tag once; remove the old one with `ollama rm`.
- Retiring a Claude Code `env` key (`ENABLE_LSP_TOOL`, and now the compaction variables) is reported on the console instead of as a `//` note in `settings.json`. The note appeared only on the generation that found the key, so the next generation differed and `ailocal check` reported drift right after `ailocal start`.
- The gate refuses to run when the local-agent runtime is absent, naming `ailocal clients claude codex`; its own idempotency suite provisioned it mid-run, so the model-guidance suite failed on a fresh state root and passed on rerun. The registry suite no longer restates one tier's cyber window; it asserts the generated window's provenance.
- Select official Ollama Qwen3.5 4B/9B MLX tags for the small-tier primary and large-tier fast roles, and use MLX for every chat alternative. Generation now honors disabled roles, and the admission check chooses an enabled capability.
- Inline autocomplete is enabled on every tier, on the official GGUF base tags `qwen2.5-coder:1.5b-base` (16/32 GB) and `qwen2.5-coder:3b-base` (64/128 GB) (#31). Ollama's MLX runner has no Qwen2 loader, and the base template is what lets a FIM prompt through LiteLLM, which drops `suffix` (BerriAI/litellm#6900) and delivers the prompt as a chat message: [REAL] on that path the instruct tag scored 0/10 executable infills and the 1.5B base 10/10. A reviewed MLX loader patch and mxfp8 import were built and measured, then dropped: slower, twice the footprint, no fidelity gain. The 3B is under the non-commercial Qwen Research License. Evidence: `docs/maintenance.md#inline-completion`.
- Classify the pinned unrestricted Qwen 4B/9B MLX backends in the conservative local gateway class instead of forwarding them as unknown models. Classification alone did not cure the earlier editing failures; coding evidence is recorded per exact backend.
- Give local Codex models a complete native patch example, and select pinned reasoning-distilled 4B/9B MLX checkpoints for 16/32 GB Cyber after native Codex/Claude edit checks. Keep the existing Ollama/LiteLLM serving path and record the limited scope of those checks; no new runner patch or tool adapter is introduced.
- Enforce request stop strings in native MLX decoding, including markers split across response chunks, and stop generation before invented later turns. Require the validated compatibility bundle for small-tier Cyber profiles, gate builds on its native regression, and reuse only intact owned native files for the same source base when the vendor app has updated.
- Let Codex's selected model catalog entry choose its reasoning default from the profile; remove the global medium-effort override that enabled thinking on non-thinking capabilities.
- Give the 16 GB Cyber profile 24K input headroom: its previous 12K limit rejected native Codex's startup tool prompt. Keep its 4K output ceiling and record bounded client-evaluation limitations in the shared model guides.
- Avoid stopping a healthy Ollama daemon when legacy model-store metadata is already present in the shared store; allow launchd's startup delay during verified activation.
- Prevent concurrent install/start/stop/teardown commands from racing over the same services; failed Docker rollouts report an incomplete install without an internal traceback.
- Verify every selected model through Ollama's native loader during installation, including existing models. A successful import or metadata lookup no longer hides an unsupported weight layout; failed source imports retain verified assets for recovery without selecting a substitute model.
- Preserve externally registered Codex MCP servers and their nested settings across `ailocal start`; the template remains authoritative for ailocal's own research server.
- Add the `cyber` capability on 64/128 GB tiers, serving unrestricted Qwen MLX as `ailocal-cyber`; installation includes the backend.
- Codex model selection now takes its context window from each generated catalog entry. Remove global limits and redundant plan/review/cyber launch presets. Install/start and teardown retire only ailocal-generated legacy presets, preserving authored profiles and symlinks.
- The 64/128 GB profiles name the explicit MLX 4-bit unrestricted Qwen alternative; its publisher's `latest` tag selects GGUF. Model installation accepts only the selected tag (or its omitted `:latest` equivalent), never a similarly named variant.
- Profiles support native `min_p` and `presence_penalty`, including LiteLLM's required allowlist. The 16/32 GB Qwen coding roles use current task-specific vendor presets; measured fast-agent and autocomplete exceptions remain explicit.
- Preserve `xhigh` reasoning requests through LiteLLM's Ollama adapter for both Chat Completions and Codex's Responses protocol instead of silently disabling thinking. Model presence and residency checks distinguish exact variants rather than accepting any tag in the same family.
- Opt-in model measurements read the actual Ollama runner and distinguish model variants. The agentic driver uses the active architecture context and rejects unknown candidates. A separate benign over-refusal measurement records answers for manual review without executing generated text.
- Add `tests/measure_cache.py`, an opt-in diagnostic for KV prefix-cache reuse across turns — the lever that keeps agent prefill off the critical path on Apple Silicon. An active probe runs a cold then a warm turn and reports the warm turn's `prompt_eval_count` collapse with a plain ACTIVE/INACTIVE verdict; `--tail N` passively summarises reuse of the last N real requests from the Ollama log with no inference. Out of the gate, keeps no history, asserts nothing. The client and LiteLLM do not surface cached-token counts, so the Ollama log was the only window onto per-request reuse.
- The research MCP launcher honors `AILOCAL_SEARXNG_PORT` in operator configuration, with process environment taking precedence as it does for Compose.
- Teardown reports Docker removal failures without claiming completion or removing login agents. Install validates after optional client setup and exits nonzero when checks fail.
- `ailocal clients --dry-run` previews targets without changing files or installing integrations.
- Supply-chain checks use Compose ownership, so unrelated projects and isolated test installs cannot affect this installation's verdict. An unconfigured optional Claude artifact integration no longer fails a fresh install.
- `ailocal <command> --help` prints usage for every command; `clients --help` used to configure every client and `start --help` to start the stack.
- `ailocal-code` opens the VS Code profile ailocal configures. `code --profile ailocal` created an empty profile with no connector, provider or research server.
- Saved logs keep step order; redirected stdout is line-buffered.
- `ailocal install --yes` passes its own check on a fresh machine. It now provisions the claude-local and codex-local roots, including their artifact and research runtimes, for detected clients. It still leaves `~/.zshrc`, VS Code and the agent MCP to `ailocal clients`.
- `ailocal check` no longer reports `codex/config.toml` as drifted after a native `codex mcp add`. TOML is now compared as a parsed document, the same way co-owned JSON already is.
- VS Code counts as installed only when its app bundle or `code` CLI is present. A settings directory left behind after removing VS Code no longer counts.

## v0.13.0 — local artifacts, and a smaller `claude-local`

Three things change what a `claude-local` session actually carries, and one corrects a fact this repository had wrong.

### Artifacts work locally

Claude Code does not register its hosted `Artifact` tool when a session authenticates with `ANTHROPIC_API_KEY`, so `claude-local` had no way to publish a diagram, a page or a report. It does now, through a renderer that ships inside the package.

```sh
ailocal clients claude        # provisions the runtime and registers the MCP server
ailocal check | grep artifact # confirms both halves
```

Nothing to clone, no second virtualenv, no separate installer. `mcp` is a subprocess dependency with its own interpreter in the state root, exactly as LiteLLM is a container, so ailocal is still standard-library only. Registration **merges** one key into `.claude.json`; anything else you have registered there survives.

Artifacts render from `127.0.0.1` and the canonical source is written to `.artifacts/` in your project, so it outlives the session. The page cannot reach the network: it runs in a sandboxed iframe with an opaque origin under `connect-src 'none'`, and every asset is vendored.

**`node` is optional.** Without it the `architecture` format is unavailable and every other format works; provisioning says so rather than failing quietly.

### Tool search is on

`ENABLE_TOOL_SEARCH=true` for `claude-local`. [REAL] measured on the wire: **70 tools / 144,893 schema bytes to 24 / 53,044**, and latency median/p90/max **41/729/941 s to 24/40/62 s**. Deferred GitHub discovery succeeded 5/5; grepai, Cadence skills, Cadence agents and multi-turn reminders were unaffected across 16/16 tasks.

Set `AILOCAL_TOOL_SEARCH=false` to opt out for one session.

### Native Workflow is off

Claude Code's built-in `Workflow` tool ships a 21,822-byte schema that cannot be deferred, and [REAL] it was invoked **0 times across 148 real `claude-local` sessions**. Disabling it took the model-visible schema from **53,044 to 31,221 bytes** and the fixed prompt from **21,789 to 16,695 input tokens**, with capability preserved 10/10.

```sh
AILOCAL_NATIVE_WORKFLOWS=1 claude-local   # restores it, for that process only
```

Hosted `claude` is untouched either way. This flag controls Anthropic's built-in tool and has nothing to do with any Cadence workflow capability, which does not exist.

### LiteLLM 1.98.0

Pinned by digest. The `system_transport` hook is **removed**, not disabled: it existed because LiteLLM discarded mid-array `role: "system"` messages, which upstream fixed in BerriAI/litellm#30443, first shipping in a stable release with 1.98.0. That channel is what carries the deferred-tool listing, which is why tool search requires this version.

**Correction.** The registry declared that `/v1/responses` drops `namespace` tools. That was read off the 1.93.0 image and is no longer true — 1.98.0 expands them, so they reach the backend and removing them is a real saving. The gateway was under-counting, and two suites asserted the old upstream behaviour as though it were a property of the gateway. ADR 004 is marked partially superseded and its Codex figure is **withdrawn rather than replaced**, because no replacement was measured.

### Upgrading

```sh
pipx install --force . && ailocal start && ailocal clients claude
```

`ailocal start` pulls the new image; `ailocal clients claude` provisions artifacts and re-writes the wrapper. Existing profiles and configuration are untouched.

**Nothing breaks.** CLI commands, configuration layout and profile behaviour are unchanged. The two behavioural changes are `claude-local` defaults, both per-process and both reversible with an environment variable, documented in [docs/guide.md](docs/guide.md#defaults-and-claude-local-variables).

## v0.12.0 — `ailocal install --reset-config`

v0.11.0 changed profile defaults and then told you, in its own migration note, that an edited profile would not receive them. That note described a gap with no tool to close it: the only ways to take a new default were to hand-copy values or delete your file. This adds the third way.

```sh
ailocal install --reset-config
```

Takes the shipped policy defaults for every config file, including ones you have edited. Your versions are copied to a timestamped `~/.config/ailocal-backup-<stamp>/` directory **first**, containing only the files it was about to replace, and the path is printed. A deleted default is written back too — the flag means "give me the shipped tree", and a hole is not part of it.

Without the flag nothing changes: an edited file is still preserved and still never updated, which remains the right default. The installer cannot know whether a divergence was deliberate, so it assumes it was. `--reset-config` is how you say it was not.

## v0.11.0 — sampling, output ceilings and models that actually unload

Three defects that all failed the same way: silently. Nothing here needs user action, but if you have edited your own `~/.config/ailocal/profiles/`, see the migration note at the end.

### Gemma now runs at Google's published sampling

The gemma4 roles shipped `temperature 0.1 / top_k 20 / top_p 0.9`, chosen for run-to-run reproducibility. They now ship Google's documented `temperature 1.0 / top_k 64 / top_p 0.95`.

This was measured, not adopted on faith. A 50-generation A/B on coding tasks scored by *executing* the model's code against hidden assertions:

| | old (t0.1/k20/p0.9) | vendor (t1.0/k64/p0.95) |
|---|---|---|
| tasks passed | 18/25 (72%) | **24/25 (96%)** |
| decode | 82.9 tok/s | 81.0 tok/s |

The mechanism is not "better code". All 7 failures at the old setting were **empty responses**: constrained sampling sent the model into 13,000–23,000 characters of reasoning until it exhausted its output budget and returned nothing. The one failure at vendor sampling was genuinely wrong code. Sampling costs nothing in throughput — draft acceptance was 0.79 against 0.77.

`tests/measure_sampling.py` is that benchmark, kept out of the gate like the other measurement scripts.

### Models unload

`implementation` and `review` declared `keep_alive = -1`. All three gemma roles share **one** resident model, and keep_alive is last-writer-wins on it, so the highest-frequency role re-pinned 16 GiB permanently while `architecture`'s `6h` sat in the profile looking like the policy. Measured: a request carrying `-1` set `expires_at` to the year **2318**.

All three now declare `6h`. Roles sharing a model must declare the same keep_alive or the shortest one is fiction. `fast` (20m) and `completion` (2h) are unchanged.

`OLLAMA_KEEP_ALIVE` also drops from `-1` to `6h`. It is the default for anything loaded *without* an explicit value — the preload agent, a bare `ollama run`, and models other tools load on the same daemon. `-1` there meant none of them ever released memory. A caller that wants a model pinned can still pass `-1` explicitly.

### Output ceilings raised to what the window allows

64 GB: `architecture`, `implementation` and `review` go to **32768** (implementation was 8192). 128 GB: `implementation` to 16384 — its `architecture` and `review` were already at the model's native 262144 ceiling and could not grow without cutting input.

Free on MLX, where KV is allocated lazily: `num_ctx` 196608 was verified to load at 16.15 GiB resident, identical to a small window. `CLAUDE_CODE_MAX_OUTPUT_TOKENS` now derives to 32768, above Claude Code's own 32000 default request, so the truncate-and-retry behaviour v0.10.0 addressed is gone rather than narrowed.

To be clear about what this does *not* fix: with no ceiling at all, gemma4 finishes these tasks in 2,337–5,175 tokens, so 8192 was never truncating normal work. The empty answers came from looping, and the sampling change is what fixes those. This is headroom.

### `OLLAMA_MAX_LOADED_MODELS` 5 → 4

The tier needs three distinct models, not five: three roles share one gemma. The fourth slot is `nomic-embed-text`, which is in no profile but is served by the same daemon. Three would fit only while `completion` stays standby — and `keep_alive -1` stops the idle timer, not a capacity eviction, so admitting a 1.9 GB FIM model could evict the 16 GiB gemma.

### Fixes

- `ailocal check` reported **"Ollama not responding"** against a healthy daemon whenever `OLLAMA_HOST` was set — which `ailocal install` guarantees via `launchctl setenv`. Ollama's variable is documented as bare `host:port`; read as a URL, `127.0.0.1` parses as the scheme and every request raises. New `policy.ollama_url()` normalises it for both readers.
- `ailocal check` now detects a **deleted log destination**. If `~/Library/Logs/ailocal/` is removed while the agent runs, launchd neither recreates it nor reopens the descriptors: the process writes to an unlinked inode, `launchctl print` still says running, and every diagnostic is lost with no symptom. Remediation is a mkdir *and* a kickstart; either alone leaves the process writing to nowhere.
- `OLLAMA_FLASH_ATTENTION` and `OLLAMA_KV_CACHE_TYPE` are documented as reaching the **llama_cpp runner only**. The MLX runner takes neither, so every MLX-served role pays unquantized fp16 KV regardless. Measured 46.2 KB/token at 64K depth, which matches the 45.4 the profiles claim.
- `registry.yaml` engine behaviour re-measured on Ollama 0.32.14 and re-stamped, not version-bumped. MLX: loaded at 24576, processed 57,787 tokens without truncation. llama_cpp: loaded at 20480, processed 10,243 — *half*, because `OLLAMA_NUM_PARALLEL` splits the window into slots.

### New measurement scripts

`tests/measure_agentic.py` compares candidate models for the agentic default — decode, speculation acceptance, cold and warm prefill, resident memory, tool-loop correctness. `tests/measure_sampling.py` A/Bs sampling on executed code. Both are out of the gate, keep no history and assert nothing, like `measure_geometry.py`.

For the record, on this hardware `gemma4:26b-mlx` remains the fastest by a wide margin: 2.9x the decode and 3.8–6x the prefill of `qwen3.8:27b-mlx`. Ollama's MLX build of gemma4 has **no vision**; the GGUF `gemma4:26b` does, and beats qwen3.8 on every axis while keeping it.

### Migration

`ailocal install` preserves a profile you have edited — it compares against the shipped manifest digest and keeps anything that differs. So an untouched profile picks these values up on upgrade; **an edited one does not**. If you have customised `~/.config/ailocal/profiles/`, copy the new `temperature`, `top_k`, `top_p`, `max_output` and `keep_alive` values across by hand, or delete your copy to take the shipped one.

## v0.10.0 — language servers, client alignment, and a runtime that cannot drift silently

`claude-local` now bootstraps a complete, self-sufficient config root, Claude Code's context and output settings match what the backend actually serves, and the generated runtime can no longer disagree with the repository without saying so.

### Language servers in `claude-local`

`ailocal clients claude` enables the official Claude Code LSP plugin for each language whose server binary is already on your machine — Python (`pyright-lsp`), TypeScript/JavaScript (`typescript-lsp`), Go (`gopls-lsp`) and C/C++ (`clangd-lsp`).

ailocal installs no language server and no language ecosystem; a missing server is reported with the command that installs it. Plugins are enabled **only in ailocal's own config root** — hosted `~/.claude` is never modified. Plugin state is per config root, so a fresh root starts empty regardless of what your hosted client has.

### Claude Code now asks for what the backend serves

Claude Code defaults to a 32,000-token output request, while the backend serves the profile's `max_output`. Long answers were truncated and retried rather than ending cleanly. `settings.json` now carries `CLAUDE_CODE_MAX_OUTPUT_TOKENS` and `CLAUDE_CODE_MAX_CONTEXT_TOKENS` derived from the active profile — the same numbers LiteLLM receives.

Those variables are process-wide while the model slots differ, so the generated file also lists the background slots whose smaller limits they cannot express.

### 64 GB tier: more usable context

`architecture` input rises 131,072 → 163,840 (180,224 total), compacting at 139,264. Re-measured cold prefill on the MLX runner justified the increase; the full 262,144 native window was measured and deliberately left unexposed, because a cache miss at that size costs over nine minutes.

### More reliable tool calls on Gemma

Repaired the one `Agent` argument `gemma4` omits, and kept `Skill` and `SendMessage` available — delegation and skill invocation now work instead of failing quietly.

### Configuration ownership

`~/.config/ailocal/.env` held generated secrets and your own provider keys in one file, which is why upgrading it meant offering to destroy your keys. It is now split: generated state is ailocal's, `.env.local` is yours and wins. Existing files migrate automatically, byte-for-byte, without rotating a key.

The persona mechanism is removed. `ENABLE_LSP_TOOL` is no longer written and is retired from existing installs — the LSP tool is built into current Claude Code.

### A runtime that reports its own drift

- `ailocal check` detects a container whose config mount a reinstall detached; previously the proxy answered 200 while serving nothing.
- The gate refuses to run on generated-config drift instead of regenerating over it mid-run.
- The gate refuses to run when the installed package is older than the checkout. `ailocal start` runs the *installed* generator, so a tested change could otherwise be missing from the live runtime with a green suite either side of it. Remediation: `pipx install --force . && ailocal start`.
- Codex keeps its own trust records across regeneration.

### Upgrading

```sh
pipx upgrade ailocal && ailocal start
```

No commands or configuration layout change. Run `ailocal clients claude` to pick up LSP plugins for servers you already have.

## v0.9.1 — context windows sized from measured runner behaviour

Every profile carried context limits inherited from a model backend ailocal no longer runs. This release re-measures the real constraints and re-sizes all four tiers against them. No commands, configuration layout or client files change shape — only the numbers inside the profiles.

### What changed

Context windows and output ceilings rise on every tier:

| Tier | `architecture` input | Auto-compaction (was → now) |
|---|---|---|
| 16 GB | 57,344 → 90,112 | 45,875 → 67,891 |
| 32 GB | 57,344 → 122,880 | 45,875 → 92,262 |
| 64 GB | 81,920 → 131,072 | 49,152 → 111,411 |
| 128 GB | 81,920 → 245,760 | 49,152 → 139,264 |

`implementation` and `review` now get the same input window as `architecture` rather than roughly half of it. Context capacity and role identity are separate concerns; a review that cannot see a whole change is not a cheaper review.

Every tier now compacts at a uniform **85%** of its window, so no tier runs a different safety margin. The window stays per-tier, because it encodes the one thing that genuinely differs: how many tokens that tier's runner can cold-prefill inside its latency budget.

Output ceilings are now set by role rather than per tier, identically everywhere:

| Role | Output | Why |
|---|---|---|
| `architecture` | 16,384 | long design documents |
| `implementation` | 8,192 | large code generation without spending input budget |
| `review` | 16,384 | long review reports |
| `fast` | 4,096 → 8,192 | more than a word, still not a generation tier |
| `completion` (FIM) | 128 → 512 | multi-line suggestions; 128 truncated mid-block |
| `embeddings` | n/a | no generation route |

### Why the old numbers were wrong

They described a llama.cpp/GGUF backend the 64 and 128 GB tiers stopped using when they moved to the MLX runner. The profiles still justified a 49,152 compaction point with "cold prefill ~5 min at ~58K, 13 min at ~88K". Measured cold on 64 GB hardware, `gemma4:26b-mlx` evaluates 137,233 tokens in 229.5s — 88K costs 147s, not 13 minutes.

No model was ever the limit. Every chat model in every tier reports 262,144 native context.

### The 32 GB tier

16 GB and 32 GB previously shared identical geometry and an identical compaction point despite different memory and different models. That was a real defect, but not the obvious one: the four roles on those tiers share one llama.cpp runner, where `num_ctx` is fixed at first load and an over-long prompt is truncated **from the front with HTTP 200 and no error**. They must declare one identical total, so `context_input` and `max_output` offset each other. Raising a single role would have silently clipped the other three. The tier now moves as a unit, and a test enforces the equality.

### Auto-compaction

Ceilings are sized by memory; compaction triggers are sized by latency. These were previously conflated, which is how a tier ended up compacting at less than half the context it could carry.

The trigger is also no longer set by cold-prefill cost alone. An interactive session grows incrementally and hits the prefix cache every turn, so the full cold cost is paid on session *resume*, not per turn — sizing for resume penalised every ordinary turn to protect the rare one.

The full model window remains available for deliberate one-shot work. Compaction is a client-side threshold, not a model limit; ailocal still never summarises conversations itself.

### Deliberately unchanged

- **Embeddings** stay at 2,048. That is `nomic-embed-text`'s real maximum — it clips silently above it and still returns a valid vector. The model's own `num_ctx 8192` default parameter is misleading and should not be followed.
- **Inline completion (FIM)** keeps its 3,968-token input. The model supports 32,768, but there are no recorded requests and no installed consumer, so a larger input window would buy nothing. Its output ceiling does rise to 512, because 128 truncated multi-line completions mid-block.

### Upgrading

Run `ailocal start` after upgrading to regenerate client configuration and restart the proxy.

**If you have edited a file in `~/.config/ailocal/profiles/`, ailocal will not overwrite it** — that is the standing promise about authored policy, and it means a customised profile keeps its old context values. To adopt the new sizing, compare your file against the shipped one and merge, or delete yours and re-run `ailocal install`.

### Notes

The 64 GB tier is measured. The 16, 32 and 128 GB tiers are sized from model limits and from per-token costs measured on 64 GB hardware; no machine of those sizes has run them, and each profile records which of its numbers are measured and which are not. The 128 GB profile is no longer a copy of the 64 GB one.

## v0.9.0 — first public release

ailocal provides a local AI development environment for Apple Silicon Macs, integrating local models with Claude Code, Codex CLI, and VS Code Copilot through a single local gateway.

Everything runs on your own hardware using Ollama and Docker. Supported clients are configured automatically when present, while remaining optional.

### Highlights

**Simple installation**

```sh
brew install --cask docker-desktop ollama-app
brew install pipx
pipx install git+https://github.com/DevelopSolutionsLLC/ailocal.git
ailocal install
ailocal check
```

**Supported clients**

- Claude Code (`claude-local`)
- Codex CLI (`codex-local`)
- VS Code Copilot (`ailocal-*` models)

Clients are optional. ailocal configures only the clients installed on your machine.

**Hardware-aware configuration**

Automatically selects appropriate model profiles for Apple Silicon systems with:

- 16 GB
- 32 GB
- 64 GB
- 128 GB (experimental)

No manual profile editing is required for typical installations.

**Local API**

Provides both an OpenAI-compatible API and an Anthropic-compatible API, allowing local models to work with existing tooling.

**Validation**

`ailocal check` performs an end-to-end validation of prerequisites, runtime, local gateway, models, client configuration, and live inference — with actionable remediation when something is missing.

### What's new

This release includes extensive stabilization work across the project:

- simplified repository structure
- cleaner packaging
- improved installation experience
- automatic client detection
- improved VS Code integration
- improved Claude Code integration
- improved Codex CLI integration
- cleaner configuration ownership
- removal of obsolete generated artifacts
- stronger validation gates
- improved documentation
- comprehensive installation verification

### Known limitations

- Docker Desktop and Ollama must be installed by the user.
- VS Code requires one manual API key paste into its encrypted SecretStorage. This is a limitation of the VS Code extension model rather than ailocal.
- 128 GB hardware profiles remain lightly validated compared to the other configurations.

### Stability

This release establishes the initial public interface for ailocal. Future releases will aim to preserve compatibility for CLI commands, configuration layout, generated client configuration, and profile behaviour. Breaking changes will be documented in release notes.

### Thank you

Thanks to everyone who tested early versions, reported issues, and helped improve the project through repeated installation, packaging, and validation testing.
