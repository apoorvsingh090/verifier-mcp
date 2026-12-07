"""Integration tests against the real ruff / mypy / pytest (skipped if absent).

These exist because fixture-based parser tests can drift from real tool
output. They cover the spec's acceptance criteria end to end: clean edits are
silent, line shifts and changed computed values do not resurrect pre-existing
failures, and a broken test is reported in a few lines.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from verifier.config import Config
from verifier.models import CRASH
from verifier.report import format_report
from verifier.runner import run_verification
from verifier.util import tool_cmd

from .helpers import write

REPO = Path(__file__).resolve().parents[1]
HAVE_TOOLS = all(tool_cmd(name, REPO) for name in ("ruff", "mypy", "pytest"))

PYPROJECT = (
    "[tool.pytest.ini_options]\npythonpath = ['.']\n\n"
    "[tool.verifier]\nchecks = ['ruff', 'mypy', 'pytest']\nfail_fast = false\n"
)

CLEAN_CALC = "def add(a: int, b: int) -> int:\n    return a + b\n"
TESTS = (
    "from src.calc import add\n\n\n"
    "def test_add():\n    assert add(1, 2) == 3\n\n\n"
    "def test_ok():\n    assert add(1, 1) == 2\n"
)


@unittest.skipUnless(HAVE_TOOLS, "ruff/mypy/pytest not all available")
class RealToolsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write(self.root, "src/__init__.py", "")
        write(self.root, "tests/test_calc.py", TESTS)
        write(self.root, "pyproject.toml", PYPROJECT)
        self.cfg = Config.load(self.root)

    def test_clean_baseline_and_silent_harmless_edit(self):
        write(self.root, "src/calc.py", CLEAN_CALC)
        first = run_verification(self.root, self.cfg)
        self.assertTrue(first.baseline_created, format_report(first))
        self.assertEqual(first.existing, 0, format_report(first))
        self.assertEqual(first.new, [], format_report(first))

        write(self.root, "src/calc.py", "# a harmless comment\n" + CLEAN_CALC)
        again = run_verification(self.root, self.cfg, files=["src/calc.py"])
        self.assertEqual(again.new, [])
        self.assertEqual(format_report(again, hook=True), "")

    def test_pre_existing_failures_stay_pre_existing_with_real_tools(self):
        write(self.root, "src/calc.py", (
            "import os\n\n\n"
            "def add(a: int, b: int) -> int:\n    return a + b\n\n\n"
            "def bad() -> int:\n    return \"x\"\n"
        ))
        write(self.root, "tests/test_calc.py", TESTS.replace("== 3", "== 4"))
        first = run_verification(self.root, self.cfg)
        self.assertTrue(first.baseline_created)
        self.assertEqual(set(first.baseline_counts), {"ruff", "mypy", "pytest"}, format_report(first))

        # Changing add() changes the computed value in the already-failing
        # test_add (3 -> -1) and breaks test_ok. Only test_ok is new.
        write(self.root, "src/calc.py", (self.root / "src/calc.py").read_text().replace("a + b", "a - b"))
        result = run_verification(self.root, self.cfg, files=["src/calc.py"])
        new_keys = {(f.check, f.function) for f in result.new}
        self.assertIn(("pytest", "test_ok"), new_keys, format_report(result))
        self.assertNotIn(("pytest", "test_add"), new_keys, format_report(result))
        self.assertEqual({f.check for f in result.new}, {"pytest"}, format_report(result))
        text = format_report(result)
        self.assertLess(len(text.splitlines()), 30)
        self.assertIn("test_ok", text)

    def test_rapid_same_size_edit_is_not_masked_by_stale_pyc(self):
        # A .pyc records source mtime to 1s granularity + size. Rewriting a
        # file with same-size content and the *same* mtime must still be seen
        # by the next run (fresh PYTHONPYCACHEPREFIX per pytest invocation).
        write(self.root, "src/calc.py", CLEAN_CALC)
        run_verification(self.root, self.cfg)  # baseline (clean)
        path = self.root / "src/calc.py"
        before = path.stat()
        write(self.root, "src/calc.py", CLEAN_CALC.replace("a + b", "a - b"))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(path.stat().st_size, before.st_size)
        result = run_verification(self.root, self.cfg, files=["src/calc.py"])
        new_keys = {(f.check, f.function) for f in result.new}
        self.assertIn(("pytest", "test_ok"), new_keys, format_report(result))

    def test_syntax_error_is_a_crash_and_stays_short(self):
        write(self.root, "src/calc.py", CLEAN_CALC)
        run_verification(self.root, self.cfg)  # baseline (clean)
        write(self.root, "src/calc.py", "def add(a, b:\n    return a + b\n")
        result = run_verification(self.root, self.cfg, files=["src/calc.py"])
        self.assertTrue(any(f.severity == CRASH for f in result.new), format_report(result))
        text = format_report(result)
        self.assertIn("SyntaxError", text)
        self.assertLess(len(text.splitlines()), 30)


if __name__ == "__main__":
    unittest.main()
