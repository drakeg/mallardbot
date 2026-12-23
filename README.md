# MallardBot

<!-- madmallard-badges:start -->
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![Docker Compose](https://img.shields.io/badge/Docker%20Compose-2496ED?logo=docker&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white) ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white)

[![ci](https://github.com/drakeg/mallardbot/actions/workflows/ci.yml/badge.svg)](https://github.com/drakeg/mallardbot/actions/workflows/ci.yml) [![License](https://img.shields.io/github/license/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/blob/HEAD/LICENSE) [![Issues](https://img.shields.io/github/issues/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/issues) [![Pull requests](https://img.shields.io/github/issues-pr/drakeg/mallardbot)](https://github.com/drakeg/mallardbot/pulls)
<!-- madmallard-badges:end -->


Your agents. Your models. Your control.

**MallardBot** is an independently developed, self-hosted AI agent workspace for people and small teams who want to use their **own models**. Connect any OpenAI-compatible endpoint, including Ollama, LM Studio, vLLM, llama.cpp, or a private inference gateway. Configure private LAN HTTP endpoints (RFC1918) or authenticated HTTPS servers without changing application code.

## Working MVP (v0.1.0)

- Browser-first workspace with configurable branding and responsive design
- First-run owner setup; no preset admin credentials or setup token
- Database-backed users, owner/admin/member permissions, revocable sessions and CSRF protection
- Argon2 password hashes and encrypted provider API keys
- Provider configuration and model discovery from the web admin GUI
- Configurable multi-agent profiles with independently selected providers and models
- Persistent private conversations with per-chat ownership checks and model request routing
- Docker Compose local server, health check, SQLite storage and optional PostgreSQL through `DATABASE_URL`
- API regression tests, GitHub Actions and documentation

This is a **chat-based agent workspace MVP**, not yet an autonomous computer-use bot. Tool calling, scheduled jobs, connectors, desktop/mobile clients, and streaming are planned, not shipped.

## Quick start

**Docker Compose (recommended):**

```bash
docker compose up -d --build
```

Open **http://localhost:8098** from the Docker host, create the first owner account, then go to **Models** and configure your endpoint. Inside Docker the first-run Ollama connection defaults to `http://host.docker.internal:11434/v1` (Ollama must be listening on an accessible host interface). For an installed Python environment use `http://127.0.0.1:11434/v1`.

**Local Python development:**

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8098
```

Open the web app and complete first-run owner creation. Set up a model provider, discover your models, create an agent, and start a conversation.

## Security and deployment

The first owner claim is atomic for SQLite. Claim the server on a **private or local network** before opening it more broadly. The Docker Compose default binds **127.0.0.1**, never all interfaces. For LAN tests set `MALLARDBOT_BIND=0.0.0.0` and protect the network. Do not expose plain HTTP to the internet. Behind an HTTPS proxy set `MALLARDBOT_SECURE_COOKIE=1`.

Provider URLs are administrator-configurable and must use HTTPS unless on a permitted loopback address, RFC1918 private network, Docker host alias, or `.local` hostname. LAN HTTP is not encrypted; restrict those networks to trusted operators. Provider credentials are encrypted with a key stored at `/data/encryption.key`, which **must** be backed up with the database. Never commit the data directory. Model servers must enforce their own network access. For remote model endpoints, use an HTTPS reverse proxy and authentication.

`DATABASE_URL` is an *infrastructure bootstrap* setting (default SQLite). PostgreSQL connection strings using `postgresql+psycopg://` are supported by SQLAlchemy, but production migration and concurrency validation are still pending. Avoid multiple app instances until migration strategy is released.

## Tests

```bash
python -m pytest -q
node --check static/app.js
python scripts/browser_smoke.py  # macOS + Chrome + local Ollama qwen3:4b
docker compose build
```

Back up database and encryption key as a pair; use an independent restore directory when testing recovery. Change your password under Settings; previous sessions are revoked. Users are created or disabled in Team by an owner or delegated administrator.

## Architecture and licensing

The original implementation is Python/FastAPI, SQLAlchemy, a dependency-free browser client and pluggable HTTP model adapters. It is not a fork of OpenBot and includes none of its code. The reference `openbot-hub/openbot` is licensed under **PolyForm Noncommercial 1.0.0**, not MIT; its commercial limitations prohibit simply republishing a modified commercial fork. MallardBot is an independently authored MIT project.

See [research notes](docs/REVERSE_ENGINEERING.md), [roadmap](BACKLOG.md), and [sprints](SPRINTS.md).

Developed by Mad Mallard Solutions. This project is independent of OpenBot and its maintainers.
