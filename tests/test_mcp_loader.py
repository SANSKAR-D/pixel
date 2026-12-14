"""Tests for pixel.mcp.loader."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from google.adk.tools.mcp_tool.mcp_session_manager import (
    SseConnectionParams,
    StdioConnectionParams,
    StreamableHTTPConnectionParams,
)
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

from pixel.config import McpServerConfig, PixelConfig, load_config
from pixel.mcp import build_mcp_toolset, expand_env_vars, load_mcp_toolset, load_mcp_toolsets


class McpLoaderTests(unittest.TestCase):
    def test_loads_default_tavily_server_and_expands_env(self) -> None:
        cfg = load_config()
        toolset = load_mcp_toolset("tavily", config=cfg)
        self.assertIsInstance(toolset, McpToolset)
        self.assertIsInstance(toolset._connection_params, StreamableHTTPConnectionParams)
        self.assertEqual(toolset._connection_params.url, "https://mcp.tavily.com/mcp/")

        with patch.dict(os.environ, {"TAVILY_API_KEY": "tvly-test-key"}, clear=False):
            headers = toolset._header_provider(None)
            self.assertEqual(headers, {"Authorization": "Bearer tvly-test-key"})

        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                toolset._header_provider(None)

    def test_builds_stdio_and_sse_toolsets(self) -> None:
        with patch.dict(os.environ, {"MY_TOKEN": "secret-123"}, clear=False):
            stdio = build_mcp_toolset(
                "local",
                McpServerConfig(
                    transport="stdio",
                    command="python",
                    args=["-m", "http.server"],
                    env={"TOKEN": "${MY_TOKEN}"},
                    tool_filter=["read_only"],
                ),
            )
            self.assertIsInstance(stdio._connection_params, StdioConnectionParams)
            self.assertEqual(stdio._connection_params.server_params.command, "python")
            self.assertEqual(stdio._connection_params.server_params.args, ["-m", "http.server"])
            self.assertEqual(stdio._connection_params.server_params.env, {"TOKEN": "secret-123"})
            self.assertEqual(stdio.tool_filter, ["read_only"])

        sse = build_mcp_toolset(
            "events",
            McpServerConfig(transport="sse", url="https://example.com/sse"),
        )
        self.assertIsInstance(sse._connection_params, SseConnectionParams)
        self.assertEqual(sse._connection_params.url, "https://example.com/sse")

    def test_skips_disabled_and_validates_missing_fields(self) -> None:
        cfg = PixelConfig(
            mcp={
                "enabled_srv": McpServerConfig(
                    transport="streamable_http", url="https://example.com/mcp"
                ),
                "disabled_srv": McpServerConfig(transport="stdio", command="echo", enabled=False),
            }
        )
        loaded = load_mcp_toolsets(config=cfg)
        self.assertEqual(list(loaded.keys()), ["enabled_srv"])

        with self.assertRaises(KeyError):
            load_mcp_toolset("unknown", config=cfg)

        with self.assertRaises(ValueError):
            load_mcp_toolset("disabled_srv", config=cfg)

        with self.assertRaises(ValueError):
            build_mcp_toolset("bad_stdio", McpServerConfig(transport="stdio"))

        with self.assertRaises(ValueError):
            build_mcp_toolset("bad_http", McpServerConfig(transport="streamable_http"))

        self.assertEqual(expand_env_vars("plain-text"), "plain-text")


if __name__ == "__main__":
    unittest.main()
