# Coding agent instructions — MallardBot

Follow https://github.com/drakeg/madmallard-repository-standards and the repo's SPRINTS.md, BACKLOG.md, RELEASES.md.
Stay in Chat for interactive owner development. Use rapid Build → Deploy → Test → Fix → Redeploy cycles. Keep an independently functioning, minimal-cost product.
Do **not** copy OpenBot source: the reference is PolyForm Noncommercial, and this is an original MIT implementation. Research notes are in docs/REVERSE_ENGINEERING.md.
No initial admin setup token, default user or hard-coded password. Owner must be created via first browser visit. Preserve roles, sessions, CSRF, encrypted provider secrets and admin GUI.
Keep model provider choice separate from agent identity. Support user-owned local or remotely hosted OpenAI-compatible inference endpoints. Do not log model credentials or expose them to frontend.
Review vulnerabilities, especially SSRF, forwarded headers, CSRF, login rate-limiting, model prompts/tool execution and tenant boundaries.
Never add autonomous computer-use capabilities without tested authorization, approvals and audit.
Keep header brand customer-controlled; Mad Mallard Solutions attribution belongs only in footer.
Run tests and check GitHub Actions; fix failed checks before asking for a merge. Update README badges when tech/CI changes; generate with madmallard-repository-standards/scripts/badges.py.
Involve both engineering/QA and product marketing on every Sprint. Target SMBs that need private AI assistants on their own models; validate demand before citing customers or revenue.
