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


class VoiceConfig(BaseModel):
    sample_rate: int = 16_000
    channels: int = 1
    frame_ms: int = 32
    input_device: int | str | None = None
    output_device: int | str | None = None
    vad_threshold: float = 0.5
    min_speech_ms: int = 150
    silence_ms: int = 600
    max_utterance_ms: int = 30_000
    wakeword_model: str = "models/wakeword/Pixel.onnx"
    wakeword_threshold: float = 0.15
    wakeword_cooldown_ms: int = 1500
    stt_model: str = "small"
    stt_device: str = "cuda"
    stt_compute_type: str = "int8"
    tts_mode: Literal["brief", "full", "mute"] = "brief"
    anc_enabled: bool = True
    anc_backend: Literal["spectral", "rnnoise", "none"] = "spectral"
    aec_enabled: bool = True
    aec_taps: int = 128
    aec_mu: float = 0.5
    speaker_embedding_path: str = "~/.pixel/speaker/owner.npy"
    speaker_model_path: str | None = None
    speaker_verify_threshold: float = 0.65
    barge_in_enabled: bool = True
    barge_in_min_speech_ms: int = 150
    hangover_ms: int = 1200
    stop_keywords: list[str] = Field(default_factory=lambda: ["done"])
    gemini_live_enabled: bool = False
    gemini_live_model: str = "gemini-2.5-flash-native-audio-preview-12-2025"


RiskTier = Literal["T0", "T1", "T2"]

DEFAULT_TOOL_TIERS: dict[str, RiskTier] = {
    "code_task_status": "T0",
    "code_task_diff": "T0",
    "fs_read": "T0",
    "fs_search": "T0",
    "mem_search": "T0",
    "skill_list": "T0",
    "skill_load": "T0",
    "code_task_start": "T1",
    "code_task_send": "T1",
    "code_task_revert": "T1",
    "code_task_cancel": "T1",
    "fs_patch": "T1",
    "mem_add": "T1",
    "mem_edit": "T1",
    "mem_delete": "T1",
    "research_agent": "T0",
    "device_agent": "T0",
    "inbox_list": "T0",
    "inbox_describe": "T0",
    "memory_agent": "T1",
    "coder_agent": "T1",
    "code_task_apply": "T2",
    "shell_exec": "T2",
    "fs_delete": "T2",
    "git_push": "T2",
}

DEFAULT_AGENT_ALLOWLISTS: dict[str, list[str]] = {
    "root_agent": [
        "research_agent",
        "coder_agent",
        "memory_agent",
        "device_agent",
        "skill_list",
        "skill_load",
        "shell_exec",
        "fs_delete",
        "git_push",
    ],
    "coder_agent": [
        "code_task_start",
        "code_task_status",
        "code_task_send",
        "code_task_diff",
        "code_task_apply",
        "code_task_revert",
        "code_task_cancel",
        "fs_read",
        "fs_search",
        "fs_patch",
    ],
    "memory_agent": ["mem_add", "mem_edit", "mem_delete", "mem_search"],
    "device_agent": ["inbox_list", "inbox_describe"],
}


class PolicyConfig(BaseModel):
    tiers: dict[str, RiskTier] = Field(default_factory=lambda: dict(DEFAULT_TOOL_TIERS))
    agent_allowlists: dict[str, list[str]] = Field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_AGENT_ALLOWLISTS.items()}
    )


class RelayClientConfig(BaseModel):
    enabled: bool = False
    url: str = ""
    device_id: str = ""
    device_key: str = ""
    heartbeat_interval_seconds: float = 5.0
    reconnect_base_seconds: float = 1.0
    reconnect_max_seconds: float = 30.0
    state_db_path: str = "~/.pixel/relay_state.db"
    e2e_key: str = ""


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
    max_calls_per_turn: int | None = None
    max_cost_usd: float | None = None


class PixelConfig(BaseModel):
    app: AppConfig = Field(default_factory=AppConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    verification: VerificationConfig = Field(default_factory=VerificationConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    policy: PolicyConfig = Field(default_factory=PolicyConfig)
    relay: RelayClientConfig = Field(default_factory=RelayClientConfig)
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
