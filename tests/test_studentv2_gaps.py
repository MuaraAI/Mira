from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.modules.studentv2 import (
    StudentV2Client,
    parse_perubahan_ujian_page,
    parse_kritik_saran,
    parse_nilai_uts,
    parse_sk_akreditasi_page,
    parse_surat_history,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_nilai_uts_rows_and_gate():
    rows = parse_nilai_uts(_fixture("sv2_nilai_uts.html"))

    assert len(rows) == 2
    assert rows[0]["kode"] == "153"
    assert rows[0]["nilai"] == 98.0
    assert rows[1]["nilai"] == 60.0


def test_parse_kritik_saran_rows():
    rows = parse_kritik_saran(_fixture("sv2_kritik_saran.html"))

    assert len(rows) == 1
    assert rows[0]["tanggal"] == "2026-12-18"
    assert rows[0]["isi"] == "Mohon cek nilai tugas."
    assert rows[0]["jawaban"] == "Sudah dicek."


def test_parse_surat_history_rows():
    rows = parse_surat_history(_fixture("sv2_surat_history.html"))

    assert len(rows) == 1
    assert rows[0]["nomor_surat"] == "001/SK/2026"
    assert rows[0]["link"] == "/mhs_download/surat_1.pdf"


def test_parse_perubahan_ujian_filters_and_links():
    parsed = parse_perubahan_ujian_page(_fixture("sv2_download_perubahan_ujian.html"))

    assert parsed["filters"]["jenis_ujian"][-1] == {"value": "UAS", "label": "UAS"}
    assert parsed["items"][0]["url"] == "/mhs_download/perubahan_ujian.pdf"


def test_parse_sk_akreditasi_page_options_and_links():
    parsed = parse_sk_akreditasi_page(_fixture("sv2_sk_akreditasi.html"))

    assert parsed["options"][-1]["value"] == "Sertifikat Akreditasi UBSI APT"
    assert parsed["items"][0]["url"] == "/mhs_download/sk_akreditasi.pdf"


def test_client_submit_form_posts_hidden_fields():
    client = StudentV2Client.__new__(StudentV2Client)
    client.authed_request = lambda *args, **kwargs: httpx.Response(
        200,
        text=_fixture("sv2_kritik_saran.html"),
        request=httpx.Request("GET", "https://students.bsi.ac.id/mahasiswa/kritik-saran"),
    )
    captured = {}

    class FakeHttp:
        def post(self, url, data=None, headers=None, **kwargs):
            captured.update({"url": url, "data": data})
            return httpx.Response(200, text="ok", request=httpx.Request("POST", url))

    client.get_client = lambda: FakeHttp()
    client.submit_form(
        page_path="/mahasiswa/kritik-saran",
        action_marker="/mahasiswa/simpan-saran",
        values={"jenisnya": "nilai", "bentuk": "saran", "saran": "Tolong dicek"},
        nim="12345678",
        password="secret",
    )

    assert captured["url"].endswith("/mahasiswa/simpan-saran")
    assert captured["data"] == {
        "_token": "csrf-test-token",
        "nim": "12345678",
        "nama": "MAHASISWA DUMMY",
        "kd_lokal": "TEST-LOCAL",
        "jenisnya": "nilai",
        "bentuk": "saran",
        "saran": "Tolong dicek",
    }


@pytest.mark.asyncio
async def test_studentv2_gap_read_routes(monkeypatch):
    monkeypatch.setenv("USERNAME_NIM", "12345678")
    monkeypatch.setenv("STUDENTS_PW", "secret")
    nilai_html = _fixture("sv2_nilai_uts.html")
    kritik_html = _fixture("sv2_kritik_saran.html")
    filter_html = _fixture("sv2_download_perubahan_ujian.html")
    sk_html = _fixture("sv2_sk_akreditasi.html")
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1

    async def fake_fetch(path, nim, password):
        if "nilai-uts" in path:
            return nilai_html
        if "kritik-saran" in path:
            return kritik_html
        if "download-perubahan-ujian" in path:
            return filter_html
        if "sk-akreditasi" in path:
            return sk_html
        if "surat-keterangan-bsi" in path:
            return _fixture("sv2_surat_history.html")
        raise AssertionError(f"unexpected path {path}")

    with patch("redis.asyncio.from_url", return_value=mock_redis), patch(
        "app.modules.studentv2.studentv2_client.fetch_page", side_effect=fake_fetch
    ), patch(
        "app.modules.studentv2.studentv2_client.fetch_json",
        new=AsyncMock(return_value={"data": {"nim": "12345678"}}),
    ), patch(
        "app.modules.studentv2.studentv2_client.lookup_mahasiswa",
        new=AsyncMock(return_value={"success": True, "data": {"nama": "MAHASISWA DUMMY"}}),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            nilai = await ac.get("/v1/studentv2/nilai-uts")
            kritik = await ac.get("/v1/studentv2/kritik-saran")
            filters = await ac.get("/v1/studentv2/download-perubahan-ujian")
            sk = await ac.get("/v1/studentv2/sk-akreditasi")
            pkl = await ac.get("/v1/studentv2/info-pkl")
            lecturer = await ac.get("/v1/studentv2/lecturer-schedule/ABC")
            lookup = await ac.post("/v1/studentv2/mahasiswa-by-nim", json={"nim": "12345678"})
            surat = await ac.get("/v1/studentv2/surat-keterangan-bsi")

    assert nilai.status_code == 200
    assert nilai.json()["data"]["items"][0]["nilai"] == 98.0
    assert kritik.json()["data"][0]["jawaban"] == "Sudah dicek."
    assert filters.json()["data"]["items"][0]["url"] == "/mhs_download/perubahan_ujian.pdf"
    assert sk.json()["data"]["options"][-1]["value"] == "Sertifikat Akreditasi UBSI APT"
    assert surat.status_code == 200
    assert surat.json()["data"][0]["nomor_surat"] == "001/SK/2026"
    assert pkl.status_code == 200
    assert lecturer.status_code == 200
    assert lookup.json()["data"]["data"]["nama"] == "MAHASISWA DUMMY"


@pytest.mark.asyncio
async def test_post_kritik_saran(monkeypatch):
    monkeypatch.setenv("USERNAME_NIM", "12345678")
    monkeypatch.setenv("STUDENTS_PW", "secret")

    with patch(
        "app.modules.studentv2.studentv2_client.submit_form",
        new=AsyncMock(return_value=SimpleNamespace(status_code=200)),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.post(
                "/v1/studentv2/kritik-saran",
                json={"jenisnya": "nilai", "bentuk": "saran", "saran": "Tolong dicek"},
            )

    assert res.status_code == 200
    assert res.json()["data"]["status"] == "success"
