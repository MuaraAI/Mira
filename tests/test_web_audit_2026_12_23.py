"""Regresi audit web 2026-12-23: auth_type, PWA, channel limit, media race. Offline, dummy."""
import os
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException


def _req(auth_type: str, nim: str = "12345678"):
    return SimpleNamespace(
        state=SimpleNamespace(nim=nim, auth_type=auth_type),
        url=SimpleNamespace(scheme="http"),
        headers={},
    )


@pytest.mark.asyncio
async def test_logout_all_rejects_api_key_and_allows_session(monkeypatch):
    from app.modules.auth import logout_all
    from app.session_store import session_store

    with pytest.raises(HTTPException) as exc:
        await logout_all(_req("api_key"))
    assert exc.value.status_code == 403

    spy = AsyncMock(return_value=2)
    monkeypatch.setattr(session_store, "delete_all_for_nim", spy)
    res = await logout_all(_req("session"))
    assert res.status_code == 200
    assert spy.await_args.args == ("12345678",)


def test_pwa_session_guard_rejects_api_key_and_master():
    from app.modules.pwa_push import _require_session_nim

    for kind in ("api_key", "master"):
        with pytest.raises(HTTPException) as exc:
            _require_session_nim(_req(kind))
        assert exc.value.status_code == 403
    assert _require_session_nim(_req("session")) == "12345678"


@pytest.mark.asyncio
async def test_pwa_subscription_trims_device_name(monkeypatch, tmp_path):
    from app.pwa_push_db import add_subscription, init_pwa_db, list_subscriptions

    monkeypatch.setattr("app.config.settings.SQLITE_DB_PATH", str(tmp_path / "pwa.db"))
    init_pwa_db()
    sub_id = await add_subscription("12345678", "https://fcm.googleapis.com/fcm/send/a", "p", "a", "  HP Leo  ")
    assert sub_id > 0
    rows = await list_subscriptions("12345678")
    assert rows[0]["device_name"] == "HP Leo"


def test_channel_limit_holds_under_concurrent_create(monkeypatch, tmp_path):
    from app.channels_db import _sync_add, init_db

    monkeypatch.setattr("app.config.settings.SQLITE_DB_PATH", str(tmp_path / "ch.db"))
    init_db()

    def add(i):
        try:
            _sync_add("12345678", "custom", ["berita-kampus"], {"url": f"https://example.com/{i}"})
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(add, range(12)))
    assert sum(results) == 5
    assert len([r for r in results if not r]) == 7


@pytest.mark.asyncio
async def test_trigger_reminder_rejects_unknown_category():
    from app.modules.channels import ReminderRequest, trigger_reminder

    with pytest.raises(HTTPException) as exc:
        await trigger_reminder(_req("session"), ReminderRequest(category="kategori-ngawur"))
    assert exc.value.status_code == 400
    assert exc.value.detail["error"]["code"] == "VALIDATION_ERROR"


def test_media_save_concurrent_same_bytes_leaves_no_tmp(monkeypatch, tmp_path):
    from app.social import media

    monkeypatch.setattr("app.config.settings.SQLITE_DB_PATH", str(tmp_path / "db.sqlite"))
    data = b"\x89PNG\r\n\x1a\n" + b"x" * 200

    def save(_):
        return media.save(data, "avatar")

    with ThreadPoolExecutor(max_workers=16) as pool:
        ids = list(pool.map(save, range(32)))
    assert len(set(ids)) == 1
    files = list(media.media_dir().iterdir())
    assert [f.name for f in files] == ids[:1]
    assert not any(f.name.endswith(".tmp") for f in files)
