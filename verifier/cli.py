"""Command line interface. `verifier check --hook` is the post-edit hook entry point."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .baseline import Baseline, BaselineError
from .checks import REGISTRY
from .config import Config
from .report import format_report
from .runner import run_verification
from .util import rel_posix


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def _hook_files(root: Path) -> list[str] | None:
    """Read the hook payload from stdin. [] = nothing to check, None = unknown."""
    if sys.stdin is None or sys.stdin.isatty():
        return None
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return None
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("path")
    if not path:
        return None
    rel = rel_posix(root, path)
    return [rel] if rel.endswith(".py") else []


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=".", help="project root (default: current directory)")

    parser = argparse.ArgumentParser(prog="verifier", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    check = sub.add_parser("check", parents=[common], help="verify the latest edits")
    check.add_argument("--files", nargs="*", help="check these files instead of git changes")
    check.add_argument("--all", action="store_true", help="check the whole project")
    check.add_argument("--hook", action="store_true",
                       help="post-edit hook mode: read payload from stdin, silent on success, exit 2 on new failures")
    check.add_argument("--json", action="store_true", help="print machine-readable JSON")
    check.add_argument("--max-failures", type=int, help="cap on reported entries")
    check.add_argument("--checks", help="comma-separated subset, e.g. ruff,mypy")
    check.add_argument("--no-fail-fast", action="store_true", help="run tests even when lint/type errors are new")

    sub.add_parser("init", parents=[common], help="record the baseline (run before the agent starts)")
    sub.add_parser("accept", parents=[common], help="re-run everything and overwrite the baseline")
    sub.add_parser("baseline", parents=[common], help="show baseline counts")
    sub.add_parser("deep", parents=[common], help="full-project run of every check (slow)")
    sub.add_parser("doctor", parents=[common], help="show which checks are available")
    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8_streams()
    args = _build_parser().parse_args(argv)
    root = Path(args.root).resolve()
    cfg = Config.load(root)

    try:
        if args.cmd == "doctor":
            for name in cfg.checks:
                cls = REGISTRY.get(name)
                state = "unknown" if cls is None else ("ok" if cls(cfg).available(root) else "NOT INSTALLED")
                print(f"{name}: {state}")
            return 0

        if args.cmd == "baseline":
            baseline = Baseline.load(root)
            if baseline is None:
                print("no baseline: run `verifier init`")
                return 1
            parts = ", ".join(f"{k} {v}" for k, v in sorted(baseline.counts_by_check().items())) or "none"
            print(f"baseline: {sum(baseline.counts_by_check().values())} issues ({parts})")
            return 0

        if args.cmd == "init":
            if Baseline.load(root) is not None:
                print("baseline already exists; use `verifier accept` to overwrite it")
                return 0
            result = run_verification(root, cfg)
            print(format_report(result, cfg.max_failures))
            return 1 if result.new or result.no_checks else 0

        if args.cmd == "accept":
            result = run_verification(root, cfg, rebuild=True)
            print(format_report(result, cfg.max_failures))
            return 1 if result.new or result.no_checks else 0

        if args.cmd == "deep":
            result = run_verification(root, cfg, full=True)
            print(format_report(result, cfg.max_failures))
            return 1 if result.new or result.no_checks else 0

        # check
        if args.max_failures:
            cfg.max_failures = args.max_failures
        if args.checks:
            cfg.checks = [c.strip() for c in args.checks.split(",") if c.strip()]
        if args.no_fail_fast:
            cfg.fail_fast = False

        files = args.files
        if args.hook:
            files = _hook_files(root) if files is None else files
            if files == []:
                return 0
        result = run_verification(
            root, cfg, files=files or None, full=args.all, allow_create=not args.hook,
        )
        if args.json:
            print(json.dumps(result.to_dict(), indent=1))
            return 1 if result.new or result.no_checks else 0
        text = format_report(result, cfg.max_failures, hook=args.hook)
        if args.hook:
            if result.no_baseline or result.no_checks:
                print(text, file=sys.stderr)  # exit 1: shown to the user, not fed to the model
                return 1
            if result.new:
                print(text, file=sys.stderr)  # exit 2: fed back to the agent
                return 2
            return 0
        if text:
            print(text)
        return 1 if result.new or result.no_checks else 0
    except BaselineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
