"""Test helpers: fake checks (no external tools needed) and a temp project builder."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from verifier.checks import REGISTRY, Check, tool_error
from verifier.config import Config
from verifier.models import LINT, TEST, CheckResult, Failure
from verifier.util import iter_py_files

HAVE_GIT = shutil.which("git") is not None


class _MarkerCheck(Check):
    marker = ""
    severity = LINT

    def available(self, root: Path) -> bool:
        return True

    def run(self, root: Path, files: list[str] | None) -> CheckResult:
        targets = files if files is not None else iter_py_files(root, self.cfg.exclude_dirs)
        failures = []
        for rel in targets:
            path = root / rel
            if not path.is_file():
                continue
            for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if self.marker in text:
                    failures.append(Failure(
                        check=self.name, file=rel, line=number,
                        message=f"{self.marker} marker found", severity=self.severity,
                    ))
        return CheckResult(self.name, failures, scope=set(files) if files is not None else None)


class FakeLint(_MarkerCheck):
    name = "fake_lint"
    stage = 1
    marker = "BUG"
    severity = LINT


class FakeTest(_MarkerCheck):
    name = "fake_test"
    stage = 2
    marker = "TESTFAIL"
    severity = TEST


class FakeBroken(Check):
    name = "fake_broken"
    stage = 1

    def available(self, root: Path) -> bool:
        return True

    def run(self, root: Path, files: list[str] | None) -> CheckResult:
        return CheckResult(self.name, [tool_error(self.name, "fake_broken did not run properly")], scope=set())


REGISTRY.update({"fake_lint": FakeLint, "fake_test": FakeTest, "fake_broken": FakeBroken})


def cfg(*checks: str, **kw) -> Config:
    c = Config(checks=list(checks) or ["fake_lint", "fake_test"])
    for key, value in kw.items():
        setattr(c, key, value)
    return c


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git_init(root: Path) -> None:
    def run(*args: str) -> None:
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    run("init", "-q")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    run("add", "-A")
    run("commit", "-q", "-m", "init")
