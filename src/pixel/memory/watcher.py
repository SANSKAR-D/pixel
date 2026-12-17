"""File watcher that reindexes `~/.pixel/memory/*.md` within <2 s of edits (P2-05)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from .indexer import MemoryIndex


class MemoryWatcher:
    """Poll-based watcher for `memory_dir/*.md` that triggers `MemoryIndex.rebuild`."""

    def __init__(
        self,
        memory_dir: str | Path,
        index: MemoryIndex,
        *,
        poll_interval: float = 0.25,
        on_rebuild: Callable[[int], None] | None = None,
    ) -> None:
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        self._memory_dir = Path(memory_dir).expanduser().resolve()
        self._index = index
        self._poll_interval = poll_interval
        self._on_rebuild = on_rebuild
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_snapshot: tuple[tuple[str, int, int], ...] = ()

    def _snapshot(self) -> tuple[tuple[str, int, int], ...]:
        if not self._memory_dir.is_dir():
            return ()
        items: list[tuple[str, int, int]] = []
        for path in sorted(self._memory_dir.glob("*.md")):
            if path.name.startswith(".") or not path.is_file():
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            items.append((path.name, st.st_mtime_ns, st.st_size))
        return tuple(items)

    def poll_once(self) -> bool:
        """Check for changes once; rebuild index and return True if anything changed."""
        snap = self._snapshot()
        if snap == self._last_snapshot:
            return False
        self._last_snapshot = snap
        count = self._index.rebuild(self._memory_dir)
        if self._on_rebuild is not None:
            self._on_rebuild(count)
        return True

    def _loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            self.poll_once()

    def start(self) -> None:
        """Capture initial snapshot, build index if needed, and start watcher thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._last_snapshot = self._snapshot()
        self._index.rebuild(self._memory_dir)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the background watcher thread."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def __enter__(self) -> MemoryWatcher:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()
