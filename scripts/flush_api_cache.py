#!/usr/bin/env python3
"""Bersihkan cache API di Redis (manual, saat deploy mengubah bentuk respons).

Cache dua lapis (``:fresh`` dan ``:lgg``) bisa bertahan sampai 7 hari. Kalau
deploy mengubah bentuk respons, entri lama tetap dilayani dari LGG dan klien
mendapat data usang atau error. Skrip ini hanya menghapus kunci cache API
(``ubsi:*:fresh`` / ``ubsi:*:lgg``) dan tidak menyentuh sesi login, API key,
claim notifikasi, maupun rate limit.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.cache import cache  # noqa: E402

PATTERNS = ("ubsi:*:fresh", "ubsi:*:lgg")
BATCH = 500


async def flush(client=None) -> int:
    """Hapus semua kunci cache API. Return jumlah kunci yang terhapus."""
    if client is None:
        client = await cache.get_client()
    deleted = 0
    for pattern in PATTERNS:
        batch: list[str] = []
        async for key in client.scan_iter(match=pattern, count=BATCH):
            batch.append(key)
            if len(batch) >= BATCH:
                deleted += await client.delete(*batch)
                batch.clear()
        if batch:
            deleted += await client.delete(*batch)
    return deleted


def main() -> None:
    deleted = asyncio.run(flush())
    print(f"Cache API dibersihkan: {deleted} kunci dihapus.")


if __name__ == "__main__":
    main()
