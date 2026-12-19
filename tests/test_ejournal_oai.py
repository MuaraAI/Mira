from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

import app.modules.ejournal as ej_mod
from app.main import app
from app.modules.ejournal import (
    EJournalClient,
    OAIError,
    paginate_articles,
    parse_oai_article_detail,
    parse_oai_records,
)

FIXTURE = Path(__file__).parent / "fixtures" / "ejournal_records.xml"


def _fixture_text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_parse_oai_records_cleans_metadata():
    parsed = parse_oai_records(_fixture_text())

    assert len(parsed["items"]) == 1
    assert parsed["resumption_token"] == "token-next"
    assert parsed["total"] == 2

    item = parsed["items"][0]
    assert item["id"] == "5176"
    assert item["journal_slug"] == "ji"
    assert item["title"] == "Optimasi Klasifikasi Jenis Hutan Menggunakan Deep Learning"
    assert item["authors"] == ["Prasetio, Rizki Tri", "Ripandi, Endang"]
    assert item["keywords"] == ["Optimasi Klasifikasi", "Deep Learning"]
    assert item["abstract"] == "Abstrak hutan – classification berhasil."
    assert item["doi"] == "10.31294/ji.v6i1.5176"
    assert item["url"] == "https://ejournal.bsi.ac.id/index.php/ji/article/view/5176"
    assert item["pdf_url"] == "https://ejournal.bsi.ac.id/index.php/ji/article/view/5176/pdf"
    assert item["journal_name"] == "Jurnal Informatika"
    assert item["issue"] == "Vol 6, No 1 (2019): April 2019"
    assert item["pages"] == "100-106"
    assert item["issns"] == ["2528-2247", "2355-6579"]


def test_parse_oai_records_maps_oai_error():
    xml = """<?xml version="1.0"?>
    <OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
      <error code="noRecordsMatch">No matching records in this repository</error>
    </OAI-PMH>
    """

    with pytest.raises(OAIError) as exc_info:
        parse_oai_records(xml)

    assert exc_info.value.code == "noRecordsMatch"


def test_parse_oai_article_detail_returns_first_record():
    detail = parse_oai_article_detail(_fixture_text())

    assert detail["id"] == "5176"
    assert detail["title"].startswith("Optimasi Klasifikasi")


def test_paginate_articles_filters_and_slices():
    items = [
        {"title": "Deep Learning", "authors": ["A"], "abstract": "klasifikasi", "keywords": [], "subjects": []},
        {"title": "Jaringan", "authors": ["B"], "abstract": "routing", "keywords": [], "subjects": []},
    ]

    result = paginate_articles(items, page=1, per_page=1, search="deep")

    assert result["pagination"] == {
        "page": 1,
        "per_page": 1,
        "total": 1,
        "total_pages": 1,
        "has_more": False,
    }
    assert result["items"][0]["title"] == "Deep Learning"


def test_ejournal_client_follows_resumption_token(monkeypatch):
    page2 = (
        _fixture_text()
        .replace("5176", "6000")
        .replace("Optimasi Klasifikasi Jenis Hutan Menggunakan Deep Learning", "Artikel Kedua")
        .replace(">token-next<", "><")
    )
    calls: list[str] = []

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            calls.append(url)
            body = page2 if "resumptionToken=token-next" in url else _fixture_text()
            return SimpleNamespace(status=200, body=body.encode("utf-8"))

    monkeypatch.setattr(ej_mod, "Fetcher", FakeFetcher)
    payload = EJournalClient().fetch_journal_articles("ji")

    assert len(payload["items"]) == 2
    assert payload["total"] == 2
    assert payload["journal_name"] == "Jurnal Informatika"
    assert len(calls) == 2
    assert "metadataPrefix=oai_dc" in calls[0]
    assert "resumptionToken=token-next" in calls[1]
    assert "metadataPrefix" not in calls[1]


