# Prioritized backlog

| Priority | Work | Acceptance |
|---|---|---|
| Done | Real model server E2E smoke | Real Ollama qwen3:4b returned answer in browser |
| Done | Browser E2E tests | Bootstrap, login, roles, providers, agents, chat, logout covered |
| Done | Harden deployment | Secure proxy, forwarded header validation, secret backup and restore |
| Done | PostgreSQL migrations | Alembic migrations, lock-safe concurrent bootstrap, production test |
| Done | Streaming | Server-delivered incremental response, cancellation and retry |
| Done | Tool registry / approvals | No risky agent action executes without a user-granted scope |
| Done | Agent tool workflows | File read/write, URL fetch and explicit approval audit |
| Done | Real-model tool check | qwen3:4b completed real Git clone after approval |
| Done | Agent memory | User-visible, editable and deletable memory per agent |
| Done | Provider health tests | Detect schema quirks, model list fallback, retry and timeout UX |
| Done | MCP tool connections | Admin grants, per-call approval, both protocol generations |
| Done | MCP sign-in | OAuth and per-user tokens, so calls use the person's own access |
| P1 | Live service check | Telegram, Discord and one hosted OAuth MCP server used with real accounts |
| Done | Mobile UX | Conversation picker, responsive settings and touch targets |
| Done | Scheduling | Persistent queue, retries, crash recovery, run history |
| Done | Schedule notifications | Tell the user when a run fails or needs approval |
| Done | Password recovery | Owner can reset an account from the server |
| Done | Agent handoffs | Admin-chosen targets, provenance and audit |
| P2 | Multi-agent channels | Shared work items across conversations |
| Done | Outbound connectors | Webhook, Slack, Discord and email, with approval |
| Done | Inbound connectors | Telegram and Discord bots, webhook triggers |
| P1 | Git commits | Commit and open a pull request, each with approval |
| P2 | Distribution | Signed desktop wrapper and installable PWA |
| P3 | SMB commercialization | Workflow-specific templates, customer interviews, pricing pilot |

Provider reliability increment: discovery diagnostics and model-list validation implemented; live Git tool calling verified with qwen3:4b; broader compatibility remains open.

- Flock: richer state-specific expressions, customizable colors and accessories, optional animation toggle, light theme and live activity overview.

- PostgreSQL future major upgrades: validate migration and rollback on a separate volume before changing the supported image major.

- P0: Action-capable agents — public GitHub cloning and workspace inspection (current increment); GitHub tokens and branch/status/diff tools are done; next: commit and pull request workflows and isolated allowlisted command execution with explicit permission, time/resource limits and audit.
- P1: General connector/MCP capabilities with per-agent grants, user approval, scoped credentials, and action results.

- Done: Chat-scoped workspace approvals and detailed action previews. Next: finer per-repository permissions, progress streaming from long-running commands, and isolated command execution.
