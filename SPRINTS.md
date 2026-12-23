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
- [ ] Green GitHub Actions required checks after import-path correction
- [ ] Test backup/restore and production PostgreSQL concurrency

## Sprint 1 — Tool-capable agents and usability
Acceptance: authenticated user can give an agent an explicit limited tool grant; every sensitive action requires approval, is logged and is cancellable.
- [ ] Incremental HTTP streaming and pause/cancel controls
- [ ] Typed tool registry with deny-by-default capabilities
- [ ] Safe workspace files and URL fetch tools with tests
- [ ] Agent routing, tool output transcript, bounded context and retries
- [ ] Polished mobile navigation and browser E2E tests

## Sprint 2 — Scheduling, channels and multi-agent collaboration
Acceptance: time-triggered actions are persisted, can be disabled and resume correctly after restart.
- [ ] Scheduler, idempotent queue, retry and status dashboard
- [ ] Structured multi-agent handoffs
- [ ] Telegram/Discord via official APIs, gated by credentials and policies
- [ ] Email/webhook/MCP integrations

## Sprint 3 — Commercial pilot
Acceptance: SMB can install, create users, connect private models, and complete a representative workflow without developer help.
- [ ] Multi-tenancy decision and enterprise SSO feasibility
- [ ] Backup/restore assistant and deployment portability
- [ ] Customer interview, priced pilot, onboarding and support workflow
- [ ] Observability, threat model, accessibility and releases
