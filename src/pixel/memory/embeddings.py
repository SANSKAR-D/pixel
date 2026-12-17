"""Local embedding interface, zero-dependency hash embedder, and vector math (P2-03)."""

from __future__ import annotations

import array
import hashlib
import math
import re
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

import httpx

_WORD_RE = re.compile(r"[a-z0-9_]+")


@runtime_checkable
class Embedder(Protocol):
    """Protocol for local text embedding models."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one L2-normalized embedding vector per input string."""
        ...


# shortcut: LocalHashEmbedder uses hashed n-grams; use OllamaEmbedder (nomic-embed-text) in prod.
class LocalHashEmbedder:
    """Deterministic, offline local embedder using signed word + char n-gram hashing."""

    def __init__(self, dim: int = 256) -> None:
        if dim <= 0:
            raise ValueError("dim must be positive")
        self.dim = dim

    def _features(self, text: str) -> list[tuple[str, float]]:
        lowered = text.lower()
        words = _WORD_RE.findall(lowered)
        feats: list[tuple[str, float]] = [(f"w:{w}", 1.5) for w in words]
        for w in words:
            padded = f"<{w}>"
            for n in (3, 4):
                if len(padded) >= n:
                    for i in range(len(padded) - n + 1):
                        feats.append((f"g:{padded[i : i + n]}", 0.5))
        return feats

    def embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for feat, weight in self._features(text):
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0.0:
            inv = 1.0 / norm
            vec = [v * inv for v in vec]
        return vec

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_one(t) for t in texts]


class OllamaEmbedder:
    """Local embedding model served by Ollama (`POST /api/embed`, e.g. `nomic-embed-text`)."""

    def __init__(
        self,
        model: str = "nomic-embed-text",
        *,
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._injected_client = client

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        items = list(texts)
        if not items:
            return []
        if self._injected_client is not None:
            resp = self._injected_client.post(
                "/api/embed",
                json={"model": self.model, "input": items},
            )
        else:
            resp = httpx.post(
                f"{self.base_url}/api/embed",
                json={"model": self.model, "input": items},
                timeout=self._timeout,
            )
        resp.raise_for_status()
        embeddings = resp.json().get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(items):
            raise ValueError(f"Unexpected Ollama /api/embed response: {resp.text[:200]}")
        return [[float(x) for x in vec] for vec in embeddings]


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def pack_vector(vec: Sequence[float]) -> bytes:
    """Serialize a float vector to compact IEEE-754 float32 bytes."""
    return array.array("f", vec).tobytes()


def unpack_vector(blob: bytes) -> list[float]:
    """Deserialize float32 bytes back to a Python float list."""
    arr = array.array("f")
    arr.frombytes(blob)
    return list(arr)
