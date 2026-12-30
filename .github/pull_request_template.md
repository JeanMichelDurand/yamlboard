## What and why

<!-- What changes for a user, and why. The title goes into the release notes. Link the issue: Fixes #123. -->

## How it was checked

- [ ] `uv run pytest -n 4` passes
- [ ] `uvx ruff@0.16.10 check src tests packaging examples` is clean
- [ ] A bug fix comes with the test that failed before it
- [ ] `docs/` updated, if users see the change
- [ ] A UI change was seen in a browser (say how, a screenshot helps)
- [ ] Database tests run (`-m db`, see docs/development.md), if SQL generation changed

<!-- See CONTRIBUTING.md and the rules in AGENTS.md. -->
