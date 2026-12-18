import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.cache import cache
from app.limiter import limiter
from app.main import app
from app.modules.elibrary import ElibraryClient

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def reset_clients():
    cache._client = None
    limiter._client = None
    yield
    cache._client = None
    limiter._client = None


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_search_books_endpoint():
    mock_html = _fixture("el_search_ok.html")
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.elibrary.elibrary_client.fetch_search", return_value=mock_html):

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/elibrary/search?q=metode&opsi=buku")

        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        body = data["data"]
        assert body["total_count"] == 967
        assert len(body["items"]) >= 10
        assert body["page"] == 1
        assert body["page_size"] == 10
        assert body["has_more"] is True


@pytest.mark.asyncio
async def test_search_books_page_and_page_size_metadata():
    mock_html = _fixture("el_search_ebook.html")
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.elibrary.elibrary_client.fetch_search", return_value=mock_html) as fetch_mock:

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/elibrary/search?q=basis+data&opsi=ebook&page=2")

        assert res.status_code == 200
        body = res.json()["data"]
        assert body["page"] == 2
        assert body["page_size"] == 50
        assert fetch_mock.call_args.args == ("basis data", "ebook", 2)


def test_elibrary_client_fetch_search_uses_result_path_and_page_size(monkeypatch):
    captured = {}

    class FakeResponse:
        status = 200
        body = b"<html></html>"

    def fake_get(url, **kwargs):
        captured["url"] = url
        return FakeResponse()

    monkeypatch.setattr("app.modules.elibrary.Fetcher.get", fake_get)
    client = ElibraryClient()
    html = client.fetch_search("basis data", "ebook", 2)
    assert html == "<html></html>"
    assert captured["url"] == (
        "https://elibrary.bsi.ac.id/opac/resultebook/?q=basis+data&o=ebook&pg=50"
    )


@pytest.mark.asyncio
async def test_book_detail_endpoint():
    mock_html = _fixture("el_book_detail.html")
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.elibrary.elibrary_client.fetch_book", return_value=mock_html):

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/elibrary/book/206060")

        assert res.status_code == 200
        data = res.json()
        assert data["success"] is True
        assert data["data"]["kode_buku"] == "206060"
        assert data["data"]["penulis"] == "Sugiyono"
        assert data["data"]["stok"] == 3
        assert data["data"]["petugas"] == "Rahidzat"


@pytest.mark.asyncio
async def test_item_detail_endpoint_all_kinds():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    cases = [
        ("ta", "B2110043", "el_item_ta.html"),
        ("skripsi", "B263260223", "el_item_skripsi.html"),
        ("jurnal", "20012", "el_item_jurnal.html"),
        ("prosiding", "25005", "el_item_prosiding.html"),
        ("ebook", "210134", "el_item_ebook_auth.html"),
    ]
    with patch("redis.asyncio.from_url", return_value=mock_redis):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            for kind, item_id, fixture in cases:
                with patch(
                    "app.modules.elibrary.elibrary_client.fetch_item",
                    return_value=_fixture(fixture),
                ):
                    res = await ac.get(f"/v1/elibrary/item/{kind}/{item_id}")
                assert res.status_code == 200, kind
                data = res.json()["data"]
                assert data["kind"] == kind
                assert data["id"] == item_id


@pytest.mark.asyncio
async def test_item_detail_rejects_unknown_kind():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    with patch("redis.asyncio.from_url", return_value=mock_redis):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/elibrary/item/unknown/123")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "INVALID_ITEM_KIND"


@pytest.mark.asyncio
async def test_downloads_endpoint():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.elibrary.elibrary_client.fetch_downloads", return_value=_fixture("el_downloads.json")) as fetch_mock:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/elibrary/downloads?page=1&per_page=20&search=panduan")
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["total_count"] == 2
        assert data["page"] == 1
        assert data["page_size"] == 20
        assert data["items"][0]["url"].startswith("https://elibrary.bsi.ac.id/homepage/download/")
        fetch_mock.assert_called_once_with(1, 20, "panduan")


