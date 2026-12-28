"""Tests for pixel.agents.research."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from google.adk.agents import LlmAgent
from google.adk.tools import FunctionTool
from google.adk.tools.agent_tool import AgentTool
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

from pixel.agents import agent as agent_module
from pixel.agents.research import (
    _make_browser_cap_callback,
    _trim_browser_tool_output,
    create_research_agent,
    create_research_tool,
    web_search,
)
from pixel.config import AgentConfig, McpServerConfig, PixelConfig, load_config


class ResearchAgentTests(unittest.TestCase):
    def test_creates_research_agent_with_direct_web_search(self) -> None:
        cfg = PixelConfig(agent=AgentConfig(model="gemini-2.5-flash"))
        research = create_research_agent(config=cfg)
        self.assertIsInstance(research, LlmAgent)
        self.assertEqual(research.name, "research_agent")
        self.assertEqual(research.model, "gemini-2.5-flash")
        self.assertEqual(len(research.tools), 1)
        self.assertIsInstance(research.tools[0], FunctionTool)
        self.assertEqual(research.tools[0].func, web_search)

    def test_wraps_research_agent_as_agent_tool(self) -> None:
        tool = create_research_tool()
        self.assertIsInstance(tool, AgentTool)
        self.assertEqual(tool.name, "research_agent")
        self.assertIsInstance(tool.agent, LlmAgent)

    def test_root_agent_includes_research_tool(self) -> None:
        tool_names = [t.name for t in agent_module.root_agent.tools]
        self.assertIn("research_agent", tool_names)

    def test_adk_agent_loader_with_src_pixel_on_sys_path(self) -> None:
        src_pixel = str(Path(__file__).resolve().parents[1] / "src" / "pixel")
        code = (
            f"import sys; sys.path.insert(0, {src_pixel!r}); "
            "from google.adk.cli.utils.agent_loader import AgentLoader; "
            "a = AgentLoader('src/pixel').load_agent('agents'); "
            "assert a.name == 'root_agent'"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_attaches_playwright_mcp_and_enforces_call_cap(self) -> None:
        cfg = load_config()
        research = create_research_agent(config=cfg)
        self.assertEqual(len(research.tools), 2)
        self.assertIsInstance(research.tools[1], McpToolset)

        cb = _make_browser_cap_callback(2)
        ctx = SimpleNamespace(invocation_id="inv-1", state={})
        nav_tool = SimpleNamespace(name="browser_navigate")
        search_tool = SimpleNamespace(name="web_search")

        self.assertIsNone(asyncio.run(cb(search_tool, {}, ctx)))
        self.assertIsNone(asyncio.run(cb(nav_tool, {}, ctx)))
        self.assertIsNone(asyncio.run(cb(nav_tool, {}, ctx)))
        blocked = asyncio.run(cb(nav_tool, {}, ctx))
        self.assertIsNotNone(blocked)
        self.assertEqual(blocked["blocked_by"], "call_cap")

    def test_t2_approval_gates_interactive_browser_actions(self) -> None:
        cfg = load_config()
        cb = _make_browser_cap_callback(
            12,
            approval_handler=lambda name, _args: name != "browser_click",
            config=cfg,
        )
        ctx = SimpleNamespace(invocation_id="inv-2", state={}, agent_name="research_agent")
        self.assertIsNone(asyncio.run(cb(SimpleNamespace(name="browser_navigate"), {}, ctx)))
        denied = asyncio.run(cb(SimpleNamespace(name="browser_click"), {"ref": "e1"}, ctx))
        self.assertIsNotNone(denied)
        self.assertEqual(denied["tier"], "T2")

    def test_trims_oversized_browser_tool_output(self) -> None:
        huge = "x" * 20_000
        res = _trim_browser_tool_output(
            SimpleNamespace(name="browser_snapshot"),
            {},
            SimpleNamespace(),
            {"content": [{"type": "text", "text": huge}]},
        )
        self.assertIsNotNone(res)
        self.assertLess(len(res["content"][0]["text"]), 16_100)
        self.assertIn("[truncated", res["content"][0]["text"])

    def test_playwright_toolset_close_is_noop_across_turns(self) -> None:
        cfg = load_config()
        research = create_research_agent(config=cfg)
        pw_toolset = research.tools[1]
        self.assertIsNone(asyncio.run(pw_toolset.close()))

    def test_skips_playwright_when_disabled(self) -> None:
        cfg = PixelConfig(
            mcp={"playwright": McpServerConfig(transport="stdio", command="npx", enabled=False)}
        )
        research = create_research_agent(config=cfg)
        self.assertEqual(len(research.tools), 1)


if __name__ == "__main__":
    unittest.main()
