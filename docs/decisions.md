# Decisions

Each section is one accepted decision, numbered as originally recorded; numbers are never reused, and a gap is a decision recorded elsewhere or never taken. Evidence labels: `[REAL]` measured on the actual path, `[APPROX]` a reduced or simulated probe, `[UNVERIFIED]` not measured.

## 004 Tool gateway and task classification

Accepted 2026-07; partially superseded at LiteLLM 1.98.0.

**Context.** Claude Code declared 61 tools / 104 KB / 24,448 Qwen tokens on every `/v1/messages` request, about 70% orchestration a local model cannot drive, and a persona holding `Read`/`Grep`/`Bash` crawled the repository before answering a plain question.

**Decision.** `tool_gateway.py` is a LiteLLM pre-call hook; `registry.yaml` is the only source of facts about models, clients, routes and tool groups. Removable groups are the intersection of what the client will drop and what the model class denies, then a task classifier narrows further. Guards: an unclassified task keeps every tool (fail-open); only `conversational` may go below the `always` floor, and only on a genuine first turn; `mention_overrides` lets an explicitly named mechanism outrank an inferred class; the hook registers after `websearch_interception`. Mode is `filter` in `.env`; the Compose default is `off`.

**Consequences.** [REAL, LiteLLM 1.93.0] conversational requests went 61 tools → 1; overhead 0.2–0.7 ms per request. At 1.98.0 LiteLLM expands `namespace` tools itself, so removing them is a real saving and the drop set is `[computer_use, image_generation, shell]`; the earlier "Codex gain is 18%, not 71%" figure is withdrawn and not re-measured. `namespace_expansion` ships disabled and has lost its justification: name a requirement 1.98 does not meet, or delete it with its config and suite. Open: the conversational class does not hold across a multi-turn loop (turn 1 kept 1/61, turns 5–9 kept 48/61) because `first_user_text()` changes under subagent context or compaction; the `conversational` task-class check fails by design until classification survives context changes. `registry.yaml` is read once at `gateway_init`.

**Rejected.** Send everything: the measured behaviour above. Fixed per-model allowlist: cannot tell "explain" from "refactor" on one model. Model self-selection: an extra round trip on the component least able to judge.

**Revisit if** a local model is reliably agentic across the full tool surface, or classification strands an agent in practice.

## 008 Local and hosted models side by side

Accepted 2026-07.

**Context.** Local models are private and free but slower and weaker; hosted are the opposite. Both are wanted on one machine, and a setup where `claude` sometimes means local is worse than either.

**Decision.** `claude-local` and `codex-local` are shell functions that inject process-scoped environment only. `CLAUDE_CONFIG_DIR` / `CODEX_HOME` relocate the whole config root to `~/.config/ailocal/`, so MCP registrations, history, credentials and session state are per root; `~/.claude` and `~/.codex` are never touched. The command name is the mode.

