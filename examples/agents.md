# Using verifier-mcp with other agents

verifier-mcp has exactly two integration points — everything else is your
agent's own config format:

1. **MCP server** — command `verifier-mcp` (optional env: `VERIFIER_ROOT`
   = project path). Tools: `verify_changes`, `deep_check`,
   `accept_baseline` (see README).
2. **CLI hook** — command `verifier check --hook`. Reads the tool payload
   from stdin, exits 2 only on *new* failures, stays silent on success.
   Claude Code wiring is in `claude-settings.json` next to this file.

Run `verifier init` once per project first (records the baseline), and
`verifier doctor` to see which checks (ruff / mypy / pytest) are installed.

## Per-agent starting points

Adapt paths to your install (`pip install verifier-mcp` or `-e .`):

- **Cursor** — add an MCP server named e.g. `verifier` with command
  `verifier-mcp` in Cursor's MCP settings; or run `verifier check` from a
  lint/terminal step after edits.
- **Windsurf** — same MCP wiring in Windsurf's `mcp_config.json`
  (`command: "verifier-mcp"`, `args: []`).
- **Aider** — Aider has no verifier hook file; run `verifier check` as a
  lint command (Aider `/lint` runs your configured linter — point it at
  `verifier check`) or just run it manually after each edit batch.
- **Any other agent/CI** — `verifier check --json` gives a machine-readable
  report; exit code is non-zero iff there are new failures (or no checks ran).

> These are starting points, not vendor-verified schemas — agent config
> formats change; the stable contract is the two commands above.
