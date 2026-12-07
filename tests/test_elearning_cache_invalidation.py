"""Invalidasi cache elearning harus mencakup semua key yang benar-benar ditulis.

Dashboard menulis key tanpa token (assignments/quiz/makeups/profile), sedangkan
endpoint GET memakai token. Kalau salah satu bentuk lupa dihapus, data basi
tetap tersaji sampai TTL habis setelah submit.
"""
from unittest.mock import AsyncMock, patch

import pytest

from app.cache import cache
from app.modules.elearning import invalidate_elearning_user_cache


def _pair(module: str, name: str, **params) -> set[str]:
    key = cache.make_key(module, name, **params)
    return {f"{key}:fresh", f"{key}:lgg"}


@pytest.mark.asyncio
async def test_invalidate_covers_dashboard_and_token_keys():
    deleted: list[str] = []

    class FakeRedis:
        async def delete(self, *keys):
            deleted.extend(keys)
            return len(keys)

    with patch("app.cache.cache.get_client", new=AsyncMock(return_value=FakeRedis())):
        await invalidate_elearning_user_cache("12345678", token="tok")

    expected: set[str] = set()
    # Key khusus dashboard (nim saja).
    for name in ("assignments", "quiz", "makeups", "profile", "courses-v3"):
        expected |= _pair("elearning", name, nim="12345678")
    # Key endpoint GET dengan token, termasuk komentar diskusi.
    for endpoint in (
        "presence",
        "presence_rekap",
        "assignments",
        "materials",
        "discussions",
        "discussion_comments",
        "grades",
    ):
        expected |= _pair("elearning", endpoint, nim="12345678", token="tok")
    # Key agregat semua mata kuliah.
    expected |= _pair("elearning", "assignments", nim="12345678", token="all")
    expected |= _pair("elearning", "grades", nim="12345678", token="all")

    assert expected <= set(deleted)
