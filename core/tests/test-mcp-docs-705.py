#!/usr/bin/env python3
"""Keep the MCP tool lists in the agent documentation in sync with the server (#705)."""
import ast
import asyncio
import importlib.util
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "core/desktops/shared/hypr/settings-mcp.py"
DOCS = ("AGENTS.md", "llms.txt", "docs/AGENTS.md")


def declared_tools():
    """Read tool registrations without requiring the optional python-mcp package."""
    tree = ast.parse(SERVER.read_text(encoding="utf-8"), filename=str(SERVER))
    build = next(node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name == "build_server")
    gates = [node.lineno for node in build.body
             if isinstance(node, ast.If)
             and ast.unparse(node.test) == "allow_writes is not True"
             and any(isinstance(item, ast.Return) for item in node.body)]
    if len(gates) != 1:
        raise AssertionError("Could not find the read-only gate in build_server")
    default, writes = [], []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                call = dec if isinstance(dec, ast.Call) else None
                target = call.func if call else dec
                if isinstance(target, ast.Attribute) and target.attr == "tool":
                    names = [kw.value for kw in call.keywords if kw.arg == "name"] if call else []
                    name = ast.literal_eval(names[0]) if names else node.name
                    if node not in build.body:
                        raise AssertionError(f"Tool {name} is registered outside build_server")
                    (default if node.lineno < gates[0] else writes).append(name)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "add_tool":
            raise AssertionError("Server uses add_tool; update this test to read those tools")
    return {"default": default, "writes": writes}


def documented_tools(text):
    result = {}
    for kind in ("default", "writes"):
        pattern = (rf"<!-- mcp-tools-{kind}:start -->(.*?)"
                   rf"<!-- mcp-tools-{kind}:end -->")
        found = re.findall(pattern, text, flags=re.DOTALL)
        if len(found) != 1:
            raise AssertionError(f"Expected one mcp-tools-{kind} block, found {len(found)}")
        result[kind] = [name for name in re.findall(r"`([^`]+)`", found[0])
                        if name != "--allow-writes"]
    return result


class McpDocumentationTests(unittest.TestCase):
    def test_documented_tools_match_server(self):
        actual = declared_tools()
        self.assertTrue(actual["default"])
        self.assertTrue(actual["writes"])
        for doc in DOCS:
            text = (ROOT / doc).read_text(encoding="utf-8")
            documented = documented_tools(text)
            for kind in ("default", "writes"):
                with self.subTest(doc=doc, tools=kind):
                    self.assertCountEqual(documented[kind], actual[kind])

    def test_declared_tools_match_running_server(self):
        if importlib.util.find_spec("mcp") is None:
            self.skipTest("python-mcp not found")
        spec = importlib.util.spec_from_file_location("mcp_docs_server", SERVER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        declared = declared_tools()
        for writes in (False, True):
            with self.subTest(allow_writes=writes):
                server = module.build_server(allow_writes=writes)
                live = [tool.name for tool in asyncio.run(server.list_tools())]
                expected = declared["default"] + (declared["writes"] if writes else [])
                self.assertCountEqual(live, expected)


if __name__ == "__main__":
    unittest.main()
