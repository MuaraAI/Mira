"""Tautan kredensial BSI.ID: verifikasi live, store kanonis, /auth/me, unlink."""
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.account_links import get_link_status, init_account_links_db, set_link
from app.bsiid_client import BsiidAuthError, BsiidError
from app.config import settings
from app.main import app

NIM = "15260767"


@pytest.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SQLITE_DB_PATH", str(tmp_path / "accounts.sqlite3"))
    monkeypatch.setattr(settings, "BSIID_ENABLED", True)
    monkeypatch.setattr("app.modules.auth.limiter.is_allowed", AsyncMock(return_value=True))
    await init_account_links_db()

    async def resolve(token):
        return {"nim": NIM, "studentv2_pass": "", "elearning_pass": "rahasia123", "expires_in": 604800}

    monkeypatch.setattr("app.session_store.session_store.resolve", resolve)

    dropped: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.campus_session_store.drop_cookies",
        lambda module, nim: dropped.append((module, nim)),
    )
    return dropped


def _client() -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"_skip_auto_auth": "1", "Authorization": "Bearer sesi-uji"},
    )


@pytest.mark.asyncio
async def test_connect_bsiid_saves_link_and_me_reports_it(env, monkeypatch):
    monkeypatch.setattr("app.bsiid_client.BsiidClient.login", AsyncMock(return_value=True))
    async with _client() as ac:
        res = await ac.post("/v1/auth/credentials", json={"system": "bsiid", "password": "rahasia-bsiid"})
        me = await ac.get("/v1/auth/me")

    assert res.status_code == 200
    data = res.json()["data"]
    assert data["system"] == "bsiid"
    assert data["connected"] is True
    assert await get_link_status(NIM, "bsiid") == "linked"

    links = me.json()["data"]["links"]
    assert links["bsiid"] == {"linked": True, "required": False, "status": "linked"}
    # Kontrak lama tidak berubah.
    assert set(me.json()["data"]["systems"]) == {"siakad", "mybest"}


@pytest.mark.asyncio
async def test_connect_bsiid_disabled_returns_503(env, monkeypatch):
    monkeypatch.setattr(settings, "BSIID_ENABLED", False)
    async with _client() as ac:
        res = await ac.post("/v1/auth/credentials", json={"system": "bsiid", "password": "x"})
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "FEATURE_DISABLED"


@pytest.mark.asyncio
async def test_connect_bsiid_rejected_credentials_returns_400(env, monkeypatch):
    monkeypatch.setattr(
        "app.bsiid_client.BsiidClient.login",
        AsyncMock(side_effect=BsiidAuthError("ditolak")),
    )
    async with _client() as ac:
        res = await ac.post("/v1/auth/credentials", json={"system": "bsiid", "password": "salah"})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert await get_link_status(NIM, "bsiid") is None


@pytest.mark.asyncio
async def test_connect_bsiid_upstream_error_returns_502(env, monkeypatch):
    monkeypatch.setattr(
        "app.bsiid_client.BsiidClient.login",
        AsyncMock(side_effect=BsiidError("timeout")),
    )
    async with _client() as ac:
        res = await ac.post("/v1/auth/credentials", json={"system": "bsiid", "password": "apa-saja"})
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "UPSTREAM_ERROR"


@pytest.mark.asyncio
async def test_disconnect_bsiid_unlinks_and_drops_cookies(env, monkeypatch):
    dropped = env
    await set_link(NIM, "bsiid", kind="password", secret="rahasia", status="linked")
    async with _client() as ac:
        res = await ac.delete("/v1/auth/credentials/bsiid")
        me = await ac.get("/v1/auth/me")
        again = await ac.delete("/v1/auth/credentials/bsiid")

    assert res.status_code == 200
    assert res.json()["data"]["connected"] is False
    assert await get_link_status(NIM, "bsiid") == "unlinked"
    assert dropped == [("bsiid", NIM)]
    assert me.json()["data"]["links"]["bsiid"] == {
        "linked": False,
        "required": False,
        "status": "unlinked",
    }
    assert again.status_code == 200
    assert again.json()["data"]["connected"] is False


@pytest.mark.asyncio
async def test_me_reports_needs_relink_status(env):
    await set_link(NIM, "bsiid", kind="password", secret="rahasia", status="needs_relink")
    async with _client() as ac:
        me = await ac.get("/v1/auth/me")
    assert me.json()["data"]["links"]["bsiid"]["linked"] is False
    assert me.json()["data"]["links"]["bsiid"]["status"] == "needs_relink"
