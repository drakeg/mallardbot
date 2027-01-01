# Delivery sprints

## Sprint 0 — Independent foundation (v0.1.0 candidate)
Status: functional MVP verified locally, CI correction in PR.
- [x] REA static reference investigation, evidence and license boundary
- [x] Independent Python and web frontend scaffold
- [x] Owner bootstrap, roles, sessions, CSRF, encrypted model secrets
- [x] Models/providers, agent CRUD, conversation persistence, local model API
- [x] Docker Compose, health check, docs, test suite and CI
- [x] Validate complete local browser owner → model → agent → chat workflow with live Ollama
- [x] Validate clean Docker image build and healthy local HTTP server
- [x] Green GitHub Actions required checks after import-path correction
- [x] Test backup/restore and production PostgreSQL concurrency

## Sprint 1 — Tool-capable agents and usability
Acceptance: authenticated user can give an agent an explicit limited tool grant; every sensitive action requires approval, is logged and is cancellable.
- [x] Incremental HTTP streaming with stop, retry and regenerate
- [x] Typed tool registry with deny-by-default capabilities
- [x] Safe workspace files and URL fetch tools with tests
- [x] Agent routing, tool output transcript, bounded context and retries
- [x] Polished mobile navigation and browser E2E tests
- [x] Verify tool calling with a real model (Ollama qwen3:4b cloned Hello-World through the browser after approval)

## Sprint 2 — Scheduling, channels and multi-agent collaboration
Acceptance: time-triggered actions are persisted, can be disabled and resume correctly after restart.
- [x] Alembic migrations adopting v0.1/v0.2 databases; PostgreSQL suite in CI
- [x] Backup/restore command and trusted-proxy, host and origin validation
- [x] Scheduler, idempotent queue, retry and status dashboard
- [x] Notify users of failed runs and pending approvals
- [x] Structured multi-agent handoffs
- [x] Telegram/Discord via official APIs, gated by credentials and policies (tested with local stand-ins, not the live services)
- [x] Outbound email, webhook, Slack and Discord connectors (tested with local servers, not the live services)
- [x] MCP tool connections (Streamable HTTP), tested against the official SDK server
- [x] Inbound integrations: webhook triggers and chat bots

## Sprint 3 — Commercial pilot
Acceptance: SMB can install, create users, connect private models, and complete a representative workflow without developer help.
- [ ] Multi-tenancy decision and enterprise SSO feasibility
- [x] Backup/restore from the browser and the command line, portable between SQLite and PostgreSQL
- [ ] Customer interview, priced pilot, onboarding and support workflow
- [ ] Observability, threat model, accessibility and releases

### Sprint 3 increment — Provider reliability
- [x] Distinguish authentication, timeout, unsupported listing and malformed response errors.
- [x] Deduplicate model IDs and identify the tested provider in the UI.
- [x] Validate live tool calling and browser deployment (Git clone browser smoke, LAN Docker health).

### Private agent memory increment
- [x] Per-user, per-agent persistent memory with edit and clear controls.
- [x] Include saved context in model requests; no automatic memory capture.

### Flock identity increment
- [x] Original duck avatars, persistent selection, dashboard and chat integration.
- [x] Idle and response animations with reduced-motion support.
- [ ] Expanded expressions, accessories, theme controls and activity dashboard.

### Action-capable agents increment
Acceptance: a tool-enabled agent can actually clone a public GitHub repository after user approval, inspect its files, and remove a clone with separate approval.
- [x] Typed clone and removal tools, no raw shell or host mounts.
- [x] Workspace quotas, staged checkout, URL allowlist, approval and isolation tests.
- [x] Preserve repository metadata in backups.
- [x] Private repository authentication with a personal token; branch, status and diff tools.
- [x] Commits, pushes and pull requests with approval.
- [ ] Isolated command execution.

### Conversation approvals and action transparency
- [x] Allow once or grant workspace clone/write actions for the current chat; revoke and audit.
- [x] Explicit action purpose, destination, exact arguments, write diff and execution status.
- [x] Read/list tools proceed without conversational permission.
- [x] Scope isolation, per-call external/destructive approval, browser and API coverage.

### MCP, memory and provider health increment
- [x] MCP servers with encrypted tokens, reviewed per-agent grants and approval of every call.
- [x] Grants and approvals end when a tool definition or server address changes.
- [x] Provider readiness test: list, streaming, tool request, tool result; named schema quirks.
- [x] Retry notices, separate timeout and connection messages, no automatic repeat after a timeout.
- [x] Agents propose memory with approval; explicit delete and edit-conflict protection.
- [ ] Repeat the readiness test with a real model (none was reachable during this increment; the last live check was qwen3:4b with the Git tools).
- [x] MCP OAuth sign-in and per-user tokens (tested against the official SDK server).

### Accounts, inbound and recovery increment (v0.6.0)
- [x] Personal MCP sign-in: discovery, PKCE, registration, refresh, scope requests, sign-out.
- [x] Persistent inbound queue shared by webhook triggers and bots; signatures, repeats, limits.
- [x] Account linking by one-time code; approvals stay in the browser.
- [x] `python -m app.recover` and a hint on the sign-in page.
- [ ] Try the bots with real Telegram and Discord accounts, and sign-in with a hosted MCP server.

### Git publishing, repository rules, work items and browser backup increment (v0.7.0)
- [x] Commit, push and pull request tools; approval tied to the exact tree, commits or branches.
- [x] Rules per person and repository, enforced when requested and again before running.
- [x] Work items shared between one person's conversations and agents, with history.
- [x] Backup download, checked restore over an installation in use, and restore on first run.
- [x] Bot fixes from a review against the service documentation: rate-limit waits, no repeated parts after a failed send, emoji-safe message lengths, Telegram renumbering after a quiet week, a clear message when a webhook is set.
- [ ] Confirm publishing with a real GitHub token, and the bots with real accounts (tested with local stand-ins).

### Isolated commands, live progress and team work items increment (v0.8.0)
- [x] Separate runner container: no network, data, keys or privileges; a new account for each command; wiped after each one.
- [x] Off by default, administrator allowlist without a shell, approval of every command tied to the exact files and limits, repository rule to block.
- [x] Time, memory, process, disk and output limits, and a command log.
- [x] Live output from commands and clone progress, also after a reload; stop one command or the whole answer.
- [x] Work items shared with chosen people to view or edit; agent changes to shared items need approval; private items stay private.
- [x] Isolation checked against the real container in CI (`scripts/runner_check.py`).
- [ ] Still open: publishing with a real GitHub token, and the bots with real accounts. None was connected at the time.
