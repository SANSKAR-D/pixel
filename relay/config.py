"""Configuration for the Pixel Relay Server (P6-01)."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from pydantic import BaseModel, Field


def _default_db_path() -> str:
    return str(Path(os.environ.get("RELAY_DATA_DIR", "relay_data")) / "relay.db")


def _default_blob_dir() -> str:
    return str(Path(os.environ.get("RELAY_DATA_DIR", "relay_data")) / "blobs")


class RelaySettings(BaseModel):
    """Runtime settings for the Pixel Relay Server."""

    db_url: str = Field(
        default_factory=lambda: os.environ.get("RELAY_DB_URL", f"sqlite:///{_default_db_path()}")
    )
    blob_dir: str = Field(
        default_factory=lambda: os.environ.get("RELAY_BLOB_DIR", _default_blob_dir())
    )
    jwt_secret: str = Field(
        default_factory=lambda: os.environ.get("RELAY_JWT_SECRET") or secrets.token_urlsafe(32)
    )
    jwt_ttl_seconds: int = Field(
        default_factory=lambda: int(os.environ.get("RELAY_JWT_TTL_SECONDS", "3600"))
    )
    pair_ttl_seconds: int = Field(
        default_factory=lambda: int(os.environ.get("RELAY_PAIR_TTL_SECONDS", "300"))
    )
    job_ttl_seconds: int = Field(
        default_factory=lambda: int(os.environ.get("RELAY_JOB_TTL_SECONDS", "86400"))
    )
    blob_ttl_seconds: int = Field(
        default_factory=lambda: int(os.environ.get("RELAY_BLOB_TTL_SECONDS", "3600"))
    )
    max_blob_bytes: int = Field(
        default_factory=lambda: int(os.environ.get("RELAY_MAX_BLOB_BYTES", str(20 * 1024 * 1024)))
    )
    presence_timeout_seconds: float = Field(
        default_factory=lambda: float(os.environ.get("RELAY_PRESENCE_TIMEOUT_SECONDS", "15.0"))
    )
    sweep_interval_seconds: float = Field(
        default_factory=lambda: float(os.environ.get("RELAY_SWEEP_INTERVAL_SECONDS", "30.0"))
    )
    admin_secret: str | None = Field(
        default_factory=lambda: os.environ.get("RELAY_ADMIN_SECRET") or None
    )
    rate_limit_requests: int = Field(
        default_factory=lambda: int(os.environ.get("RELAY_RATE_LIMIT_REQUESTS", "120"))
    )
    pair_rate_limit_requests: int = Field(
        default_factory=lambda: int(os.environ.get("RELAY_PAIR_RATE_LIMIT_REQUESTS", "10"))
    )
    rate_limit_window_seconds: float = Field(
        default_factory=lambda: float(os.environ.get("RELAY_RATE_LIMIT_WINDOW_SECONDS", "60.0"))
    )
