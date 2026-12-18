import pytest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.cache import cache
from app.limiter import limiter

FIXTURES = Path(__file__).parent / "fixtures"

@pytest.fixture(autouse=True)
def reset_clients():
    cache._client = None
    limiter._client = None
    yield
    cache._client = None
    limiter._client = None

@pytest.mark.asyncio
async def test_get_news_endpoints():
    mock_posts = [
        {
            "id": 10,
            "date": "2026-09-25T10:00:00",
            "link": "https://news.bsi.ac.id/post-10",
            "title": {"rendered": "Berita Kampus UBSI"},
            "excerpt": {"rendered": "Ringkasan..."},
            "_embedded": {}
        }
    ]
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch(
             "app.modules.news.news_client.fetch_posts_page",
             return_value={
                 "items": mock_posts,
                 "page": 1,
                 "per_page": 5,
                 "total": 1,
                 "total_pages": 1,
             },
         ):

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/news?page=1&per_page=5")

        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert len(data["data"]["items"]) == 1
        assert data["data"]["items"][0]["title"] == "Berita Kampus UBSI"
        assert data["data"]["pagination"]["total"] == 1

@pytest.mark.asyncio
async def test_repository_endpoints():
    sample_html = """
    <div class="ep_view_blurb">
      <a href="https://repository.bsi.ac.id/index.php/repo/viewitem/999">Sistem Pakar AI</a> (2026)
    </div>
    """
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.repository.repository_client.fetch_recent", return_value=sample_html):

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/repository/recent")

        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["data"]["page"] == 1
        assert data["data"]["items"][0]["title"] == "Sistem Pakar AI"


@pytest.mark.asyncio
async def test_repository_search_and_item_endpoints():
    search_html = (FIXTURES / "repo_search_item.html").read_text(encoding="utf-8")
    item_html = (FIXTURES / "repo_item.html").read_text(encoding="utf-8")
    payload = {
        "result": 1,
        "type": "item",
        "keysearch": "sistem informasi",
        "current_page": 2,
        "last_page": 4,
        "html": search_html,
    }
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.repository.repository_client.fetch_search", return_value=payload), \
         patch("app.modules.repository.repository_client.fetch_item", return_value=item_html):

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            search_res = await ac.get(
                "/v1/repository/search?q=sistem+informasi&type=item&page=2"
            )
            item_res = await ac.get("/v1/repository/item/333333")

        assert search_res.status_code == 200
        search_data = search_res.json()["data"]
        assert search_data["query"] == "sistem informasi"
        assert search_data["type"] == "item"
        assert search_data["page"] == 2
        assert search_data["total_pages"] == 4
        assert search_data["has_more"] is True
        assert search_data["items"][0]["id"] == "111111"
        assert search_data["items"][0]["year"] == 2026
        assert search_data["items"][0]["authors"] == ["PENULIS, DUMMY"]

        assert item_res.status_code == 200
        item_data = item_res.json()["data"]
        assert item_data["id"] == "333333"
        assert item_data["keywords"] == ["sistem informasi", "dummy"]
        assert item_data["files"][0]["file_id"] == "444444"


@pytest.mark.asyncio
async def test_ejournal_endpoints():
    sample_html = """
    <a href="/ejurnal/index.php/wanastra/">Wanastra</a>
    """
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.ejournal.ejournal_client.fetch_catalog", return_value=sample_html):

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/ejournal/journals")

        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert len(data["data"]) == 1
        assert data["data"][0]["slug"] == "wanastra"
