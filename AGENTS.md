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

## Paperclip GitHub-first development (organization standard)

Follow [central Paperclip GitHub-first standard](https://github.com/drakeg/madmallard-repository-standards/blob/main/PAPERCLIP_GITHUB_FIRST.md). Paperclip agents must use independently hosted, isolated development runners: fetch this repository's **actual default branch**, implement and test in a `paperclip/<agent>/<task>` branch, push the exact revision, and dispatch the GitHub-hosted `paperclip-pr-publish.yml` workflow with branch/full SHA/open issue number. A real PR URL and passing CI are delivery requirements. Do not depend on the owner's MacBook Pro, share GitHub tokens in containers or GitHub issues, use generated setup credentials, or bypass branch protections. Keep this repository's app/deployment behavior and data unchanged unless separately authorized; GitHub hosts CI/PR and eligible static Pages, while existing dynamic hosting stays in place.
