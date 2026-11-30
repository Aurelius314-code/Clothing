# Claude Code project instructions

## Scope and safeguards
- Work on a feature branch. Do not merge into main without explicit user approval.
- Preserve the existing Windows/PyCharm project, venv, SQLite data, images, settings and .env.
- Never print, commit, transmit to unrelated services, or copy secrets into tracked MCP configuration.
- Keep the Python watcher deterministic; MCP is a development/testing aid, not a runtime dependency.
- Read CODEBASE_REVIEW_SUGGESTIONS.md and EUROPEAN_MARKETPLACES.md before architectural changes.
- Report actual tests and limitations; do not claim live validation from mocked tests.

## Next task: eBay developer tooling evaluation
Read [EBAY_MCP_EVALUATION.md](EBAY_MCP_EVALUATION.md) for the requested audit, local setup procedure and acceptance criteria. Start by checking upstream documentation and installed package capabilities. Use read-only operations and existing authorized credentials locally, with a small bounded request budget. Do not invoke write operations or install unreviewed packages automatically. Ask for approval before any operation requiring new permissions or external credential disclosure.
