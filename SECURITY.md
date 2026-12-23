# Security

Report vulnerabilities privately to the repository owner using GitHub private vulnerability reporting when available. Avoid posting credentials or exploit details in public issues.

The default Docker binding is loopback-only. Before LAN exposure, claim the instance from a trusted connection. For public deployment use a trusted TLS proxy and secure cookies. API keys are encrypted at rest using the data-volume encryption key; backup the encryption key securely and do not publish it. Restrict model endpoints and data files to trusted services.

Current limitations: per-process login throttling (not suitable for distributed deployments), no password recovery workflow, no PostgreSQL migration framework, no external security audit. These are release blockers for public production hosting. Agents currently have **no code execution or filesystem tools**.
