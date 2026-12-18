"""Offline tests untuk endpoint ujian semester (ujiankampusa SSO).

Parser murni dites dari fixture; router dites dengan mock fetch tanpa jaringan.
"""
from pathlib import Path

import pytest

from app.modules.elearning import parse_exam_dashboard, parse_exam_schedule, parse_exam_types

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def dashboard_html() -> str:
    return (FIXTURES / "uk_dashboard.html").read_text()


@pytest.fixture
def schedule_html() -> str:
    return (FIXTURES / "uk_schedule_active.html").read_text()


@pytest.fixture
def empty_html() -> str:
    return (FIXTURES / "uk_schedule_empty.html").read_text()


# ---------- parser: dashboard ----------


def test_parse_exam_types_returns_eight_unique(dashboard_html):
    data = parse_exam_types(dashboard_html)
    keys = [t["key"] for t in data["types"]]
    # sidebar + quick-tile merender set link dua kali dengan token berbeda
    assert len(keys) == len(set(keys)) == 8
    assert set(keys) == {
        "latihan", "uts", "uas", "uts-pengganti", "uas-pengganti",
        "her", "her-pengganti", "her-khusus",
    }
    # token ada di level parser (internal) tapi endpoint /exams yang membuangnya
    assert all(t["token"].startswith("eyJ") for t in data["types"])


def test_parse_exam_types_rejects_login_page():
    with pytest.raises(ValueError):
        parse_exam_types("<html><body><form action='/login'></form></body></html>")


# ---------- parser: jadwal ----------


def test_parse_exam_schedule_full_cards(schedule_html):
    data = parse_exam_schedule(schedule_html)
    assert data["identity"]["nim"] == "15260001"
    assert data["identity"]["nama"] == "MAHASISWA UJI"
    assert data["empty_marker"] is True

    assert len(data["exams"]) == 2
    first = data["exams"][0]
    assert first["mata_kuliah"] == "LOGIKA DAN ALGORITMA"
    assert first["waktu"] == "Rabu - 08:20-09:20"
    assert first["kode_dosen"] == "ERX"
    assert first["kode_mtk"] == "207"
    assert first["jenis_mtk"] == "PG ONLINE"
    assert first["sks"] == "4"
    assert first["no_ruang"] == "301-P1"
    assert "21 Oktober 2026" in (first["tanggal_ujian"] or "")
    assert first["durasi_menit"] == "60"
    assert first["soal_pg"] == "20"  # suffix label "LATIHAN" dibuang
    assert first["soal_essay"] == "0"
    # ujian lewat: tanpa status & tanpa pintu masuk
    assert first["status"] is None
    assert first["can_enter"] is False
    assert first["cetak_bukti_url"] is not None
    assert first["cetak_bukti_url"].startswith("/cetak-ujian-pdf/")
    assert first["token_bukti"] is not None
    assert len(first["token_bukti"]) > 20

    ongoing = data["exams"][1]
    assert ongoing["mata_kuliah"] == "PENGANTAR TEKNOLOGI INFORMASI DAN KOMUNIKASI"
    assert ongoing["status"] == "Sedang Berlangsung"
    assert ongoing["can_enter"] is True


def test_parse_exam_schedule_live_header_identity():
    """Markup live 2026: identitas teks polos di header.g-topbar (bukan ul.app-actions)."""
    html = (FIXTURES / "uk_schedule_live.html").read_text(encoding="utf-8")
    data = parse_exam_schedule(html)
    assert data["identity"]["nim"] == "12345678"
    assert data["identity"]["nama"].upper() == "DUMMY NAME"
    assert len(data["exams"]) >= 1
    assert "LOGIKA" in (data["exams"][0]["mata_kuliah"] or "")
    assert data["exams"][0]["status"] == "Selesai"
    assert data["empty_marker"] is True


def test_parse_exam_schedule_empty_state_is_valid(empty_html):
    data = parse_exam_schedule(empty_html)
    assert data["exams"] == []
    assert data["empty_marker"] is True
    assert data["identity"]["nim"] == "15260001"


