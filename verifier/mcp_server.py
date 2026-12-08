"""MCP server: on-demand verification tools for an agent.

Run with `verifier-mcp`. The project root is taken from the VERIFIER_ROOT
environment variable (default: the current directory). Tool functions never
print to stdout, which the stdio transport reserves for protocol messages.
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path

from .baseline import Baseline, BaselineError
from .config import Config
from .models import VerifyResult
from .report import format_report
from .runner import run_verification


def _apply_overrides(cfg: Config, checks: str | None, max_failures: int | None) -> None:
    if checks:
        cfg.checks = [c.strip() for c in checks.split(",") if c.strip()]
    if max_failures is not None:
        cfg.max_failures = max_failures


def _report(result: VerifyResult, cfg: Config) -> str:
    if result.no_baseline:
        return "no baseline: call accept_baseline (or run `verifier init`) before the agent starts editing."
    return format_report(result, cfg.max_failures)


def verify_changes(
    root: Path,
    files: list[str] | None = None,
    run_all: bool = False,
    checks: str | None = None,
    max_failures: int | None = None,
) -> str:
    """Verify recent edits. Never creates a baseline: without one it reports
    that accept_baseline/init must be called first, so a broken starting
    state cannot silently become the baseline."""
    cfg = Config.load(root)
    _apply_overrides(cfg, checks, max_failures)
    try:
        result = run_verification(root, cfg, files=files or None, full=run_all, allow_create=False)
    except BaselineError as exc:
        return f"error: {exc}"
    return _report(result, cfg)


def show_baseline(root: Path) -> str:
    try:
        baseline = Baseline.load(root)
    except BaselineError as exc:
        return f"error: {exc}"
    if baseline is None:
        return "no baseline: call accept_baseline before the agent starts editing."
    counts = baseline.counts_by_check()
    parts = ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none"
    return f"baseline: {sum(counts.values())} issues ({parts})"


def accept_baseline(root: Path) -> str:
    cfg = Config.load(root)
    try:
        result = run_verification(root, cfg, rebuild=True)
    except BaselineError as exc:
        return f"error: {exc}"
    return format_report(result, cfg.max_failures)


def deep_check(root: Path, checks: str | None = None, max_failures: int | None = None) -> str:
    """Full-project run of the configured checks. Like verify_changes, it
    never creates a baseline."""
    cfg = Config.load(root)
    _apply_overrides(cfg, checks, max_failures)
    try:
        result = run_verification(root, cfg, full=True, allow_create=False)
    except BaselineError as exc:
        return f"error: {exc}"
    return _report(result, cfg)


def _server_class():  # pragma: no cover - exercised via build_server tests when SDK present
    """SDK v1 calls it FastMCP; v2 renamed it MCPServer (same tool/run API)."""
    for module_name, attr in (
        ("mcp.server.fastmcp", "FastMCP"),
        ("mcp.server.mcpserver", "MCPServer"),
    ):
        try:
            return getattr(importlib.import_module(module_name), attr)
        except (ImportError, AttributeError):
            continue
    raise SystemExit(
        "The MCP SDK is not installed or an unsupported version is present "
        "(need mcp>=1.2,<3). Run: pip install 'verifier-mcp[mcp]'"
    )


def build_server(root: Path):
    server = _server_class()("verifier")

    @server.tool(name="verify_changes")
    def verify_changes_tool(
        files: list[str] | None = None,
        run_all: bool = False,
        checks: str | None = None,
        max_failures: int | None = None,
    ) -> str:
        """Verify recent edits with local checks (lint, types, affected tests).
        Returns "ok" or a short list of NEW failures. Defaults to files changed in git.
        Never creates a baseline; call accept_baseline first. `checks` is an optional
        comma-separated subset such as "ruff,pytest"; `max_failures` caps reported entries."""
        return verify_changes(root, files, run_all, checks, max_failures)

    @server.tool(name="show_baseline")
    def show_baseline_tool() -> str:
        """Show how many pre-existing issues were recorded in the baseline."""
        return show_baseline(root)

    @server.tool(name="accept_baseline")
    def accept_baseline_tool() -> str:
        """Re-run all checks on the whole project and record the result as the new baseline.
        Use only after a human has approved the current state."""
        return accept_baseline(root)

    @server.tool(name="deep_check")
    def deep_check_tool(checks: str | None = None, max_failures: int | None = None) -> str:
        """Slow: full-project run of every configured check (same checks as verify_changes,
        larger scope; mutation/property testing is not included yet), reporting failures
        that are new vs the baseline. Never creates a baseline."""
        return deep_check(root, checks, max_failures)

    return server


def main() -> None:
    root = Path(os.environ.get("VERIFIER_ROOT", ".")).resolve()
    build_server(root).run()


if __name__ == "__main__":
    main()
