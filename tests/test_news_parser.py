import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.cache import cache
from app.limiter import limiter
from app.main import app
from app.modules.news import (
    clean_html_text,
    parse_posts_page,
    parse_post_html_author,
    parse_terms_page,
    parse_wp_post_detail,
    parse_wp_posts,
)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def reset_clients():
    cache._client = None
    limiter._client = None
    yield
    cache._client = None
    limiter._client = None


def _json(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_clean_html_text_decodes_numeric_and_named_entities():
    assert clean_html_text("A &#038; B &#8220;quoted&#8221; &amp; &nbsp; C") == 'A & B “quoted” & C'


def test_parse_wp_posts_adds_metadata_and_terms():
    posts = parse_wp_posts(_json("news_posts.json"))
    assert len(posts) == 2
    first = posts[0]
    assert first["title"] == "Berita Kampus & Inovasi"
    assert first["excerpt"] == "Ringkasan “berita” kampus."
    assert first["slug"] == "berita-dummy"
    assert first["date_gmt"] == "2026-09-29T03:00:00"
    assert first["modified"] == "2026-09-29T10:30:00"
    assert first["author"] == "Redaksi"
    assert first["author_id"] == 67
    assert first["author_source"] == "fallback"
    assert first["sticky"] is False
    assert first["categories"] == [
        {"id": 3, "name": "Berita", "slug": "berita", "link": "https://news.bsi.ac.id/category/berita/"},
        {"id": 15, "name": "Pendidikan", "slug": "pendidikan", "link": "https://news.bsi.ac.id/category/pendidikan/"},
    ]
    assert first["tags"] == [
        {"id": 11120, "name": "Kultur", "slug": "kultur", "link": "https://news.bsi.ac.id/tag/kultur/"}
    ]
    assert first["featured_image"] == "https://news.bsi.ac.id/wp-content/uploads/2026/09/dummy.jpg"
    assert posts[1]["sticky"] is True


def test_parse_wp_post_detail_uses_html_author_fallback():
    detail = parse_wp_post_detail(_json("news_post_detail.json"))
    assert detail["author"] == "Ana Ramadhayanti"
    assert detail["author_source"] == "html"
    assert detail["author_url"] == "https://news.bsi.ac.id/author/ana-ramadhayanti/"
    assert detail["content"] == "<p>Isi berita kampus dummy.</p>"


def test_parse_post_html_author():
    html = (FIXTURES / "news_post_author.html").read_text(encoding="utf-8")
    name, url = parse_post_html_author(html)
    assert name == "Ana Ramadhayanti"
    assert url == "https://news.bsi.ac.id/author/ana-ramadhayanti/"


def test_parse_posts_page_pagination():
    posts = _json("news_posts.json")
    data = parse_posts_page({
        "items": posts,
        "page": 2,
        "per_page": 2,
        "total": 10,
        "total_pages": 5,
    })
    assert len(data["items"]) == 2
    assert data["pagination"] == {
        "page": 2,
        "per_page": 2,
        "total": 10,
        "total_pages": 5,
        "has_more": True,
    }


def test_parse_terms_page():
    categories = _json("news_categories.json")
    data = parse_terms_page({
        "items": categories,
        "page": 1,
        "per_page": 3,
        "total": 19,
        "total_pages": 7,
    })
    assert data["items"][0] == {
        "id": 3,
        "name": "Berita",
        "slug": "berita",
        "count": 13996,
        "link": "https://news.bsi.ac.id/category/berita/",
        "parent": 0,
        "taxonomy": "category",
    }
    assert data["pagination"]["total"] == 19
    assert data["pagination"]["has_more"] is True


@pytest.mark.asyncio
async def test_news_router_paginated_posts_and_filters():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    payload = {
        "items": _json("news_posts.json"),
        "page": 2,
        "per_page": 2,
        "total": 10,
        "total_pages": 5,
    }
    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.news.news_client.fetch_posts_page", return_value=payload) as fetch_posts:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get(
                "/v1/news?search=kampus&category_id=3&tag_id=11120&page=2&per_page=2"
            )
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["pagination"]["page"] == 2
    assert data["items"][0]["title"] == "Berita Kampus & Inovasi"
    fetch_posts.assert_called_once_with("kampus", 2, 2, 3, 11120)


@pytest.mark.asyncio
async def test_news_router_categories_and_tags():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    cats = {
        "items": _json("news_categories.json"),
        "page": 1,
        "per_page": 3,
        "total": 19,
        "total_pages": 7,
    }
    tags = {
        "items": _json("news_tags.json"),
        "page": 1,
        "per_page": 3,
        "total": 11061,
        "total_pages": 3687,
    }
    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.news.news_client.fetch_categories", return_value=cats), \
         patch("app.modules.news.news_client.fetch_tags", return_value=tags):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_cat = await ac.get("/v1/news/categories?page=1&per_page=3")
            r_tag = await ac.get("/v1/news/tags?page=1&per_page=3")
    assert r_cat.status_code == 200
    assert r_cat.json()["data"]["items"][0]["name"] == "Berita"
    assert r_cat.json()["data"]["pagination"]["total"] == 19
    assert r_tag.status_code == 200
    assert r_tag.json()["data"]["items"][0]["name"] == "Kultur"
    assert r_tag.json()["data"]["pagination"]["total"] == 11061


@pytest.mark.asyncio
async def test_news_detail_endpoint_uses_parser():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.news.news_client.fetch_post_detail", return_value=_json("news_post_detail.json")):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/news/101")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["author"] == "Ana Ramadhayanti"
    assert data["author_source"] == "html"
    assert data["content"] == "<p>Isi berita kampus dummy.</p>"
