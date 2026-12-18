import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.modules.elearning import (
    _quiz_cache_ttl,
    fetch_quiz_questions,
    parse_quiz,
    parse_quiz_questions,
    submit_quiz_answer,
)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def exercise_html() -> str:
    return (FIXTURES / "el_exercise_2026_11.html").read_text(encoding="utf-8")


@pytest.fixture
def exam_html() -> str:
    return (FIXTURES / "el_exercise_show_2026_11.html").read_text(encoding="utf-8")


def test_parse_quiz_splits_period_and_classifies_status(exercise_html):
    quizzes = parse_quiz(exercise_html)

    assert len(quizzes) == 8
    active = quizzes[-1]
    assert active["status_aksi"] == "Mulai Ujian"
    assert active["status"] == "aktif"
    assert active["ujian_mulai"] == "20 Nov 2026 10:30"
    assert active["ujian_selesai"] == "20 Nov 2026 11:30"
    assert active["quiz_url"].startswith("/exercise-show/")

    expired = quizzes[5]
    assert expired["status_aksi"] == "Ujian Lewat"
    assert expired["status"] == "lewat"
    assert expired["ujian_mulai"] == "30 Oct 2026 10:40"
    assert expired["ujian_selesai"] == "30 Oct 2026 11:10"
    assert expired["quiz_url"] is None

    completed = quizzes[0]
    assert completed["status"] == "selesai"
    assert completed["token_bukti"]
    assert completed["quiz_url"] is None


def test_parse_quiz_questions_uses_real_question_id_and_option_payload(exam_html):
    result = parse_quiz_questions(exam_html)

    assert result["csrf_token"] == "dummy-csrf-token"
    assert result["total_soal"] == 10
    assert result["daftar_soal"][0] == {"no": 1, "id_soal": "104643", "jenis": "pg"}

    current = result["current_soal"]
    assert current is not None
    assert current["jenis"] == "pg"
    assert current["id_soal"] == "104643"
    assert "format suara" in current["pertanyaan"].lower()
    assert [o["key"] for o in current["opsi"]] == ["A", "B", "C", "D", "E"]
    assert current["opsi"][0]["text"] == "MIDI"
    assert current["opsi"][0]["data_jawab"] == "A/104643/269441"


class FakeResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text


@pytest.mark.asyncio
async def test_fetch_quiz_questions_uses_exercise_show_route(monkeypatch, exam_html):
    calls: list[str] = []

    async def fake_fetch(path, nim, password):
        calls.append(path)
        return FakeResponse(200, exam_html)

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page_response", fake_fetch
    )

    result = await fetch_quiz_questions("12345678", "secret", token="tok-aktif")

    assert calls == ["/exercise-show/tok-aktif"]
    assert result["current_soal"]["id_soal"] == "104643"


@pytest.mark.asyncio
async def test_fetch_quiz_question_parses_get_soal_fragment(monkeypatch):
    from app.modules.elearning import fetch_quiz_question

    fragment = (
        "<div id='nomerurut' class='soal' data-id='2'>2. Soal kedua</div>"
        "<div class='jawab ' soal-id='104647' data-id='104647' data-jawab='B/104647/2'>"
        "<span class='option-badge'>B</span><div class='pilihan'>Jawaban B</div></div>"
    )

    class FakeResp:
        status_code = 200
        text = json.dumps({"html": fragment})

    async def fake_fetch(path, nim, password):
        assert path == "/get-soal?id_soal=104647&no_urut=2"
        return FakeResp()

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page_response", fake_fetch
    )

    result = await fetch_quiz_question("12345678", "secret", "104647", 2)

    assert result["id_soal"] == "104647"
    assert result["opsi"][0]["data_jawab"] == "B/104647/2"


@pytest.mark.asyncio
async def test_finish_quiz_validates_path(monkeypatch):
    from app.modules.elearning import finish_quiz

    with pytest.raises(Exception):
        await finish_quiz("12345678", "secret", "https://evil.example.com/selesai")

    class FakeResp:
        status_code = 200
        text = "OK"

    async def fake_fetch(path, nim, password):
        assert path.startswith("/selesai-ujian/")
        return FakeResp()

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page_response", fake_fetch
    )
    result = await finish_quiz("12345678", "secret", "/selesai-ujian/tok-selesai")
    assert result["success"] is True


@pytest.mark.asyncio
async def test_fetch_quiz_questions_falls_back_to_halaman_ujian(monkeypatch, exam_html):
    calls: list[str] = []

    async def fake_fetch(path, nim, password):
        calls.append(path)
        if path.startswith("/exercise-show/"):
            return FakeResponse(404, "<title>Not Found</title>")
        return FakeResponse(200, exam_html)

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page_response", fake_fetch
    )

    result = await fetch_quiz_questions("12345678", "secret", token="tok-lama")

    assert calls == ["/exercise-show/tok-lama", "/halaman-ujian/tok-lama"]
    assert result["current_soal"] is not None


