# Contributing

Use issues and small reviewable PRs linked to SPRINTS.md acceptance criteria. Run `python -m pytest -q`, `node --check static/app.js` and `docker compose build` before requesting merge. Keep first-run browser setup, role checks, secrets, and data preservation protected by tests.

Never include proprietary reference code from OpenBot or unsupported claims of model/OS compatibility. Prefer Python standard patterns and minimal dependencies. Tests must not require paid APIs. Use supplied mock model servers and opt-in real-provider smoke tests. Follow the [shared standards](https://github.com/drakeg/madmallard-repository-standards).
