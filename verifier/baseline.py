"""Baseline: the set of failures that existed before the agent started."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .models import TOOL_ERROR, Failure

BASELINE_VERSION = 1


class BaselineError(Exception):
    pass


class Baseline:
    def __init__(self, entries: dict[str, dict]):
        # fingerprint -> {"count": int, "check": str, "file": str, "message": str}
        self.entries = entries

    @staticmethod
    def path(root: Path) -> Path:
        return root / ".verifier" / "baseline.json"

    @classmethod
    def load(cls, root: Path) -> "Baseline | None":
        path = cls.path(root)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(dict(data["entries"]))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise BaselineError(f"{path} is unreadable ({exc}); run `verifier accept` to rebuild it") from exc

    @classmethod
    def from_failures(cls, failures: list[Failure]) -> "Baseline":
        entries: dict[str, dict] = {}
        for f in failures:
            if f.code == TOOL_ERROR:  # a broken tool must never be baselined
                continue
            entry = entries.setdefault(
                f.fingerprint,
                {"count": 0, "check": f.check, "file": f.file, "message": f.message[:200]},
            )
            entry["count"] += 1
        return cls(entries)

    def save(self, root: Path) -> None:
        path = self.path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": BASELINE_VERSION, "entries": self.entries}
        # Atomic: write to a sibling temp file, then rename over the old
        # baseline. A crash mid-write must not corrupt the only baseline
        # (Baseline.load would then refuse every subsequent verify).
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(path)

    def count(self, fp: str) -> int:
        return int(self.entries.get(fp, {}).get("count", 0))

    def counts_by_check(self) -> dict[str, int]:
        totals: Counter[str] = Counter()
        for entry in self.entries.values():
            totals[entry["check"]] += int(entry["count"])
        return dict(totals)


def compare(
    failures: list[Failure],
    baseline: Baseline,
    scopes: dict[str, set[str] | None],
) -> tuple[int, int]:
    """Mark each failure new or pre-existing. Returns (existing_count, fixed_count).

    Identical fingerprints are counted: if the baseline had two of them and
    there are now three, exactly one is new.

    `scopes` maps each check that ran to the files it covered (None = whole
    project). Baseline entries outside that scope are not counted as fixed,
    because they were simply not re-checked.
    """
    seen: Counter[str] = Counter()
    existing = 0
    for f in sorted(failures, key=lambda x: (x.file, x.line)):
        if f.code == TOOL_ERROR:
            f.is_new = True
            continue
        seen[f.fingerprint] += 1
        f.is_new = seen[f.fingerprint] > baseline.count(f.fingerprint)
        if not f.is_new:
            existing += 1

    fixed = 0
    for fp, entry in baseline.entries.items():
        if entry["check"] not in scopes:
            continue
        scope = scopes[entry["check"]]
        if scope is not None and entry["file"] not in scope:
            continue
        missing = int(entry["count"]) - seen.get(fp, 0)
        if missing > 0:
            fixed += missing
    return existing, fixed
