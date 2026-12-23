"""Sandboxed inbox tools for phone photo/audio attachments (P6-21)."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

DEFAULT_INBOX_DIR = Path("~/.pixel/inbox")


def _resolve_inbox_dir(inbox_dir: Path | str | None = None) -> Path:
    root = Path(inbox_dir or DEFAULT_INBOX_DIR).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def save_inbox_attachment(
    filename: str,
    data: bytes,
    *,
    inbox_dir: Path | str | None = None,
) -> Path:
    """Save a downloaded relay attachment safely inside the inbox directory."""
    root = _resolve_inbox_dir(inbox_dir)
    safe_name = Path(filename).name
    if not safe_name or safe_name in (".", ".."):
        raise ValueError(f"Invalid attachment filename: {filename!r}")
    dest = (root / safe_name).resolve()
    if dest.parent != root:
        raise ValueError(f"Path traversal blocked: {filename!r}")
    dest.write_bytes(data)
    return dest


def create_inbox_tools(*, inbox_dir: Path | str | None = None) -> list[Any]:
    """Return `inbox_list` and `inbox_describe` tools bound to `inbox_dir`."""

    def inbox_list() -> dict[str, Any]:
        """List received photo and audio attachments in Pixel's inbox folder."""
        root = _resolve_inbox_dir(inbox_dir)
        files = []
        for entry in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if entry.is_file():
                mime, _ = mimetypes.guess_type(entry.name)
                files.append(
                    {
                        "name": entry.name,
                        "size_bytes": entry.stat().st_size,
                        "mime_type": mime or "application/octet-stream",
                    }
                )
        return {"inbox_dir": str(root), "count": len(files), "files": files[:50]}

    def inbox_describe(
        filename: str,
        question: str = "Describe this image concisely.",
    ) -> dict[str, Any]:
        """Inspect an inbox attachment (e.g. a phone photo) and return a description or metadata."""
        root = _resolve_inbox_dir(inbox_dir)
        safe_name = Path(filename).name
        target = (root / safe_name).resolve()
        if target.parent != root or not target.is_file():
            return {"error": f"Attachment not found in inbox: {filename}"}

        data = target.read_bytes()
        mime, _ = mimetypes.guess_type(target.name)
        mime_type = mime or "application/octet-stream"
        if not mime_type.startswith("image/"):
            return {
                "name": target.name,
                "mime_type": mime_type,
                "size_bytes": len(data),
                "description": f"Non-image attachment ({mime_type}, {len(data)} bytes).",
            }

        try:
            from google import genai
            from google.genai import types

            client = genai.Client()
            resp = client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=[
                    types.Part.from_bytes(data=data, mime_type=mime_type),
                    question,
                ],
            )
            desc = (resp.text or "").strip() or "No description returned."
        except Exception as exc:
            desc = (
                f"Image {target.name} ({mime_type}, {len(data)} bytes); vision unavailable: {exc}"
            )

        return {
            "name": target.name,
            "mime_type": mime_type,
            "size_bytes": len(data),
            "description": desc,
        }

    return [inbox_list, inbox_describe]
