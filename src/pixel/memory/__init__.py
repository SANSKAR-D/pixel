"""Pixel long-term memory package."""

from .embeddings import Embedder, LocalHashEmbedder, OllamaEmbedder, cosine_similarity
from .format import (
    MemoryDocument,
    MemoryEntry,
    MemoryFrontmatter,
    parse_memory_markdown,
    render_memory_markdown,
)
from .indexer import MemoryIndex, MemorySearchHit, load_memory_dir
from .service import (
    PixelMemoryService,
    format_top_k_memories,
    make_memory_before_model_callback,
)
from .watcher import MemoryWatcher

__all__ = [
    "Embedder",
    "LocalHashEmbedder",
    "MemoryDocument",
    "MemoryEntry",
    "MemoryFrontmatter",
    "MemoryIndex",
    "MemorySearchHit",
    "MemoryWatcher",
    "OllamaEmbedder",
    "PixelMemoryService",
    "cosine_similarity",
    "format_top_k_memories",
    "load_memory_dir",
    "make_memory_before_model_callback",
    "parse_memory_markdown",
    "render_memory_markdown",
]
