"""Configuration, read from [tool.verifier] in pyproject.toml."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

DEFAULT_CHECKS = ["ruff", "mypy", "pytest"]
DEFAULT_EXCLUDES = [
    ".git", ".venv", "venv", "env", "node_modules", ".verifier", "build", "dist",
    "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache", ".tox", "site-packages",
]


@dataclass
class Config:
    checks: list[str] = field(default_factory=lambda: list(DEFAULT_CHECKS))
    max_failures: int = 10
    fail_fast: bool = True          # skip tests while new lint/type errors exist
    timeout: int = 120              # seconds per tool run
    unmapped_tests: str = "all"     # "all" = run full suite if no tests map to a change, "none" = run nothing
    mypy_daemon: bool = False       # use dmypy for a warm cache (needs mypy importable)
    exclude_dirs: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDES))

    @classmethod
    def load(cls, root: Path) -> "Config":
        cfg = cls()
        pyproject = root / "pyproject.toml"
        if pyproject.is_file():
            try:
                data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError):
                return cfg
            known = {f.name for f in fields(cls)}
            for key, value in data.get("tool", {}).get("verifier", {}).items():
                if key in known:
                    setattr(cfg, key, value)
        if cfg.unmapped_tests not in ("all", "none"):
            cfg.unmapped_tests = "all"
        return cfg
