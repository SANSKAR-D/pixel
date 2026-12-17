"""Typed configuration loader backed by Pydantic and YAML."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "default.yaml"


class AppConfig(BaseModel):
    name: str = "pixel"
    host: str = "127.0.0.1"


class AgentConfig(BaseModel):
    name: str = "root_agent"
    model: str = "gemini-3.1-flash-lite"


class TelemetryConfig(BaseModel):
    traces_dir: str = "traces"


class PathsConfig(BaseModel):
    allowed_roots: list[str] = Field(default_factory=lambda: ["."])
    skills_dirs: list[str] = Field(default_factory=lambda: ["skills"])


class VerificationConfig(BaseModel):
    test_command: str | None = None
    lint_command: str | None = None
    timeout_seconds: float = 60.0


class MemoryConfig(BaseModel):
    dir: str = "~/.pixel/memory"
    embedder: Literal["ollama", "local_hash"] = "ollama"
    embedding_model: str = "nomic-embed-text"
    ollama_url: str = "http://127.0.0.1:11434"


class McpServerConfig(BaseModel):
    transport: Literal["stdio", "sse", "streamable_http"]
    enabled: bool = True
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    timeout: float = 5.0
    tool_filter: list[str] | None = None


class PixelConfig(BaseModel):
    app: AppConfig = Field(default_factory=AppConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    verification: VerificationConfig = Field(default_factory=VerificationConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    mcp: dict[str, McpServerConfig] = Field(default_factory=dict)


def load_config(path: str | Path | None = None) -> PixelConfig:
    """Load and validate Pixel configuration from a YAML file."""
    target = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not target.is_file():
        raise FileNotFoundError(f"Config file not found: {target}")
    raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {target}, got {type(raw).__name__}")
    return PixelConfig.model_validate(raw)
