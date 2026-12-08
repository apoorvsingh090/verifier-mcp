# Contributing

```powershell
pip install -e ".[dev]"
python -m pytest -q
ruff check .
```

- Python ≥ 3.11, no runtime dependencies for the CLI hook path
  (the MCP server is the optional `mcp` extra).
- Keep check fingerprints line-number-free (see README "How it works") —
  a failure that merely moved lines must never look new.
- Add a CHANGELOG entry under [Unreleased] for user-visible changes.

By participating you agree to the MIT license terms in [LICENSE](LICENSE).
