"""The checks themselves. Each wraps one tool and returns a CheckResult."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import sys
import tempfile
from pathlib import Path

from .config import Config
from .models import CRASH, TOOL_ERROR, CheckResult, Failure
from .parsers import parse_junit, parse_mypy, parse_ruff
from .util import (
    TIMEOUT_RC, is_test_file, iter_py_files, run_cmd, tool_cmd, venv_python,
)


def tool_error(check: str, message: str) -> Failure:
    return Failure(check=check, file="", line=0, message=message, severity=CRASH, code=TOOL_ERROR)


def _first_line(*texts: str) -> str:
    for text in texts:
        for line in text.splitlines():
            if line.strip():
                return line.strip()[:160]
    return ""


def _crashed(check: str, rc: int, out: str, err: str, what: str = "") -> CheckResult:
    """A tool failed to run properly. Covers nothing, and is never baselined."""
    reason = "timed out" if rc == TIMEOUT_RC else f"exited {rc}: {_first_line(err, out)}"
    message = f"{check} {what or 'did not run properly'} ({reason})"
    return CheckResult(check, [tool_error(check, message)], scope=set())


class Check:
    name = ""
    stage = 1  # 1 = fast (lint, types), 2 = tests

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def available(self, root: Path) -> bool:
        return tool_cmd(self.name, root) is not None

    def run(self, root: Path, files: list[str] | None) -> CheckResult:
        raise NotImplementedError


class RuffCheck(Check):
    name = "ruff"
    stage = 1

    def run(self, root: Path, files: list[str] | None) -> CheckResult:
        if files is not None and not files:
            return CheckResult(self.name, scope=set())
        cmd = tool_cmd("ruff", root)
        if cmd is None:
            return CheckResult(self.name, [tool_error(self.name, "ruff not installed")], scope=set())
        targets = files if files is not None else ["."]
        args = ["check", "--output-format", "json", "--no-fix", "--force-exclude", *targets]
        rc, out, err = run_cmd(cmd + args, root, self.cfg.timeout)
        if rc not in (0, 1):
            return _crashed(self.name, rc, out, err)
        try:
            failures = parse_ruff(out, root)
        except ValueError as exc:
            return CheckResult(self.name, [tool_error(self.name, str(exc))], scope=set())
        return CheckResult(self.name, failures, scope=set(files) if files is not None else None)


class MypyCheck(Check):
    name = "mypy"
    stage = 1

    def run(self, root: Path, files: list[str] | None) -> CheckResult:
        if files is not None and not files:
            return CheckResult(self.name, scope=set())
        cmd = tool_cmd("mypy", root)
        if cmd is None:
            return CheckResult(self.name, [tool_error(self.name, "mypy not installed")], scope=set())
        args = ["--show-error-codes", "--no-error-summary", "--no-color-output"]
        python = venv_python(root)
        if python is not None:
            args += ["--python-executable", str(python)]
        if files is None:
            dirs = "|".join(re.escape(d) for d in self.cfg.exclude_dirs)
            args += ["--exclude", rf"(^|[/\\])({dirs})([/\\]|$)", "."]
        else:
            args += files
        if self.cfg.mypy_daemon and importlib.util.find_spec("mypy") is not None:
            cmd = [sys.executable, "-m", "mypy.dmypy", "run", "--"]
        rc, out, err = run_cmd(cmd + args, root, self.cfg.timeout)
        failures = parse_mypy(out, root)
        if rc not in (0, 1) and not failures:
            return _crashed(self.name, rc, out, err)
        return CheckResult(self.name, failures, scope=set(files) if files is not None else None)


class PytestCheck(Check):
    name = "pytest"
    stage = 2

    def run(self, root: Path, files: list[str] | None) -> CheckResult:
        targets = None if files is None else select_tests(root, files, self.cfg)
        if targets is not None and not targets:
            return CheckResult(self.name, scope=set())
        cmd = tool_cmd("pytest", root)
        if cmd is None:
            return CheckResult(self.name, [tool_error(self.name, "pytest not installed")], scope=set())
        with tempfile.TemporaryDirectory() as tmp:
            junit = Path(tmp) / "junit.xml"
            args = ["-q", "--tb=short", "--no-header", "-p", "no:cacheprovider", f"--junitxml={junit}"]
            if targets:
                args += targets
            # Fresh bytecode cache per run: a .pyc stores source mtime to 1s
            # granularity, so a rapid same-size edit could otherwise reuse
            # stale bytecode and mask the very change being verified.
            env = {**os.environ, "PYTHONPYCACHEPREFIX": str(Path(tmp) / "pycache")}
            rc, out, err = run_cmd(cmd + args, root, self.cfg.timeout, env=env)
            xml = junit.read_text(encoding="utf-8", errors="replace") if junit.is_file() else ""
        failures = parse_junit(xml, root) if xml else []
        scope = set(targets) if targets else None
        if rc == 5:  # no tests collected: nothing failed
            return CheckResult(self.name, scope=scope)
        if rc not in (0, 1) and not failures:
            return _crashed(self.name, rc, out, err)
        if rc == 1 and not failures:
            return _crashed(self.name, rc, out, err, "reported failures but no report was readable")
        return CheckResult(self.name, failures, scope=scope)


REGISTRY: dict[str, type[Check]] = {
    "ruff": RuffCheck,
    "mypy": MypyCheck,
    "pytest": PytestCheck,
}


# ------------------------------------------------------ affected test lookup

def _imported_names(path: Path) -> set[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError, OSError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.update(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.update(node.module.split("."))
            for alias in node.names:
                names.add(alias.name)
    return names


def _stem(rel: str) -> str:
    p = Path(rel)
    return p.parent.name if p.stem == "__init__" else p.stem


def tests_reaching(root: Path, all_py: list[str], changed: list[str], depth: int = 3) -> set[str]:
    """Test files that import (directly or through up to `depth` hops) a changed module.

    Matching is by module name, so it errs towards running too many tests.
    """
    importers: dict[str, set[str]] = {}
    for rel in all_py:
        for name in _imported_names(root / rel):
            importers.setdefault(name, set()).add(rel)
    frontier = {_stem(f) for f in changed}
    seen = set(frontier)
    found: set[str] = set()
    for _ in range(depth):
        nxt: set[str] = set()
        for name in frontier:
            for importer in importers.get(name, ()):
                if is_test_file(importer):
                    found.add(importer)
                else:
                    stem = _stem(importer)
                    if stem not in seen:
                        seen.add(stem)
                        nxt.add(stem)
        frontier = nxt
        if not frontier:
            break
    return found


def select_tests(root: Path, files: list[str], cfg: Config) -> list[str] | None:
    """Pick test files for a change. None means "run the whole suite"."""
    if any(Path(f).name == "conftest.py" for f in files):
        return None
    changed_tests = [f for f in files if is_test_file(f)]
    changed_src = [f for f in files if not is_test_file(f)]
    selected = set(changed_tests)
    if changed_src:
        reached = tests_reaching(root, iter_py_files(root, cfg.exclude_dirs), changed_src)
        if not reached and cfg.unmapped_tests == "all":
            return None
        selected |= reached
    return sorted(selected)
