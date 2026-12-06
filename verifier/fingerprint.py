"""Stable fingerprints for failures.

The fingerprint deliberately excludes line numbers: an unrelated edit above a
failure shifts its line, and that must not make it look new.
"""
from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path

_RULES = [
    (re.compile(r"0x[0-9a-fA-F]+"), "0x?"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?\b"), "<ts>"),
    (re.compile(r"/(?:tmp|var/folders)/[^\s'\"]*"), "<tmp>"),
    (re.compile(r"[A-Za-z]:\\[^\s'\"]*\\Temp\\[^\s'\"]*"), "<tmp>"),
    (re.compile(r"\bline \d+\b"), "line N"),
    (re.compile(r"\b\d+\.\d+s\b"), "<t>"),
    # Incidental measurements (asserted/computed values, line lengths,
    # argument positions) must not respawn a pre-existing failure as "new"
    # when an edit changes the numbers but not the problem.
    (re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?!\w)"), "N"),
]

_QUOTED = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")


def normalise_message(message: str) -> str:
    for pattern, replacement in _RULES:
        message = pattern.sub(replacement, message)
    return " ".join(message.split())


def fingerprint(check: str, file: str, message: str, function: str) -> str:
    msg = normalise_message(message)
    if check == "pytest" and msg.startswith("assert "):
        # Rewritten asserts embed the computed values: `assert 'bye' == 'hello'`.
        # The literals are incidental; the test/function identity is the problem.
        msg = _QUOTED.sub("'?'", msg)
    raw = "\x1f".join([check, file, msg, function])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------- enclosing function lookup

_SPAN_CACHE: dict[tuple[str, int], list[tuple[int, int, str]]] = {}


def _function_spans(path: Path) -> list[tuple[int, int, str]]:
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return []
    cached = _SPAN_CACHE.get(key)
    if cached is not None:
        return cached
    spans: list[tuple[int, int, str]] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError, OSError):
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                spans.append((node.lineno, node.end_lineno or node.lineno, node.name))
    if len(_SPAN_CACHE) > 512:
        _SPAN_CACHE.clear()
    _SPAN_CACHE[key] = spans
    return spans


def enclosing_function(root: Path, rel: str, line: int) -> str:
    """Name of the innermost function containing `line` ('' if none)."""
    if not rel or line <= 0:
        return ""
    best: tuple[int, str] | None = None
    for start, end, name in _function_spans(root / rel):
        if start <= line <= end and (best is None or start >= best[0]):
            best = (start, name)
    return best[1] if best else ""
