"""Demo: an "agent" edit introduces a bug, the verifier catches it, and we compare token cost.

Uses whichever of ruff, mypy and pytest are installed. The token numbers are a rough
estimate (about 4 characters per token), not a measurement of any real model audit.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from verifier.config import Config  # noqa: E402
from verifier.report import format_report  # noqa: E402
from verifier.runner import run_verification  # noqa: E402
from verifier.util import approx_tokens  # noqa: E402

GOOD = '''def add(a: int, b: int) -> int:
    return a + b


def total(values: list[int]) -> int:
    result = 0
    for v in values:
        result = add(result, v)
    return result
'''

# The "agent" refactors total() and silently breaks it (returns a str, drops the last item).
BAD = GOOD.replace("for v in values:", "for v in values[:-1]:").replace("    return result\n", '    return f"{result}"\n')

TESTS = '''from src.calc import total


def test_total():
    assert total([1, 2, 3]) == 6
'''


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write(root, "src/__init__.py", "")
        write(root, "src/calc.py", GOOD)
        write(root, "tests/test_calc.py", TESTS)
        # pythonpath=['.'] so `pytest` (not just `python -m pytest`) can import src.calc.
        write(root, "pyproject.toml", "[tool.pytest.ini_options]\npythonpath = ['.']\n\n[tool.verifier]\nchecks = ['ruff', 'mypy', 'pytest']\n")
        git(root, "init", "-q")
        git(root, "config", "user.email", "demo@example.com")
        git(root, "config", "user.name", "demo")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")

        cfg = Config.load(root)
        first = run_verification(root, cfg)
        print("1) baseline:", format_report(first))
        if first.no_checks:
            return

        print("\n2) agent makes a harmless edit (adds a comment):")
        write(root, "src/calc.py", "# helper functions\n" + GOOD)
        print("   verifier says:", repr(format_report(run_verification(root, cfg), hook=True)), "(empty = zero tokens)")

        print("\n3) agent edit introduces a bug:")
        write(root, "src/calc.py", BAD)
        report = format_report(run_verification(root, cfg, files=["src/calc.py"]))
        print(report)

        audit_input = sum(approx_tokens((root / p).read_text()) for p in ("src/calc.py", "tests/test_calc.py"))
        print(f"\nverifier report: ~{approx_tokens(report)} tokens, no model call")
        print(f"just re-reading the edited file and its test for a model audit: ~{audit_input} tokens in,")
        print("plus the model's own reasoning and answer. On real projects the gap grows with file size.")


if __name__ == "__main__":
    main()
