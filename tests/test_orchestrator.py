"""Tests for pixel.agents.orchestrator."""

from __future__ import annotations

import unittest

from google.adk.agents import LlmAgent

from pixel.agents import agent as agent_module
from pixel.agents.orchestrator import create_orchestrator
from pixel.config import AgentConfig, PixelConfig


class OrchestratorTests(unittest.TestCase):
    def test_creates_root_agent_from_default_config(self) -> None:
        orchestrator = create_orchestrator()
        self.assertIsInstance(orchestrator, LlmAgent)
        self.assertEqual(orchestrator.name, "root_agent")
        self.assertEqual(orchestrator.model, "gemini-3.1-flash-lite")
        self.assertEqual(orchestrator.tools, [])

    def test_creates_root_agent_from_custom_config(self) -> None:
        cfg = PixelConfig(agent=AgentConfig(name="orchestrator", model="gemini-2.5-flash"))
        orchestrator = create_orchestrator(config=cfg)
        self.assertEqual(orchestrator.name, "orchestrator")
        self.assertEqual(orchestrator.model, "gemini-2.5-flash")

    def test_accepts_tools_list(self) -> None:
        def ping() -> str:
            """Return pong."""
            return "pong"

        orchestrator = create_orchestrator(tools=[ping])
        self.assertEqual(len(orchestrator.tools), 1)

    def test_adk_entrypoint_exposes_root_agent(self) -> None:
        self.assertIsInstance(agent_module.root_agent, LlmAgent)
        self.assertEqual(agent_module.root_agent.name, "root_agent")


if __name__ == "__main__":
    unittest.main()
