"""Offline tests untuk alur kuesioner SIAKAD (gate nilai-murni).

Fixture dari halaman live students.bsi.ac.id yang dianonimkan
(NIM dummy 12345678, nama/prodi/upps DUMMY, _token dummy).
"""
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.modules.studentv2 import (
    parse_grades_gate,
    parse_kuesioner,
    parse_kuesioner_form,
    parse_kuesioner_surveys,
    studentv2_client,
    submit_kuesioner,
)

FIXTURES = Path(__file__).parent / "fixtures"
LAYANAN_HTML = (FIXTURES / "siakad_kuesioner_layanan.html").read_text(encoding="utf-8")
VISIMISI_HTML = (FIXTURES / "siakad_kuesioner_visimisi.html").read_text(encoding="utf-8")
LIST_HTML = (FIXTURES / "siakad_kuesioner_list.html").read_text(encoding="utf-8")
SUCCESS_HTML = "<html><body><div class='alert alert-success'>Terima kasih, kuesioner Anda telah terkirim.</div></body></html>"


def _mock_resp(status_code=302, location="/mahasiswa/kuesioner/layanan"):
    resp = AsyncMock()
    resp.status_code = status_code
    resp.headers = {"location": location}
    resp.text = ""
    return resp


# ---------- parser: daftar survei ----------


def test_parse_kuesioner_surveys():
    surveys = parse_kuesioner_surveys(LIST_HTML)
    by_slug = {s["slug"]: s for s in surveys}
    assert set(by_slug) == {"visi-misi", "layanan"}
    assert by_slug["layanan"]["status"] == "open"
    assert "Layanan Kemahasiswaan" in by_slug["layanan"]["title"]
    assert by_slug["layanan"]["opened_at"]
    assert by_slug["visi-misi"]["status"] == "closed"


# ---------- parser: form ----------


def test_parse_kuesioner_form_layanan():
    form = parse_kuesioner_form(LAYANAN_HTML)
    assert form["available"] is True
    assert form["action"] == "/mahasiswa/kuesioner/layanan"
    assert form["inputs"]["_token"].startswith("dummy_csrf")
    assert form["inputs"]["nim"] == "DUMMY"

    by_code = {q["code"]: q for q in form["questions"]}
    assert by_code["f21"]["kind"] == "likert"
    assert [o["value"] for o in by_code["f21"]["options"]] == ["1", "2", "3", "4", "5"]
    assert any("puas" in o["label"].lower() for o in by_code["f21"]["options"])
    assert "PMB" in by_code["f21"]["section"]
    assert by_code["f53"]["kind"] == "choice_multi"
    assert [o["field_name"] for o in by_code["f53"]["options"]][:2] == ["f53_1", "f53_2"]
    assert by_code["f215"]["kind"] == "textarea"
    assert by_code["f41"]["required"] is True


def test_parse_kuesioner_form_visimisi_inline_choice():
    form = parse_kuesioner_form(VISIMISI_HTML)
    by_code = {q["code"]: q for q in form["questions"]}
    assert by_code["f21"]["kind"] == "likert"
    assert any("perlu" in o["label"].lower() for o in by_code["f21"]["options"])
    assert by_code["f22"]["kind"] == "choice_multi"
    assert all(o["field_name"] == "f22[]" for o in by_code["f22"]["options"])
    assert by_code["f22a"]["kind"] == "text"


def test_parse_kuesioner_public_has_no_secrets():
    pub = parse_kuesioner(LAYANAN_HTML)
    assert pub["available"] is True
    assert pub["sections"], "sections tidak boleh kosong"
    serialized = json.dumps(pub, ensure_ascii=False)
    assert "_token" not in serialized
    assert "12345678" not in serialized
    assert "DUMMY" not in serialized


# ---------- gate nilai: entitas HTML didecode ----------


