"""Uji skrip pembersih cache deploy: hanya kunci cache API yang dihapus."""
from __future__ import annotations

import fnmatch

import pytest

from scripts.flush_api_cache import flush


class FakeRedis:
    def __init__(self, keys: list[str]) -> None:
        self.keys = list(keys)
        self.deleted: list[str] = []

    async def scan_iter(self, match: str | None = None, count: int | None = None):
        for key in self.keys:
            if match is None or fnmatch.fnmatchcase(key, match):
                yield key

    async def delete(self, *batch: str) -> int:
        self.deleted.extend(batch)
        return len(batch)


@pytest.mark.asyncio
async def test_flush_only_touches_api_cache_keys() -> None:
    client = FakeRedis(
        [
            "ubsi:news:abc123:fresh",
            "ubsi:news:abc123:lgg",
            "ubsi:elearning:def456:fresh",
            "ubsi:elearning:def456:lgg",
            "ubsi:session:deadbeef",
            "ubsi:apikey:hash",
            "ubsi:notify:schedule:123",
            "ubsi:ratelimit:1.2.3.4:99",
        ]
    )

    deleted = await flush(client)

    assert deleted == 4
    assert sorted(client.deleted) == [
        "ubsi:elearning:def456:fresh",
        "ubsi:elearning:def456:lgg",
        "ubsi:news:abc123:fresh",
        "ubsi:news:abc123:lgg",
    ]


@pytest.mark.asyncio
async def test_flush_empty_redis_returns_zero() -> None:
    client = FakeRedis([])
    assert await flush(client) == 0
    assert client.deleted == []
