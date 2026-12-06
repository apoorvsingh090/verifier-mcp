"""End-to-end tests of baseline, new-vs-old, fail-fast, CLI and hook mode.

They use fake checks, so they exercise the engine without ruff/mypy/pytest.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

from verifier.cli import main
from verifier.report import format_report
from verifier.runner import run_verification
from verifier.checks import select_tests

from .helpers import HAVE_GIT, cfg, git_init, write

CLEAN = "def add(a, b):\n    return a + b\n"
PRE_EXISTING = "def old():\n    x = 1  # BUG already here\n    return x\n"


class _Project(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write(self.root, "src/calc.py", CLEAN)
        write(self.root, "src/legacy.py", PRE_EXISTING)
        write(self.root, "pyproject.toml", '[tool.verifier]\nchecks = ["fake_lint", "fake_test"]\n')
        if HAVE_GIT:
            git_init(self.root)

    def baseline(self):
        return run_verification(self.root, cfg())


@unittest.skipUnless(HAVE_GIT, "git not available")
class EngineTests(_Project):
    def test_first_run_records_baseline_without_new_failures(self):
        result = self.baseline()
        self.assertTrue(result.baseline_created)
        self.assertEqual(result.new, [])
        self.assertEqual(result.existing, 1)
        self.assertTrue((self.root / ".verifier" / "baseline.json").is_file())

    def test_no_changes_means_nothing_to_check(self):
        self.baseline()
        result = run_verification(self.root, cfg())
        self.assertTrue(result.nothing_to_check)
        self.assertEqual(format_report(result, hook=True), "")

    def test_harmless_edit_shifting_lines_creates_no_new_failures(self):
        self.baseline()
        write(self.root, "src/legacy.py", "# a new comment\n# another\n" + PRE_EXISTING)
        result = run_verification(self.root, cfg())
        self.assertEqual(result.new, [])
        self.assertEqual(result.existing, 1)

    def test_new_bug_is_reported_and_pre_existing_is_not(self):
        self.baseline()
        write(self.root, "src/legacy.py", PRE_EXISTING + "\ndef newer():\n    return 2  # BUG introduced\n")
        result = run_verification(self.root, cfg())
        self.assertEqual(len(result.new), 1)
        self.assertEqual(result.new[0].file, "src/legacy.py")
        self.assertEqual(result.new[0].function, "newer")
        text = format_report(result)
        self.assertIn("1 new, 1 pre-existing", text)
        self.assertLess(len(text.splitlines()), 10)

    def test_fixing_a_pre_existing_failure_counts_as_fixed(self):
        self.baseline()
        write(self.root, "src/legacy.py", CLEAN.replace("add", "old"))
        result = run_verification(self.root, cfg())
        self.assertEqual((len(result.new), result.fixed), (0, 1))

    def test_fail_fast_skips_tests_while_lint_is_new(self):
        self.baseline()
        write(self.root, "src/calc.py", CLEAN + "# BUG\n# TESTFAIL\n")
        fast = run_verification(self.root, cfg())
        self.assertEqual({f.check for f in fast.new}, {"fake_lint"})
        self.assertTrue(any("fake_test skipped" in n for n in fast.notes))
        slow = run_verification(self.root, cfg(fail_fast=False))
        self.assertEqual({f.check for f in slow.new}, {"fake_lint", "fake_test"})

    def test_explicit_files_override_git_detection(self):
        self.baseline()
        write(self.root, "src/calc.py", CLEAN + "# BUG\n")
        result = run_verification(self.root, cfg(), files=["src/legacy.py"])
        self.assertEqual(result.new, [])  # calc.py was not asked about

    def test_untracked_new_file_is_checked(self):
        self.baseline()
        write(self.root, "src/fresh.py", "# BUG\n")
        result = run_verification(self.root, cfg())
        self.assertEqual([f.file for f in result.new], ["src/fresh.py"])

    def test_broken_tool_is_always_reported_and_never_baselined(self):
        first = run_verification(self.root, cfg("fake_lint", "fake_broken"))
        self.assertEqual(first.existing, 1)  # only the real BUG marker is baselined
        # The baseline-recording run must not hide the broken tool either.
        self.assertEqual([f.check for f in first.new], ["fake_broken"])
        self.assertIn("fake_broken did not run properly", format_report(first))
        write(self.root, "src/calc.py", CLEAN + "# harmless\n")
        again = run_verification(self.root, cfg("fake_lint", "fake_broken"))
        self.assertEqual([f.check for f in again.new], ["fake_broken"])

    def test_nothing_runnable_is_reported_and_no_baseline_is_written(self):
        result = run_verification(self.root, cfg("does_not_exist"))
        self.assertTrue(result.no_checks)
        self.assertIn("no checks ran", format_report(result))
        self.assertFalse((self.root / ".verifier" / "baseline.json").exists())

    def test_accept_rebuilds_baseline(self):
        self.baseline()
        write(self.root, "src/calc.py", CLEAN + "# BUG\n")
        self.assertEqual(len(run_verification(self.root, cfg()).new), 1)
        run_verification(self.root, cfg(), rebuild=True)
        self.assertEqual(run_verification(self.root, cfg()).new, [])

    def test_deleted_file_is_not_checked(self):
        self.baseline()
        (self.root / "src" / "calc.py").unlink()
        result = run_verification(self.root, cfg())
        self.assertEqual(result.new, [])


class NoGitTests(_Project):
    def test_without_git_changes_cannot_be_detected_so_full_run_happens(self):
        # Fresh directory that is not a repository.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "a.py", "# BUG\n")
            run_verification(root, cfg())  # baseline
            write(root, "b.py", "# BUG\n")
            result = run_verification(root, cfg())
            self.assertEqual([f.file for f in result.new], ["b.py"])


class CliTests(_Project):
    def run_cli(self, *argv: str, stdin: str | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        old_stdin = sys.stdin
        if stdin is not None:
            sys.stdin = io.StringIO(stdin)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(list(argv))
        finally:
            sys.stdin = old_stdin
        return code, out.getvalue(), err.getvalue()

    def test_init_then_check_flow(self):
        code, out, _ = self.run_cli("init", "--root", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("baseline created", out)
        write(self.root, "src/calc.py", CLEAN + "# BUG\n")
        code, out, _ = self.run_cli("check", "--root", str(self.root), "--files", "src/calc.py")
        self.assertEqual(code, 1)
        self.assertIn("[lint] src/calc.py:3", out)
        code, out, _ = self.run_cli("baseline", "--root", str(self.root))
        self.assertEqual((code, out.strip()), (0, "baseline: 1 issues (fake_lint 1)"))

    def test_hook_mode_exit_codes(self):
        root = str(self.root)
        # No baseline yet: exit 1, message on stderr (user-visible, not fed to the model).
        payload = json.dumps({"tool_input": {"file_path": str(self.root / "src" / "calc.py")}})
        code, out, err = self.run_cli("check", "--hook", "--root", root, stdin=payload)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("verifier init", err)

        self.run_cli("init", "--root", root)
        # Clean edit: silent, exit 0.
        code, out, err = self.run_cli("check", "--hook", "--root", root, stdin=payload)
        self.assertEqual((code, out, err), (0, "", ""))

        # Breaking edit: report on stderr, exit 2.
        write(self.root, "src/calc.py", CLEAN + "# BUG\n")
        code, out, err = self.run_cli("check", "--hook", "--root", root, stdin=payload)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("FAIL: 1 new", err)

        # Non-Python file: ignored.
        other = json.dumps({"tool_input": {"file_path": str(self.root / "README.md")}})
        code, out, err = self.run_cli("check", "--hook", "--root", root, stdin=other)
        self.assertEqual((code, out, err), (0, "", ""))

    def test_json_output(self):
        self.run_cli("init", "--root", str(self.root))
        write(self.root, "src/calc.py", CLEAN + "# BUG\n")
        code, out, _ = self.run_cli("check", "--root", str(self.root), "--files", "src/calc.py", "--json")
        data = json.loads(out)
        self.assertEqual((code, len(data["new"])), (1, 1))

    def test_no_checks_ran_exits_nonzero_and_writes_no_baseline(self):
        write(self.root, "pyproject.toml", '[tool.verifier]\nchecks = ["does_not_exist"]\n')
        for argv in (["init"], ["accept"], ["deep"], ["check", "--files", "src/calc.py"]):
            code, out, _ = self.run_cli(*argv, "--root", str(self.root))
            self.assertEqual(code, 1, argv)
            self.assertIn("no checks ran", out, argv)
        self.assertFalse((self.root / ".verifier" / "baseline.json").exists())

    def test_doctor_lists_checks(self):
        code, out, _ = self.run_cli("doctor", "--root", str(self.root))
        self.assertEqual(code, 0)
        self.assertIn("fake_lint: ok", out)


class SelectTestsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write(self.root, "pkg/__init__.py", "")
        write(self.root, "pkg/core.py", "def f():\n    return 1\n")
        write(self.root, "pkg/api.py", "from pkg import core\n")
        write(self.root, "pkg/other.py", "x = 1\n")
        write(self.root, "tests/test_api.py", "from pkg import api\n")
        write(self.root, "tests/test_other.py", "from pkg import other\n")

    def test_changed_test_file_runs_itself(self):
        self.assertEqual(select_tests(self.root, ["tests/test_other.py"], cfg()), ["tests/test_other.py"])

    def test_direct_import(self):
        self.assertEqual(select_tests(self.root, ["pkg/other.py"], cfg()), ["tests/test_other.py"])

    def test_transitive_import(self):
        self.assertEqual(select_tests(self.root, ["pkg/core.py"], cfg()), ["tests/test_api.py"])

    def test_unmapped_change_falls_back_to_full_suite_by_default(self):
        write(self.root, "pkg/lonely.py", "y = 2\n")
        self.assertIsNone(select_tests(self.root, ["pkg/lonely.py"], cfg()))
        self.assertEqual(select_tests(self.root, ["pkg/lonely.py"], cfg(unmapped_tests="none")), [])

    def test_conftest_change_runs_everything(self):
        write(self.root, "tests/conftest.py", "")
        self.assertIsNone(select_tests(self.root, ["tests/conftest.py"], cfg()))


if __name__ == "__main__":
    unittest.main()
