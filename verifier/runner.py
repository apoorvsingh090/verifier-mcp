"""Orchestration: run checks (fast stage first, in parallel), compare to baseline."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .baseline import Baseline, compare
from .checks import REGISTRY, Check, tool_error
from .config import Config
from .fingerprint import enclosing_function, fingerprint
from .models import TOOL_ERROR, CheckResult, Failure, VerifyResult
from .util import changed_py_files, read_line


def _safe_run(check: Check, root: Path, targets: list[str] | None) -> CheckResult:
    try:
        return check.run(root, targets)
    except Exception as exc:  # a broken check must never look like a pass
        msg = f"{check.name} internal error: {type(exc).__name__}: {exc}"
        return CheckResult(check.name, [tool_error(check.name, msg)], scope=set())


def _run_group(group: list[Check], root: Path, targets: list[str] | None) -> list[CheckResult]:
    if len(group) == 1:
        return [_safe_run(group[0], root, targets)]
    with ThreadPoolExecutor(max_workers=len(group)) as pool:
        futures = [pool.submit(_safe_run, c, root, targets) for c in group]
        return [f.result() for f in futures]


def _finalise(failures: list[Failure], root: Path) -> None:
    for f in failures:
        if f.file and f.line:
            f.function = f.function or enclosing_function(root, f.file, f.line)
            f.snippet = f.snippet or read_line(root, f.file, f.line)
        f.fingerprint = fingerprint(f.check, f.file, f.message, f.function)


def run_verification(
    root: Path,
    cfg: Config | None = None,
    *,
    files: list[str] | None = None,
    full: bool = False,
    rebuild: bool = False,
    allow_create: bool = True,
) -> VerifyResult:
    """Verify the working tree.

    files        explicit files to check (default: Python files changed vs git HEAD)
    full         check the whole project instead of only what changed
    rebuild      re-run everything and overwrite the baseline (`verifier accept`)
    allow_create when there is no baseline, record one (False: just report that)
    """
    root = root.resolve()
    cfg = cfg or Config.load(root)
    result = VerifyResult()
    baseline = Baseline.load(root)

    if baseline is None and not allow_create and not rebuild:
        result.no_baseline = True
        return result

    record = baseline is None or rebuild
    targets: list[str] | None
    if record or full:
        targets = None
    elif files is not None:
        targets = files
    else:
        targets = changed_py_files(root, cfg.exclude_dirs)  # None: not a git repo -> full run
    if targets is not None and not targets:
        result.nothing_to_check = True
        return result

    checks: list[Check] = []
    for name in cfg.checks:
        cls = REGISTRY.get(name)
        if cls is None:
            result.notes.append(f"unknown check '{name}' ignored")
            continue
        check = cls(cfg)
        if check.available(root):
            checks.append(check)
        else:
            result.notes.append(f"{name} skipped (not installed)")

    if not checks:  # never record an empty baseline or report a pass when nothing ran
        result.no_checks = True
        return result

    failures: list[Failure] = []
    scopes: dict[str, set[str] | None] = {}
    stages = sorted({c.stage for c in checks})
    for index, stage in enumerate(stages):
        group = [c for c in checks if c.stage == stage]
        for res in _run_group(group, root, targets):
            _finalise(res.failures, root)
            failures.extend(res.failures)
            scopes[res.check] = res.scope
            result.notes.extend(res.notes)
            result.ran.append(res.check)
        if record or baseline is None:
            continue
        compare(failures, baseline, scopes)  # marks each failure new/existing
        later = stages[index + 1:]
        if cfg.fail_fast and later and any(f.is_new for f in failures):
            skipped = ", ".join(c.name for c in checks if c.stage in later)
            result.notes.append(f"{skipped} skipped (fix new lint/type errors first)")
            break

    if record:
        new_baseline = Baseline.from_failures(failures)
        new_baseline.save(root)
        for f in failures:
            # Tool errors are never baselined, so they must stay visible as
            # new even on the run that records the baseline.
            f.is_new = f.code == TOOL_ERROR
        result.baseline_created = baseline is None
        result.baseline_rebuilt = rebuild and baseline is not None
        result.baseline_counts = new_baseline.counts_by_check()
        result.existing = sum(new_baseline.counts_by_check().values())
    else:
        assert baseline is not None  # record=False implies a baseline was loaded
        result.existing, result.fixed = compare(failures, baseline, scopes)
    result.failures = failures
    return result