@pytest.mark.asyncio
async def test_fetch_quiz_questions_prefers_explicit_quiz_url(monkeypatch, exam_html):
    calls: list[str] = []

    async def fake_fetch(path, nim, password):
        calls.append(path)
        return FakeResponse(200, exam_html)

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page_response", fake_fetch
    )

    await fetch_quiz_questions(
        "12345678", "secret", token="ignored", quiz_url="/exercise-show/tok-persis"
    )

    assert calls == ["/exercise-show/tok-persis"]


@pytest.mark.asyncio
async def test_submit_quiz_answer_sends_full_option_payload(monkeypatch):
    post = AsyncMock(return_value=FakeResponse(200, "2"))
    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.post_page", post
    )

    result = await submit_quiz_answer(
        "12345678", "secret", "104643", "A/104643/269441", "dummy-csrf-token"
    )

    post.assert_awaited_once()
    _, kwargs = post.await_args
    assert kwargs["data"] == {"get_jawab": "A/104643/269441"}
    assert kwargs["headers"] == {"X-CSRF-TOKEN": "dummy-csrf-token"}
    assert result["success"] is True


@pytest.mark.asyncio
async def test_router_accepts_token_ujian_alias(monkeypatch):
    from app.modules.elearning import require_elearning_creds

    captured = {}

    async def fake_fetch(nim, password, token=None, quiz_url=None):
        captured.update(token=token, quiz_url=quiz_url)
        return {"csrf_token": None, "total_soal": 0, "daftar_soal": [], "current_soal": None}

    monkeypatch.setattr("app.modules.elearning.fetch_quiz_questions", fake_fetch)
    app.dependency_overrides[require_elearning_creds] = lambda: ("12345678", "secret")
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get("/v1/elearning/quiz/questions?token_ujian=tok-alias")
    finally:
        app.dependency_overrides.pop(require_elearning_creds, None)

    assert response.status_code == 200
    assert captured["token"] == "tok-alias"


@pytest.mark.asyncio
async def test_router_accepts_mybest_answer_format(monkeypatch, exam_html):
    """data_jawab MyBest 2026 memuat garis miring; validasi router tidak boleh menolaknya."""
    from app.modules.elearning import require_elearning_creds

    option = parse_quiz_questions(exam_html)["current_soal"]["opsi"][0]["data_jawab"]
    post = AsyncMock(return_value=FakeResponse(200, "2"))
    monkeypatch.setattr("app.modules.elearning.pooled_elearning_client.post_page", post)
    app.dependency_overrides[require_elearning_creds] = lambda: ("12345678", "secret")
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/v1/elearning/quiz/answer",
                json={"id_soal": "104643", "data_jawab": option, "csrf_token": "dummy-csrf-token"},
            )
    finally:
        app.dependency_overrides.pop(require_elearning_creds, None)

    assert response.status_code == 200
    assert post.await_args.kwargs["data"] == {"get_jawab": "A/104643/269441"}


@pytest.mark.asyncio
async def test_submit_quiz_answer_refreshes_csrf_after_419(monkeypatch):
    """Sesi MyBest diperbarui di tengah ujian: CSRF lama ditolak, kirim ulang dengan yang baru."""
    post = AsyncMock(side_effect=[FakeResponse(419, "Page Expired"), FakeResponse(200, "2")])
    fetch = AsyncMock(return_value="<meta name='csrf-token' content='csrf-baru'>")
    monkeypatch.setattr("app.modules.elearning.pooled_elearning_client.post_page", post)
    monkeypatch.setattr("app.modules.elearning.pooled_elearning_client.fetch_page", fetch)

    result = await submit_quiz_answer(
        "12345678", "secret", "104643", "A/104643/269441", "csrf-lama"
    )

    assert result["success"] is True
    assert [c.kwargs["headers"] for c in post.await_args_list] == [
        {"X-CSRF-TOKEN": "csrf-lama"},
        {"X-CSRF-TOKEN": "csrf-baru"},
    ]
    # Klien memakai token ini untuk jawaban berikutnya, supaya 419 tidak terulang tiap soal.
    assert result["csrf_token"] == "csrf-baru"


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [404, 419, 500])
async def test_submit_quiz_answer_reports_rejection(monkeypatch, status_code):
    post = AsyncMock(return_value=FakeResponse(status_code, "error"))
    fetch = AsyncMock(return_value="<meta name='csrf-token' content='csrf-baru'>")
    monkeypatch.setattr("app.modules.elearning.pooled_elearning_client.post_page", post)
    monkeypatch.setattr("app.modules.elearning.pooled_elearning_client.fetch_page", fetch)

    with pytest.raises(HTTPException) as exc:
        await submit_quiz_answer("12345678", "secret", "104643", "A/104643/269441", "csrf-lama")

    assert exc.value.status_code == 502
    assert exc.value.detail["error"]["code"] == "QUIZ_ANSWER_REJECTED"


