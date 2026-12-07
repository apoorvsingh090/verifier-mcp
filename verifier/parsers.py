"""Parsers: raw tool output -> Failure records."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .models import CRASH, LINT, STYLE, TEST, TYPE, Failure
from .util import rel_posix

# ------------------------------------------------------------------- ruff

_RUFF_STYLE = re.compile(r"^(W\d|D\d|Q\d|COM\d|E501|E[123]\d\d|I00\d)")


def parse_ruff(stdout: str, root: Path) -> list[Failure]:
    """Parse `ruff check --output-format json`. Raises ValueError on bad JSON."""
    text = stdout.strip()
    if not text:
        return []
    try:
        items = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"unparseable ruff output: {exc}") from exc
    failures: list[Failure] = []
    for item in items:
        code = item.get("code") or ""
        if not code or code in {"E999", "invalid-syntax"}:  # syntax errors (code varies by ruff version)
            severity = CRASH
        elif _RUFF_STYLE.match(code):
            severity = STYLE
        else:
            severity = LINT
        message = item.get("message", "")
        failures.append(Failure(
            check="ruff",
            file=rel_posix(root, item.get("filename", "")),
            line=int((item.get("location") or {}).get("row") or 0),
            message=f"{code} {message}".strip(),
            severity=severity,
            code=code,
        ))
    return failures


# ------------------------------------------------------------------- mypy

_MYPY_LINE = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+)(?::\d+)?: (?P<level>error|warning): (?P<msg>.*)$"
)
_MYPY_CODE = re.compile(r"\s+\[([\w-]+)\]$")


def parse_mypy(stdout: str, root: Path) -> list[Failure]:
    failures: list[Failure] = []
    for raw in stdout.splitlines():
        match = _MYPY_LINE.match(raw.strip())
        if not match or match["level"] != "error":
            continue
        message = match["msg"]
        code = ""
        code_match = _MYPY_CODE.search(message)
        if code_match:
            code = code_match.group(1)
            message = message[: code_match.start()]
        failures.append(Failure(
            check="mypy",
            file=rel_posix(root, match["path"]),
            line=int(match["line"]),
            message=message.strip() + (f" [{code}]" if code else ""),
            severity=CRASH if code == "syntax" else TYPE,
            code=code,
        ))
    return failures


# ----------------------------------------------------------------- pytest

_FRAME = re.compile(r"^(?P<path>(?:[A-Za-z]:)?[^\s:]+\.py):(?P<line>\d+): in (?P<func>\S+)", re.M)
_E_LINE = re.compile(r"^E\s+(.*)$", re.M)
_ASSERT_EQ = re.compile(r"^assert (.+?) == (.+)$")
_EXCEPTION_LINE = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception|Warning|Failure|Interrupt)\b")


def _exception_line(text: str) -> str:
    """The final E-line of a traceback: the exception, not `File "...", line N`."""
    lines = []
    for m in _E_LINE.finditer(text):
        line = m.group(1).strip()
        if line and not line.startswith('File "') and set(line.strip("^ ")) != {"^"} and line.strip("^ "):
            lines.append(line)
    if not lines:
        return ""
    for line in reversed(lines):
        if _EXCEPTION_LINE.match(line):
            return line
    return lines[-1]


def _relativise(message: str, root: Path) -> str:
    """Strip the absolute project root from a message (stable fingerprints)."""
    if not root.is_absolute():
        return message
    for variant in {str(root), root.as_posix()}:
        message = message.replace(variant + "\\", "").replace(variant + "/", "")
        message = message.replace(variant, ".")
    return message


def _locate_test_file(root: Path, classname: str, name: str, text: str) -> str:
    parts = [p for p in classname.split(".") if p]
    while parts:
        candidate = "/".join(parts) + ".py"
        if (root / candidate).is_file():
            return candidate
        parts.pop()
    for candidate in (name, name.replace(".", "/") + ".py"):
        if candidate.endswith(".py") and (root / candidate).is_file():
            return candidate
    for frame in _FRAME.finditer(text):
        rel = rel_posix(root, frame["path"])
        if (root / rel).is_file():
            return rel
    return ""


def parse_junit(xml_text: str, root: Path) -> list[Failure]:
    try:
        tree = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    failures: list[Failure] = []
    for case in tree.iter("testcase"):
        for kind in ("failure", "error"):
            node = case.find(kind)
            if node is not None:
                failures.append(_junit_failure(case, node, kind, root))
                break
    return failures


def _junit_failure(case: ET.Element, node: ET.Element, kind: str, root: Path) -> Failure:
    classname = case.get("classname", "")
    name = case.get("name", "")
    text = node.text or ""
    attr = (node.get("message") or "").strip()

    file = _locate_test_file(root, classname, name, text)
    frames = [(rel_posix(root, m["path"]), int(m["line"])) for m in _FRAME.finditer(text)]
    test_line = next((ln for path, ln in reversed(frames) if path == file), 0)

    message = attr.splitlines()[0] if attr else ""
    if not message or message == "collection failure":
        message = _exception_line(text) or "test collection failed"
    message = _relativise(message, root)

    crash = kind == "error" and (
        not classname or "collection failure" in attr
        or any(t in message for t in ("ImportError", "ModuleNotFoundError", "SyntaxError"))
    )
    if frames and frames[-1][0] != file and not crash:
        message += f" (at {frames[-1][0]}:{frames[-1][1]})"

    expected = actual = ""
    eq = _ASSERT_EQ.match(message)
    if eq and len(eq[1]) <= 60 and len(eq[2]) <= 60 and " == " not in eq[1]:
        actual, expected = eq[1], eq[2]

    return Failure(
        check="pytest",
        file=file,
        line=test_line,
        message=message,
        severity=CRASH if crash else TEST,
        function="" if crash else name,
        expected=expected,
        actual=actual,
    )