**Consequences.** Hosted clients do not route through LiteLLM, so routing, tool gating and classification affect local paths only; every served model name, including the `claude-*`/`gpt-*` compat names, aliases onto a local capability. `CLAUDE_CODE_DISABLE_1M_CONTEXT=1` keeps the client from requesting a window the backend cannot hold. The wrappers exist only in shells that source `.zshrc`; each root accumulates its own state (Codex's plugin cache regrows to ~77 MB per root, disk only).

**Rejected.** Replace hosted entirely: local models cannot yet carry all work. A `.zshrc` mode switch: invisible global state.

**Revisit if** local models close the gap, or a client stops honouring its config-root variable.

## 010 Host policy is TOML, read by `tomllib`

Accepted 2026-08-07.

**Context.** The five policy files (`profiles/{16,32,64,128}gb`, `profiles/clients`) were YAML read by a ~185-line constrained parser in `policy.py`, written because PyYAML is absent from the host interpreter. `tomllib` is standard library from Python 3.11.

**Decision.** The files are TOML, read by `tomllib`, with no YAML fallback. `registry.yaml` and the generated LiteLLM config stay YAML because LiteLLM defines that format.

**Consequences.** Every construct round-trips, and duplicate keys, duplicate tables and malformed files raise `TOMLDecodeError`; regeneration from YAML and TOML sources was byte-identical. `policy.py` lost 223 lines. Hazard: an unquoted dotted key (`gpt-5.5 = …`) silently nests, so `load_client_policy` requires string `compat` values and the suite asserts the bare form is rejected.

**Rejected.** Keep the hand-written parser: a second parser to keep in step with the schema. PyYAML: a dependency for five small files.

## 011 The artifact capability ships inside ailocal

Accepted 2026-08.

**Context.** Claude Code does not register its hosted `Artifact` tool under API-key auth, so a `claude-local` session could not produce a diagram, page or report.

**Decision.** The renderer ships under `resources/integrations/local-artifacts/`. `ailocal clients claude` provisions a venv for it in the state root, installs `mcp` there, and merges one `artifact` key into the local root's `.claude.json`. `mcp` is a subprocess dependency; nothing in `ailocal/` imports it, so `dependencies = []` holds.

**Consequences.** 5.2 MB of vendored elkjs, mermaid and marked enter the wheel, which is what makes the page's `connect-src 'none'` enforceable. Provisioning needs the network once, content-addressed against `requirements.txt`. `architecture` diagrams need `node`; without it only that format fails. [REAL] clean-machine provisioning preserved `github`/`grepai`, a second run wrote nothing, and `claude-local -p` called `mcp__artifact__publish` with the source landing in `.artifacts/`.

**Rejected.** Keep it external: four extra steps to a `claude-local` that silently cannot draw. Add `mcp` to ailocal's dependencies: breaks standard-library-only for code ailocal never imports.

**Revisit if** Claude Code registers `Artifact` for API-key auth (delete the component, its provisioning, its suite and this section together), or the vendored bundle outgrows a wheel.

## 012 Artifact colour comes from a pinned upstream design system

Accepted 2026-08.

**Context.** The renderer's palette was ~20 hand-picked literals: gated for contrast, but untraceable and without an update path.

**Decision.** Colour values derive from `@carbon/themes@11.80.0` (Apache-2.0, DTCG Format Module 2025.10), generated into `themes/carbon.tokens.json` by `tools/update_carbon_tokens.py` (pinned, integrity-verified, byte-reproducible). The semantic mapping, typography and geometry stay authored in `themes/artifact.tokens.json`; `tokens.py` resolves both. Renderers see semantic names only, and a test asserts they hard-code no colour.

**Consequences.** Bumping upstream is `--pin` plus a commit; `--check` fails a stale tree. Accents take Carbon step 60 on light and 40 on dark: [REAL] 4.53–4.57:1 and 6.15–6.48:1 across ten families, which makes the C4 text label the carrier of meaning in greyscale. [REAL] design gates 25 → 47, artifact suite 171 checks, palette 15.8 KB from 255 KB upstream, 26/26 rendered colours traceable to a token. `NOTICE` carries attribution and modification. The authoritative reference is `src/ailocal/resources/integrations/local-artifacts/DESIGN-SYSTEM.md`.

**Rejected.** Runtime dependency on Carbon: needs Node and the network. Hand-copied values: no provenance, silent drift. Vendor the DTCG files whole: 255 KB for ~30 used tokens. Keep the hand palette: no update path.

## 013 The artifact preview server outlives the session

Accepted 2026-08.

**Context.** Artifact URLs intermittently refused connections. [REAL] Cause: the HTTP listener was a daemon thread inside the stdio MCP process, which Claude Code terminates at session end, so every URL died with its session. A second defect: a session that found the port taken never retried. Both were inherited from upstream `xiagaohui/local-artifacts-for-claude-code`.

**Decision.** `server.py --serve` is one shared, on-demand, idle-exiting preview server, started by the first `publish()` with `start_new_session=True` so the session's `SIGTERM` does not reach it; later sessions probe `/status` and reuse it, and a bind-race loser exits. Publishing crosses the process boundary through the existing 0600 state file, written atomically and polled at 4 Hz; no write endpoint is reintroduced. `publish()` returns a URL only after the server confirms it serves that artifact, otherwise reports "Artifact saved, but NOT viewable" with the source path. The server exits after `LOCAL_ARTIFACTS_IDLE_EXIT` (default 30 minutes) without requests, publishes or an open viewer.

**Consequences.** One ~24 MiB process outlives the session, bounded by the reaper; the gate sets the idle exit to 5 s. [REAL] cold start 0.351 s vs 0.18 s warm; a killed publisher or process group leaves the viewer serving; four racing publishers leave one viewer; a foreign server on the port is refused; `test_lifetime.py` 32 passed. Up to 250 ms between publish and tab update. Windows is [UNVERIFIED].

**Rejected.** Ephemeral port: fixes collision, which was not the defect. A container or the LiteLLM container: 23.6 MiB on the host against 121–854 MiB per container. A login-time service: a session that never draws should cost no process.

## 014 Local research owns its evidence boundary and the only Brave path

Accepted 2026-10-18 (#9, #13).

**Context.** Providers may ignore site filters and some pages cannot be read, so a cited answer must not imply every source was fetched. Operators want Brave used automatically when keyless coverage is thin, within a per-period allowance and no overage; SearXNG's `braveapi` engine discards Brave's rate-limit headers, so neither SearXNG nor LiteLLM's interception can bound spending. [REAL] this account's key reports `Policy: 50;w=1, 0;w=2678400`: no monthly cap is visible.

**Decision.** A bundled MCP component (packaged per 011) exposes `search(query, sites?, preset?, use_brave?)` and optional `answer(question, sites?)`. Site scope is enforced on returned URLs and redirects; records distinguish page text from indexed snippets; only public pages are fetched. The server plans providers per preset and bounds fan-out, concurrency, time and session spend; an identical repeated search is served once more with a warning, then refused. `braveapi` is not a SearXNG engine: the research server calls Brave directly behind a cross-process SQLite ledger that reserves each request under `BEGIN IMMEDIATE` and settles it as billed, not billed or unknown, against `AILOCAL_BRAVE_BUDGET` (default 1,000) per provider period; at most two Brave requests per call; a non-`RATE_LIMITED` 429 or 402 stops spending until reset. Every result carries a `brave.summary` separating the local budget from account-wide usage. `answer` uses keyless providers and the local LiteLLM route with no tools, no history and no hosted fallback, and is registered in claude-local only on opt-in because it shares the inference slot.

**Consequences.** ailocal owns fetch safety, cache correctness and citation checks; a valid source ID does not show a source supports a claim. The ledger counts only this machine; Brave's dashboard usage limit is the account bound. [REAL] local models omitted `brave.summary` from 12 of 12 final answers. General web search in the local clients stays keyless.

**Rejected.** Native search plus a Fetch MCP: leaves provenance and scope to each caller. `braveapi` behind a counter: cannot see quota headers. Patching the engine: forks upstream. A per-process counter: cannot bound concurrent sessions.

**Revisit if** a supported component meets the evidence contract, SearXNG exposes provider headers, Brave publishes a usage API, or scheduling makes the `answer` restriction unnecessary.

## 015 Delegation binds session authority and takes explicit images

Accepted 2026-10-28 (#35–#37).

**Context.** The delegation adapter took only a string prompt, and a resume UUID was not bound to the agent, mode, directory or model that created it; omitted options reused fresh-call defaults, and native clients allow overrides on resume.

**Decision.** Native CLIs keep inference and transcripts. ailocal stores only a private, versioned binding under the state root: UUID, CLI, worker root, mode, requested and effective working directories, alias and execution-policy fingerprint; no prompt, reply, transcript or image bytes. Only bound IDs resume; ID-only resumes inherit, conflicts and policy changes fail before launch, and the operator ceiling is rechecked. Images are an optional list of explicit local paths inside `cwd`: four PNG/JPEG, 5 MiB, 8192 px per side, 16 Mpx each, validated with macOS `sips`, staged as private copies, delivered as Claude structured input or repeated Codex image flags. A native completion without a final reply is `DELEGATE_EMPTY` carrying `resume=UUID`; no automatic retry, mode change or reasoning-to-answer promotion.

**Consequences.** Resume cannot silently switch model or reuse a stronger session under a weaker mode. Deleting binding state makes native sessions unmanaged, not deleted. Remote URLs, parent-conversation copying, video and PDF are outside the interface.

**Rejected.** UUID plus prompt advice: scope unenforced. Reading native transcripts: a second history reader coupled to two clients. Signed resume tokens: a new key lifecycle. Mode change on resume: an untested transition. Filenames in prose or parent-generated base64: no guaranteed binary input, inflated arguments.

## 016 Qwen tool-loop history keeps the thinking-mode signature

Accepted 2026-10-29 (#38).

**Context.** With thinking on, Qwen3.5 4B/9B could finish a correct tool loop with its answer inside an open think block and no visible content. [REAL production inference; APPROX one captured Codex conversation, 2026-10-29] earlier assistant turns reached the model as empty `<think>\n\n</think>` blocks, the non-thinking signature: the stock renderer ended empty in 9 of 12 replays, restored or omitted blocks in none. Two causes: Ollama's `Qwen35Renderer` writes a think block for every post-query assistant turn, and LiteLLM 1.106.2's non-streaming Responses bridge emits reasoning without `summary`, which Codex 0.165 drops.

**Decision.** A reviewed Ollama patch omits the think block of a completed assistant turn in the current tool loop when thinking is on and the turn has no reasoning; reference rendering is unchanged elsewhere, and `prepare()` must execute the three history regressions. `tool_repair` gives each de-streamed reasoning item the `summary_text` form, so Codex replays real reasoning. No client message is dropped, reordered or invented; `DELEGATE_EMPTY` stays an error.

**Consequences.** The patch is reapplied and its regressions rerun on every Ollama base; it retires when upstream renders the case or every client replays reasoning, and the `tool_repair` normalisation retires when LiteLLM's bridge emits `summary`. No shipped profile currently selects a role that needs the patch.

**Rejected.** A decoder grammar forbidding end-of-generation in thinking: treats the symptom and changes sampling. Disabling thinking, retrying or promoting reasoning: hides the defect. Replay only: depends on every client and two third-party hops.

## 017 Local client roots publish an instruction budget; delegated denials are reported

Accepted 2026-10-29 (#39, #47, DevelopSolutionsLLC/cadence#64).

**Context.** ailocal and Cadence each run without the other; their only seam is the versioned `integration-contract.json`. Cadence composes `CLAUDE.md`/`AGENTS.md` into ailocal's roots. [REAL claude-local 2.1.308, 32gb Qwen3.5 9B thinking; APPROX three fixture tasks, 2026-10-29] with the 17 KB hosted policy, auto memory on failed 3/6 and off passed 4/6 (one run re-read `CLAUDE.md` ~90 times); with the file excluded, 9/9 passed in ~36 s instead of 55 s. A delegated child retried one denied `Read` 228 times, and headless Claude reports denied runs as `subtype: success`.

**Decision.** ailocal publishes `instructions.<client>.max_bytes` (contract schema 3) from `instruction_max_bytes` in `clients.toml`, default 4096, replaced per tier by `instruction_max_bytes_by_tier` where measured; `ailocal check` warns when always-on instructions plus the output of every hook ailocal registers exceed it, and never rewrites the file. Cadence composes a compact policy for a published budget and refuses to write over it. `claude-local` defaults `autoMemoryEnabled: false`. Delegated Claude runs with `--permission-prompts none` and the result reports `permission_denials`.

**Consequences.** [REAL 2026-11-04] #60 cut the guide hook to 1,368–1,742 bytes for a named model; #62 excludes the hosted `~/.claude/CLAUDE.md` and `~/.claude/rules/` (13,335 bytes loaded as ancestor memory); #66 denies eight unused grepai tools (7.2 KB). [REAL claude-local, 128gb gemma4:26b-qat-mtp, stock Ollama 0.40.14, 2026-11-07; APPROX three fixture tasks] 4.6 KB and 8.2 KB always-on both passed 3/3 fix and scope tasks; both failed 5/5 on a denied-write task, so denial reporting remains the guard; `claude.instruction_max_bytes_by_tier = { "128gb" = 8192 }`. Codex and the other tiers keep 4,096, unmeasured. A Cadence without schema 3 fails closed; Codex denials stay invisible where its JSON stream omits them.

**Rejected.** ailocal excludes the file itself: silently overrides a co-installed tool. ailocal writes its own instruction file: two writers for one path. Fail a delegation on any denial: some denials are harmless.

## 018 The chat roles are `primary` and an optional `fast`

Accepted 2026-11-05 (#89).

**Context.** Read from the 0.15.1 profiles: every tier served `architecture`, `implementation` and `review` from one backend with one thinking mode, differing only in output reserve and prose; `fast` was that backend with thinking off.

**Decision.** The roles are `primary`, `fast`, `cyber` and `completion` (`policy.ROLES`). `primary` thinks on 64/128 GB and not on 16/32 GB. `fast` (the primary with thinking off) is declared only where the primary thinks; a slot, compat id or default naming it elsewhere resolves to `primary` through `policy.resolve_capability()`. Claude opus, sonnet and fable map to `primary`, haiku to `fast`. The retired names are served for one release as deprecated LiteLLM aliases (`policy.RETIRED_ROLES`) and removed in 0.17. A profile still declaring a retired section fails closed; `ailocal install` migrates it (`install.migrate_profile_roles`): `[primary]` takes `[architecture]` verbatim, a conflicting edit is reported and nothing is written, originals are backed up.

**Consequences.** The picker, Codex catalog, VS Code group and LiteLLM `model_list` each list one chat model plus `fast` where it exists. The alias override is per role (`AILOCAL_PRIMARY_ALIAS_OVERRIDE`, `AILOCAL_FAST_ALIAS_OVERRIDE`). [REAL 2026-11-05] ailocal-owned always-on Claude context is 2,100 bytes on 64/128 GB and 1,549 on 16/32 GB. No backend, geometry, sampling or thinking mode changed for any request.

**Rejected.** Keep the names as roles on one backend: four entries for one thing. `fast` on every tier: a second name with a smaller reserve. Resolve absent `fast` in each consumer: per-tier cases that can disagree. Precedence-based conflict migration: discards an operator value silently.

## 019 Off loopback, the proxy is reached only through a TLS sidecar

Accepted 2026-11-16 (#126).

**Context.** `ailocal bind lan` published LiteLLM on `0.0.0.0` over plain HTTP. Every request carries the master key as a bearer token, and prompts and completions travel with it, so anyone on the network path could read both. LiteLLM's own `--ssl_keyfile_path` serves one listener, which would force HTTPS and a trusted CA on every local client for no gain: reading loopback traffic needs root, and root reads the key from `$AILOCAL_STATE/env`.

**Decision.** The proxy always publishes `127.0.0.1`; no setting moves it. `ailocal bind lan|<ip>` validates a private IPv4 address of this machine, issues TLS material and only then records the address; `ailocal start` merges `deploy/tls/compose.yaml`, a ghostunnel sidecar that terminates TLS on that address alone (`AILOCAL_TLS_PORT`, default 4443) and forwards bytes to `litellm:4000` over the internal Compose network. ailocal is its own CA (`tls.py`, the `openssl` CLI, ECDSA P-256): a 10-year CA whose name constraints permit only RFC 1918, RFC 6598 and link-local IPv4 and `.local`, and a 397-day server certificate whose SANs are the LAN IP and `<LocalHostName>.local`, reissued by `ailocal start` inside 30 days of expiry or when the address changes, under the same CA. Keys are 0600 in 0700 directories under `$AILOCAL_STATE/tls`; only `server/` is mounted, read-only, into a read-only, capability-free container running as the host user. Verification is a TLS handshake against the CA, never a parse. A bind that cannot be issued and verified is refused and nothing is written; `ailocal start` refuses one before touching Docker, including a pre-#126 `AILOCAL_BIND=0.0.0.0`; `ailocal check` fails any off-loopback listener that answers cleartext HTTP, is not the sidecar on the bound address, or serves TLS the CA does not verify.

**Sidecar choice.** Read 2026-11-16 from GitHub, Docker Hub and OSV. ghostunnel v1.11.5 (Apache-2.0, published 2026-10-21, a Go 1.27.3 security release): a TLS-only proxy that never parses HTTP on the data path, an official distroless image (no shell, SBOM and provenance attestations), GitHub releases that `version_policy` already reads, and no GitHub or OSV advisory against any release. Docker Scout listed two HIGH findings in its dependencies, neither reachable in this configuration by import inspection of the vendored v1.11.5 tree ([APPROX]; govulncheck was not run): GO-2026-6860/6866 are in `x/net/html`, which nothing imports, and GHSA-mgcc-cww5-fp2q is JWK parsing in go-jose, reached only through SPIFFE or ACME flags not passed. GO-2026-6859 (`net/http` server) is reached only through `--status`, not passed. `ailocal audit` maps the image to `ghostunnel/ghostunnel` and `ailocal update` applies the version policy to its releases.

**Consequences.** Local clients are unchanged: plain HTTP on `127.0.0.1:4000`, no CA. A LAN client uses `https://<ip>:4443` and trusts `$AILOCAL_STATE/tls/ca/ca.pem`; deleting the state root mints a new CA, which every client must trust again. A client misconfigured with `http://<ip>:4443` still sends its request, key included, before the handshake fails: a server cannot refuse bytes already sent, so documentation names only the `https://` URL. ghostunnel's Landlock sandbox is off (`--disable-landlock`): on Docker Desktop 4.99.0 (linuxkit 7.0.14) it denied reading the bind-mounted certificate, while the same files on a named volume loaded [REAL, 2026-11-16]. The sidecar has no container healthcheck, because the image has no client; `ailocal start` and `ailocal check` probe the LAN address over TLS instead. [APPROX] The end-to-end proof dialled the LAN address from this host and from a separate container, not from a second machine.

**Rejected.** LiteLLM's native TLS: every local client would need HTTPS and the CA. Caddy: an HTTP server with a file server and dynamic config, and five advisories published 2026-11-04 against ≤ 2.11.7, one HIGH. nginx and HAProxy: C HTTP parsers for a byte-forwarding job; HAProxy publishes no GitHub releases for the version policy. stunnel: no official image. A user-supplied certificate: a second trust path to validate, with no demand yet. Mutual TLS: the master key already authenticates clients, and client certificates are a second credential to distribute. A named volume to keep Landlock: a second copy of the key with its own lifecycle.

**Amended 2026-12-16 (#212).** A certificate the operator supplies is served when present. Claude Code cannot verify the CA's IP name constraints (`UNSUPPORTED_CONSTRAINT_TYPE`, #192), and the owner already issues LAN certificates from pfSense, which clients trust without another CA. When `<config>/tls/cert.pem` and `key.pem` exist, `ailocal bind` and `ailocal start` copy them to `server/` and create no CA; an optional `ca.pem` is the authority verification trusts, otherwise the system roots. Clients use the certificate's name: `AILOCAL_TLS_NAME`, else the address if it is a SAN, else the first non-wildcard DNS SAN. Verification is the same handshake against that trust and name. The issuer renews; `ailocal start` installs a changed file and recreates the sidecar, and `ailocal check` fails inside 30 days of expiry. The ailocal CA remains the default without supplied files, and its constraints are unchanged.

**Revisit if** Docker Desktop file sharing supports Landlock (drop `--disable-landlock`), a client cannot honour name constraints, a user needs a public or IPv6 address, or LiteLLM serves TLS on a second listener.

## 020 `ailocal audit` scans running image layers with trivy

Accepted 2026-12-02 (#159).

**Context.** `ailocal audit` matched each image by its tag's version against the publisher's advisories and, for LiteLLM, PyPI. The packages inside the image were covered only by a manual trivy command in the candidate review, which nothing ran between promotions. [REAL] 2026-12-02, trivy 0.76.2 on the running images: LiteLLM v1.111.0 carried 7 HIGH findings with a fixed package (OpenSSL 4.0.3 in Wolfi, `semver` 3.1.0) among 64, and SearXNG 2026.10.17 one CRITICAL (certifi 2026.7.22; the advisory is dated 2026-10-26, eight days after the digest was pinned and scanned clean). A scan made at promotion goes stale; a pin's version says nothing about its base image.

**Decision.** `ailocal audit` scans every running service image by image ID with `trivy image --image-src docker --scanners vuln`, one at a time, and adds one result of kind `image-layers` per image beside that image's pin (`imagescan.py`). A finding of severity HIGH or CRITICAL for which the distribution or registry publishes a fixed package is an advisory, and the layer result is `affected`; one advisory per vulnerability ID names every package. Findings below HIGH, and HIGH or CRITICAL findings with no fixed package, are counted in the result's note and not raised: no image can ship a fix that does not exist, and a Debian-based image carries dozens of such findings. Reachability is not part of the rule: trivy reads the package inventory, not call paths, so `affected` means the package version is present, and triage (maintenance, security review) establishes whether the defect is reached. A missing trivy, a non-zero exit, a timeout, a report that is not schema 2 or names no package inventory, and a container whose image ID Docker does not name are each `unverified`. The scan runs on every `ailocal audit`, because every result of that command is a live answer and Cadence reuses the record for a week; trivy keeps its own database cache and downloads only when its copy has expired. trivy is required: the README installs it and `ailocal check` fails without it. The audit record is schema 4.

**Consequences.** An audit takes longer by the scans: [REAL] 2026-12-02, a first scan took 10 s for one image including the database download and 1 to 8 s for each other image; with trivy's cache current the whole audit, two images scanned, ran in 10 s. A layer finding is cleared only by promoting an image that ships the fixed package or by the publisher rebuilding; ailocal has no disposition mechanism, so an unreachable finding stays `affected` with its triage recorded in the issue; Cadence's dispositions hold it ([021](#021-reviewed-findings-are-held-in-cadence-not-in-ailocal-audit)). A declared image that is not running (the TLS sidecar on a loopback install) has no layer result. trivy's version is whatever Homebrew installed, named in each result's sources; ailocal does not pin it.

**Rejected.** Raising every severity: 64 findings for LiteLLM, 57 of them LOW or MEDIUM, would bury the pins. Raising unfixed HIGH and CRITICAL findings: nothing the operator can promote clears them. Caching scan results per image ID: the database changes daily while the image does not, so a cached clean result would outlive the advisory that ends it. Docker Scout: needs a Docker login. Scanning the declared reference instead of the running image ID: the audit's subject is what runs, and drift from the declaration is `ailocal check`'s finding.

**Revisit if** a disposition mechanism lands in ailocal (then unfixed findings can be raised and assessed; Cadence holds reviewed findings instead, [021](#021-reviewed-findings-are-held-in-cadence-not-in-ailocal-audit)), trivy's report schema changes, or scan time grows past the time the advisory queries take.

## 021 Reviewed findings are held in Cadence, not in `ailocal audit`

Accepted 2026-12-03 (#161).

**Context.** `ailocal audit` raised three HIGH image-layer findings against LiteLLM 1.111.0 (CVE-2026-107494 and CVE-2026-124709 in OpenSSL 4.0.3, CVE-2026-140095 in `semver` 3.1.0) and six CPython 3.14.8 advisories against the SearXNG image's interpreter (#145). Triage found none reachable here, and no newer image fixes them: [REAL] 2026-12-03, LiteLLM 1.111.1 and 1.112.0 carry the same three, and SearXNG 2026.12.3 still ships CPython 3.14.8. `cadence audit --local` reads ailocal's audit record and holds each finding with a disposition. A disposition is an exact advisory, component and version, plus the advisory's updated time, a revisit date of at most 90 days and conditions on the shipped files. Each one is reviewed in a pull request and lapses when any of those changes (DevelopSolutionsLLC/cadence#339, #343).

**Decision.** Reviewed findings are held only by Cadence's dispositions. `ailocal audit` reports every live finding and exits non-zero while one is `affected`; it reads no reviewed-finding record. The question "is anything affected and not yet reviewed?" is answered by `cadence audit --local`. ailocal's triage evidence stays in its issue, which the disposition cites.

**Consequences.** `ailocal audit` exits 1 for as long as a held finding exists. Its output alone cannot separate an assessed finding from a new one, so the weekly review reads `cadence audit --local` for that. A host without Cadence sees every finding as `affected`, with its triage in the issue. When an advisory, a version or a revisit date changes, Cadence alerts again, and ailocal needs no change.

**Rejected.** A second disposition record inside ailocal: it would hold the same assessments as Cadence under a second set of expiry rules, and the two would drift. Having `ailocal audit` read Cadence's verdict: Cadence reads ailocal's record to reach that verdict, so the two would depend on each other.

**Revisit if** ailocal must run reviewed audits without Cadence, or Cadence stops reading ailocal's audit record.

## 022 Machines share an owner-set key; apps reach Ollama only through the proxy

Accepted 2026-12-11 (#180).

**Context.** One owner ran ailocal on three Macs, each with its own generated master key, and an app that speaks Ollama's native API (`/api/chat` with images, `/api/ps`) reached one Mac by opening Ollama on `0.0.0.0:11434` with no authentication. Anyone on the network could run, pull or delete models there. Since LiteLLM 1.84.0 the open-source proxy authenticates pass-through routes (`auth: true`); 1.111.0 is pinned.

**Decision.** `ailocal key set` writes an owner-supplied key into the generated env file, which every reader of the key uses, and refuses while `.env.local` holds one. The LiteLLM config passes `/ollama/api/<route>` to the local Ollama for an allowlist of inference and read routes, each with `auth: true`; targets are literal URLs resolved as Compose resolves `OLLAMA_URL`. Ollama stays on loopback.

**Consequences.** One key, kept outside ailocal, opens every Mac that has it; rotating it means running `ailocal key set` on each. A key holder can run any installed model on a Mac but cannot pull, create or delete one; `ailocal models require` does that on the Mac. A wrong key is refused with 400 ("No connected db"), not 401, because LiteLLM looks an unknown key up in a database the proxy does not have.

**Rejected.** Virtual keys per app: they need LiteLLM's Postgres database, and per-key route lists (`allowed_passthrough_routes`) are Enterprise-only. One `/ollama` route with `include_subpath`: it also forwards pull and delete. Keeping the key in `.env.local`: the shell launchers and checks read only the generated file, so the key would split. Rewriting apps for the OpenAI API: ailocal's model list holds only its own roles, so an app's model would still need a route.

**Revisit if** LiteLLM's open-source build gains per-key route lists, or ailocal adds a database.

## 023 Research uses a search engine only within its terms

Accepted 2026-12-16 (#178).

**Context.** Mojeek's terms (§3.5, read 2026-12-04) forbid access "by any automated means (unless you are an authorised Mojeek API user)" and scraping without consent. SearXNG's Mojeek engine solves Mojeek's proof-of-work CAPTCHA to search, and upstream ships it inactive for that reason. Mojeek also suspended this machine's address after a burst of queries (27 `403` responses on 2026-12-04).

**Decision.** SearXNG loads no Mojeek engine. General web search runs on Keenable and mwmbl, both official keyless APIs; a `site:` search runs on Keenable, then Brave when keyless coverage is thin.

**Consequences.** A site Keenable returns nothing on-topic for has no keyless second source; without a Brave key, that search reports thin coverage. General web has two engines, so one outage halves it.

**Rejected.** Keeping Mojeek and recording the terms as accepted: the terms forbid exactly this use. Mojeek's paid Search API as a keyed provider beside Brave: SearXNG's engine has no API mode, so it needs its own client, allowance and ledger, about the size of `brave.py`, for a second paid fallback.

**Revisit if** a keyless engine that honours `site:` permits automated access, or SearXNG's Mojeek engine gains API-key support (searxng/searxng#6681).

## 024 A research date floor is applied per engine and reported

Accepted 2026-12-19 (#216).

**Context.** A caller reviewing reports posted after an event, such as a firmware release, needs results from a date onward. `search` had no date argument and sources carried no date, so callers estimated dates from snippets. The engines differ (documentation read 2026-12-19). [Hacker News' Algolia API](https://hn.algolia.com/api) filters with `numericFilters=created_at_i>…` and returns `created_at`, but SearXNG 2026.12.1's `hackernews` engine exposes only `time_range` (`day`, `week`, `month`, `year`, counted back from now). [Brave](https://api-dashboard.search.brave.com/api-reference/web/search/get) takes `freshness=YYYY-MM-DDtoYYYY-MM-DD` and returns `page_age`. [Keenable's API](https://docs.keenable.ai/api-reference/openapi.json) takes `published_after` and returns `published_at`, but SearXNG's `keenable` engine sends only `query` and `mode`, so the date reaches ailocal and the filter does not. [mwmbl's API](https://api.mwmbl.org/api/v1/openapi.json) takes only `s` and returns `url`, `title`, `extract` and `source`.

**Decision.** `search` takes `since` (`YYYY-MM-DD`, refused as `INVALID_SINCE` otherwise). An engine SearXNG reports with `time_range_support` receives the narrowest `time_range` that reaches the date; Brave receives `freshness` from `since` to today, only on a request the Brave policy of 014 already makes. Every result with a date is then compared with `since` as a UTC day and dropped when older, whichever engine returned it. A result with no date is kept. Sources carry `published` and `date_filtered`; each attempt and the response say per engine `native`, `post_filtered` or `unsupported`, and `SINCE_NOT_APPLIED` warns when any source was not checked.

**Consequences.** With a `time_range`, SearXNG's Hacker News engine orders its 30 hits by date, not relevance; a window wider than the date loses none, because the newest come first and the date check drops the rest. A date more than 364 days back sends no `time_range` and relies on returned dates. Keenable's undated pages are kept unverified, where its own `published_after` would leave them out. With `since`, keyless coverage is thinner, so an unset `use_brave` reaches Brave more often, within the same budget. `since` joins the cache key and the repeated-call signature.

**Rejected.** Calling Hacker News or Keenable directly for an exact filter: a second client and failure path beside SearXNG for each. Mounting a patched SearXNG engine: forks upstream (014). Dropping undated results: hides pages that may match, and the caller cannot tell absence from omission. Turning Brave on when `since` is set: spends a metered provider the caller did not ask for.

**Revisit if** SearXNG's `keenable` engine passes a publication bound, its `hackernews` engine accepts an absolute date, or mwmbl returns dates.

## 025 Client-only connections use the existing gateway

Accepted 2026-12-24 (#220).

**Context.** A client Mac can reach an existing LiteLLM gateway over HTTPS without having Docker, Ollama, model weights or a local proxy. Full-install generation and lifecycle operations assume those services and must not run on a client-only machine.

**Decision.** Client-only setup authenticates the existing gateway, requires the primary chat alias with its advertised limits, and saves the origin, key, limits and an optional copy of the public CA in private state. A launch uses that record without a request and fixes routing on the client's command line and in its environment. Separate roots allow a full installation to coexist. No remote audit or Cadence integration contract is asserted.

**Why arguments and not generated files.** Codex and Claude Code save settings into the same files a generator would own, so verifying those files refused every launch after the first saved setting. Arguments outrank them and need no ownership rule. Codex marks `-c` as deprecated, but a profile file ranks below a trusted project's configuration, which could then move the key.

**OpenCode.** Version 2.6.1 enables its native LiteLLM provider explicitly and pins the provider's own transport package to avoid a startup race when discovery is slow. A standalone private server imports the key through stdin into a temporary credential store, keeping key variables out of tool environments. The same-user file-access limitation and temporary history are documented in the guide.

**Evidence and limits.** `tests/remote-client-fixture.py` runs the real clients against a scripted private-CA gateway while project and saved settings try to redirect them. Dated results are in [maintenance.md](maintenance.md#client-only-compatibility-evidence).

**Rejected.** Installing the full inference stack on a client; storing the server environment or private keys; a new forwarding daemon; a guessed hardware profile; treating a models list as proof of tool support; publishing a local-server audit for a remote gateway; exact client version pins, which refused Claude Code within four days; comparing the gateway's models at every launch, which locked all clients out after a server profile change.

## 026 ailocal installs OpenCode and configures the user's own settings

Accepted 2026-12-24 (#238).

**Context.** `opencode-local` wrapped OpenCode in a temporary profile, refused every version but one, and left the download to the user. Plain OpenCode finds Ollama's models by itself, but not the profile's limits: on a 32 GB Mac the same model loaded with 32,768 tokens there and 163,840 through the proxy (2026-12-24).

**Decision.** A full installation downloads one tested release, checks a pinned SHA-256, and links it beside `ailocal`. It adds an `ailocal` provider to the user's OpenCode settings, with explicit limits and a reference to a private key file. The first change to existing settings needs `ailocal clients opencode`; later changes touch only the provider. An `opencode` from elsewhere is never replaced. This is the one client ailocal installs, because its settings format and version move together.

**Consequences.** OpenCode 2.6.1 answers from a free online provider, without saying so, when it cannot resolve the default model (observed 2026-12-24). Settings that ailocal creates therefore deny that provider, and OpenCode then stops with an error. Signing in to an online provider stays possible, so a session is local by default, not by guarantee; the guide gives the policy that guarantees it. OpenCode's updater is off, so a fix reaches users through an ailocal release. Client-only Macs keep `opencode-local`, which needs a private CA in the client's environment and has no local proxy to configure.

**Rejected.** Homebrew's formula: it follows its own schedule (2.5.1 on 2026-12-24) and would move ahead of the tested version. LiteLLM discovery: it lists every compatibility alias, 18 entries for three models. Marking `ailocal-fast` as OpenCode's small model through `family`: OpenCode also reads that field for model-specific behaviour.

**Revisit if** OpenCode reads limits from Ollama's running configuration, or its settings accept a CA file.

## 027 Every model list names the model, and OpenCode's the machine

Accepted 2026-12-30 (#265).

**Context.** Every ailocal gateway serves the same aliases, so OpenCode's list showed several entries called `ailocal-primary`. A second gateway typed into the settings by hand had wrong limits after its profile changed.

**Decision.** An entry is named `<alias> · <model>` and its group `ailocal · <machine>`, for example `ailocal-cyber · Spellbreak Qwen 4 35B Unrestricted` in `ailocal · m3`. The model's readable name is `model_guidance.name` in the profile. The proxy serves it as `display_name` in `/model/info`, where another gateway's ailocal reads it; a release without that field shows the selection name. Claude Code, Codex and VS Code use the same label. `AILOCAL_PEERS` lists the other gateways. ailocal writes one provider for each, with this machine's own key file, and refreshes it at every start. It owns only providers that use this key file and carry its name; one typed by hand is replaced only when `AILOCAL_PEERS` names it.

**Online models.** The shipped default still hides OpenCode's free online provider, and an empty `policies` list is kept as the user's choice. OpenCode 2.6.1 has no error for a default model that it cannot resolve: it takes the last session's model, then the newest one. The local primary is therefore dated 2099-12-31. In a scratch profile whose default model did not exist, OpenCode chose a free online model without that date and the local primary with it ([REAL] 2026-12-30). The date does not help when the last session was online.

**Limit.** A gateway that is off costs a start about 5 seconds. One that sends its answer very slowly has no total time limit.

**Rejected.** LiteLLM discovery in OpenCode: it lists all 18 aliases and reports the input limit as the window. Raw model tags as aliases: every client would need a new setting after each profile change.

**Revisit if** OpenCode reports an unresolved default model as an error; check the order again at each version change.

## 028 Splash can serve the large models of a large Mac

Accepted 2026-12-31 (#275).

**Context.** On a 128 GB M5 Max, Splash 1.9.3 took 8 to 12 minutes for a set of five OpenCode jobs with the stock Qwen4 35B, against 14 to 23 on Ollama with the same weights. It read a long prompt at 8,182 tokens/s against 1,890, and both engines recalled every planted code up to 366K tokens (2026-12-30). On a 64 GB M3 Max the first word after 98,978 tokens came in 60 seconds against 117 (2026-12-31).

**Decision.** A role may name `engine = "splash"`. Ollama stays the owner of every model file and serves all other roles; clients and aliases do not change. The engine is off in every shipped profile.

**Consequences.** Two engines share one GPU and one memory, and neither gives way to the other, so the operator states a limit and a reserve. `primary` and `cyber` have a server each and take turns: a switch waits for the answer in progress, frees one model and loads the other in 2 to 5 seconds. The repeat notice does not cover it. Its bundled Python packages are not in the audit, only its own advisories.

**Rejected.** Replacing Ollama: Splash does not serve autocomplete or embeddings. Both models in memory at once: 12% of a 64 GB Mac stayed free, and two servers that work at once slow each other down. llama-swap before the servers: it stops and starts the process, and a start took 39 seconds on an M3 Max. Falling back to Ollama when Splash fails: the user would not learn that the fast engine is off.

**Revisit if** Ollama reaches a similar speed with this model, or Splash releases a change that the pinned version needs for safety.

## 029 A Mac can run without Ollama

Accepted 2026-12-31 (#282).

**Context.** With the main and the cyber model on Splash (028), Ollama stayed for one 3 GB autocomplete model and because Splash read its weights from Ollama's store. That kept a second engine, three launchd agents and its updates and advisories on the Mac.

**Decision.** ailocal keeps the weights of a role on another engine in its own store, by pinned commit. `[completion]` may name `engine = "llama-server"`. `AILOCAL_OLLAMA=off` takes Ollama out of install, start, check, audit and update. It is a setting and not a conclusion from the profile, because an operator's other apps may call the same Ollama.

**Consequences.** A role on Splash must name the files of a pinned commit; the form that names an Ollama pull is refused there. While both stores exist on one volume, the files are hard links, so deleting Ollama's copy frees nothing until the other goes too. There are two engines to pin and audit in place of one. Ollama remains the default and the only engine below an M3.

**Rejected.** Autocomplete on Splash: it has no such endpoint. The large models on llama-server: Splash was faster with the same files (028). Turning Ollama off without a setting: apps that ailocal does not know would stop.

**Revisit if** Splash runs on an M2 or serves autocomplete.