@pytest.mark.asyncio
async def test_finish_quiz_reports_server_error(monkeypatch):
    from app.modules.elearning import finish_quiz

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page_response",
        AsyncMock(return_value=FakeResponse(500, "Server Error")),
    )

    with pytest.raises(HTTPException) as exc:
        await finish_quiz("12345678", "secret", "/selesai-ujian/tok-selesai")

    assert exc.value.status_code == 502


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["<html><script>alert('Ujian berakhir')</script></html>", ""])
async def test_submit_quiz_answer_rejects_non_json_success(monkeypatch, text):
    """jquery-ujian.js MyBest memakai dataType json: status 200 tanpa JSON berarti belum tersimpan."""
    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.post_page",
        AsyncMock(return_value=FakeResponse(200, text)),
    )

    with pytest.raises(HTTPException) as exc:
        await submit_quiz_answer("12345678", "secret", "104643", "A/104643/269441", "csrf")

    assert exc.value.detail["error"]["code"] == "QUIZ_ANSWER_REJECTED"


def test_quiz_cache_ttl_is_short_while_pending_or_active():
    assert _quiz_cache_ttl([{"status": "menunggu"}, {"status": "lewat"}]) == 30
    assert _quiz_cache_ttl([{"status": "aktif"}]) == 30
    assert _quiz_cache_ttl([{"status": "selesai"}]) > 30


def test_parse_quiz_keeps_slash_in_token_ujian():
    html = """
    <table>
      <tr><td>No</td><td>Mata Kuliah &amp; Paket</td><td>Dosen</td><td>Durasi</td><td>Periode Ujian</td><td>Aksi</td></tr>
      <tr>
        <td>1</td><td>153 LATIHAN</td><td>NPR</td><td>30 Menit</td>
        <td>18 Dec 2026 10:50 WIB &mdash; 11:20 WIB</td>
        <td><a href="/exercise-show/eyJabc/def==">Mulai Ujian</a></td>
      </tr>
    </table>
    """
    quiz = parse_quiz(html)[0]
    assert quiz["token_ujian"] == "eyJabc/def=="
    assert quiz["quiz_url"] == "/exercise-show/eyJabc/def=="


def test_parse_quiz_questions_supports_essay_spans_and_fragment():
    page = """
    <meta name="csrf-token" content="csrf-essay">
    <div id="maxsoal" data-max="1"></div>
    <span class="no_soal" data-id="104643" data-no="1">1</span>
    <span class="no_soal_essay" data-id="501" data-no="2">2</span>
    <div id="nomerurut" class="soal">1. Soal pilihan ganda</div>
    <div class="jawab" data-id="104643" data-jawab="A/104643/269441">
      <span class="option-badge">A</span><div class="pilihan">Opsi A</div>
    </div>
    """
    parsed = parse_quiz_questions(page)
    assert parsed["total_soal"] == 2
    assert parsed["daftar_soal"] == [
        {"no": 1, "id_soal": "104643", "jenis": "pg"},
        {"no": 2, "id_soal": "501", "jenis": "essay", "tersimpan": False},
    ]

    fragment = (
        "<div class='soal'>2. Jelaskan proses komunikasi data.</div>"
        "<textarea id='jawab_essay'>Jawaban tersimpan</textarea>"
        "<button id='simpan-essay' data-id='501' data-soal='104643'>Simpan</button>"
    )
    essay = parse_quiz_questions(fragment)["current_soal"]
    assert essay is not None
    assert essay["jenis"] == "essay"
    assert essay["id_soal_esay"] == "501"
    assert essay["id_soal_pg"] == "104643"
    assert essay["pertanyaan"] == "2. Jelaskan proses komunikasi data."
    assert essay["jawaban"] == "Jawaban tersimpan"


