"""Config-driven MCP toolset loader."""

from __future__ import annotations

import importlib
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any


def ensure_pypi_mcp() -> None:
    """Prevent src/pixel/mcp from shadowing PyPI `mcp` when ADK puts src/pixel on sys.path."""
    pkg_dir = Path(__file__).resolve().parents[1]
    existing = sys.modules.get("mcp")
    if existing is not None and getattr(existing, "__file__", None):
        if Path(existing.__file__).resolve().is_relative_to(pkg_dir):
            sys.modules.pop("mcp", None)
        else:
            return
    saved_path = sys.path[:]
    try:
        sys.path = [p for p in sys.path if Path(p or ".").resolve() != pkg_dir]
        importlib.import_module("mcp")
    finally:
        sys.path = saved_path


ensure_pypi_mcp()

from google.adk.tools.mcp_tool.mcp_session_manager import (  # noqa: E402
    SseConnectionParams,
    StdioConnectionParams,
    StreamableHTTPConnectionParams,
)
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset  # noqa: E402
from mcp import StdioServerParameters  # noqa: E402

from pixel.config import McpServerConfig, PixelConfig, load_config  # noqa: E402

_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def expand_env_vars(value: str) -> str:
    """Expand `${VAR}` placeholders from `os.environ`, failing if any is unset."""

    def _replace(match: re.Match[str]) -> str:
        var = match.group(1)
        resolved = os.environ.get(var, "").strip()
        if not resolved:
            raise RuntimeError(f"Environment variable {var} is not set")
        return resolved

    return _ENV_VAR_RE.sub(_replace, value)


def _make_header_provider(headers: dict[str, str]) -> Any:
    def _provider(_context: Any) -> dict[str, str]:
        return {k: expand_env_vars(v) for k, v in headers.items()}

    return _provider


def _expand_arg(arg: str) -> str:
    if arg.startswith("--user-data-dir=~"):
        return "--user-data-dir=" + str(Path(arg.split("=", 1)[1]).expanduser())
    return arg


def build_mcp_toolset(name: str, server: McpServerConfig) -> McpToolset:
    """Build an ADK `McpToolset` from a validated `McpServerConfig`."""
    if server.transport == "stdio":
        if not server.command:
            raise ValueError(f"MCP server '{name}' with stdio transport requires 'command'")
        env = {k: expand_env_vars(v) for k, v in server.env.items()} if server.env else None
        params = StdioConnectionParams(
            server_params=StdioServerParameters(
                command=shutil.which(server.command) or server.command,
                args=[_expand_arg(a) for a in server.args],
                env=env,
            ),
            timeout=server.timeout,
        )
        return McpToolset(connection_params=params, tool_filter=server.tool_filter)

    if not server.url:
        raise ValueError(f"MCP server '{name}' with {server.transport} transport requires 'url'")

    url = expand_env_vars(server.url)
    conn_cls = SseConnectionParams if server.transport == "sse" else StreamableHTTPConnectionParams
    connection_params = conn_cls(url=url, timeout=server.timeout)
    header_provider = _make_header_provider(server.headers) if server.headers else None
    return McpToolset(
        connection_params=connection_params,
        header_provider=header_provider,
        tool_filter=server.tool_filter,
    )


def load_mcp_toolset(name: str, config: PixelConfig | None = None) -> McpToolset:
    """Load a single named MCP server from config."""
    cfg = config if config is not None else load_config()
    if name not in cfg.mcp:
        raise KeyError(f"MCP server '{name}' not found in config")
    server = cfg.mcp[name]
    if not server.enabled:
        raise ValueError(f"MCP server '{name}' is disabled in config")
    return build_mcp_toolset(name, server)


def load_mcp_toolsets(config: PixelConfig | None = None) -> dict[str, McpToolset]:
    """Load all enabled MCP servers from config keyed by server name."""
    cfg = config if config is not None else load_config()
    return {
        name: build_mcp_toolset(name, server) for name, server in cfg.mcp.items() if server.enabled
    }
