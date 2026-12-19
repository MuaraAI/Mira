"""Regresi audit keamanan 2026-12-19 (M1, M3, L1, L2, L3, L5, L7, L9, L10, L12). Offline, data dummy."""
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException


def _req(auth_type: str):
    return SimpleNamespace(state=SimpleNamespace(nim="12345678", auth_type=auth_type))


# M1: API key tidak boleh mendaftarkan/mengaktifkan tujuan notifikasi baru.
@pytest.mark.asyncio
async def test_api_key_cannot_create_or_activate_channel():
    from app.modules.channels import (
        ChannelCategoriesRequest,
        ChannelRequest,
        create_channel,
        edit_channel_categories,
        test_channel,
    )

    req = _req("api_key")
    body = ChannelRequest(type="custom", categories=["berita"], config={"url": "https://example.com/hook"})
    for call in (
        create_channel(req, body),
        test_channel(1, req),
        edit_channel_categories(1, req, ChannelCategoriesRequest(categories=["berita"])),
    ):
        with pytest.raises(HTTPException) as exc:
            await call
        assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_api_key_cannot_subscribe_pwa_device():
    from app.modules.pwa_push import SubscribeRequest, subscribe_device

    body = SubscribeRequest.model_construct(
        endpoint="https://fcm.googleapis.com/fcm/send/dummy", keys={"p256dh": "x", "auth": "y"}, device_name="B"
    )
    with pytest.raises(HTTPException) as exc:
        await subscribe_device(_req("api_key"), body)
    assert exc.value.status_code == 403


# L10: allowlist host push Mozilla dipersempit.
def test_push_endpoint_mozilla_allowlist_is_narrow():
    from app.modules.pwa_push import _endpoint_allowed

    assert _endpoint_allowed("https://updates.push.services.mozilla.com/wpush/v2/dummy")
    assert not _endpoint_allowed("https://evil.mozilla.com/x")
    assert not _endpoint_allowed("https://mozilla.com/x")


# L3: preset avatar wajib exact match.
def test_mura_preset_rejects_path_traversal():
    from app.social.service import SocialError, _require_media

    assert _require_media("/avatars/mura/mura_welcome.png") == "/avatars/mura/mura_welcome.png"
    with pytest.raises(SocialError):
        _require_media("/avatars/mura/../../x?y=/mura_welcome.png")


# L2: token bukti ujian tidak boleh membawa traversal/query ke URL upstream.
@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["..", "x/..", "%2e%2e", "abc?x=1"])
async def test_exam_proof_rejects_malformed_token(token, monkeypatch):
    from app.modules.elearning import download_exam_proof, pooled_elearning_client

    def _no_network(nim):
        raise AssertionError("tidak boleh menyentuh upstream")

    monkeypatch.setattr(pooled_elearning_client._pool, "get", _no_network)
    with pytest.raises(HTTPException) as exc:
        await download_exam_proof(_req("session"), token=token, creds=("12345678", "password-dummy"))
    assert exc.value.status_code == 400


# L1: POST yang mengubah state kampus tidak di-retry (hindari submit ganda).
@pytest.mark.asyncio
async def test_elibrary_post_action_not_retried(monkeypatch):
    from app.modules.elibrary import pooled_elibrary_client

    calls = []

    class Fake:
        def post_action(self, *a, **k):
            calls.append(1)
            raise httpx.ReadTimeout("dummy")

    monkeypatch.setattr(pooled_elibrary_client._pool, "get", lambda nim: Fake())
    with pytest.raises(httpx.ReadTimeout):
        await pooled_elibrary_client.post_action("/x", "12345678", "password-dummy", data={})
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_studentv2_post_page_not_retried(monkeypatch):
    from app.modules.studentv2 import studentv2_client

    calls = []

    class Fake:
        def authed_request(self, *a, **k):
            calls.append(1)
            raise httpx.ReadTimeout("dummy")

    monkeypatch.setattr(studentv2_client._pool, "get", lambda nim: Fake())
    with pytest.raises(httpx.ReadTimeout):
        await studentv2_client.post_page("/x", "12345678", "password-dummy", data={})
    assert len(calls) == 1


