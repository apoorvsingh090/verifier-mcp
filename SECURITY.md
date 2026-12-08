# Security

Report vulnerabilities privately via
[GitHub Security Advisories](https://github.com/apoorvsingh090/verifier-mcp/security/advisories).

Notes for users:

- `verifier check --hook` executes your configured checks (ruff / mypy /
  pytest from your own project config) after agent edits — treat project
  config (`.verifier.toml` / `pyproject.toml`) as trusted code.
- The MCP server runs checks locally with the configured root; it does not
  accept network input.
- Baselines live in `.verifier/baseline.json` inside your project; review
  diffs to it like code (`verifier accept` rewrites it).