@pytest.mark.asyncio
async def test_fetch_quiz_essay_question_uses_get_soal_essay(monkeypatch):
    from app.modules.elearning import fetch_quiz_essay_question

    fragment = (
        "<div class='soal'>2. Jelaskan proses komunikasi data.</div>"
        "<textarea id='jawab_essay'></textarea>"
        "<button id='simpan-essay' data-id='501' data-soal='104643'>Simpan</button>"
    )

    async def fake_fetch(path, nim, password):
        assert path == "/get-soal_essay?id_soal_esay=501&no_urut=2"
        return FakeResponse(200, json.dumps({"html": fragment}))

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page_response", fake_fetch
    )

    result = await fetch_quiz_essay_question("12345678", "secret", "501", 2)
    assert result["jenis"] == "essay"
    assert result["id_soal_esay"] == "501"


@pytest.mark.asyncio
async def test_submit_quiz_essay_answer_sends_mybest_payload(monkeypatch):
    from app.modules.elearning import submit_quiz_essay_answer

    post = AsyncMock(return_value=FakeResponse(200, "1"))
    monkeypatch.setattr("app.modules.elearning.pooled_elearning_client.post_page", post)

    result = await submit_quiz_essay_answer(
        "12345678", "secret", "501", "Isi jawaban essay", "104643", "dummy-csrf-token"
    )

    post.assert_awaited_once()
    _, kwargs = post.await_args
    assert kwargs["data"] == {
        "_token": "dummy-csrf-token",
        "jawab_essay": "Isi jawaban essay",
        "id_soal_esay": "501",
        "id_soal": "104643",
    }
    assert kwargs["headers"] == {"X-CSRF-TOKEN": "dummy-csrf-token"}
    assert result["success"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ["0", '{"success":false}', "<html>login</html>"])
async def test_submit_quiz_essay_answer_rejects_unsaved(monkeypatch, body):
    from app.modules.elearning import submit_quiz_essay_answer

    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.post_page",
        AsyncMock(return_value=FakeResponse(200, body)),
    )
    monkeypatch.setattr(
        "app.modules.elearning.pooled_elearning_client.fetch_page",
        AsyncMock(return_value="<meta name='csrf-token' content='csrf-baru'>"),
    )

    with pytest.raises(HTTPException) as exc:
        await submit_quiz_essay_answer("12345678", "secret", "501", "Jawaban", "104643", "csrf")

    assert exc.value.detail["error"]["code"] == "QUIZ_ANSWER_REJECTED"


@pytest.mark.asyncio
@pytest.mark.parametrize("evil", ["/profile", "/logout", "/exercise-show/../../admin"])
async def test_fetch_quiz_questions_rejects_non_exam_paths(evil):
    with pytest.raises(HTTPException) as exc:
        await fetch_quiz_questions("12345678", "secret", quiz_url=evil)
    assert exc.value.status_code == 400
    assert exc.value.detail["error"]["code"] == "INVALID_PATH"


@pytest.mark.asyncio
async def test_router_quiz_question_jenis_essay(monkeypatch):
    from app.modules.elearning import require_elearning_creds

    captured = {}

    async def fake_essay(nim, password, id_soal, no_urut):
        captured.update(nim=nim, id_soal=id_soal, no_urut=no_urut)
        return {"jenis": "essay", "id_soal": id_soal, "pertanyaan": "Soal", "opsi": []}

    monkeypatch.setattr("app.modules.elearning.fetch_quiz_essay_question", fake_essay)
    app.dependency_overrides[require_elearning_creds] = lambda: ("12345678", "secret")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.get(
                "/v1/elearning/quiz/question?id_soal=501&no_urut=2&jenis=essay"
            )
    finally:
        app.dependency_overrides.pop(require_elearning_creds, None)

    assert response.status_code == 200
    assert captured == {"nim": "12345678", "id_soal": "501", "no_urut": 2}
    assert response.json()["data"]["jenis"] == "essay"


@pytest.mark.asyncio
async def test_router_quiz_answer_essay(monkeypatch):
    from app.modules.elearning import require_elearning_creds

    async def fake_submit(nim, password, id_soal_esay, jawaban, id_soal=None, csrf_token=None):
        assert (id_soal_esay, jawaban, id_soal, csrf_token) == (
            "501", "Isi jawaban", "104643", "csrf-1"
        )
        return {"success": True, "id_soal_esay": id_soal_esay}

    monkeypatch.setattr("app.modules.elearning.submit_quiz_essay_answer", fake_submit)
    app.dependency_overrides[require_elearning_creds] = lambda: ("12345678", "secret")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                "/v1/elearning/quiz/answer-essay",
                json={
                    "id_soal_esay": "501",
                    "id_soal": "104643",
                    "jawaban": "Isi jawaban",
                    "csrf_token": "csrf-1",
                },
            )
    finally:
        app.dependency_overrides.pop(require_elearning_creds, None)

    assert response.status_code == 200
    assert response.json()["data"]["success"] is True
