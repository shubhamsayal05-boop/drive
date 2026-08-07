"""Streaming upload helpers for large MDF recordings."""
from __future__ import annotations

import shutil
from pathlib import Path

CHUNK_SIZE = 1024 * 1024  # 1 MB


async def stream_to_disk(upload, dest: Path) -> int:
    """Stream an UploadFile to disk in chunks. Returns bytes written."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    with open(dest, "wb") as f:
        while True:
            chunk = await upload.read(CHUNK_SIZE)
            if not chunk:
                break
            f.write(chunk)
            total += len(chunk)
    return total


def copy_stream_to_disk(src, dest: Path) -> int:
    """Sync variant for non-async contexts."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        shutil.copyfileobj(src, f, length=CHUNK_SIZE)
    return dest.stat().st_size
