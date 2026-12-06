"""Shared data model for the verifier."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

# Severity ranks, highest priority first.
CRASH, TEST, TYPE, LINT, STYLE = range(5)
SEVERITY_LABEL = {CRASH: "crash", TEST: "test", TYPE: "type", LINT: "lint", STYLE: "style"}

# Failures with this code mean "a tool could not run properly".
# They are never baselined and are always reported as new, so a broken
# tool can never look like a pass.
TOOL_ERROR = "tool-error"


@dataclass
class Failure:
    check: str
    file: str
    line: int
    message: str
    severity: int
    function: str = ""
    snippet: str = ""
    expected: str = ""
    actual: str = ""
    code: str = ""
    is_new: bool = True
    fingerprint: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CheckResult:
    check: str
    failures: list[Failure] = field(default_factory=list)
    # Files this run covered. None means the whole project; an empty set
    # means "covered nothing" (used when a tool crashed or had nothing to do).
    scope: set[str] | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class VerifyResult:
    failures: list[Failure] = field(default_factory=list)
    existing: int = 0
    fixed: int = 0
    notes: list[str] = field(default_factory=list)
    ran: list[str] = field(default_factory=list)
    baseline_created: bool = False
    baseline_rebuilt: bool = False
    no_baseline: bool = False
    nothing_to_check: bool = False
    no_checks: bool = False
    baseline_counts: dict[str, int] = field(default_factory=dict)

    @property
    def new(self) -> list[Failure]:
        return [f for f in self.failures if f.is_new]

    def to_dict(self) -> dict:
        return {
            "new": [f.to_dict() for f in self.new],
            "existing": self.existing,
            "fixed": self.fixed,
            "notes": self.notes,
            "ran": self.ran,
            "baseline_created": self.baseline_created,
            "baseline_rebuilt": self.baseline_rebuilt,
            "no_baseline": self.no_baseline,
            "nothing_to_check": self.nothing_to_check,
            "no_checks": self.no_checks,
        }
