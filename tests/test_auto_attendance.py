"""Tests Auto Absen (khusus NIM 15260225) — 100% offline (FakeRedis + mock MyBest)."""
import json
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from zoneinfo import ZoneInfo

from app.auto_attendance import (
    AUTO_ATTENDANCE_NIM,
    get_auto_attendance_enabled,
    init_auto_attendance_db,
    run_auto_attendance_cycle,
    set_auto_attendance_enabled,
)
from app.main import app
from app.session_store import session_store

FIXTURES = Path(__file__).parent / "fixtures"
ACTIVE_HTML = (FIXTURES / "el_absen_active.html").read_text(encoding="utf-8")
SCH_V2_HTML = (FIXTURES / "el_sch_v2.html").read_text(encoding="utf-8")

# Selasa 13 Oktober 2026, 09:30 WIB — BAHASA INGGRIS I di el_sch_v2.html berlangsung 09:10-10:50.
TUESDAY_0930 = datetime(2026, 10, 13, 9, 30, tzinfo=ZoneInfo("Asia/Jakarta"))
SCHEDULE = [
    {
        "kode": "104",
        "nama": "BAHASA INGGRIS I",
        "hari": "Selasa",
        "jam": "09:10-10:50",
        "ruang": "EN2-P1",
    }
]


class FakeRedis:
    def __init__(self):
        self.kv: dict = {}

    async def get(self, key):
        return self.kv.get(key)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    async def delete(self, *keys):
        n = 0
        for k in keys:
            if k in self.kv:
                del self.kv[k]
                n += 1
        return n

    async def expire(self, key, ttl):
        return key in self.kv

    async def ttl(self, key):
        return 3600 if key in self.kv else -2

    async def sadd(self, key, member):
        self.kv.setdefault("__sets__", {}).setdefault(key, set()).add(member)
        return 1

    async def srem(self, key, member):
        s = self.kv.get("__sets__", {}).get(key, set())
        s.discard(member)
        return 1

    async def smembers(self, key):
        return set(self.kv.get("__sets__", {}).get(key, set()))

    async def incr(self, key):
        self.kv[key] = int(self.kv.get(key, 0)) + 1
        return self.kv[key]

    async def ping(self):
        return True

    async def aclose(self):
        pass


@pytest.fixture(autouse=True)
def tmp_sqlite(monkeypatch, tmp_path):
    monkeypatch.setattr("app.config.settings.SQLITE_DB_PATH", str(tmp_path / "test_ubsi.db"))
    init_auto_attendance_db()


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(session_store, "_client", fake)
    monkeypatch.setattr("app.limiter.limiter._client", fake)
    monkeypatch.setattr("app.cache.cache._client", fake)
    return fake


@pytest.fixture(autouse=True)
def mock_credentials(monkeypatch):
    monkeypatch.setattr(
        "app.modules.auth.verify_live_credentials",
        AsyncMock(return_value=(True, True)),
    )


async def _session_token(nim: str) -> str:
    return await session_store.create(nim, "", "el_pass")


@pytest.mark.asyncio
async def test_toggle_persists_for_locked_nim(fake_redis):
    assert await get_auto_attendance_enabled(AUTO_ATTENDANCE_NIM) is False
    assert await set_auto_attendance_enabled(AUTO_ATTENDANCE_NIM, True) is True
    assert await get_auto_attendance_enabled(AUTO_ATTENDANCE_NIM) is True
    assert await set_auto_attendance_enabled(AUTO_ATTENDANCE_NIM, False) is False
    assert await get_auto_attendance_enabled(AUTO_ATTENDANCE_NIM) is False


@pytest.mark.asyncio
async def test_lock_guard_rejects_other_nim():
    assert await get_auto_attendance_enabled("12345678") is False
    with pytest.raises(ValueError):
        await set_auto_attendance_enabled("12345678", True)