def test_parse_exam_schedule_live_pbl_cards():
    html = (FIXTURES / "uk_schedule_pbl.html").read_text(encoding="utf-8")
    data = parse_exam_schedule(html)

    assert data["identity"] == {
        "nim": "12345678",
        "nama": "DUMMY NAME",
        "kelas": "12.1A.01",
    }
    assert data["server_time_ms"] == 1797614723798
    assert data["is_empty"] is False
    assert len(data["exams"]) == 2

    pbl = data["exams"][0]
    assert pbl["id"] == "mtk-104-12a10a"
    assert pbl["data_state"] == "pbl"
    assert pbl["mata_kuliah"] == "BAHASA INGGRIS I"
    assert pbl["jenis_ujian"] == "UTS"
    assert pbl["kode_mtk"] == "104"
    assert pbl["jenis_mtk"] == "PBL"
    assert pbl["status"] == "PBL"
    assert pbl["catatan"] == "Absensi dilakukan melalui dosen pengawas"
    assert pbl["hari"] == "Selasa"
    assert pbl["jam_mulai"] == "09:10"
    assert pbl["jam_selesai"] == "10:10"
    assert pbl["tanggal_mulai"] == "10 November 2026"
    assert pbl["tanggal_selesai"] == "10 November 2026"
    assert pbl["can_enter"] is False

    done = data["exams"][1]
    assert done["mata_kuliah"] == "LOGIKA DAN ALGORITMA"
    assert done["jenis_mtk"] == "PG ONLINE"
    assert done["status"] == "Selesai"
    assert done["catatan"] is None
    assert done["token_bukti"] == "eyJkdW1teS10b2tlbg="


def test_parse_exam_types_descriptions_from_v2_dashboard():
    html = (FIXTURES / "uk_dashboard_v2.html").read_text(encoding="utf-8")
    types = parse_exam_types(html)["types"]
    by_key = {t["key"]: t for t in types}

    assert by_key["uts"]["description"] == "Ujian Tengah Semester"
    assert by_key["uas-pengganti"]["description"] == "Susulan UAS"


def test_parse_exam_dashboard_v2():
    html = (FIXTURES / "uk_dashboard_v2.html").read_text(encoding="utf-8")
    data = parse_exam_dashboard(html)

    assert data["identity"]["kelas"] == "12.1A.01"
    assert data["today_empty"] is True
    assert data["today_exams"] == []
    assert data["server_time_ms"] == 1797615385914
    assert len(data["types"]) == 8


# ---------- router ----------


@pytest.fixture(autouse=True)
def reset_clients():
    from app.cache import cache
    from app.limiter import limiter

    cache._client = None
    limiter._client = None
    yield
    cache._client = None
    limiter._client = None


def _mock_redis(store: dict | None = None):
    """AsyncMock redis dengan in-memory store: get/set benar-benar menyimpan.

    Dipakai untuk membuktikan cache-hit kedua (panggilan kedua cached=True).
    """
    from unittest.mock import AsyncMock, patch

    store = store if store is not None else {}
    mock = AsyncMock()
    mock.store = store

    async def _get(key):
        return store.get(key)

    async def _set(key, value, ex=None):
        store[key] = value
        return True

    mock.get.side_effect = _get
    mock.set.side_effect = _set
    mock.incr.return_value = 1
    return patch("redis.asyncio.from_url", return_value=mock)


@pytest.mark.asyncio
async def test_exams_endpoint_cached(monkeypatch):
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    html = (FIXTURES / "uk_dashboard.html").read_text()

    async def fake_fetch(path, nim, password):
        return html

    with _mock_redis(), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_page", fake_fetch
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r1 = await ac.get("/v1/elearning/exams")
            r2 = await ac.get("/v1/elearning/exams")

    assert r1.status_code == 200
    keys = {t["key"] for t in r1.json()["data"]["types"]}
    assert keys >= {"latihan", "uts"}
    assert all("token" not in t for t in r1.json()["data"]["types"])  # token internal
    assert r2.status_code == 200
    assert r2.json()["cached"] is True  # served from cache, no upstream refetch


@pytest.mark.asyncio
async def test_exam_schedule_endpoint(monkeypatch):
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    dash = (FIXTURES / "uk_dashboard.html").read_text()
    sched = (FIXTURES / "uk_schedule_active.html").read_text()

    async def fake_dash(path, nim, password):
        return dash

    async def fake_cross(url, nim, password):
        return sched

    with _mock_redis(), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_page", fake_dash
    ), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_cross_host", fake_cross
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get("/v1/elearning/exams/latihan")

    assert r.status_code == 200
    body = r.json()["data"]
    assert body["identity"]["nim"] == "15260001"
    assert len(body["exams"]) == 2
    # keamanan: URL pintu masuk ujian tidak boleh bocor ke klien
    assert "ujiankampusa" not in r.text


