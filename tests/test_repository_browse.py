from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.cache import cache
from app.limiter import limiter
from app.main import app
from app.modules.repository import (
    RepositoryClient,
    _normalize_browse_kind,
    parse_repository_facet_listing,
    parse_repository_facets,
)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def reset_clients():
    cache._client = None
    limiter._client = None
    yield
    cache._client = None
    limiter._client = None


def test_parse_repository_facets_categories_and_pagination():
    html = (FIXTURES / "repo_browse_categories.html").read_text(encoding="utf-8")
    page = parse_repository_facet_listing(html, "kategori", page=2)
    assert page["kind"] == "categories"
    assert page["page"] == 2
    assert page["total_pages"] == 3
    assert page["has_more"] is True
    assert [item["id"] for item in page["items"]] == ["24", "117"]
    assert page["items"][0]["name"] == "Bahan Perkuliahan"
    assert page["items"][0]["description"] == "DOC"


def test_parse_repository_facets_years():
    html = (FIXTURES / "repo_browse_years.html").read_text(encoding="utf-8")
    facets = parse_repository_facets(html, "years")
    assert len(facets) == 2
    first = facets[0]
    assert first["id"] == "2020-2024"
    assert first["start"] == 2020
    assert first["end"] == 2024
    assert first["count"] == 21
    assert first["meta"] == ["21 Repository"]


def test_parse_repository_facets_units_decodes_html_and_meta():
    html = (FIXTURES / "repo_browse_units.html").read_text(encoding="utf-8")
    facets = parse_repository_facets(html, "units")
    assert facets[0]["description"] == "Warek II Non Akademik"
    assert facets[0]["meta"] == ["Wadir II Non Akademik"]
    assert facets[1]["meta"] == ["Program Studi", "Bahasa Asing"]


def test_parse_repository_facets_authors_decodes_id():
    html = (FIXTURES / "repo_browse_authors.html").read_text(encoding="utf-8")
    page = parse_repository_facet_listing(html, "authors", page=1)
    assert page["total_pages"] == 5
    first = page["items"][0]
    assert first["id"] == "Septiani, D., Rani Ade Saputri"
    assert first["count"] == 1
    assert first["description"] == "1 Tulisan"


def test_browse_kind_aliases_and_invalid():
    assert _normalize_browse_kind("tahun") == "years"
    assert _normalize_browse_kind("kategori") == "categories"
    assert _normalize_browse_kind("unitkerja") == "units"
    assert _normalize_browse_kind("author") == "authors"
    with pytest.raises(HTTPException) as exc:
        _normalize_browse_kind("kontributor")
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "INVALID_BROWSE_KIND"


def test_fetch_browse_facets_builds_url(monkeypatch):
    import app.modules.repository as repo_mod

    calls: list[str] = []
    body = b"<html></html>"

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            calls.append(url)
            return SimpleNamespace(status=200, body=body)

    monkeypatch.setattr(repo_mod, "Fetcher", FakeFetcher)
    html = RepositoryClient().fetch_browse_facets("kategori", page=2)
    assert html == "<html></html>"
    assert calls == ["https://repository.bsi.ac.id/repo/kategori?page=2"]


@pytest.mark.parametrize(
    "kind,value,page,expected",
    [
        ("years", "2020-2024", 2, "https://repository.bsi.ac.id/repo/tahun/2020/2024?page=2"),
        ("fields", "12", 1, "https://repository.bsi.ac.id/repo/bidangilmu/12?page=1"),
        ("categories", "24", 1, "https://repository.bsi.ac.id/repo/kategori/24?page=1"),
        ("units", "15", 1, "https://repository.bsi.ac.id/repo/unitkerja/15?page=1"),
        (
            "authors",
            "Septiani, D., Rani",
            1,
            "https://repository.bsi.ac.id/repo/author/Septiani%2C+D.%2C+Rani?page=1",
        ),
    ],
)
def test_fetch_browse_items_builds_url(monkeypatch, kind, value, page, expected):
    import app.modules.repository as repo_mod

    calls: list[str] = []
    body = b"<html></html>"

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            calls.append(url)
            return SimpleNamespace(status=200, body=body)

    monkeypatch.setattr(repo_mod, "Fetcher", FakeFetcher)
    assert RepositoryClient().fetch_browse_items(kind, value, page=page) == "<html></html>"
    assert calls == [expected]


@pytest.mark.parametrize(
    "kind,value",
    [("years", "2020/2024"), ("categories", "abc"), ("authors", "   ")],
)
def test_fetch_browse_items_rejects_invalid_value(kind, value):
    with pytest.raises(HTTPException) as exc:
        RepositoryClient().fetch_browse_items(kind, value)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"]["code"] == "INVALID_BROWSE_VALUE"


@pytest.mark.asyncio
async def test_browse_facets_and_items_endpoints():
    facets_html = (FIXTURES / "repo_browse_categories.html").read_text(encoding="utf-8")
    items_html = (FIXTURES / "repo_latest.html").read_text(encoding="utf-8")
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.repository.repository_client.fetch_browse_facets", return_value=facets_html), \
         patch("app.modules.repository.repository_client.fetch_browse_items", return_value=items_html):

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            facets_res = await ac.get("/v1/repository/browse/kategori")
            items_res = await ac.get("/v1/repository/browse/categories?id=24&page=2")

        assert facets_res.status_code == 200
        facets = facets_res.json()["data"]
        assert facets["kind"] == "categories"
        assert facets["page"] == 1
        assert facets["items"][0]["id"] == "24"

        assert items_res.status_code == 200
        items = items_res.json()["data"]
        assert items["kind"] == "categories"
        assert items["value"] == "24"
        assert items["page"] == 2
        assert items["total_pages"] == 3
        assert [item["id"] for item in items["items"]] == ["333331", "333332"]
