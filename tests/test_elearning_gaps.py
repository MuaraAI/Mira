from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.modules.elearning import (
    ElearningClient,
    parse_discussions,
    parse_elearning_profile,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _profile_html() -> str:
    return (FIXTURES / "el_profile.html").read_text(encoding="utf-8")


def _discussion_html() -> str:
    return (FIXTURES / "el_discussion_gap.html").read_text(encoding="utf-8")


def test_parse_profile_adds_nim_and_form_flags():
    profile = parse_elearning_profile(_profile_html())

    assert profile["nama"] == "MAHASISWA DUMMY"
    assert profile["email"] == "mahasiswa@example.test"
    assert profile["nim"] == "12345678"
    assert profile["profile_update_available"] is True
    assert profile["password_update_available"] is True


def test_parse_discussions_exposes_delete_token_and_attachments():
    parsed = parse_discussions(_discussion_html())

    thread = parsed["threads"][0]
    assert thread["id_chat"] == "19585"
    assert thread["delete_token"] == "tok_delete_1"
    assert thread["attachments"] == [
        {"_token": "csrf-test-token", "id": "tok_file_1", "file": "lampiran.pdf"}
    ]


def test_client_update_profile_posts_patch_form():
    client = ElearningClient.__new__(ElearningClient)
    client.authed_request = lambda *args, **kwargs: httpx.Response(
        200, text=_profile_html(), request=httpx.Request("GET", "https://elearning.bsi.ac.id/profil")
    )
    captured = {}

    class FakeHttp:
        def post(self, url, data=None, **kwargs):
            captured.update({"url": url, "data": data})
            return httpx.Response(200, text="ok", request=httpx.Request("POST", url))

    client.get_client = lambda: FakeHttp()
    result = client.update_profile("Nama Baru", "baru@example.test", "12345678", "secret")

    assert result["status"] == "success"
    assert captured["url"].endswith("/foto-profil/update")
    assert captured["data"] == {
        "_token": "csrf-test-token",
        "_method": "patch",
        "name": "Nama Baru",
        "email": "baru@example.test",
    }


def test_client_change_profile_password_posts_patch_form():
    client = ElearningClient.__new__(ElearningClient)
    client.authed_request = lambda *args, **kwargs: httpx.Response(
        200, text=_profile_html(), request=httpx.Request("GET", "https://elearning.bsi.ac.id/profil")
    )
    captured = {}

    class FakeHttp:
        def post(self, url, data=None, **kwargs):
            captured.update({"url": url, "data": data})
            return httpx.Response(200, text="ok", request=httpx.Request("POST", url))

    client.get_client = lambda: FakeHttp()
    result = client.change_profile_password("old", "NewPassword1!", "NewPassword1!", "12345678", "secret")

    assert result["status"] == "success"
    assert captured["url"].endswith("/profil/update")
    assert captured["data"]["_method"] == "patch"
    assert captured["data"]["current_password"] == "old"
    assert captured["data"]["password"] == "NewPassword1!"


def test_client_delete_discussion_posts_delete_form():
    client = ElearningClient.__new__(ElearningClient)
    client.authed_request = lambda *args, **kwargs: httpx.Response(
        200, text=_discussion_html(), request=httpx.Request("GET", "https://elearning.bsi.ac.id/form-diskusimhs/tok")
    )
    captured = {}

    class FakeHttp:
        def post(self, url, data=None, **kwargs):
            captured.update({"url": url, "data": data})
            return httpx.Response(200, text="ok", request=httpx.Request("POST", url))

    client.get_client = lambda: FakeHttp()
    result = client.delete_discussion("tok_course", "19585", "12345678", "secret")

    assert result["status"] == "success"
    assert captured["url"].endswith("/hapus-diskusimhs/19585")
    assert captured["data"] == {
        "_token": "csrf-test-token",
        "_method": "delete",
        "id_chat": "19585",
        "id": "tok_delete_1",
    }


def test_client_toefl_question_and_answer(monkeypatch):
    client = ElearningClient.__new__(ElearningClient)
    calls = []

    def fake_authed(method, path, nim, password, **kwargs):
        calls.append((method, path, kwargs.get("headers", {})))
        if path.startswith("/toefl-get-soal"):
            return httpx.Response(
                200,
                json={"html": "<div>Soal</div>"},
                request=httpx.Request("GET", "https://elearning.bsi.ac.id" + path),
            )
        return httpx.Response(
            200, text="<meta name=\"csrf-token\" content=\"csrf-toefl\">", request=httpx.Request("GET", "https://elearning.bsi.ac.id/toefl")
        )

    class FakeHttp:
        def post(self, url, data=None, headers=None, **kwargs):
            calls.append(("POST", url, data, headers))
            return httpx.Response(200, json=2, request=httpx.Request("POST", url))

    client.authed_request = fake_authed
    client.get_client = lambda: FakeHttp()

    question = client.fetch_toefl_question("soal-1", 2, "12345678", "secret")
    answer = client.submit_toefl_answer("A/soal-1", "12345678", "secret")

    assert question == {"html": "<div>Soal</div>"}
    assert answer == {"result": 2}
    assert any(call[0] == "POST" and call[1].endswith("/toefl-jawaban") for call in calls)


@pytest.mark.asyncio
async def test_discussion_download_route(monkeypatch):
    monkeypatch.setenv("ELEARNING_NIM", "12345678")
    monkeypatch.setenv("ELEARNING_PASS", "secret")
    mock_resp = httpx.Response(
        200,
        content=b"%PDF-1.7 attachment",
        headers={"content-type": "application/pdf"},
        request=httpx.Request("POST", "https://elearning.bsi.ac.id/download-file-diskusimhs"),
    )

    with patch(
        "app.modules.elearning.pooled_elearning_client.download_discussion_file",
        new=AsyncMock(return_value=mock_resp),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get(
                "/v1/elearning/discussions/download?token_course=tok_course&id_chat=19585&file=lampiran.pdf"
            )

    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert "lampiran.pdf" in res.headers.get("content-disposition", "")
    assert res.content == b"%PDF-1.7 attachment"


@pytest.mark.asyncio
async def test_profile_update_routes(monkeypatch):
    monkeypatch.setenv("ELEARNING_NIM", "12345678")
    monkeypatch.setenv("ELEARNING_PASS", "secret")

    with patch(
        "app.modules.elearning.pooled_elearning_client.update_profile",
        new=AsyncMock(return_value={"status": "success"}),
    ), patch("app.modules.elearning.invalidate_elearning_user_cache", new=AsyncMock()):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.patch(
                "/v1/elearning/profile",
                json={"name": "Nama Baru", "email": "baru@example.test"},
            )

    assert res.status_code == 200
    assert res.json()["data"]["status"] == "success"


@pytest.mark.asyncio
async def test_profile_update_rejects_invalid_email(monkeypatch):
    monkeypatch.setenv("ELEARNING_NIM", "12345678")
    monkeypatch.setenv("ELEARNING_PASS", "secret")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.patch("/v1/elearning/profile", json={"name": "Nama", "email": "bukan-email"})

    assert res.status_code == 400
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_profile_password_route_validates_confirmation(monkeypatch):
    monkeypatch.setenv("ELEARNING_NIM", "12345678")
    monkeypatch.setenv("ELEARNING_PASS", "secret")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.post(
            "/v1/elearning/profile/password",
            json={
                "current_password": "old-password",
                "new_password": "NewPassword1!",
                "password_confirmation": "DifferentPassword1!",
            },
        )

    assert res.status_code == 400
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_profile_password_route_success(monkeypatch):
    monkeypatch.setenv("ELEARNING_NIM", "12345678")
    monkeypatch.setenv("ELEARNING_PASS", "secret")

    with patch(
        "app.modules.elearning.pooled_elearning_client.change_profile_password",
        new=AsyncMock(return_value={"status": "success"}),
    ), patch("app.modules.elearning.invalidate_elearning_user_cache", new=AsyncMock()):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.post(
                "/v1/elearning/profile/password",
                json={
                    "current_password": "old-password",
                    "new_password": "NewPassword1!",
                    "password_confirmation": "NewPassword1!",
                },
            )

    assert res.status_code == 200


@pytest.mark.asyncio
async def test_discussion_delete_and_toefl_and_chat_routes(monkeypatch):
    monkeypatch.setenv("ELEARNING_NIM", "12345678")
    monkeypatch.setenv("ELEARNING_PASS", "secret")

    with patch(
        "app.modules.elearning.pooled_elearning_client.delete_discussion",
        new=AsyncMock(return_value={"status": "success"}),
    ), patch("app.modules.elearning.invalidate_elearning_user_cache", new=AsyncMock()), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_toefl_question",
        new=AsyncMock(return_value={"html": "<div>Soal</div>"}),
    ), patch(
        "app.modules.elearning.pooled_elearning_client.submit_toefl_answer",
        new=AsyncMock(return_value={"result": 2}),
    ), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_online_users",
        new=AsyncMock(return_value={"users": [], "total": 0}),
    ), patch(
        "app.modules.elearning.pooled_elearning_client.fetch_private_messages",
        new=AsyncMock(return_value=[]),
    ), patch(
        "app.modules.elearning.pooled_elearning_client.send_private_message",
        new=AsyncMock(return_value={"status": "success"}),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            deleted = await ac.post(
                "/v1/elearning/discussions/delete",
                json={"token_course": "tok_course", "id_chat": "19585"},
            )
            question = await ac.get("/v1/elearning/toefl/question?id_soal=soal-1&no_urut=2")
            answer = await ac.post("/v1/elearning/toefl/answer", json={"get_jawab": "A/soal-1"})
            users = await ac.get("/v1/elearning/chat/users?limit=10&offset=0")
            messages = await ac.get("/v1/elearning/chat/messages/42?limit=10&offset=0")
            sent = await ac.post("/v1/elearning/chat/messages", json={"receiver_id": 42, "message": "Halo"})

    assert deleted.status_code == 200
    assert question.json()["data"]["html"] == "<div>Soal</div>"
    assert answer.status_code == 200
    assert users.json()["data"]["total"] == 0
    assert messages.json()["data"] == []
    assert sent.status_code == 200
