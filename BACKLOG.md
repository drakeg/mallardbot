# Prioritized backlog

| Priority | Work | Acceptance |
|---|---|---|
| Done | Real model server E2E smoke | Real Ollama qwen3:4b returned answer in browser |
| P0 | Browser E2E tests | Bootstrap, login, roles, providers, agents, chat, logout covered |
| P0 | Harden deployment | Secure proxy, forwarded header validation, secret backup and restore |
| P0 | PostgreSQL migrations | Alembic migrations, lock-safe concurrent bootstrap, production test |
| P1 | Streaming | Server-delivered incremental response, cancellation and retry |
| P1 | Tool registry / approvals | No risky agent action executes without a user-granted scope |
| P1 | Agent tool workflows | File read, URL fetch, memory and explicit approval audit |
| P1 | Provider health tests | Detect schema quirks, model list fallback, retry and timeout UX |
| P1 | Mobile UX | Conversation picker, responsive settings and touch targets |
| P2 | Scheduling | Crash-recovered queue, notifications and rate limits |
| P2 | Multi-agent channels | Shared work items, provenance, handoffs |
| P2 | Connectors | MCP, email, Telegram, Discord and webhooks |
| P2 | Distribution | Signed desktop wrapper and installable PWA |
| P3 | SMB commercialization | Workflow-specific templates, customer interviews, pricing pilot |
