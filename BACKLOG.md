# Prioritized backlog

| Priority | Work | Acceptance |
|---|---|---|
| Done | Real model server E2E smoke | Real Ollama qwen3:4b returned answer in browser |
| Done | Browser E2E tests | Bootstrap, login, roles, providers, agents, chat, logout covered |
| P0 | Harden deployment | Secure proxy, forwarded header validation, secret backup and restore |
| P0 | PostgreSQL migrations | Alembic migrations, lock-safe concurrent bootstrap, production test |
| Done | Streaming | Server-delivered incremental response, cancellation and retry |
| Done | Tool registry / approvals | No risky agent action executes without a user-granted scope |
| Done | Agent tool workflows | File read/write, URL fetch and explicit approval audit |
| P1 | Real-model tool check | qwen3 or similar completes a write with approval |
| P1 | Agent memory | User-visible, editable and deletable memory per agent |
| P1 | Provider health tests | Detect schema quirks, model list fallback, retry and timeout UX |
| Done | Mobile UX | Conversation picker, responsive settings and touch targets |
| P2 | Scheduling | Crash-recovered queue, notifications and rate limits |
| P2 | Multi-agent channels | Shared work items, provenance, handoffs |
| P2 | Connectors | MCP, email, Telegram, Discord and webhooks |
| P2 | Distribution | Signed desktop wrapper and installable PWA |
| P3 | SMB commercialization | Workflow-specific templates, customer interviews, pricing pilot |