# L9: input tool MCP tidak boleh keluar dari segmen path REST.
async def test_mcp_tools_encode_path_segments(monkeypatch):
    import app.mcp_server as mcp

    paths: list[str] = []

    async def fake_get(path, **_kw):
        paths.append(path)
        return {"success": True}

    monkeypatch.setattr(mcp, "_api_get", fake_get)
    evil = "../../auth/me"
    await mcp.mira_get_repository(item_id=evil)
    await mcp.mira_get_repository(browse=evil)
    await mcp.mira_search_library(item_id=evil, kind=evil)
    await mcp.mira_search_library(filter_kind=evil)
    assert len(paths) == 4
    assert all("../" not in p and p.count("/") <= 5 for p in paths), paths


# L7: card_payload dibatasi ukurannya sebelum menyentuh DB.
def test_card_payload_size_capped():
    from app.social import service

    with pytest.raises(service.SocialError) as exc:
        service.send_message("12345678", 1, "halo", card_type="nilai", card_payload={"x": "a" * 3000})
    assert exc.value.code == "VALIDATION_ERROR"


# L12: slug di luar katalog ditolak tanpa crawl OAI.
async def test_unknown_journal_slug_rejected(monkeypatch):
    import app.modules.ejournal as ej

    async def fake_catalog():
        return {"data": [{"slug": "ji"}]}

    monkeypatch.setattr(ej, "get_journals", fake_catalog)
    await ej._require_known_journal("ji")
    await ej._require_known_journal("paradigma")  # host OAI khusus, selalu boleh
    with pytest.raises(HTTPException) as exc:
        await ej._require_known_journal("acak123")
    assert exc.value.status_code == 404


# M3: berkas upload yatim yang sudah tua dihapus, yang dipakai/baru disimpan.
def test_media_gc_removes_only_old_orphans(monkeypatch, tmp_path):
    import os
    import time

    from app.social import media

    monkeypatch.setattr(media, "media_dir", lambda: tmp_path)
    old = time.time() - media.GC_MIN_AGE_SECONDS - 60
    for name in ("used.webp", "orphan.webp"):
        (tmp_path / name).write_bytes(b"x")
        os.utime(tmp_path / name, (old, old))
    (tmp_path / "fresh.webp").write_bytes(b"x")

    assert media.collect_garbage({"used.webp"}) == 1


def test_media_gc_skips_when_nothing_is_referenced(tmp_path, monkeypatch):
    """DB kosong/salah (fallback SQLite) tidak boleh menghapus semua media."""
    import os
    import time

    from app.social import media

    monkeypatch.setattr(media, "media_dir", lambda: tmp_path)
    old = tmp_path / "orphan.webp"
    old.write_bytes(b"x")
    stale = time.time() - media.GC_MIN_AGE_SECONDS - 60
    os.utime(old, (stale, stale))

    assert media.collect_garbage(set()) == 0
    assert old.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fresh.webp", "used.webp"]


# L5: Personal API key ikut tunduk pada maintenance mode (kecuali NIM whitelist).
def test_api_key_blocked_during_maintenance(monkeypatch):
    from unittest.mock import AsyncMock

    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr("app.config.settings.MAINTENANCE_MODE", True)
    monkeypatch.setattr("app.config.settings.MAINTENANCE_WHITELIST_NIMS", "99999999")
    key_data = {"nim": "12345678", "studentv2_pass": "", "elearning_pass": "password-dummy"}
    monkeypatch.setattr("app.api_keys_db.resolve_api_key", AsyncMock(return_value=key_data))
    client = TestClient(app)
    headers = {"Authorization": "Bearer muara_mira_dummy"}

    res = client.get("/v1/__tidak-ada", headers=headers)
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "MAINTENANCE"

    monkeypatch.setattr("app.api_keys_db.resolve_api_key", AsyncMock(return_value={**key_data, "nim": "99999999"}))
    assert client.get("/v1/__tidak-ada", headers=headers).status_code == 404