def test_ejournal_client_uses_jurnal_host_for_migrated_journal(monkeypatch):
    page = _fixture_text().replace(">token-next<", "><")
    calls: list[str] = []

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            calls.append(url)
            return SimpleNamespace(status=200, body=page.encode("utf-8"))

    monkeypatch.setattr(ej_mod, "Fetcher", FakeFetcher)
    payload = EJournalClient().fetch_journal_articles("paradigma")

    assert payload["journal"] == "paradigma"
    assert len(calls) == 1
    assert calls[0].startswith("https://jurnal.bsi.ac.id/index.php/index/oai?")


def test_ejournal_client_maps_oai_errors_to_404(monkeypatch):
    error_xml = """<?xml version="1.0"?>
    <OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
      <error code="noRecordsMatch">No matching records in this repository</error>
    </OAI-PMH>
    """

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            return SimpleNamespace(status=200, body=error_xml.encode("utf-8"))

    monkeypatch.setattr(ej_mod, "Fetcher", FakeFetcher)
    client = EJournalClient()

    with pytest.raises(HTTPException) as journal_exc:
        client.fetch_journal_articles("tidak-ada")
    assert journal_exc.value.status_code == 404
    assert journal_exc.value.detail["error"]["code"] == "JOURNAL_NOT_FOUND"

    with pytest.raises(HTTPException) as article_exc:
        client.fetch_article_detail("99999999")
    assert article_exc.value.status_code == 404
    assert article_exc.value.detail["error"]["code"] == "ARTICLE_NOT_FOUND"


def test_article_detail_uses_journal_host(monkeypatch):
    page = _fixture_text()
    calls: list[str] = []

    class FakeFetcher:
        @staticmethod
        def get(url, timeout=None, impersonate=None, proxy=None):
            calls.append(url)
            return SimpleNamespace(status=200, body=page.encode("utf-8"))

    monkeypatch.setattr(ej_mod, "Fetcher", FakeFetcher)
    client = EJournalClient()

    client.fetch_article_detail("8810", journal="paradigma")
    client.fetch_article_detail("8810", journal="ji")
    client.fetch_article_detail("8810")

    assert calls[0].startswith("https://jurnal.bsi.ac.id/index.php/index/oai?")
    assert calls[1].startswith(client.OAI_URL + "?")
    assert calls[2].startswith(client.OAI_URL + "?")
    assert len(calls) == 3


@pytest.mark.asyncio
async def test_ejournal_oai_routes(monkeypatch):
    parsed = parse_oai_records(_fixture_text())
    first = parsed["items"][0]
    second = {
        **first,
        "id": "6000",
        "title": "Artikel Lain",
        "abstract": "Tanpa kata kunci pencarian",
        "keywords": [],
        "subjects": [],
    }
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1
    monkeypatch.setattr(
        ej_mod.ejournal_client,
        "fetch_journal_articles",
        lambda slug: {
            "journal": slug,
            "journal_name": first["journal_name"],
            "items": [first, second],
            "total": 2,
        },
    )
    monkeypatch.setattr(ej_mod.ejournal_client, "fetch_article_detail", lambda article_id, journal=None: first)
    monkeypatch.setattr(
        ej_mod.ejournal_client,
        "fetch_catalog",
        lambda: '<a href="https://ejournal.bsi.ac.id/ejurnal/index.php/ji">Jurnal Informatika</a>',
    )

    with patch("redis.asyncio.from_url", return_value=mock_redis):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            list_res = await ac.get("/v1/ejournal/journals/ji/articles?page=1&per_page=1&search=deep")
            detail_res = await ac.get("/v1/ejournal/articles/5176")

    assert list_res.status_code == 200
    list_data = list_res.json()["data"]
    assert list_data["journal"] == "ji"
    assert list_data["journal_name"] == "Jurnal Informatika"
    assert [item["id"] for item in list_data["items"]] == ["5176"]
    assert list_data["pagination"]["total"] == 1

    assert detail_res.status_code == 200
    assert detail_res.json()["data"]["id"] == "5176"