def test_elibrary_client_login_posts_student_credentials(monkeypatch):
    class FakeResponse:
        status_code = 303
        headers = {"location": "/"}
        text = ""

    class FakeClient:
        def __init__(self):
            self.calls = []

        def post(self, url, **kwargs):
            self.calls.append((url, kwargs))
            return FakeResponse()

    fake = FakeClient()
    client = ElibraryClient()
    monkeypatch.setattr(client, "get_client", lambda: fake)
    monkeypatch.setattr(client, "_mark_logged_in", lambda nim=None: None)
    assert client.login("12345678", "secret-pass") is True
    url, kwargs = fake.calls[0]
    assert url == "https://elibrary.bsi.ac.id/member/authuser"
    assert kwargs["data"] == {"email": "12345678", "password": "secret-pass"}
    assert kwargs["follow_redirects"] is False


@pytest.mark.asyncio
async def test_member_dashboard_profile_and_tables():
    with patch("app.modules.elibrary.pooled_elibrary_client.fetch_page", new=AsyncMock(side_effect=[
        _fixture("el_member_dashboard.html"),
        _fixture("el_member_profile.html"),
    ])), patch(
        "app.modules.elibrary.pooled_elibrary_client.post_json",
        new=AsyncMock(side_effect=[
            json.loads(_fixture("el_member_loans.json")),
            json.loads(_fixture("el_member_bookings.json")),
            json.loads(_fixture("el_member_fines.json")),
            json.loads(_fixture("el_member_proposals.json")),
        ]),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_dash = await ac.get("/v1/elibrary/me")
            r_profile = await ac.get("/v1/elibrary/me/profile")
            r_loans = await ac.get("/v1/elibrary/me/loans?page=2&per_page=5&search=x")
            r_bookings = await ac.get("/v1/elibrary/me/bookings")
            r_fines = await ac.get("/v1/elibrary/me/fines")
            r_proposals = await ac.get("/v1/elibrary/me/proposals")

    assert r_dash.status_code == 200
    assert r_dash.json()["data"]["belum_pernah_pinjam"] is True
    assert r_profile.json()["data"] == {
        "nim": "12345678",
        "nama": "Nama Dummy",
        "kode_kampus": "K1",
        "kode_prodi": "P1",
        "kelas": "15.1A.01",
    }
    loans = r_loans.json()["data"]
    assert loans["total"] == 1
    assert loans["page"] == 2
    assert loans["page_size"] == 5
    assert loans["items"][0]["nib"] == "NIB-1"
    assert r_bookings.json()["data"]["items"][0]["kode_booking"] == "BK-1"
    assert r_fines.json()["data"]["total"] == 0
    assert r_proposals.json()["data"]["items"][0]["judul"] == "Buku Usulan"


@pytest.mark.asyncio
async def test_member_reference_questionnaire_and_ebook():
    async def fake_fetch(path, nim, password):
        if path == "/member/layanan_referensi_mhs":
            return _fixture("el_member_reference.html")
        if path == "/member/kuesioner_mhs":
            return _fixture("el_member_kuesioner.html")
        if path == "/readebook/210134/detail.html":
            return _fixture("el_item_ebook_auth.html")
        raise AssertionError(path)

    with patch("app.modules.elibrary.pooled_elibrary_client.fetch_page", new=AsyncMock(side_effect=fake_fetch)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_ref = await ac.get("/v1/elibrary/me/reference-services")
            r_q = await ac.get("/v1/elibrary/me/questionnaire/status")
            r_ebook = await ac.get("/v1/elibrary/me/ebook/210134")

    assert r_ref.status_code == 200
    assert r_ref.json()["data"]["form_tersedia"] is True
    assert r_q.json()["data"]["aktif"] is False
    ebook = r_ebook.json()["data"]
    assert ebook["kind"] == "ebook"
    assert ebook["pdf_url"] == "https://elibrary.bsi.ac.id/assets/fileebook/210134.pdf"
    assert ebook["login_required"] is False


@pytest.mark.asyncio
async def test_filter_endpoint():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.elibrary.elibrary_client.fetch_filter", return_value=_fixture("el_filter_buku.html")) as fetch_mock:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/elibrary/filter/library?library=Kramat%2098&page=2")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["total_count"] == 5671
    assert data["page"] == 2
    assert data["page_size"] == 10
    assert data["filter"]["kind"] == "library"
    assert data["filter"]["library"] == "Kramat 98"
    assert data["items"][0]["publisher"] == "Penerbit Filter"
    fetch_mock.assert_called_once_with("library", 2, "Kramat 98", "", "", "")


@pytest.mark.asyncio
async def test_filter_invalid_year_range():
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    with patch("redis.asyncio.from_url", return_value=mock_redis):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get("/v1/elibrary/filter/year?year_from=2024&year_to=2020")
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "INVALID_FILTER_RANGE"


@pytest.mark.asyncio
async def test_member_record_details():
    with patch(
        "app.modules.elibrary.pooled_elibrary_client.post_text",
        new=AsyncMock(return_value=_fixture("el_member_detail.html")),
    ) as post_text:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_loan = await ac.get("/v1/elibrary/me/loans/123")
            r_booking = await ac.get("/v1/elibrary/me/bookings/123")
            r_proposal = await ac.get("/v1/elibrary/me/proposals/501")
    assert r_loan.status_code == 200
    assert r_loan.json()["data"]["type"] == "loan"
    assert r_loan.json()["data"]["fields"]["nib"] == "NIB-1"
    assert r_booking.json()["data"]["type"] == "booking"
    assert r_proposal.json()["data"]["type"] == "proposal"
    assert post_text.call_count == 3


@pytest.mark.asyncio
async def test_member_create_booking():
    with patch(
        "app.modules.elibrary.pooled_elibrary_client.post_action",
        new=AsyncMock(return_value={"status": "ok"}),
    ) as post_action:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.post(
                "/v1/elibrary/me/bookings",
                json={
                    "book_id": "111",
                    "library_code": "B2",
                    "pickup_date": "2026-12-22",
                    "title": "Buku Booking",
                    "author": "Penulis Booking",
                },
            )
    assert res.status_code == 200
    assert res.json()["data"]["book_id"] == "111"
    post_action.assert_awaited_once()
    path, _nim, _password = post_action.call_args.args
    assert path == "/homepage/cekpeminjaman"
    payload = post_action.call_args.kwargs["data"]
    assert payload == {
        "jud": "Buku Booking",
        "penu": "Penulis Booking",
        "daterange": "22 Desember 2026",
        "perpus": "B2",
        "idbook": "111",
        "ambil": "2026-12-22",
    }


@pytest.mark.asyncio
async def test_member_delete_booking_and_proposal():
    with patch(
        "app.modules.elibrary.pooled_elibrary_client.post_action",
        new=AsyncMock(return_value={"status": "ok"}),
    ) as post_action:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_booking = await ac.delete("/v1/elibrary/me/bookings/123")
            r_proposal = await ac.delete("/v1/elibrary/me/proposals/501")
    assert r_booking.status_code == 200
    assert r_proposal.status_code == 200
    paths = [call.args[0] for call in post_action.await_args_list]
    assert paths == [
        "/member/bookingmhs/hapus/123",
        "/member/usulanbukumhs/hapususulanbuku/501",
    ]


@pytest.mark.asyncio
async def test_member_create_proposal():
    with patch(
        "app.modules.elibrary.pooled_elibrary_client.post_action",
        new=AsyncMock(return_value={"status": "ok"}),
    ) as post_action:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.post(
                "/v1/elibrary/me/proposals",
                json={
                    "judul": "Buku Usulan",
                    "penulis": "Penulis Usulan",
                    "penerbit": "Penerbit Usulan",
                    "tahun": "2025",
                    "alasan": "Kebutuhan referensi",
                },
            )
    assert res.status_code == 200
    assert res.json()["data"]["judul"] == "Buku Usulan"
    path, _nim, _password = post_action.call_args.args
    assert path == "/member/usulanbukumhs/add"
    assert post_action.call_args.kwargs["data"]["tahun"] == "2025"
