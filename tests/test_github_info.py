from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.cache import cache
from app.limiter import limiter
from app.main import app
from app.modules.github_info import parse_github

RAW = {
    "releases": [
        {"tag_name": "v2.0.0", "name": "Mira v2 \u2014 besar", "html_url": "https://x/2", "published_at": "2026-12-19T00:00:00Z", "body": "- a"},
        {"tag_name": "v1.9.0-rc", "name": "rc", "prerelease": True},
        {"tag_name": "v1.8.0", "name": "draft", "draft": True},
    ],
    "contributors": [
        {"login": "dummy-b", "type": "User", "contributions": 3, "avatar_url": "a", "html_url": "h"},
        {"login": "dependabot[bot]", "type": "Bot", "contributions": 99},
        {"login": "dummy-a", "type": "User", "contributions": 10, "avatar_url": "a", "html_url": "h"},
    ],
}


@pytest.fixture(autouse=True)
def reset_clients():
    cache._client = None
    limiter._client = None
    yield
    cache._client = None
    limiter._client = None


def test_parse_github_filters_and_sorts():
    data = parse_github(RAW)
    assert [r["tag"] for r in data["releases"]] == ["v2.0.0"]
    assert data["releases"][0]["name"] == "Mira v2: besar"
    assert [c["login"] for c in data["contributors"]] == ["dummy-a", "dummy-b"]


@pytest.mark.asyncio
async def test_github_endpoint_public_without_auth():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1
    with (
        patch("redis.asyncio.from_url", return_value=mock_redis),
        patch("app.modules.github_info.fetch_github_raw", AsyncMock(return_value=RAW)),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/github")
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["releases"][0]["tag"] == "v2.0.0"