def test_parse_grades_gate_unescapes_entities():
    html = (
        "<html><body><script>Swal.fire({icon:'error', text: 'Kuesioner "
        "&#039;Layanan Kemahasiswaan&#039; (Periode: 2026/2027 Ganjil) masih terbuka.'})</script></body></html>"
    )
    gate = parse_grades_gate(html)
    assert gate is not None
    assert "&#039;" not in gate
    assert "'Layanan Kemahasiswaan'" in gate


# ---------- submit ----------


@pytest.mark.asyncio
async def test_submit_kuesioner_success():
    sent = {}

    async def fake_post(path, nim, password, data=None):
        sent["path"] = path
        sent["data"] = data
        return _mock_resp()

    with patch.object(studentv2_client, "fetch_page", AsyncMock(side_effect=[LAYANAN_HTML, SUCCESS_HTML])), \
         patch.object(studentv2_client, "post_page", side_effect=fake_post):
        result = await submit_kuesioner(
            "12345678",
            "password-dummy",
            "layanan",
            {
                "f41": "1", "f51": "1", "f91": "1", "f1017": "4", "f111": "1",
                "f114": "1", "f121": "1", "f124": "1", "f131": "1",
                "f215": "Masukan dummy",
            },
        )
    assert result["success"] is True
    assert sent["path"] == "/mahasiswa/kuesioner/layanan"
    assert sent["data"]["f41"] == "1"
    assert sent["data"]["f215"] == "Masukan dummy"
    assert sent["data"]["_token"].startswith("dummy_csrf")
    assert sent["data"]["nim"] == "DUMMY"


@pytest.mark.asyncio
async def test_submit_kuesioner_rejected_surfaces_post_response_error():
    """Error validasi upstream tampil di respons POST (redirect), bukan di refetch."""

    async def fake_post(path, nim, password, data=None):
        resp = _mock_resp()
        resp.text = '<html><body><div class="alert alert-danger">Semua pertanyaan wajib diisi.</div></body></html>'
        return resp

    with patch.object(studentv2_client, "fetch_page", AsyncMock(return_value=LAYANAN_HTML)), \
         patch.object(studentv2_client, "post_page", side_effect=fake_post):
        result = await submit_kuesioner(
            "12345678",
            "password-dummy",
            "layanan",
            {
                "f41": "1", "f51": "1", "f91": "1", "f1017": "4", "f111": "1",
                "f114": "1", "f121": "1", "f124": "1", "f131": "1",
            },
        )
    assert result["success"] is False
    assert result["status"] == "REJECTED"
    assert "Semua pertanyaan wajib diisi" in result["message"]


@pytest.mark.asyncio
async def test_submit_kuesioner_logs_outcome_without_answers_or_nim(caplog):
    """Outcome submit tercatat di log tanpa isi jawaban dan tanpa NIM."""

    async def fake_post(path, nim, password, data=None):
        resp = _mock_resp()
        resp.text = '<html><body><div class="alert alert-danger">Semua pertanyaan wajib diisi.</div></body></html>'
        return resp

    with caplog.at_level(logging.WARNING, logger="app.modules.studentv2"):
        with patch.object(studentv2_client, "fetch_page", AsyncMock(return_value=LAYANAN_HTML)), \
             patch.object(studentv2_client, "post_page", side_effect=fake_post):
            await submit_kuesioner(
                "12345678",
                "password-dummy",
                "layanan",
                {
                    "f41": "1", "f51": "1", "f91": "1", "f1017": "4", "f111": "1",
                    "f114": "1", "f121": "1", "f124": "1", "f131": "1",
                    "f215": "rahasia-jawaban-xyz",
                },
            )
    assert "submit_kuesioner rejected survey=layanan" in caplog.text
    assert "rahasia-jawaban-xyz" not in caplog.text
    assert "12345678" not in caplog.text


@pytest.mark.asyncio
async def test_submit_kuesioner_missing_required():
    with patch.object(studentv2_client, "fetch_page", AsyncMock(return_value=LAYANAN_HTML)), \
         patch.object(studentv2_client, "post_page", AsyncMock()) as mock_post:
        result = await submit_kuesioner("12345678", "password-dummy", "layanan", {"f215": "x"})
    assert result["success"] is False
    assert result["status"] == "VALIDATION_ERROR"
    assert "f41" in result["message"]
    mock_post.assert_not_called()