@pytest.mark.asyncio
async def test_exam_schedule_unknown_type(monkeypatch):
    """Path pattern menolak jenis tak dikenal -> 422 (hermetic: env di-set)."""
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    monkeypatch.setenv("ELEARNING_NIM", "15260001")
    monkeypatch.setenv("ELEARNING_PASS", "secret")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        r = await ac.get(
            "/v1/elearning/exams/bukan-ujian",
            headers={"X-Elearning-Nim": "15260001", "X-Elearning-Pass": "secret"},
        )
    assert r.status_code in (401, 422)  # auth dulu bila tanpa kredensial; 422 saat kredensial sah


@pytest.mark.asyncio
async def test_parse_exam_schedule_rejects_unknown_markup():
    """Markup berubah (tanpa kartu & tanpa empty-state) -> error, bukan cache kosong."""
    html = """
    <html><body><ul class="app-actions">
    <li><a>NIM2020</a></li><li><a>NAMA</a></li>
    </ul><div class="layout-baru">konten generik</div></body></html>
    """
    from app.modules.elearning import parse_exam_schedule

    with pytest.raises(ValueError, match="empty-state tidak ditemukan"):
        parse_exam_schedule(html)


def test_parse_exam_schedule_empty_state_without_identity():
    """Halaman kosong tanpa blok identitas tetap valid (bukan error 502)."""
    from app.modules.elearning import parse_exam_schedule

    html = (
        "<html><body><header class='g-topbar'>Ujian Online</header>"
        "<div>Jadwal Ujian Tidak Tersedia</div></body></html>"
    )
    data = parse_exam_schedule(html)
    assert data["exams"] == []
    assert data["identity"]["nim"] is None


def test_parse_exam_schedule_halo_identity_fallback():
    """Fallback sapaan Halo saat header tidak berpola NIM+NAMA+KELAS."""
    from app.modules.elearning import parse_exam_schedule

    html = (
        "<html><body><header class='g-topbar'>Portal 1234567890</header>"
        "<div>Halo, BUDI SANTOSO Jadwal Ujian Dashboard</div>"
        "<div>Jadwal Ujian Tidak Tersedia</div></body></html>"
    )
    data = parse_exam_schedule(html)
    assert data["identity"]["nim"] == "1234567890"
    assert data["identity"]["nama"] == "BUDI SANTOSO"


@pytest.mark.asyncio
async def test_exam_dashboard_endpoint():
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    html = (FIXTURES / "uk_dashboard_v2.html").read_text(encoding="utf-8")

    async def fake_fetch(path, nim, password):
        return html

    with _mock_redis(), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_page", fake_fetch
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get("/v1/elearning/exams/dashboard")
            alias = await ac.get("/v1/ujian/dashboard")

    assert r.status_code == 200
    body = r.json()["data"]
    assert body["identity"]["kelas"] == "12.1A.01"
    assert body["today_empty"] is True
    assert body["types"][1]["description"] == "Ujian Tengah Semester"
    assert all("token" not in t for t in body["types"])
    assert alias.status_code == 200


@pytest.mark.asyncio
async def test_exam_server_time_endpoint():
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    calls = []

    async def fake_cross(url, nim, password):
        assert url == "https://ujiankampusa.bsi.ac.id/get-server-time"
        calls.append(url)
        return '{"server_time":1797615650,"server_time_ms":1797615650008}'

    with _mock_redis(), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_cross_host", fake_cross
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get("/v1/elearning/exams/server-time")
            alias = await ac.get("/v1/ujian/server-time")

    assert r.status_code == 200
    data = r.json()["data"]
    assert abs(data["server_time_ms"] - 1797615650008) < 5000
    assert data["server_time"] == data["server_time_ms"] // 1000
    assert alias.status_code == 200
    assert len(calls) == 1  # panggilan kedua memakai selisih jam dari cache


@pytest.mark.asyncio
async def test_exam_server_time_invalid_payload():
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async def fake_cross(url, nim, password):
        return "<html>login</html>"

    with _mock_redis(), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_cross_host", fake_cross
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get("/v1/elearning/exams/server-time")

    assert r.status_code == 502
    assert r.json()["error"]["code"] == "EXAM_SERVER_TIME_FAILED"


