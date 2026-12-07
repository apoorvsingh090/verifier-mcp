"""Unit tests with fixture output for ruff/mypy/pytest. The fixtures are also
exercised against the real tools in test_real_tools.py (skipped when absent).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from verifier.baseline import Baseline, compare
from verifier.fingerprint import enclosing_function, fingerprint, normalise_message
from verifier.models import CRASH, LINT, STYLE, TEST, TOOL_ERROR, TYPE, Failure, VerifyResult
from verifier.parsers import parse_junit, parse_mypy, parse_ruff
from verifier.report import format_report
from verifier.util import run_cmd

from .helpers import write


def fail(check="fake_lint", file="a.py", line=1, msg="boom", sev=LINT, fn="", **kw) -> Failure:
    f = Failure(check=check, file=file, line=line, message=msg, severity=sev, function=fn, **kw)
    f.fingerprint = fingerprint(f.check, f.file, f.message, f.function)
    return f


class FingerprintTests(unittest.TestCase):
    def test_line_number_is_not_part_of_fingerprint(self):
        self.assertEqual(fingerprint("ruff", "a.py", "F401 unused", "f"), fingerprint("ruff", "a.py", "F401 unused", "f"))

    def test_normalisation_strips_noise(self):
        self.assertEqual(normalise_message("obj at 0x7f12ab took 0.31s on line 42"), "obj at 0x? took <t> on line N")
        self.assertEqual(normalise_message("see /tmp/pytest-1/x.txt"), "see <tmp>")

    def test_different_messages_differ(self):
        self.assertNotEqual(fingerprint("ruff", "a.py", "x", ""), fingerprint("ruff", "a.py", "y", ""))

    def test_incidental_numbers_do_not_change_fingerprint(self):
        # A pre-existing E501 whose measured length changes after an edit.
        a = fingerprint("ruff", "a.py", "E501 Line too long (82 > 88 characters)", "f")
        b = fingerprint("ruff", "a.py", "E501 Line too long (91 > 88 characters)", "f")
        self.assertEqual(a, b)

    def test_pytest_assert_values_do_not_change_fingerprint(self):
        # Computed values in a rewritten assert change when the code changes,
        # but a test that was already failing must not become "new".
        a = fingerprint("pytest", "tests/test_calc.py", "assert 3 == 4", "test_add")
        b = fingerprint("pytest", "tests/test_calc.py", "assert -1 == 4", "test_add")
        c = fingerprint("pytest", "tests/test_calc.py", "assert 'bye' == 'hello'", "test_add")
        d = fingerprint("pytest", "tests/test_calc.py", "assert 'hi' == 'hello'", "test_add")
        self.assertEqual(a, b)
        self.assertEqual(c, d)
        # ...while a different test or a non-assert message still differs.
        self.assertNotEqual(a, fingerprint("pytest", "tests/test_calc.py", "assert 3 == 4", "test_sub"))
        self.assertNotEqual(
            fingerprint("pytest", "t.py", "ImportError: cannot import name 'add'", ""),
            fingerprint("pytest", "t.py", "ImportError: cannot import name 'sub'", ""),
        )

    def test_enclosing_function(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "m.py", "x = 1\n\ndef outer():\n    def inner():\n        return 1\n    return inner\n")
            self.assertEqual(enclosing_function(root, "m.py", 5), "inner")
            self.assertEqual(enclosing_function(root, "m.py", 6), "outer")
            self.assertEqual(enclosing_function(root, "m.py", 1), "")


class UtilTests(unittest.TestCase):
    def test_run_cmd_passes_env(self):
        env = {**os.environ, "VERIFIER_TEST_ENV": "present"}
        rc, out, _ = run_cmd(
            [sys.executable, "-c", "import os,sys; sys.stdout.write(os.environ.get('VERIFIER_TEST_ENV', 'missing'))"],
            Path("."), 30, env=env,
        )
        self.assertEqual((rc, out), (0, "present"))


class ParserTests(unittest.TestCase):
    def test_ruff_json(self):
        root = Path(tempfile.gettempdir())
        payload = json.dumps([
            {"code": "F401", "message": "`os` imported but unused", "filename": str(root / "a.py"),
             "location": {"row": 3, "column": 8}},
            {"code": "W291", "message": "Trailing whitespace", "filename": str(root / "a.py"),
             "location": {"row": 9, "column": 1}},
            {"code": None, "message": "SyntaxError: bad", "filename": str(root / "b.py"),
             "location": {"row": 1, "column": 1}},
            {"code": "invalid-syntax", "message": "Expected `)`, found newline", "filename": str(root / "b.py"),
             "location": {"row": 2, "column": 1}},
        ])
        found = parse_ruff(payload, root)
        self.assertEqual([f.severity for f in found], [LINT, STYLE, CRASH, CRASH])
        self.assertEqual((found[0].file, found[0].line), ("a.py", 3))
        self.assertTrue(found[0].message.startswith("F401"))

    def test_ruff_empty_and_bad_json(self):
        self.assertEqual(parse_ruff("", Path(".")), [])
        with self.assertRaises(ValueError):
            parse_ruff("not json", Path("."))

    def test_mypy_lines(self):
        out = (
            'src/a.py:10: error: Incompatible return value type (got "str", expected "int")  [return-value]\n'
            "src/a.py:10: note: something helpful\n"
            "src\\b.py:3:5: error: invalid syntax  [syntax]\n"
        )
        found = parse_mypy(out, Path("."))
        self.assertEqual(len(found), 2)
        self.assertEqual((found[0].file, found[0].line, found[0].severity), ("src/a.py", 10, TYPE))
        self.assertIn("[return-value]", found[0].message)
        self.assertEqual((found[1].file, found[1].severity), ("src/b.py", CRASH))

    def test_junit_assertion_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "tests/test_calc.py", "def test_add():\n    assert 3 == 4\n")
            xml = (
                '<testsuites><testsuite name="pytest"><testcase classname="tests.test_calc" name="test_add">'
                '<failure message="assert 3 == 4">tests/test_calc.py:2: in test_add\n'
                "    assert 3 == 4\nE   assert 3 == 4</failure></testcase>"
                '<testcase classname="tests.test_calc" name="test_ok"/></testsuite></testsuites>'
            )
            found = parse_junit(xml, root)
            self.assertEqual(len(found), 1)
            f = found[0]
            self.assertEqual((f.file, f.line, f.function, f.severity), ("tests/test_calc.py", 2, "test_add", TEST))
            self.assertEqual((f.actual, f.expected), ("3", "4"))

    def test_junit_collection_error_is_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "tests/test_bad.py", "import nope\n")
            xml = (
                '<testsuites><testsuite><testcase classname="" name="tests.test_bad">'
                '<error message="collection failure">tests/test_bad.py:1: in &lt;module&gt;\n'
                "E   ModuleNotFoundError: No module named 'nope'</error></testcase></testsuite></testsuites>"
            )
            found = parse_junit(xml, root)
            self.assertEqual(len(found), 1)
            self.assertEqual((found[0].severity, found[0].file), (CRASH, "tests/test_bad.py"))
            self.assertIn("ModuleNotFoundError", found[0].message)

    def test_junit_syntax_error_uses_exception_line_not_file_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "tests/test_calc.py", "from src.calc import add\n")
            write(root, "src/calc.py", "def add(a, b:\n")
            xml = (
                '<testsuites><testsuite><testcase classname="" name="tests.test_calc">'
                '<error message="collection failure">tests/test_calc.py:1: in &lt;module&gt;\n'
                '    from src.calc import add\n'
                f'E     File "{root}/src/calc.py", line 1\n'
                "E       def add(a, b:\n"
                "E              ^\n"
                "E   SyntaxError: '(' was never closed</error></testcase></testsuite></testsuites>"
            )
            found = parse_junit(xml, root)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].severity, CRASH)
            self.assertEqual(found[0].message, "SyntaxError: '(' was never closed")
            self.assertEqual(found[0].file, "tests/test_calc.py")

    def test_junit_message_has_no_absolute_root_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "tests/test_bad.py", "import nope\n")
            xml = (
                '<testsuites><testsuite><testcase classname="" name="tests.test_bad">'
                '<error message="collection failure">tests/test_bad.py:1: in &lt;module&gt;\n'
                f"E   ImportError: cannot import name 'add' from 'src.calc' ({root}/src/calc.py)"
                "</error></testcase></testsuite></testsuites>"
            )
            found = parse_junit(xml, root)
            self.assertEqual(len(found), 1)
            self.assertNotIn(str(root), found[0].message)
            self.assertIn("src/calc.py", found[0].message)

    def test_junit_bad_xml(self):
        self.assertEqual(parse_junit("<nope", Path(".")), [])


class BaselineTests(unittest.TestCase):
    def test_counts_duplicates(self):
        base = Baseline.from_failures([fail(line=1), fail(line=5)])
        current = [fail(line=2), fail(line=6), fail(line=9)]
        existing, _ = compare(current, base, {"fake_lint": None})
        self.assertEqual(existing, 2)
        self.assertEqual(sum(f.is_new for f in current), 1)

    def test_line_shift_is_not_new(self):
        base = Baseline.from_failures([fail(line=10)])
        current = [fail(line=14)]
        compare(current, base, {"fake_lint": None})
        self.assertFalse(current[0].is_new)

    def test_fixed_only_counts_files_in_scope(self):
        base = Baseline.from_failures([fail(file="a.py"), fail(file="b.py")])
        _, fixed = compare([], base, {"fake_lint": {"a.py"}})
        self.assertEqual(fixed, 1)
        _, fixed = compare([], base, {"fake_lint": set()})
        self.assertEqual(fixed, 0)
        _, fixed = compare([], base, {})  # check did not run at all
        self.assertEqual(fixed, 0)

    def test_tool_errors_are_never_baselined_and_always_new(self):
        err = fail(check="ruff", msg="ruff crashed", sev=CRASH, code=TOOL_ERROR)
        self.assertEqual(Baseline.from_failures([err]).entries, {})
        base = Baseline.from_failures([])
        compare([err], base, {"ruff": set()})
        self.assertTrue(err.is_new)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Baseline.from_failures([fail(), fail()]).save(root)
            loaded = Baseline.load(root)
            self.assertEqual(loaded.counts_by_check(), {"fake_lint": 2})
            self.assertIsNone(Baseline.load(root / "missing"))


class ReportTests(unittest.TestCase):
    def result(self, failures, **kw) -> VerifyResult:
        return VerifyResult(failures=failures, **kw)

    def test_clean_is_silent_in_hook_mode_and_one_word_otherwise(self):
        self.assertEqual(format_report(self.result([]), hook=True), "")
        self.assertEqual(format_report(self.result([])), "ok")

    def test_orders_by_severity_and_caps(self):
        failures = [fail(file=f"f{i}.py", msg=f"lint {i}", sev=LINT) for i in range(12)]
        failures.append(fail(file="z.py", msg="crash!", sev=CRASH))
        text = format_report(self.result(failures, existing=3, fixed=1), max_failures=10)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("FAIL: 13 new, 3 pre-existing, 1 fixed"))
        self.assertTrue(lines[1].startswith("[crash]"))
        self.assertIn("... plus 3 more new", text)

    def test_groups_duplicates(self):
        failures = [fail(file=f"f{i}.py", msg="No module named x", sev=CRASH) for i in range(5)]
        text = format_report(self.result(failures))
        self.assertEqual(sum(1 for line in text.splitlines() if line.startswith("[crash]")), 1)
        self.assertIn("(x5", text)

    def test_pre_existing_failures_are_not_listed(self):
        old, new = fail(msg="old"), fail(msg="new")
        old.is_new = False
        text = format_report(self.result([old, new], existing=1))
        self.assertIn("new", text)
        self.assertNotIn(": old", text)

    def test_test_failure_shows_expected_vs_actual_and_stays_short(self):
        f = fail(check="pytest", file="tests/test_calc.py", line=2, msg="assert 3 == 4", sev=TEST,
                 fn="test_add", expected="4", actual="3", snippet="assert add(1, 2) == 4")
        text = format_report(self.result([f]))
        self.assertIn("expected 4, got 3", text)
        self.assertLess(len(text.splitlines()), 30)

    def test_baseline_report_surfaces_tool_errors(self):
        err = fail(check="ruff", msg="ruff did not run properly", sev=CRASH, code=TOOL_ERROR)
        result = VerifyResult(
            failures=[err], baseline_created=True, existing=1, baseline_counts={"ruff": 1},
        )
        text = format_report(result)
        self.assertIn("baseline created: 1 existing issues (ruff 1)", text)
        self.assertIn("[crash] ruff did not run properly", text)

    def test_no_baseline_and_baseline_created_messages(self):
        self.assertIn("verifier init", format_report(VerifyResult(no_baseline=True)))
        text = format_report(VerifyResult(baseline_created=True, existing=2, baseline_counts={"ruff": 2}))
        self.assertIn("baseline created: 2 existing issues (ruff 2)", text)

    def test_output_is_ascii(self):
        f = fail(msg="x" * 400 + " → café", snippet="y" * 400 + " λ")
        format_report(self.result([f])).encode("ascii")  # must not raise


if __name__ == "__main__":
    unittest.main()
