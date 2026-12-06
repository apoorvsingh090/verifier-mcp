"""Compact report: the smallest message that still lets the agent fix the problem.

Output is plain ASCII so it prints safely on any console.
"""
from __future__ import annotations

from .models import SEVERITY_LABEL, TOOL_ERROR, Failure, VerifyResult


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _group(failures: list[Failure]) -> list[list[Failure]]:
    """Group duplicates (same check, severity and message) into one entry."""
    groups: dict[tuple, list[Failure]] = {}
    for f in failures:
        groups.setdefault((f.check, f.severity, f.message), []).append(f)
    return list(groups.values())


def _entry(group: list[Failure]) -> list[str]:
    f = group[0]
    label = SEVERITY_LABEL[f.severity]
    if f.code == TOOL_ERROR:
        return [f"[{label}] {_clip(f.message, 160)}"]
    where = f.file or f.check
    if f.line:
        where += f":{f.line}"
    if f.function:
        where += f" in {f.function}"
    if f.expected and f.actual:
        message = f"expected {_clip(f.expected, 40)}, got {_clip(f.actual, 40)}"
    else:
        message = _clip(f.message, 160)
    text = f"[{label}] {where}: {message}"
    if len(group) > 1:
        others = sorted({g.file for g in group[1:] if g.file and g.file != f.file})
        extra = f" also {', '.join(others[:3])}" + (f" +{len(others) - 3}" if len(others) > 3 else "") if others else ""
        text += f" (x{len(group)}{extra})"
    lines = [text]
    if f.snippet:
        lines.append(f"    > {_clip(f.snippet, 100)}")
    return lines


def format_report(result: VerifyResult, max_failures: int = 10, hook: bool = False) -> str:
    """Return the report text (plain ASCII). In hook mode a clean result is empty."""
    return _format_report(result, max_failures, hook).encode("ascii", "replace").decode("ascii")


def _format_report(result: VerifyResult, max_failures: int = 10, hook: bool = False) -> str:
    if result.no_checks:
        why = "; ".join(result.notes) or "no checks configured"
        return f"no checks ran ({why}). Install them: pip install ruff mypy pytest"
    if result.no_baseline:
        return "no baseline: run `verifier init` before the agent starts editing."
    if result.baseline_created or result.baseline_rebuilt:
        parts = ", ".join(f"{k} {v}" for k, v in sorted(result.baseline_counts.items())) or "none"
        verb = "created" if result.baseline_created else "updated"
        tail = " (taken from the current state, so run init before the agent edits)" if result.baseline_created else ""
        notes = "".join(f"\nnote: {n}" for n in result.notes)
        # Tool errors are not stored in the baseline; say so instead of hiding them.
        broken = "".join(
            "\n" + "\n".join(_entry([f]))
            for f in result.failures
            if f.code == TOOL_ERROR
        )
        return f"baseline {verb}: {result.existing} existing issues ({parts}){tail}{broken}{notes}"

    new = result.new
    if not new:
        if hook:
            return ""
        if result.nothing_to_check:
            return "ok (no Python changes)"
        detail = []
        if result.existing:
            detail.append(f"{result.existing} pre-existing")
        if result.fixed:
            detail.append(f"{result.fixed} fixed")
        detail.extend(result.notes)
        return "ok" + (f" ({', '.join(detail)})" if detail else "")

    ordered = sorted(new, key=lambda f: (f.severity, f.file, f.line))
    groups = _group(ordered)
    lines = [f"FAIL: {len(new)} new, {result.existing} pre-existing, {result.fixed} fixed"]
    for group in groups[:max_failures]:
        lines.extend(_entry(group))
    hidden = sum(len(g) for g in groups[max_failures:])
    if hidden:
        lines.append(f"... plus {hidden} more new")
    for note in result.notes:
        lines.append(f"note: {note}")
    return "\n".join(lines)