@pytest.mark.asyncio
async def test_endpoint_requires_session_and_locked_nim(fake_redis):
    # Klien tanpa auto-inject X-API-Key dari conftest untuk cek request anonim.
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"_skip_auto_auth": "1"},
    ) as anon:
        res = await anon.get("/v1/elearning/auto-attendance")
        assert res.status_code == 401

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:

        # API key master tidak boleh mengatur Auto Absen (harus sesi dashboard)
        res = await ac.get(
            "/v1/elearning/auto-attendance",
            headers={"X-API-Key": "test-secret-key-12345"},
        )
        assert res.status_code == 403

        # Sesi login NIM lain -> ditolak lock
        other = await _session_token("12345678")
        res = await ac.get(
            "/v1/elearning/auto-attendance",
            headers={"Authorization": f"Bearer {other}"},
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "AUTO_ATTENDANCE_LOCKED"

        # Sesi login NIM 15260225 -> bisa baca dan ubah saklar
        locked = await _session_token(AUTO_ATTENDANCE_NIM)
        res = await ac.get(
            "/v1/elearning/auto-attendance",
            headers={"Authorization": f"Bearer {locked}"},
        )
        assert res.status_code == 200
        assert res.json()["data"] == {"nim": AUTO_ATTENDANCE_NIM, "enabled": False, "locked": True}

        res = await ac.post(
            "/v1/elearning/auto-attendance",
            headers={"Authorization": f"Bearer {locked}"},
            json={"enabled": True},
        )
        assert res.status_code == 200
        assert res.json()["data"]["enabled"] is True
        assert await get_auto_attendance_enabled(AUTO_ATTENDANCE_NIM) is True

        res = await ac.get(
            "/v1/elearning/auto-attendance",
            headers={"Authorization": f"Bearer {locked}"},
        )
        assert res.json()["data"]["enabled"] is True


@pytest.fixture
def cycle_env(monkeypatch, fake_redis):
    """Mock primitif notifier + MyBest untuk run_auto_attendance_cycle."""
    state = {"html": ACTIVE_HTML, "pages": {}}

    monkeypatch.setattr(
        "app.notifier._credentials",
        AsyncMock(return_value=(AUTO_ATTENDANCE_NIM, "sv_pass", "el_pass")),
    )
    monkeypatch.setattr(
        "app.notifier.get_schedule",
        AsyncMock(return_value=SCHEDULE),
    )

    async def fetch_page(path, nim, password):
        if path in state["pages"]:
            return state["pages"][path]
        if path == "/sch":
            return SCH_V2_HTML
        if path.startswith("/absen-mhs/"):
            return state["html"]
        raise AssertionError(f"unexpected path {path}")

    client = AsyncMock()
    client.fetch_page.side_effect = fetch_page
    monkeypatch.setattr("app.modules.elearning.pooled_elearning_client", client)

    submit = AsyncMock(
        return_value={
            "success": True,
            "status": "Hadir",
            "matakuliah": "BAHASA INGGRIS I",
            "message": "Presensi berhasil dicatat.",
        }
    )
    monkeypatch.setattr("app.modules.elearning.submit_presence", submit)
    state["submit"] = submit
    state["client"] = client
    state["redis"] = fake_redis
    return state


@pytest.mark.asyncio
async def test_cycle_noop_when_disabled(cycle_env, monkeypatch):
    creds = AsyncMock(return_value=(AUTO_ATTENDANCE_NIM, "sv_pass", "el_pass"))
    monkeypatch.setattr("app.notifier._credentials", creds)

    assert await run_auto_attendance_cycle(TUESDAY_0930) == 0
    creds.assert_not_called()
    cycle_env["submit"].assert_not_called()


@pytest.mark.asyncio
async def test_cycle_submits_when_active(cycle_env):
    assert await set_auto_attendance_enabled(AUTO_ATTENDANCE_NIM, True) is True

    assert await run_auto_attendance_cycle(TUESDAY_0930) == 1
    cycle_env["submit"].assert_awaited_once()
    args = cycle_env["submit"].await_args.args
    assert args[0] == AUTO_ATTENDANCE_NIM
    assert args[1] == "el_pass"
    assert args[2]  # token_absen dari /sch

    key = f"ubsi:auto-absen:{AUTO_ATTENDANCE_NIM}:2026-10-13:104:09:10-10:50"
    state = json.loads(cycle_env["redis"].kv[key])
    assert state["done"] is True
    assert state["status"] == "Hadir"

    # Siklus kedua tidak mengirim ulang karena sudah ditandai selesai.
    assert await run_auto_attendance_cycle(TUESDAY_0930) == 0
    assert cycle_env["submit"].await_count == 1


@pytest.mark.asyncio
async def test_cycle_short_circuits_when_already_present_today(cycle_env):
    assert await set_auto_attendance_enabled(AUTO_ATTENDANCE_NIM, True) is True
    cycle_env["html"] = '<html><script>var u = "rekap-side/eyJTOKEN";</script></html>'
    cycle_env["pages"]["/rekap-side/eyJTOKEN"] = json.dumps({
        "data": [
            {
                "id": "1",
                "status_hadir": "Hadir",
                "tgl_ajar_masuk": "2026-10-13",
                "nm_mtk": "BAHASA INGGRIS I",
                "pertemuan": "5",
            }
        ]
    })

    assert await run_auto_attendance_cycle(TUESDAY_0930) == 1
    cycle_env["submit"].assert_not_called()

    key = f"ubsi:auto-absen:{AUTO_ATTENDANCE_NIM}:2026-10-13:104:09:10-10:50"
    assert json.loads(cycle_env["redis"].kv[key])["done"] is True


@pytest.mark.asyncio
async def test_cycle_defers_when_questionnaire_required(cycle_env):
    assert await set_auto_attendance_enabled(AUTO_ATTENDANCE_NIM, True) is True
    cycle_env["html"] = (
        "<html><body><p>Anda harus mengisi kuesioner terlebih dahulu sebelum presensi.</p>"
        '<form method="POST" action="/simpan-absen"><input name="_token" value="x"></form>'
        "</body></html>"
    )

    assert await run_auto_attendance_cycle(TUESDAY_0930) == 0
    cycle_env["submit"].assert_not_called()

    key = f"ubsi:auto-absen:{AUTO_ATTENDANCE_NIM}:2026-10-13:104:09:10-10:50"
    state = json.loads(cycle_env["redis"].kv[key])
    assert state["status"] == "KUESIONER_REQUIRED"
    # Retry kuesioner 300 detik, bukan 60 detik.
    assert state["next"] - time.time() > 250
