# MallardBot

<!-- madmallard-badges:start -->
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![Docker Compose](https://img.shields.io/badge/Docker%20Compose-2496ED?logo=docker&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) [![Git](https://img.shields.io/badge/Git-F05032?logo=git&logoColor=white)](https://git-scm.com/) [![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)

[![ci](https://github.com/drakeg/mallardbot/actions/workflows/ci.yml/badge.svg)](https://github.com/drakeg/mallardbot/actions/workflows/ci.yml) [![License](https://img.shields.io/github/license/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/blob/HEAD/LICENSE) [![Issues](https://img.shields.io/github/issues/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/issues) [![Pull requests](https://img.shields.io/github/issues-pr/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/pulls)
<!-- madmallard-badges:end -->


Your agents. Your models. Your control.

**MallardBot** is an independently developed, self-hosted AI agent workspace for people and small teams who want to use their **own models**. Connect any OpenAI-compatible endpoint, including Ollama, LM Studio, vLLM, llama.cpp, or a private inference gateway. Configure private LAN HTTP endpoints (RFC1918) or authenticated HTTPS servers without changing application code.

## What works (v0.5.0 candidate)

- Browser-first workspace with configurable branding and responsive design
- First-run owner setup; no preset admin credentials or setup token
- Database-backed users, owner/admin/member permissions, revocable sessions and CSRF protection
- Argon2 password hashes and encrypted provider API keys
- Provider configuration and model discovery from the web admin GUI
- Configurable multi-agent profiles with independently selected providers and models
- Persistent private conversations with per-chat ownership checks and model request routing
- Streaming responses with stop, retry and regenerate; a response keeps running if you close the tab
- Agent tools, off by default: current time, list/read/write workspace files, clone public GitHub repositories, fetch public web pages
- Detailed action previews, per-call or conversation-scoped workspace approvals, recorded in the audit log
- Schedules: run an agent at set times or intervals, with retries, catch-up after downtime and a run history
- Handoffs: an agent can pass a conversation to other agents an administrator chose
- Notifications for failed runs and pending approvals, in the app and through Slack, Discord, email or a webhook
- Private text-file workspace for each user, and a mobile conversation picker
- Docker Compose local server, health check, SQLite or PostgreSQL storage, automatic database upgrades, and one-file backup and restore
- MCP tool connections with per-agent grants and approval of every call
- Agent readiness test for each model provider
- Private memory per user and agent, which agents can add to only with approval
- API, tool-security and browser tests in GitHub Actions and documentation

This is a **chat-based agent workspace**, not an autonomous computer-use bot. Inbound chat bots and desktop/mobile clients are planned, not shipped.

## Quick start

**Docker Compose (recommended):**

```bash
docker compose up -d --build
```

Open **http://localhost:8098**, or `http://<this computer's IP>:8098` from another device on your network. Create the first owner account **right away**: until you do, anyone on the network can claim it. Then go to **Models** and configure your endpoint. Inside Docker the first-run Ollama connection defaults to `http://host.docker.internal:11434/v1` (Ollama must be listening on an accessible host interface). For an installed Python environment use `http://127.0.0.1:11434/v1`.

**Local Python development:**

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8098 --no-proxy-headers
```

Open the web app and complete first-run owner creation. Set up a model provider, discover your models, create an agent, and start a conversation.

## Agent tools

Edit an agent to grant tools. An agent with no grants cannot use any, and the model must support tool calling.

| Tool | Runs |
|---|---|
| Current time, list files, read files | Automatically, once granted |
| Write files, clone repositories | Approve once or allow granted workspace actions for this conversation |
| Remove repositories, fetch web pages, send messages | Only after the chat's user approves that exact call |

- Files live in `/data/workspaces/<user id>`: Ordinary file tools support UTF-8 text up to 1 MB per file. Workspace capacity is 100 MB and 5,000 files per user, including Git metadata. They are not encrypted at rest.
- **Allow for this chat** approves pending and future granted clone/write actions in that conversation until revoked. It can replace local files; review the exact path, content, and bounded diff before granting. Read/list tools already run without additional approval. Deletes, general web fetches and outbound messages always ask first. Approval scope is not shared across conversations or agent handoffs and is cleared when the agent is edited. Revoke from the chat banner when idle (or stop an active response first).
- To clone a repository, open Agents → Edit / mascot → Tools, enable **Clone GitHub repositories**, **List workspace files** and **Read workspace files**, and save. Ask the agent to clone a public GitHub HTTPS URL, approve the tool call, then inspect the files. Clones are shallow default-branch checkouts under `repositories/owner/repo` in your persistent workspace. Existing folders are never overwritten. Private repos, arbitrary hosts, submodules, full history, and running repository code are not supported yet. Git metadata is hidden from file tools but included in backups. Enable Remove cloned repositories only if desired; it requires approval and permanently deletes the local clone.
- URL fetching reaches public addresses on ports 80 and 443 only. Private, loopback and cloud-metadata addresses are blocked, and a redirect to another site needs a new approval. It connects directly and does not use an outbound proxy.
- Granting both file reading and web fetching lets a model put file contents in a URL. Check the full address before approving.
- A turn stops after 8 model steps. After a server restart, unfinished responses are marked interrupted and pending approvals remain.

## Handoffs

Edit an agent and tick the agents it **can hand off to**. It can then pass a conversation on, with a task and context, without asking first. The receiving agent sees the conversation and uses its own model, instructions and tools, so the conversation goes to that agent's model server. It stays with that agent until it is handed on. Messages show which agent wrote them, and handoffs are in the audit log.

## MCP servers

Administrators add servers under **Settings → MCP servers**, then load their tools and tick the ones each agent may use under **Agents → Edit**. The chat owner approves every call and sees its exact arguments first. There is no "allow for this chat" for MCP tools, and a server's own "read-only" labels are ignored.

- Streamable HTTP servers only, using protocol 2026-07-28 or the earlier versions that start with `initialize`. Command-line (stdio) servers, the old HTTP+SSE transport and OAuth sign-in are not supported.
- One access token per server, encrypted and never shown again. Everyone who uses a granted agent acts through that token.
- A grant covers the tool definition you reviewed. If the server changes it, or you change the address, the grant stops until you select the tool again. MallardBot notices definition changes when you press **Load tools**.
- A call that times out is not repeated, because it may have taken effect.

## Testing a model provider

**Models → Test agent readiness** runs the requests an agent needs: list models, stream an answer, request a tool, and continue after its result. It sends up to four short requests, which a paid provider may charge for.

Busy servers (HTTP 429, 502, 503, 504) are retried twice, and the chat says so. A model that sends nothing for 300 seconds is stopped. Change that with `MALLARDBOT_MODEL_TIMEOUT` (seconds, up to 3600).

## Connectors and notifications

Administrators add connectors under **Settings**: Slack or Discord webhook URLs, an SMTP mail server, or your own webhook. URLs and passwords are encrypted and never shown again.

- **Notifications:** failed scheduled runs and runs waiting for approval always appear under **Notifications**. Each user can also send theirs to one connector. Failed sends are retried twice.
- **Agent messages:** grant **Send messages** to an agent. It can only choose a connector by name, never an address, and you approve each message.
- **Webhook format:** JSON with `subject`, `text` and `link`. With a signing secret, `X-MallardBot-Signature` is `sha256=` plus the HMAC-SHA256 of the body.
- Plain HTTP webhooks work only on your local network. Links in notifications need `MALLARDBOT_PUBLIC_URL`.

## Schedules

Open **Schedules**, pick an agent, write the prompt, and choose days and a time or an interval of 15 minutes to 7 days. Each run is its own conversation.

- Tools that ask first still wait for approval; the run shows **Needs approval**. Later runs are skipped until it is decided.
- Model outages are retried twice, after 1 and 5 minutes. A run interrupted by a restart is retried the same way, without repeating tools that already ran.
- If the server was off, one catch-up run starts when it returns. Pausing and resuming does not replay missed times.
- The newest 50 runs per schedule are kept. Older ones are deleted with their conversations, unless you replied in them. Each user can have 20 schedules.

## Security and deployment

Docker Compose listens on **all network interfaces**, so other devices on your network can use it. Set `MALLARDBOT_BIND=127.0.0.1` to limit it to this computer. LAN traffic is plain HTTP and can be read by others on that network. Do not forward this port to the internet; use HTTPS instead.

See [deployment](docs/DEPLOYMENT.md) for HTTPS, reverse proxies, PostgreSQL, upgrades, and backup and restore.

Provider URLs are administrator-configurable and must use HTTPS unless on a permitted loopback address, RFC1918 private network, Docker host alias, or `.local` hostname. LAN HTTP is not encrypted; restrict those networks to trusted operators. Provider credentials are encrypted with a key stored at `/data/encryption.key`, which the backup command includes. Never commit the data directory. Model servers must enforce their own network access. For remote model endpoints, use an HTTPS reverse proxy and authentication.

Run a **single app process**: active responses are held in memory.

## Tests

```bash
python -m pytest -q
MALLARDBOT_TEST_POSTGRES=postgresql://user:password@127.0.0.1/postgres python -m pytest -q  # same suite on PostgreSQL
node --check static/app.js
python -m playwright install chromium
python scripts/browser_smoke.py  # isolated app + scripted model server
# Against a real model:
MALLARDBOT_E2E_URL=http://127.0.0.1:11434/v1 MALLARDBOT_E2E_MODEL=qwen3:4b python scripts/browser_smoke.py
scripts/docker_smoke.sh  # HTTPS + PostgreSQL deployment, then restore; needs test ports 18080, 18443 and 18099
```

Change your password under Settings; previous sessions are revoked. Users are created or disabled in Team by an owner or delegated administrator.

## Architecture and licensing

The original implementation is Python/FastAPI, SQLAlchemy with Alembic migrations, a dependency-free browser client and pluggable HTTP model adapters. It is not a fork of OpenBot and includes none of its code. The reference `openbot-hub/openbot` is licensed under **PolyForm Noncommercial 1.0.0**, not MIT; its commercial limitations prohibit simply republishing a modified commercial fork. MallardBot is an independently authored MIT project.

See [research notes](docs/REVERSE_ENGINEERING.md), [roadmap](BACKLOG.md), and [sprints](SPRINTS.md).

Developed by Mad Mallard Solutions. This project is independent of OpenBot and its maintainers.

### Agent memory
Open **Agents → Memory**, or **Memory** in a chat, to see, edit or delete what is saved for you and that agent. It is included in future requests to the agent's model and is not shared with other users. Grant **Save to memory** to let an agent suggest a line; it is saved only if you approve it. Do not store secrets.

### Your flock
Choose one of seven original duck companions when editing an agent. The avatar follows the agent into chat, and the companion moves during model responses. Reduced-motion system preferences disable animation.
