# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `examples/agents.md`: wiring notes for Cursor, Windsurf, Aider and other
  agents (the two integration points are the `verifier-mcp` MCP server and
  the `verifier check --hook` CLI hook).
- CONTRIBUTING.md and SECURITY.md.

### Notes
- `verifier doctor` (per-check availability preflight) has existed since
  v0.1.0; it is documented in the README command table.

## [0.2.0] - 2025

### Changed
- `verify_changes` and `deep_check` (MCP) and `check`/`deep` (CLI) never create a
  baseline. Without one they report that `accept_baseline` / `verifier init` must
  run first, so a broken starting state cannot silently become the baseline.

## [0.1.2]

### Fixed
- A ruff `invalid-syntax` result is classified as crash severity instead of a
  normal lint finding, so a file that no longer parses is reported as a broken
  run rather than a style problem.

## [0.1.1]

### Fixed
- Pytest runs with a fresh `PYTHONPYCACHEPREFIX`, so a rapid same-size edit can no
  longer be masked by a stale `.pyc` whose recorded mtime has 1-second granularity.

## [0.1.0]

### Added
- First release. Deterministic, zero-token verification of AI agent edits:
  a post-edit hook (`verifier check --hook`) and an MCP server (`verifier-mcp`).
- Baseline of pre-existing failures in `.verifier/baseline.json`; line-number-free
  fingerprints so shifting lines never make an old failure look new.
- Changed-file scoping, affected-test selection, `fail_fast`, and a capped report.
- MIT license.

[Unreleased]: https://github.com/apoorvsingh090/verifier-mcp/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/apoorvsingh090/verifier-mcp/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/apoorvsingh090/verifier-mcp/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/apoorvsingh090/verifier-mcp/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/apoorvsingh090/verifier-mcp/releases/tag/v0.1.0
