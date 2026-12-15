"""Tes offline kuesioner persepsi mahasiswa (gate presensi MyBest).

Fixture live teranonimkan (el_absen_kuisoner_live.html): nilai profil/CSRF
sudah diganti dummy, token eyJ dihapus. Semua tes di file ini offline.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.modules.elearning import (
    parse_presence,
    parse_questionnaire,
    parse_questionnaire_form,
    submit_questionnaire,
)

FIXTURES = Path(__file__).parent / "fixtures"
LIVE_HTML = (FIXTURES / "el_absen_kuisoner_live.html").read_text(encoding="utf-8")
LEGACY_HTML = (FIXTURES / "el_absen_1.html").read_text(encoding="utf-8")
ACTIVE_HTML = (FIXTURES / "el_absen_active.html").read_text(encoding="utf-8")

CODES = ["f31", "f32", "f33", "f34", "f41", "f42", "f43", "f44", "f51", "f52", "f53", "f54"]


def test_parse_questionnaire_form_live_answers_bracket_names():
    form = parse_questionnaire_form(LIVE_HTML)
    assert form["available"] is True
    assert form["action"] == "/store/kuisoner-mpd"
    assert [g["code"] for g in form["groups"]] == CODES
    f31 = form["groups"][0]
    assert f31["field_name"] == "answers[f31]"
    assert [o["value"] for o in f31["options"]] == ["5", "4", "3", "2", "1"]
    assert f31["options"][0]["label"] == "Sangat Setuju"
    assert f31["options"][-1]["label"] == "Sangat Tidak Setuju"
    assert f31["statement"] == "Menguasai materi yang diajarkan"
    assert f31["required"] is True
    assert form["comment_field"] == "answers[f6]"
    assert form["inputs"]["_token"].startswith("dummy_csrf_value")
    assert form["inputs"]["nim"] == "DUMMY"


def test_parse_questionnaire_public_shape_without_secrets():
    pub = parse_questionnaire(LIVE_HTML)
    assert pub["available"] is True
    assert pub["required"] is True
    assert [s["title"] for s in pub["sections"]] == [
        "F3: Kemampuan Mengajar Dosen",
        "F4: Kemampuan Berkomunikasi Dosen dengan Mahasiswa",
        "F5: Perilaku dan Sikap Dosen",
    ]
    questions = [q for s in pub["sections"] for q in s["questions"]]
    assert [q["code"] for q in questions] == CODES
    assert "CPL Program Studi" in questions[2]["statement"]
    assert pub["comment"]["code"] == "f6"
    assert "asukan" in pub["comment"]["label"].lower()
    serialized = json.dumps(pub)
    assert "_token" not in serialized
    assert "DUMMY" not in serialized


def test_parse_questionnaire_form_legacy_cf_names():
    form = parse_questionnaire_form(LEGACY_HTML)
    assert form["available"] is True
    assert [g["code"] for g in form["groups"]] == CODES
    assert form["groups"][0]["field_name"] == "cf31"
    assert form["comment_field"] == "cf6"
    pub = parse_questionnaire(LEGACY_HTML)
    assert pub["sections"][0]["title"] == "F3: Kemampuan Mengajar Dosen"


def test_parse_questionnaire_absent():
    pub = parse_questionnaire("<html><body>kosong</body></html>")
    assert pub["available"] is False
    assert pub["required"] is False


def test_parse_presence_flags_questionnaire_gate():
    gated = parse_presence(LIVE_HTML)
    assert gated["questionnaire_required"] is True
    assert gated["can_submit"] is False
    assert gated["status_sesi"] == "Isi Kuisioner"

    active = parse_presence(ACTIVE_HTML)
    assert active["questionnaire_required"] is False


def _fake_resp(status_code=302, location="/absen-mhs/test_tok"):
    resp = AsyncMock()
    resp.status_code = status_code
    resp.headers = {"location": location}
    resp.text = ""
    return resp


@pytest.mark.asyncio
async def test_submit_questionnaire_posts_profile_answers_and_comment():
    sent = {}

    async def fake_post(path, nim, password, data=None, json_body=None, headers=None):
        sent["path"] = path
        sent["data"] = data
        return _fake_resp()

    answers = {code: 4 for code in CODES}
    answers["f31"] = 5
    fetches = [LIVE_HTML, ACTIVE_HTML]

    async def fake_fetch(path, nim, password):
        return fetches.pop(0)

    with patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=fake_fetch), \
         patch("app.modules.elearning.pooled_elearning_client.post_page", side_effect=fake_post), \
         patch("app.modules.elearning.invalidate_elearning_user_cache", new_callable=AsyncMock):
        result = await submit_questionnaire(
            "12345678", "password-dummy", "test_tok", answers, "Saran dummy", "absen-mhs"
        )

    assert result["success"] is True
    assert result["questionnaire_required_after"] is False
    assert sent["path"] == "/store/kuisoner-mpd"
    assert sent["data"]["answers[f31]"] == "5"
    assert sent["data"]["answers[f54]"] == "4"
    assert sent["data"]["answers[f6]"] == "Saran dummy"
    assert sent["data"]["_token"].startswith("dummy_csrf_value")
    assert sent["data"]["nim"] == "DUMMY"


@pytest.mark.asyncio
async def test_submit_questionnaire_missing_answer_never_posts():
    sent = {}

    async def fake_post(path, nim, password, data=None, json_body=None, headers=None):
        sent["path"] = path
        return _fake_resp()

    answers = {code: 4 for code in CODES if code != "f54"}
    with patch("app.modules.elearning.pooled_elearning_client.fetch_page", return_value=LIVE_HTML), \
         patch("app.modules.elearning.pooled_elearning_client.post_page", side_effect=fake_post):
        result = await submit_questionnaire(
            "12345678", "password-dummy", "test_tok", answers, None, "absen-mhs"
        )

    assert result["success"] is False
    assert result["status"] == "VALIDATION_ERROR"
    assert "f54" in result["message"]
    assert sent == {}


@pytest.mark.asyncio
async def test_submit_questionnaire_invalid_value_never_posts():
    sent = {}
    answers = {code: 4 for code in CODES}
    answers["f31"] = 9
    with patch("app.modules.elearning.pooled_elearning_client.fetch_page", return_value=LIVE_HTML), \
         patch("app.modules.elearning.pooled_elearning_client.post_page", side_effect=lambda *a, **k: sent.update(x=1)):
        result = await submit_questionnaire(
            "12345678", "password-dummy", "test_tok", answers, None, "absen-mhs"
        )
    assert result["success"] is False
    assert result["status"] == "VALIDATION_ERROR"
    assert sent == {}


@pytest.mark.asyncio
async def test_submit_questionnaire_unverified_when_gate_remains():
    async def fake_post(path, nim, password, data=None, json_body=None, headers=None):
        return _fake_resp()

    answers = {code: 4 for code in CODES}
    with patch("app.modules.elearning.pooled_elearning_client.fetch_page", return_value=LIVE_HTML), \
         patch("app.modules.elearning.pooled_elearning_client.post_page", side_effect=fake_post):
        result = await submit_questionnaire(
            "12345678", "password-dummy", "test_tok", answers, None, "absen-mhs"
        )
    assert result["success"] is False
    assert result["status"] == "UNVERIFIED"


@pytest.mark.asyncio
async def test_router_get_and_post_questionnaire(monkeypatch):
    from app.main import app

    monkeypatch.setenv("ELEARNING_NIM", "12345678")
    monkeypatch.setenv("ELEARNING_PASS", "secret")
    mock_redis = AsyncMock()
    mock_redis.get.return_value = None
    mock_redis.incr.return_value = 1
    sent = {}

    async def fake_post(path, nim, password, data=None, json_body=None, headers=None):
        sent["path"] = path
        sent["data"] = data
        return _fake_resp()

    fetches = [LIVE_HTML, LIVE_HTML, ACTIVE_HTML]

    async def fake_fetch(path, nim, password):
        return fetches.pop(0)

    with patch("redis.asyncio.from_url", return_value=mock_redis), \
         patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=fake_fetch), \
         patch("app.modules.elearning.pooled_elearning_client.post_page", side_effect=fake_post), \
         patch("app.modules.elearning.invalidate_elearning_user_cache", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            get_res = await client.get("/v1/elearning/presence/questionnaire?token=test_tok")
            assert get_res.status_code == 200
            get_body = get_res.json()
            assert get_body["success"] is True
            assert len(get_body["data"]["sections"]) == 3
            assert "_token" not in get_res.text

            answers = {code: 4 for code in CODES}
            post_res = await client.post("/v1/elearning/presence/questionnaire", json={
                "token": "test_tok",
                "answers": answers,
                "komentar": "Saran router",
            })
    assert post_res.status_code == 200
    assert post_res.json()["success"] is True
    assert sent["path"] == "/store/kuisoner-mpd"
    assert sent["data"]["answers[f6]"] == "Saran router"
