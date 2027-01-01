# MallardBot

<!-- madmallard-badges:start -->
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![Docker Compose](https://img.shields.io/badge/Docker%20Compose-2496ED?logo=docker&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) [![Git](https://img.shields.io/badge/Git-F05032?logo=git&logoColor=white)](https://git-scm.com/) [![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)

[![paperclip-pr-publish](https://github.com/drakeg/mallardbot/actions/workflows/paperclip-pr-publish.yml/badge.svg)](https://github.com/drakeg/mallardbot/actions/workflows/paperclip-pr-publish.yml) [![ci](https://github.com/drakeg/mallardbot/actions/workflows/ci.yml/badge.svg)](https://github.com/drakeg/mallardbot/actions/workflows/ci.yml) [![License](https://img.shields.io/github/license/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/blob/HEAD/LICENSE) [![Issues](https://img.shields.io/github/issues/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/issues) [![Pull requests](https://img.shields.io/github/issues-pr/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/pulls)
<!-- madmallard-badges:end -->


Your agents. Your models. Your control.

**MallardBot** is an independently developed, self-hosted AI agent workspace for people and small teams who want to use their **own models**. Connect any OpenAI-compatible endpoint, including Ollama, LM Studio, vLLM, llama.cpp, or a private inference gateway. Configure private LAN HTTP endpoints (RFC1918) or authenticated HTTPS servers without changing application code.

## What works (v0.8.0 candidate)

- Browser-first workspace with configurable branding and responsive design
- First-run owner setup; no preset admin credentials or setup token
- Database-backed users, owner/admin/member permissions, revocable sessions and CSRF protection
- Argon2 password hashes and encrypted provider API keys
- Provider configuration and model discovery from the web admin GUI
- Configurable multi-agent profiles with independently selected providers and models
- Persistent private conversations with per-chat ownership checks and model request routing
- Streaming responses with stop, retry and regenerate; a response keeps running if you close the tab
- Agent tools, off by default: current time, list/read/write workspace files, clone GitHub repositories (private ones with your own token), work on branches, commit, push and open pull requests, fetch public web pages
- Your own rules for each repository: ask, allow or block file changes, branch switches, commits, pushes, pull requests and removal
- Work items that carry over between your conversations and agents, and that you can share with chosen people
- Allowlisted commands, such as test suites, in an isolated container: off by default, approved one by one, with live output, a stop button and a log
- Detailed action previews, per-call or conversation-scoped workspace approvals, recorded in the audit log
- Schedules: run an agent at set times or intervals, with retries, catch-up after downtime and a run history
- Handoffs: an agent can pass a conversation to other agents an administrator chose
- Notifications for failed runs and pending approvals, in the app and through Slack, Discord, email or a webhook
- Private text-file workspace for each user, and a mobile conversation picker
- Docker Compose local server, health check, SQLite or PostgreSQL storage, automatic database upgrades, and one-file backup and restore from the browser or the command line
- MCP tool connections with per-agent grants and approval of every call, using one shared token or each person's own OAuth sign-in
- Webhook triggers that start an agent, and Telegram and Discord bots that work without a public address
- Password recovery from the server
- Agent readiness test for each model provider
- Private memory per user and agent, which agents can add to only with approval
- API, tool-security and browser tests in GitHub Actions and documentation

This is a **chat-based agent workspace**, not an autonomous computer-use bot. Desktop and mobile clients are planned, not shipped.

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
| Current time, list files, read files, repository status, changes and branch list | Automatically, once granted |
| Write files, clone repositories | Approve once or allow granted workspace actions for this conversation |
| Work items | Automatically, once granted. Changing an item that other people can see needs approval |
| Run commands | Only after an administrator turns commands on, and you approve that exact command |
| Commit, push to GitHub, open pull requests | Only after you approve that exact commit, push or pull request |
| Switch branches, remove repositories, fetch web pages, send messages, save to memory | Only after the chat's user approves that exact call |

- Files live in `/data/workspaces/<user id>`: Ordinary file tools support UTF-8 text up to 1 MB per file. Workspace capacity is 100 MB and 5,000 files per user, including Git metadata. They are not encrypted at rest.
- **Allow for this chat** approves pending and future granted clone/write actions in that conversation until revoked. It can replace local files; review the exact path, content, and bounded diff before granting. Read/list tools already run without additional approval. Deletes, general web fetches and outbound messages always ask first. Approval scope is not shared across conversations or agent handoffs and is cleared when the agent is edited. Revoke from the chat banner when idle (or stop an active response first).
- To clone a repository, open Agents → Edit / mascot → Tools, enable **Clone GitHub repositories**, **List workspace files** and **Read workspace files**, and save. Ask the agent to clone a GitHub HTTPS URL, approve the tool call, then inspect the files. Clones are shallow default-branch checkouts under `repositories/owner/repo` in your persistent workspace. Existing folders are never overwritten. Arbitrary hosts, submodules and full history are not supported. Git metadata is hidden from file tools but included in backups. Enable Remove cloned repositories only if desired; it requires approval and permanently deletes the local clone.
- **Private repositories:** under **Settings → Your connected accounts**, paste a fine-grained GitHub token for the repositories you want: read-only Contents access to read, or read and write for Contents and Pull requests to publish. It is encrypted, used only in your own conversations, and tried only after access without it fails. Anything read from a repository goes to the agent's model.
- **Branch tools:** status, changes and branch list run without asking. Switching branches asks first, downloads the branch if needed, and stops if local changes would be lost.
- **Publishing:** the agent asks separately to commit, push and open a pull request. Each request shows the diff, the commits or the branches. If the repository changes before you approve, nothing happens and the agent must ask again. Pushes are never forced, and never go to the repository's main branch. Commits use your GitHub name once it is connected.
- **Repository rules:** under **Files → Repositories**, choose what agents may do in each clone. **Ask every time** ignores "Allow for this chat"; **Allow without asking** exists only for file changes and branch switches, and also covers scheduled, webhook and bot runs; **Never** blocks the action, including commands. Rules are yours alone and stay if you remove the clone.
- URL fetching reaches public addresses on ports 80 and 443 only. Private, loopback and cloud-metadata addresses are blocked, and a redirect to another site needs a new approval. It connects directly and does not use an outbound proxy.
- Granting both file reading and web fetching lets a model put file contents in a URL. Check the full address before approving.
- A turn stops after 8 model steps. After a server restart, unfinished responses are marked interrupted and pending approvals remain.

## Commands

Agents can run tests and other programs on a copy of a repository. This is **off** until an administrator turns it on under **Settings → Commands** and lists what may run, one command per line. Then grant **Run commands** to an agent.

- **Approval:** you approve every command and see its exact words, files and limits first. There is no "allow for this chat". If the files or the limits change before you approve, nothing runs.
- **Allowlist:** `pytest` allows `pytest -q tests`, but not `python`. There is no shell, so pipes, redirects and `&&` are refused. Listing a whole language, such as `python` or `node`, allows any program in it.
- **Isolation:** commands run in the separate `runner` container. It has no network, no MallardBot data, keys or accounts, a read-only system and no privileges. Each command gets its own account, one runs at a time, and everything is wiped afterwards.
- **Limits:** 60 seconds by default (up to 600), 1 GB of memory, one processor, 256 processes and 100 KB of output. Set `MALLARDBOT_RUNNER_MEMORY` and `MALLARDBOT_RUNNER_CPUS` to change the container's share.
- **Changes are discarded.** The result names the files a command wrote, but your workspace stays as it was. Git metadata and symbolic links are not copied.
- Output appears live in the chat. **Stop command** ends only the command, and the agent carries on. **Stop** ends the whole answer.
- Python, pytest, Node.js, Git and make are installed. Packages cannot be downloaded while a command runs; add what you need to the `runner` stage of the `Dockerfile`.
- Administrators see who ran what, when and how it ended in the command log. It keeps the newest 1,000 commands and never the output.

Containers share the server's kernel. Turn this on only for people you trust with the server, and treat unknown repositories with care. Without Docker Compose there is no runner, so commands stay unavailable.

## Work items

**Work** is one task list for all your conversations and agents. Add items yourself, or grant the work item tools so agents can list, read, add and update them. Each item keeps a history of who did what, with a link to the conversation. **Work on this** opens a new conversation with the item filled in. Agents change your private items without asking, so treat their text as you would any agent's answer.

Nobody else sees an item until you share it. Open it and choose a person under **Sharing**:

- **Can view** shows the details and the whole history, including notes from before you shared it. **Can edit** also allows changes and notes. Only you can share or delete the item, and people can leave it.
- Conversations are never shared. Links to them show only for the person they belong to.
- Once an item is shared, an agent needs its user's approval for each change, whoever owns the item. If the item or its audience changes first, the agent must ask again.
- Everyone with an account can see the usernames of other active accounts, to choose from.

## Handoffs

Edit an agent and tick the agents it **can hand off to**. It can then pass a conversation on, with a task and context, without asking first. The receiving agent sees the conversation and uses its own model, instructions and tools, so the conversation goes to that agent's model server. It stays with that agent until it is handed on. Messages show which agent wrote them, and handoffs are in the audit log.

## MCP servers

Administrators add servers under **Settings → MCP servers**, then load their tools and tick the ones each agent may use under **Agents → Edit**. The chat owner approves every call and sees its exact arguments first. There is no "allow for this chat" for MCP tools, and a server's own "read-only" labels are ignored.

- Streamable HTTP servers only, using protocol 2026-07-28 or the earlier versions that start with `initialize`. Command-line (stdio) servers and the old HTTP+SSE transport are not supported.
- **One shared token:** encrypted and never shown again. Everyone who uses a granted agent acts through it.
- **Each person signs in (OAuth):** people connect their own account under **Settings → Your connected accounts**, and calls have that person's access only. The server must publish its sign-in details and support PKCE. MallardBot registers itself when the server allows it; otherwise an administrator enters a client ID. Many sign-in servers accept only an `https` or `localhost` address to return to, so a plain `http://192.168…` address may be refused.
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

## Chat bots

An administrator adds a bot under **Settings → Chat bots** and picks its agent. For Telegram, get a token from [@BotFather](https://t.me/BotFather). For Discord, create an application in the [Developer Portal](https://discord.com/developers/applications), copy its bot token, and use **Add it to a server** once it connects. MallardBot connects outward, so this works on a home network with no open port.

- Each person links their own chat account under **Settings → Your connected accounts**. Anyone else gets one message saying the bot is private.
- Direct messages only. Group and server messages are ignored.
- `/new` starts a new conversation and `/stop` stops the answer (`!new` and `!stop` on Discord). The conversation also appears in MallardBot.
- Approvals are given in MallardBot, not in the chat. The bot says when one is needed, then sends the answer after you decide.
- Messages pass through Telegram or Discord, which can read them.

## Webhook triggers

Open **Schedules → New trigger**, pick an agent and write what it should do. Send a `POST` to the address it gives you:

```bash
curl -X POST -H 'Content-Type: application/json' -d '{"title":"Leak at the dock"}' http://localhost:8098/hooks/<your address>
```

- The answer is `202` as soon as the call is stored; the run follows. What you send, up to 64 KB, is added to the prompt and marked as untrusted. The agent sees the first 16,000 characters.
- Anyone with the address can start the agent. For GitHub and other services that sign their calls, also set a signing secret (HMAC-SHA256 in `X-Hub-Signature-256` or `X-MallardBot-Signature`).
- Repeats with the same `Idempotency-Key`, `X-GitHub-Delivery` or `webhook-id` are ignored. The limit is 30 calls a minute.
- Tools that ask first wait for your approval, and failures appear under **Notifications**. Model outages are retried twice. The newest 50 runs are kept.
- Services on the internet, such as GitHub, can only reach MallardBot at a [public HTTPS address](docs/DEPLOYMENT.md).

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
scripts/docker_smoke.sh  # HTTPS + PostgreSQL deployment, command isolation, then restore; needs test ports 18080, 18443 and 18099
```

Change your password under Settings; previous sessions are revoked. If the owner is locked out, run `docker compose exec mallardbot python -m app.recover` on the server ([details](docs/DEPLOYMENT.md#forgotten-password)). Users are created or disabled in Team by an owner or delegated administrator.

## Architecture and licensing

The original implementation is Python/FastAPI, SQLAlchemy with Alembic migrations, a dependency-free browser client and pluggable HTTP model adapters. It is not a fork of OpenBot and includes none of its code. The reference `openbot-hub/openbot` is licensed under **PolyForm Noncommercial 1.0.0**, not MIT; its commercial limitations prohibit simply republishing a modified commercial fork. MallardBot is an independently authored MIT project.

See [research notes](docs/REVERSE_ENGINEERING.md), [roadmap](BACKLOG.md), and [sprints](SPRINTS.md).

Developed by Mad Mallard Solutions. This project is independent of OpenBot and its maintainers.

### Agent memory
Open **Agents → Memory**, or **Memory** in a chat, to see, edit or delete what is saved for you and that agent. It is included in future requests to the agent's model and is not shared with other users. Grant **Save to memory** to let an agent suggest a line; it is saved only if you approve it. Do not store secrets.

### Your flock
Choose one of seven original duck companions when editing an agent. The avatar follows the agent into chat, and the companion moves during model responses. Reduced-motion system preferences disable animation.
