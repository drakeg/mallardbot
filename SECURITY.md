# Security

Report vulnerabilities privately to the repository owner using GitHub private vulnerability reporting when available. Avoid posting credentials or exploit details in public issues.

The default Docker binding is reachable from the local network over plain HTTP. Create the owner account immediately after the first start: until then, anyone who can reach the port can claim it. For public deployment follow docs/DEPLOYMENT.md: a TLS proxy listed in `MALLARDBOT_TRUSTED_PROXIES`, and `MALLARDBOT_PUBLIC_URL`. API keys are encrypted at rest using the data-volume encryption key; backup files contain that key, so store them as secrets. Restrict model endpoints and data files to trusted services.

Current limitations: per-process login throttling (not suitable for distributed deployments), no password recovery workflow, no external security audit. These are release blockers for public production hosting. Agents have no code execution. Their file tools reach only their user's workspace; writes and GitHub clones require per-call or explicit conversation-scoped approval; local clone removals, web requests and outgoing messages always need per-call approval. Scheduled runs start without a conversation scope. Scope is limited to existing grants, cleared on agent edit/handoff, and revocable.

Git cloning uses only public GitHub HTTPS URLs, a pinned public DNS address, no redirects, no configured credentials, no hooks or submodules, a bounded workspace and a 90-second timeout. Clones are staged and never execute repository code. Git metadata is not accessible through workspace file tools.

MCP servers are configured by administrators only and reached over HTTP with the address pinned after DNS checks, no redirects, and plain HTTP limited to private networks; link-local addresses are blocked. MallardBot never starts local MCP processes. Grants and approvals are bound to a fingerprint of the server address and tool definition. Tool results are untrusted model input. A malicious server can still lie about what its tools do, so connect only servers you trust and use narrowly scoped tokens.