@pytest.mark.asyncio
async def test_submit_kuesioner_invalid_value():
    with patch.object(studentv2_client, "fetch_page", AsyncMock(return_value=LAYANAN_HTML)), \
         patch.object(studentv2_client, "post_page", AsyncMock()) as mock_post:
        result = await submit_kuesioner(
            "12345678", "password-dummy", "layanan",
            {"f41": "9", "f51": "1", "f91": "3", "f1017": "3", "f111": "3",
             "f114": "3", "f121": "3", "f124": "3", "f131": "3"},
        )
    assert result["success"] is False
    assert result["status"] == "VALIDATION_ERROR"
    mock_post.assert_not_called()


@pytest.mark.asyncio
async def test_submit_kuesioner_choice_multi_shared_name():
    form = parse_kuesioner_form(VISIMISI_HTML)
    answers = {
        q["code"]: q["options"][2]["value"]
        for q in form["questions"]
        if q["kind"] == "likert" and q["required"]
    }
    answers["f22"] = ["1", "3"]
    sent = {}

    async def fake_post(path, nim, password, data=None):
        sent["path"] = path
        sent["data"] = data
        return _mock_resp(location="/mahasiswa/kuesioner/visi-misi")

    with patch.object(studentv2_client, "fetch_page", AsyncMock(side_effect=[VISIMISI_HTML, SUCCESS_HTML])), \
         patch.object(studentv2_client, "post_page", side_effect=fake_post):
        result = await submit_kuesioner("12345678", "password-dummy", "visi-misi", answers)
    assert result["success"] is True
    assert sent["data"]["f22[]"] == ["1", "3"]


# ---------- router ----------


@pytest.mark.asyncio
async def test_kuesioner_router_get_and_post(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.deps import require_studentv2_creds
    from app.main import app

    monkeypatch.setenv("STUDENTV2_NIM", "12345678")
    monkeypatch.setenv("STUDENTV2_PASS", "password-dummy")
    app.dependency_overrides[require_studentv2_creds] = lambda: ("12345678", "password-dummy")

    sent = {}

    async def fake_post(path, nim, password, data=None):
        sent["path"] = path
        sent["data"] = data
        return _mock_resp()

    mock_redis = AsyncMock()
    mock_redis.get = AsyncMock(return_value=None)
    mock_redis.set = AsyncMock(return_value=True)
    mock_redis.incr = AsyncMock(return_value=1)
    mock_redis.expire = AsyncMock(return_value=True)
    mock_redis.delete = AsyncMock(return_value=1)
    mock_redis.ttl = AsyncMock(return_value=60)

    try:
        with patch("redis.asyncio.from_url", return_value=mock_redis), \
             patch.object(studentv2_client, "fetch_page", AsyncMock(side_effect=[LIST_HTML, LAYANAN_HTML, LAYANAN_HTML, SUCCESS_HTML])), \
             patch.object(studentv2_client, "post_page", side_effect=fake_post):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                r = await client.get("/v1/studentv2/kuesioner")
                assert r.status_code == 200
                slugs = [s["slug"] for s in r.json()["data"]["surveys"]]
                assert "layanan" in slugs

                r = await client.get("/v1/studentv2/kuesioner/form?survey=layanan")
                assert r.status_code == 200
                assert "_token" not in r.text

                r = await client.post("/v1/studentv2/kuesioner/submit", json={
                    "survey": "layanan",
                    "answers": {"f41": "1", "f51": "1", "f91": "1", "f1017": "3",
                                "f111": "1", "f114": "1", "f121": "1", "f124": "1", "f131": "1"},
                })
                assert r.status_code == 200
                assert r.json()["data"]["success"] is True
                assert sent["path"] == "/mahasiswa/kuesioner/layanan"
    finally:
        app.dependency_overrides.pop(require_studentv2_creds, None)
