# Releases

Versioning follows Semantic Versioning. MVP target is **0.1.0** after browser workflow and CI verification. Do not tag releases until checked.
- v0.1.0 candidate: owner setup, model provider registry, custom agents, conversations, API security and Docker Compose.
- v0.2.0 candidate: streaming, stop/retry, deny-by-default tools, approvals, workspace files. New tables are created automatically; no existing table changes.
- v0.3.0 candidate: schedules, Alembic migrations that adopt v0.1 and v0.2 databases, PostgreSQL test coverage, backup and restore, trusted-proxy validation. **Changed:** Docker Compose now listens on the local network by default; set `MALLARDBOT_BIND=127.0.0.1` for the old behaviour. Forwarded headers are ignored unless `MALLARDBOT_TRUSTED_PROXIES` lists the proxy.
- v0.4.0 candidate: agent handoffs, outbound connectors (webhook, Slack, Discord, email) and notifications.
- v0.5.0 candidate: MCP tool connections with admin grants and per-call approval, provider readiness tests with clearer failure and retry messages, agent-proposed memory with delete, and migration 0008. Includes everything listed as unreleased below.
- v0.6.0 candidate: personal OAuth sign-in to MCP servers, webhook triggers, Telegram and Discord bots, private GitHub repositories with status, diff and branch tools, password recovery from the server, and migration 0009.
- v0.7.0 candidate: commit, push and pull request tools with approval of the exact change, rules for each repository, shared work items, backup and restore from the browser, sturdier Telegram and Discord delivery, and migration 0010.
- v0.8.0 candidate: allowlisted commands in an isolated runner container (off by default), live output with stop, work items shared with chosen people, and migration 0011. **Changed:** Docker Compose starts a second container, `runner`, which stays idle until commands are turned on. Update with `docker compose up -d --build`.
- v1.0.0 planned: validated production deployment, backups, compatibility and security.

- Unreleased: actionable model discovery errors, deduplicated model IDs and provider-specific discovery results.

- Unreleased: private editable agent memory and migration 0005.

- Unreleased: seven selectable duck companions, flock dashboard branding, chat avatars and migration 0006.

- Unreleased: approval-gated public GitHub cloning and local clone removal, workspace inspection and repository-aware backups. Docker image includes Git.

- Unreleased: detailed action summaries and file diff previews, conversation-scoped workspace approvals, visible scope revocation, and migration 0007.
