"""MCP server tests: the plain tool functions, server construction, and a real
stdio client round-trip (skipped when the MCP SDK or ruff is unavailable)."""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from verifier.mcp_server import (
    accept_baseline,
    build_server,
    deep_check,
    show_baseline,
    verify_changes,
)

from .helpers import write  # noqa: F401  (importing helpers registers the fake checks)


class PlainFunctionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        write(self.root, "src/calc.py", "def add(a, b):\n    return a + b\n")
        write(self.root, "src/legacy.py", "x = 1  # BUG old\n")
        write(self.root, "pyproject.toml", '[tool.verifier]\nchecks = ["fake_lint", "fake_test"]\n')

    def test_tool_functions_end_to_end(self):
        text = accept_baseline(self.root)
        self.assertIn("baseline created: 1 existing issues (fake_lint 1)", text)
        self.assertEqual(show_baseline(self.root), "baseline: 1 issues (fake_lint 1)")

        write(self.root, "src/calc.py", "def add(a, b):\n    return a + b  # BUG new\n")
        text = verify_changes(self.root, files=["src/calc.py"])
        self.assertIn("FAIL: 1 new, 0 pre-existing, 0 fixed", text)
        self.assertIn("[lint] src/calc.py:2", text)

        text = deep_check(self.root)
        self.assertIn("FAIL: 1 new, 1 pre-existing, 0 fixed", text)

    def test_verify_and_deep_do_not_create_baseline(self):
        self.assertIn("no baseline", verify_changes(self.root, files=["src/calc.py"]))
        self.assertIn("accept_baseline", verify_changes(self.root, files=["src/calc.py"]))
        self.assertIn("no baseline", deep_check(self.root))
        self.assertFalse((self.root / ".verifier" / "baseline.json").exists())
        # accept_baseline is the explicit creation path.
        self.assertIn("baseline created", accept_baseline(self.root))
        self.assertTrue((self.root / ".verifier" / "baseline.json").is_file())

    def test_per_call_checks_and_max_failures_overrides(self):
        write(self.root, "pyproject.toml",
              '[tool.verifier]\nchecks = ["fake_lint", "fake_test"]\nfail_fast = false\n')
        accept_baseline(self.root)
        write(self.root, "src/calc.py", "def add(a, b):\n    return a + b  # BUG\n    # TESTFAIL\n")

        text = verify_changes(self.root, files=["src/calc.py"], checks="fake_lint, fake_test", max_failures=1)
        self.assertIn("[test]", text)  # severity order: test before lint
        self.assertIn("... plus 1 more new", text)

        text = verify_changes(self.root, files=["src/calc.py"], checks="fake_test")
        self.assertIn("[test] src/calc.py:3", text)
        self.assertNotIn("[lint]", text)

    def test_corrupt_baseline_is_an_error_string_not_an_exception(self):
        write(self.root, ".verifier/baseline.json", "{not json")
        for fn in (show_baseline, accept_baseline, deep_check):
            self.assertTrue(fn(self.root).startswith("error:"), fn.__name__)
        self.assertTrue(verify_changes(self.root, files=["src/calc.py"]).startswith("error:"))


class BuildServerTests(unittest.TestCase):
    def test_server_registers_four_tools(self):
        try:
            server = build_server(Path("."))
        except SystemExit:
            self.skipTest("MCP SDK not installed")
        list_tools = getattr(server, "list_tools", None)
        if list_tools is None:
            self.skipTest("this SDK version exposes no in-process list_tools")
        result = list_tools()
        if inspect.isawaitable(result):
            result = asyncio.run(result)
        self.assertEqual(
            {t.name for t in result},
            {"verify_changes", "show_baseline", "accept_baseline", "deep_check"},
        )


def _ruff_available() -> bool:
    here = Path(sys.executable).parent
    return bool(
        shutil.which("ruff")
        or importlib.util.find_spec("ruff") is not None
        or (here / "ruff.exe").is_file()
        or (here / "ruff").is_file()
    )


@unittest.skipUnless(_ruff_available(), "ruff not available for the stdio client test")
class StdioClientTests(unittest.TestCase):
    def test_real_client_round_trip(self):
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
        except ImportError:
            self.skipTest("MCP client SDK not installed")

        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, "src/calc.py", "def add(a, b):\n    return a + b\n")
            write(root, "src/legacy.py", "import os\n\nx = 1\n")
            write(root, "pyproject.toml", '[tool.verifier]\nchecks = ["ruff"]\n')

            env = dict(os.environ)
            env["VERIFIER_ROOT"] = str(root)
            env["PYTHONPATH"] = str(repo_root) + os.pathsep + env.get("PYTHONPATH", "")
            env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "verifier.mcp_server"],
                env=env,
                cwd=str(root),
            )

            async def run():
                async with stdio_client(params) as (read, write_):
                    async with ClientSession(read, write_) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        names = {t.name for t in tools.tools}
                        assert names == {"verify_changes", "show_baseline", "accept_baseline", "deep_check"}, names

                        def text_of(res):
                            return res.content[0].text if res.content else ""

                        out = {}
                        out["verify_no_baseline"] = text_of(
                            await session.call_tool("verify_changes", {"files": ["src/calc.py"]})
                        )
                        out["accept"] = text_of(await session.call_tool("accept_baseline", {}))
                        out["show"] = text_of(await session.call_tool("show_baseline", {}))
                        write(root, "src/calc.py", "import json\n\ndef add(a, b):\n    return a + b\n")
                        out["verify"] = text_of(await session.call_tool("verify_changes", {"files": ["src/calc.py"]}))
                        return out

            out = asyncio.run(run())
            self.assertIn("no baseline", out["verify_no_baseline"])
            self.assertIn("accept_baseline", out["verify_no_baseline"])
            self.assertIn("baseline created: 1 existing issues (ruff 1)", out["accept"])
            self.assertEqual(out["show"], "baseline: 1 issues (ruff 1)")
            self.assertIn("FAIL:", out["verify"])  # the new unused import
            self.assertIn("src/calc.py", out["verify"])


if __name__ == "__main__":
    unittest.main()