@pytest.mark.asyncio
async def test_exam_schedule_type_her_khusus_valid(monkeypatch):
    """Jenis valid yang ada di fixture harus 200 (regresi untuk allowlist jenis)."""
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient

    from app.main import app

    dash = (FIXTURES / "uk_dashboard.html").read_text()

    async def fake_dash(path, nim, password):
        return dash

    async def fake_cross(url, nim, password):
        return (FIXTURES / "uk_schedule_active.html").read_text()

    with _mock_redis(), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_page", fake_dash
    ), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_cross_host", fake_cross
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.get("/v1/elearning/exams/her-khusus")
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_fetch_cross_host_rejects_foreign_host(monkeypatch):
    """Allowlist host: URL selain ujiankampusa.bsi.ac.id ditolak sebelum request."""
    from unittest.mock import MagicMock

    from fastapi import HTTPException

    from app.modules.elearning import PooledElearningClient

    pooled = PooledElearningClient()
    fake_client = MagicMock()
    monkeypatch.setattr(pooled._pool, "get", lambda nim: fake_client)

    with pytest.raises(HTTPException) as exc:
        await pooled.fetch_cross_host("https://evil.example.com/steal", "15260001", "pw")
    assert exc.value.status_code == 400
    fake_client.fetch_page.assert_not_called()  # SSO handshake tidak pernah terjadi


@pytest.mark.asyncio
async def test_download_exam_proof_endpoint(monkeypatch):
    """Endpoint download bukti ujian PDF mengambil file dari ujiankampusa via SSO."""
    from unittest.mock import MagicMock
    import httpx
    from httpx import ASGITransport, AsyncClient
    from app.main import app
    from app.deps import require_elearning_creds

    fake_client = MagicMock()
    fake_resp = httpx.Response(200, content=b"%PDF-1.4 mock pdf content", headers={"content-type": "application/pdf"})
    fake_client.get_client().get.return_value = fake_resp

    from app.modules import elearning
    monkeypatch.setattr(elearning.pooled_elearning_client._pool, "get", lambda nim: fake_client)
    _mock_redis()
    app.dependency_overrides[require_elearning_creds] = lambda: ("15260001", "pw")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            r = await ac.get("/v1/elearning/exams/proof/download?token=dummy_token_12345")
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"
        assert b"%PDF-1.4" in r.content
    finally:
        app.dependency_overrides.pop(require_elearning_creds, None)


@pytest.mark.asyncio
async def test_exam_schedule_query_and_ujian_router(monkeypatch, dashboard_html, schedule_html):
    """Endpoint /v1/elearning/exams/schedule dan alias /v1/ujian/* berfungsi identik."""
    from unittest.mock import AsyncMock
    from httpx import ASGITransport, AsyncClient
    from app.main import app
    from app.deps import require_elearning_creds
    from app.modules import elearning

    monkeypatch.setattr(
        elearning.pooled_elearning_client,
        "fetch_page",
        AsyncMock(return_value=dashboard_html),
    )
    monkeypatch.setattr(
        elearning.pooled_elearning_client,
        "fetch_cross_host",
        AsyncMock(return_value=schedule_html),
    )
    _mock_redis()
    app.dependency_overrides[require_elearning_creds] = lambda: ("15260001", "pw")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            # 1. /v1/elearning/exams/schedule?type=uts
            r1 = await ac.get("/v1/elearning/exams/schedule?type=uts")
            assert r1.status_code == 200
            body1 = r1.json()["data"]
            assert body1["identity"]["nim"] == "15260001"
            assert len(body1["exams"]) == 2

            # 2. /v1/ujian/jadwal?type=uts
            r2 = await ac.get("/v1/ujian/jadwal?type=uts")
            assert r2.status_code == 200
            body2 = r2.json()["data"]
            assert body2["identity"]["nim"] == "15260001"
            assert len(body2["exams"]) == 2

            # 3. /v1/ujian/types
            r3 = await ac.get("/v1/ujian/types")
            assert r3.status_code == 200
            assert "types" in r3.json()["data"]
    finally:
        app.dependency_overrides.pop(require_elearning_creds, None)


def test_exam_card_without_h3_falls_back_to_text_title():
    """Regresi: fallback judul tanpa grup tangkap memicu IndexError."""
    from app.modules.elearning import parse_exam_schedule

    html = """<html><body><article class="jadwal-card"><div class="jc-head"><p>104 · UTS</p></div>
<div>104 · UTS BAHASA INGGRIS I Selesai Selasa · 09:10 – 10:10 No Ruang · EN2-P1
Tanggal · 10 November 2026 – 10 November 2026 Waktu Ujian · 60</div></article></body></html>"""
    exam = parse_exam_schedule(html)["exams"][0]
    assert exam["mata_kuliah"].endswith("BAHASA INGGRIS I")
    assert exam["no_ruang"] == "EN2-P1"
