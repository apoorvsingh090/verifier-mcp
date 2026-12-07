"""Benchmark: time a typical small edit end to end (spec target: under 5s).

Creates a tiny demo project in a temp dir, records a baseline, then times
(1) a harmless edit, (2) a bug-introducing edit, and (3) a full deep check.
Exit code 1 if the small-edit checks exceed the 5 second target.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from verifier.config import Config  # noqa: E402
from verifier.report import format_report  # noqa: E402
from verifier.runner import run_verification  # noqa: E402

GOOD = (
    "def add(a: int, b: int) -> int:\n    return a + b\n\n\n"
    "def total(values: list[int]) -> int:\n    result = 0\n"
    "    for v in values:\n        result = add(result, v)\n    return result\n"
)
BAD = GOOD.replace("for v in values:", "for v in values[:-1]:").replace(
    "    return result\n", '    return f"{result}"\n'
)
TESTS = "from src.calc import total\n\n\ndef test_total():\n    assert total([1, 2, 3]) == 6\n"
PYPROJECT = (
    "[tool.pytest.ini_options]\npythonpath = ['.']\n\n"
    "[tool.verifier]\nchecks = ['ruff', 'mypy', 'pytest']\n"
)


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


T = TypeVar("T")


def timed(label: str, fn: Callable[[], T]) -> tuple[float, T]:
    start = time.perf_counter()
    result = fn()
    elapsed = time.perf_counter() - start
    print(f"{label}: {elapsed:.2f}s")
    return elapsed, result


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root, "src/__init__.py", "")
        write(root, "src/calc.py", GOOD)
        write(root, "tests/test_calc.py", TESTS)
        write(root, "pyproject.toml", PYPROJECT)
        for args in (["init", "-q"], ["config", "user.email", "bench@example.com"],
                     ["config", "user.name", "bench"], ["add", "-A"], ["commit", "-qm", "init"]):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

        cfg = Config.load(root)
        _, first = timed("baseline (full, excluded from target)", lambda: run_verification(root, cfg))
        if first.no_checks:
            print(format_report(first))
            return 2
        assert first.existing == 0, format_report(first)

        write(root, "src/calc.py", "# harmless comment\n" + GOOD)
        t_clean, _ = timed("harmless small edit (changed file)", lambda: run_verification(root, cfg, files=["src/calc.py"]))

        write(root, "src/calc.py", BAD)
        t_bug, _ = timed("buggy small edit (changed file)    ", lambda: run_verification(root, cfg, files=["src/calc.py"]))

        timed("deep check (full project)            ", lambda: run_verification(root, cfg, full=True))

        ok = t_clean < 5 and t_bug < 5
        print(f"target <5s for a typical small edit: {'PASS' if ok else 'FAIL'} "
              f"(clean {t_clean:.2f}s, buggy {t_bug:.2f}s)")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
