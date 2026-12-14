"""Tests for pixel.agents.research."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

from pixel.agents import agent as agent_module
from pixel.agents.research import create_research_agent, create_research_tool
from pixel.config import AgentConfig, PixelConfig


class ResearchAgentTests(unittest.TestCase):
    def test_creates_research_agent_with_tavily_mcp(self) -> None:
        cfg = PixelConfig(agent=AgentConfig(model="gemini-2.5-flash"))
        research = create_research_agent(config=cfg)
        self.assertIsInstance(research, LlmAgent)
        self.assertEqual(research.name, "research_agent")
        self.assertEqual(research.model, "gemini-2.5-flash")
        self.assertEqual(len(research.tools), 1)
        self.assertIsInstance(research.tools[0], McpToolset)
        self.assertEqual(research.tools[0]._connection_params.url, "https://mcp.tavily.com/mcp/")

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


if __name__ == "__main__":
    unittest.main()
