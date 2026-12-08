# verifier-mcp

[![CI](https://github.com/apoorvsingh090/verifier-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/apoorvsingh090/verifier-mcp/actions/workflows/ci.yml)

Deterministic, zero-token verification of AI agent edits for Python projects.

After every edit the agent makes, this tool runs local checks (ruff, mypy, pytest) and tells the agent
only about **new** problems that edit introduced. A clean edit costs **zero tokens**: the hook prints
nothing. A failing edit returns a short report instead of a full log.

> **Honest limits.** A green result means the checks passed, not that the code is correct. The value
> depends on how good your tests and type coverage are. Mutation testing and property-based tests
> (milestone 7) are not included yet.

## Install

```bash
pip install -e ".[dev]"      # tool + ruff, mypy, pytest + MCP SDK
verifier doctor              # shows which checks are available
```

Requires Python 3.11+. The core package has no dependencies; ruff, mypy and pytest are only needed
for the checks you want, and a missing tool is reported instead of silently passing.

## Quick start

1. **Before the agent starts editing**, record the baseline (the problems that already exist):

   ```bash
   verifier init
   ```

2. **Add the hook** so every edit is verified. For Claude Code, put this in `.claude/settings.json`
   (also in `examples/claude-settings.json`; check the hooks docs for your version):

   ```json
   {
     "hooks": {
       "PostToolUse": [
         {
           "matcher": "Edit|Write|MultiEdit",
           "hooks": [{ "type": "command", "command": "verifier check --hook" }]
         }
       ]
     }
   }
   ```

   Hook behaviour: clean edit = silent, exit 0. New failures = report on stderr, exit 2 (fed back to
   the agent). No baseline or no checks installed = message on stderr, exit 1 (shown to you only).
   Outside hook mode, `check`/`init`/`accept`/`deep` also exit 1 when no checks ran: a run that
   checked nothing is never a pass.

3. **Optional MCP server** for on-demand checks:

   ```bash
   claude mcp add verifier -e VERIFIER_ROOT=/path/to/project -- verifier-mcp
   ```

   Tools: `verify_changes`, `show_baseline`, `accept_baseline`, `deep_check`.
   `verify_changes` and `deep_check` never create a baseline themselves — call `accept_baseline`
   (or `verifier init`) first, so a broken starting state can't silently become the baseline.
   Both accept per-call `checks` (comma-separated subset) and `max_failures` options. `deep_check`
   is a full-project run of the same configured checks (no mutation/property testing yet).

4. When you approve the agent's work, update the baseline: `verifier accept`.

## Commands

| Command | What it does |
|---|---|
| `verifier init` | Record the baseline if none exists. |
| `verifier check` | Verify files changed in git (or `--files a.py b.py`, or `--all`). |
| `verifier check --hook` | Hook mode (reads the hook payload from stdin). |
| `verifier accept` | Re-run everything, overwrite the baseline. |
| `verifier deep` | Full-project run of every check. |
| `verifier baseline` | Show baseline counts. |
| `verifier doctor` | Show which tools are installed. |

## How it works

- **Baseline** (`.verifier/baseline.json`): fingerprints of every failure that existed before the agent
  started. Commit it or gitignore it, your choice.
- **Fingerprint** = check + file + normalised message + enclosing function. **No line numbers**, so a
  harmless edit that shifts lines never makes an old failure look new. Incidental numbers (computed
  assert values, measured line lengths) and assert string literals are normalised too, so a
  pre-existing failure whose values change stays pre-existing. Identical failures are counted,
  so adding a third copy of a duplicated problem reports exactly one new failure.
- **Scope**: only changed files are checked, and a baseline issue is only called "fixed" if its file
  was actually re-checked.
- **Staging**: ruff and mypy run in parallel first. If they find new problems, pytest is skipped
  (`fail_fast`) because the agent should fix those first.
- **Affected tests**: changed test files, plus test files that import a changed module, directly or
  through up to 3 hops (matched by module name, so it errs towards running more). If nothing maps,
  the full suite runs (`unmapped_tests = "all"`). A changed `conftest.py` also runs everything.
  Pytest runs with a fresh `PYTHONPYCACHEPREFIX`, so a rapid same-size edit can't be masked by a
  stale `.pyc` (whose recorded mtime only has 1-second granularity).
- **Tool failures are never green**: if a tool crashes, times out or prints something unreadable, that
  is reported as a new failure and is never stored in the baseline — including on the `init`/`accept`
  run that records the baseline, whose report lists the broken tool explicitly.

## Report format

```
FAIL: 2 new, 5 pre-existing, 1 fixed
[test] tests/test_calc.py:12 in test_add: expected 4, got 3
    > assert add(1, 2) == 4
[type] src/calc.py:8 in add: Incompatible return value type (got "str", expected "int") [return-value]
    > return "x"
```

Capped at 10 entries ("... plus N more new"), duplicates grouped, worst first (crash, test, type,
lint, style). Pre-existing failures are only counted, never listed.

## Configuration

In `pyproject.toml`:

```toml
[tool.verifier]
checks = ["ruff", "mypy", "pytest"]
max_failures = 10
fail_fast = true
timeout = 120            # seconds per tool run
unmapped_tests = "all"   # or "none"
mypy_daemon = false      # warm cache via dmypy
```

Tools are looked up in `.venv`/`venv` of the project first, then on `PATH`.
Your project should import the way it already does for a direct pytest/mypy run (installed package,
or e.g. `pythonpath = ["."]` under `[tool.pytest.ini_options]`); the verifier runs the same tools
from the project root and does not add the root to `sys.path` for you.

## Tests and status

```bash
python -m unittest discover -s tests -t .     # stdlib only (tool/MCP tests skip if absent)
pytest                                        # also works (needs the package installed, e.g. pip install -e ".[dev]")
python examples/demo.py                       # bug introduced, caught, token comparison
python examples/benchmark.py                  # small-edit timing vs the 5s target
```

Coverage, in layers: the engine (fingerprints, baseline, new-vs-old, scoping, fail-fast, report,
CLI, hook exit codes, affected-test selection) is tested with fake checks; parsers are tested with
fixture output; `tests/test_real_tools.py` runs the acceptance scenarios against the real
ruff/mypy/pytest; `tests/test_mcp.py` covers the MCP tool functions, server construction, and a
real stdio-client round-trip.

Verified against: Python 3.12 and 3.14, ruff 0.7.4 and 0.17.6, mypy 2.4.x, pytest 8.4 and 9.2,
MCP SDK 2.3, and `dmypy` daemon mode smoke-tested. On the benchmark project a small edit checks in
~0.6–1.6s (cold-cache first run is slower). If a future tool version changes its output format, the
real-tool tests are the ones that will fail first.

CI (`.github/workflows/ci.yml`) runs the full suite on Python 3.11–3.14 × Ubuntu/Windows with the
latest MCP SDK 2.x, plus a dedicated job that pins MCP SDK 1.x and re-runs the MCP tests and mypy
against the v1 `FastMCP` code path, so both supported SDK majors stay exercised.

## Not in v1

LLM-based review, formal verification, languages other than Python, mutation testing (mutmut),
property-based tests (Hypothesis), pytest-testmon, and the text checks (quote grounding, diff
validation) discussed in the design.

## License

MIT — see [LICENSE](LICENSE).
