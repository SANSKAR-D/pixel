"""Device key hashing and HS256 JWT utilities for Pixel Relay (P6-02)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * ((4 - len(text) % 4) % 4)
    return base64.urlsafe_b64decode(text + pad)


def hash_device_key(device_key: str) -> str:
    """Return a SHA-256 hex digest of a per-device secret key."""
    return hashlib.sha256(device_key.encode("utf-8")).hexdigest()


def verify_device_key(device_key: str, key_hash: str) -> bool:
    """Constant-time comparison between a raw device key and its stored hash."""
    return hmac.compare_digest(hash_device_key(device_key), key_hash)


def generate_pair_code() -> str:
    """Return an 8-character uppercase one-time pairing code."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def create_jwt(
    *,
    device_id: str,
    role: str,
    secret: str,
    ttl_seconds: int = 3600,
    now: float | None = None,
) -> str:
    """Create a signed HS256 JWT for a paired device."""
    iat = int(time.time() if now is None else now)
    exp = iat + max(1, ttl_seconds)
    header_json = json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode()
    header = _b64url_encode(header_json)
    payload = _b64url_encode(
        json.dumps(
            {"sub": device_id, "role": role, "iat": iat, "exp": exp},
            separators=(",", ":"),
        ).encode()
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def verify_jwt(token: str, *, secret: str, now: float | None = None) -> dict[str, Any]:
    """Verify an HS256 JWT and return its payload claims; raise ValueError on failure."""
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("Invalid token format")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64, expected_sig):
        raise ValueError("Invalid token signature")
    try:
        payload = json.loads(_b64url_decode(payload_b64))
    except Exception as exc:
        raise ValueError("Invalid token payload") from exc
    if not isinstance(payload, dict) or "sub" not in payload or "role" not in payload:
        raise ValueError("Malformed token claims")
    current = time.time() if now is None else now
    if int(payload.get("exp", 0)) < current:
        raise ValueError("Token expired")
    return payload
