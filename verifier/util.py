"""Small helpers: paths, git, subprocesses, tool discovery."""
from __future__ import annotations

import importlib.util
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

TIMEOUT_RC = -999


def approx_tokens(text: str) -> int:
    """Very rough token estimate (about 4 characters per token)."""
    return math.ceil(len(text) / 4)


def rel_posix(root: Path, path: str | Path) -> str:
    """Return `path` relative to `root`, with forward slashes."""
    text = str(path)
    p = Path(text)
    if not p.is_absolute():
        return text.replace("\\", "/")
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return p.as_posix()


def read_line(root: Path, rel: str, line: int, limit: int = 100) -> str:
    """Return one stripped, truncated source line (empty string if unavailable)."""
    if not rel or line <= 0:
        return ""
    try:
        with open(root / rel, encoding="utf-8", errors="replace") as fh:
            for number, text in enumerate(fh, 1):
                if number == line:
                    text = text.strip()
                    return text if len(text) <= limit else text[: limit - 3] + "..."
    except OSError:
        pass
    return ""


def iter_py_files(root: Path, exclude: list[str]) -> list[str]:
    skip = set(exclude)
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip and not d.endswith(".egg-info")]
        for name in filenames:
            if name.endswith(".py"):
                found.append((Path(dirpath) / name).relative_to(root).as_posix())
    return sorted(found)


def is_test_file(rel: str) -> bool:
    name = Path(rel).name
    return name.startswith("test_") or name.endswith("_test.py")


# --------------------------------------------------------------------- git

def _git(root: Path, *args: str) -> list[str] | None:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=off", *args],
            cwd=root, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.splitlines() if proc.returncode == 0 else None


def changed_py_files(root: Path, exclude: list[str]) -> list[str] | None:
    """Python files changed vs HEAD (staged, unstaged, untracked).

    Returns None when `root` is not a git work tree, meaning "cannot tell".
    """
    if _git(root, "rev-parse", "--is-inside-work-tree") is None:
        return None
    names: set[str] = set()
    if _git(root, "rev-parse", "--verify", "HEAD") is not None:
        names.update(_git(root, "diff", "--name-only", "--relative", "HEAD") or [])
    else:  # repository without commits yet
        names.update(_git(root, "ls-files", "--cached") or [])
    names.update(_git(root, "ls-files", "--others", "--exclude-standard") or [])
    skip = set(exclude)
    result = []
    for name in sorted(names):
        if not name.endswith(".py") or skip.intersection(Path(name).parts):
            continue
        if (root / name).is_file():  # deleted files are not checked
            result.append(name)
    return result


# -------------------------------------------------------------- subprocess

def run_cmd(cmd: list[str], cwd: Path, timeout: int, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, env=env,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return TIMEOUT_RC, "", f"timed out after {timeout}s"
    except OSError as exc:
        return 127, "", f"could not start {cmd[0]}: {exc}"
    return proc.returncode, proc.stdout, proc.stderr


def venv_bin(root: Path) -> Path | None:
    sub = "Scripts" if os.name == "nt" else "bin"
    for name in (".venv", "venv"):
        candidate = root / name / sub
        if candidate.is_dir():
            return candidate
    return None


def venv_python(root: Path) -> Path | None:
    bindir = venv_bin(root)
    if bindir is None:
        return None
    for name in ("python.exe", "python"):
        if (bindir / name).is_file():
            return bindir / name
    return None


def tool_cmd(name: str, root: Path) -> list[str] | None:
    """Locate a tool: project venv first, then PATH, then `python -m name`."""
    bindir = venv_bin(root)
    if bindir is not None:
        for candidate in (f"{name}.exe", name):
            if (bindir / candidate).is_file():
                return [str(bindir / candidate)]
    exe = shutil.which(name)
    if exe:
        return [exe]
    if importlib.util.find_spec(name) is not None:
        return [sys.executable, "-m", name]
    return None
