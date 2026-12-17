"""Tests for local embeddings, vector search, and hybrid RRF ranking (P2-03)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx

from pixel.memory import (
    Embedder,
    LocalHashEmbedder,
    MemoryIndex,
    OllamaEmbedder,
    cosine_similarity,
)


class MemoryHybridTests(unittest.TestCase):
    def test_ollama_embedder_with_mock_transport(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/api/embed")
            body = json.loads(request.content.decode("utf-8"))
            self.assertEqual(body["model"], "nomic-embed-text")
            vecs = [[1.0, 0.0] if "coffee" in t else [0.0, 1.0] for t in body["input"]]
            return httpx.Response(200, json={"embeddings": vecs})

        client = httpx.Client(
            base_url="http://127.0.0.1:11434",
            transport=httpx.MockTransport(_handler),
        )
        embedder = OllamaEmbedder(client=client)
        self.assertIsInstance(embedder, Embedder)
        vecs = embedder.embed(["morning coffee", "python code"])
        self.assertEqual(vecs, [[1.0, 0.0], [0.0, 1.0]])
        client.close()

    def test_vector_and_hybrid_rrf_ranking(self) -> None:
        embedder = LocalHashEmbedder(dim=256)
        self.assertIsInstance(embedder, Embedder)
        self.assertGreater(
            cosine_similarity(
                embedder.embed_one("espresso coffee"),
                embedder.embed_one("coffees espresso"),
            ),
            0.5,
        )

        with tempfile.TemporaryDirectory() as tmp:
            mem_dir = Path(tmp) / "memory"
            mem_dir.mkdir()
            (mem_dir / "preferences.md").write_text(
                "- Drinks black espresso every morning.\n- Prefers dark mode in Neovim.\n",
                encoding="utf-8",
            )
            (mem_dir / "projects.md").write_text(
                "- Building Pixel voice assistant.\n",
                encoding="utf-8",
            )

            with MemoryIndex(":memory:", embedder=embedder) as index:
                index.rebuild(mem_dir)

                # Partial/morphological query where exact FTS5 token match fails.
                self.assertEqual(index.search_fts("espressos"), [])
                vec_hits = index.search_vector("espressos", limit=3)
                self.assertTrue(vec_hits)
                self.assertIn("espresso", vec_hits[0].text)

                hybrid_hits = index.search_hybrid("black espresso", limit=3)
                self.assertTrue(hybrid_hits)
                self.assertIn("espresso", hybrid_hits[0].text)

                filtered = index.search_hybrid("espresso", topic="projects")
                self.assertEqual(
                    [h for h in filtered if "espresso" in h.text],
                    [],
                )


if __name__ == "__main__":
    unittest.main()
