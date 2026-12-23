# OpenBot reference investigation — evidence and limits

Reference: https://github.com/openbot-hub/openbot
Source revision inspected: `6389f3c` on `main`, December 22, 2026.

## Methods

1. Read repository README, package metadata, documented architecture, providers, and license.
2. Shallow sparse clone of reference into a **separate research directory**, outside MallardBot.
3. Run the installed **Reverse Engineer Anything (REA) v6.9.0** CLI in passive static mode:
   `rea analyze-javascript-application ./src/backend/agent --detail summary --evidence_output <local-evidence-path> --max-semantic-nodes 2500 --analysis-timeout-ms 15000 --format json`.
4. Retain raw Evidence in the local research workspace (not redistributed in this repository). Subject SHA-256: `12d36bd37d21a93d4eafa552d8f6859824647352cdf258741d7b78b0638a2615`. Summary Evidence ID: `ev_2f413821a600996deb0cf3f54532fd9b3e5a5a7cf5e797694a339afa8ce168f5`.
5. Derive original functional requirements, then build independent implementation from the behavior and architecture descriptions, without copying reference implementation code or assets.

## Confirmed high-level reference features

- Bun workspace, Electron desktop application, SolidJS UI, mobile and web clients, local agent runtime, shared contracts and API.
- Multiple model-provider adapters and local model endpoints (including Ollama and LM Studio).
- Per-agent instructions, context, conversations, event/queue handling, and persistent SQLite projections.
- Agent-to-agent messaging, scheduled routines, browser/computer operations, plugin/tool discovery, remote team access.

Sources: repository README and `docs/architecture/{structure,providers,agents}.md`.

## REA limitations

REA successfully generated a retained static Evidence bundle for the selected agent subdirectory, but **semantic node retention reached the 2,500-node ceiling**. It reported 1,502 semantic unknowns. Static analysis identifies syntax/relationship candidates; it does not establish runtime behavior, security, or completeness. No OpenBot binary or user data was executed or accessed. No claim of reverse engineered feature equivalence is made.

## Reconstruction decisions

Use a *clean independent design*: Python HTTP API, SQLite, provider/model isolation, model requests on the server, explicit agent definitions and individual user accounts. Start with a deterministic, reviewable browser chat MVP rather than copying an overlarge desktop orchestration system. Add tool approval boundaries, work queues, local automation, adapters, and cross-platform clients only after tests cover each.

## License and compliance boundary

Reference LICENSE is **PolyForm Noncommercial 1.0.0** and includes a commercial-license contact. Its source was examined for behavior and architecture only. No original source, icons, names, assets, or translated functions were copied into this implementation. Review external names and feature licenses before publishing future releases. MallardBot is MIT.
