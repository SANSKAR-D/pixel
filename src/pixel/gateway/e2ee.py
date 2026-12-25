"""Optional end-to-end encryption (AES-256-GCM) for relay payloads (P6-23)."""

from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

E2E_PREFIX = "e2ee:v1:"
E2E_BYTES_PREFIX = b"E2EEv1:"


def _b64_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _b64_decode(text: str) -> bytes:
    pad = "=" * ((4 - len(text) % 4) % 4)
    return base64.urlsafe_b64decode(text + pad)


def generate_e2e_key() -> str:
    """Generate a URL-safe base64 256-bit key for pairing-time E2EE exchange."""
    return _b64_encode(os.urandom(32))


def encrypt_text(plaintext: str, key_b64: str) -> str:
    """Encrypt UTF-8 text into `e2ee:v1:<iv_b64>:<ct_b64>`."""
    if not key_b64 or not plaintext:
        return plaintext
    key = _b64_decode(key_b64)
    iv = os.urandom(12)
    ct = AESGCM(key).encrypt(iv, plaintext.encode("utf-8"), None)
    return f"{E2E_PREFIX}{_b64_encode(iv)}:{_b64_encode(ct)}"


def decrypt_text(payload: str, key_b64: str) -> str:
    """Decrypt `e2ee:v1:<iv_b64>:<ct_b64>` if prefixed; pass plaintext through otherwise."""
    if not key_b64 or not payload.startswith(E2E_PREFIX):
        return payload
    body = payload[len(E2E_PREFIX) :]
    iv_b64, ct_b64 = body.split(":", 1)
    key = _b64_decode(key_b64)
    pt = AESGCM(key).decrypt(_b64_decode(iv_b64), _b64_decode(ct_b64), None)
    return pt.decode("utf-8")


def encrypt_bytes(data: bytes, key_b64: str) -> bytes:
    """Encrypt raw attachment bytes with `E2EEv1:` + 12-byte IV + ciphertext."""
    if not key_b64:
        return data
    key = _b64_decode(key_b64)
    iv = os.urandom(12)
    ct = AESGCM(key).encrypt(iv, data, None)
    return E2E_BYTES_PREFIX + iv + ct


def decrypt_bytes(data: bytes, key_b64: str) -> bytes:
    """Decrypt `E2EEv1:`-prefixed attachment bytes if present."""
    if not key_b64 or not data.startswith(E2E_BYTES_PREFIX):
        return data
    rest = data[len(E2E_BYTES_PREFIX) :]
    iv, ct = rest[:12], rest[12:]
    key = _b64_decode(key_b64)
    return AESGCM(key).decrypt(iv, ct, None)
