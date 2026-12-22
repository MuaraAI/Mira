import asyncio
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.account_links import init_account_links_db, set_link
from app.bsiid_client import BsiidRelinkRequired
from app.cache import cache
from app.config import settings
from app.main import app
from app.bsiid_client import bsiid_client

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


PROFILE = load("bsiid_profile.html")
BILLING = load("bsiid_billing.html")
KIP = load("bsiid_kip.html")
PAYMENTS = load("bsiid_payments.html")
FEES = load("bsiid_fees.html")
WALLET = load("bsiid_wallet.html")
INBOX = load("bsiid_inbox.html")


class FakeRedis:
    async def get(self, *args, **kwargs):
        return None

    async def set(self, *args, **kwargs):
        return True

    async def delete(self, *args, **kwargs):
        return 1


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SQLITE_DB_PATH", str(tmp_path / "accounts.sqlite3"))
    monkeypatch.setattr(settings, "BSIID_ENABLED", True)
    asyncio.run(init_account_links_db())

    store: dict = {}

    async def get_fresh(key):
        return store.get(key)

    async def get_lgg(key):
        return None

    async def set_(key, payload, ttl=None):
        store[key] = payload

    async def get_client():
        return FakeRedis()

    monkeypatch.setattr(cache, "get_fresh", get_fresh)
    monkeypatch.setattr(cache, "get_lgg", get_lgg)
    monkeypatch.setattr(cache, "set", set_)
    monkeypatch.setattr(cache, "get_client", get_client)

    users = {"sesi-a": "11111111", "sesi-b": "22222222"}

    async def resolve(token):
        nim = users.get(token)
        if not nim:
            return None
        return {"nim": nim, "studentv2_pass": "", "elearning_pass": "x", "expires_in": 600}

    monkeypatch.setattr("app.session_store.session_store.resolve", resolve)
    yield store


def _client(token: str = "sesi-a") -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"_skip_auto_auth": "1", "Authorization": f"Bearer {token}"},
    )


def _fake_fetch(calls: list[str] | None = None):
    async def fetch_page(nim, password, path):
        if calls is not None:
            calls.append(path)
        if path == "mahasiswa/profile":
            return PROFILE.replace("12345678", nim)
        return {
            "mahasiswa/bsipay_main/baku_kuliah_v2": BILLING,
            "mahasiswa/bsipay_main/baku_kip": KIP,
            "mahasiswa/riwayat_bayar": PAYMENTS,
            "mahasiswa/bsipay/info_bayar": FEES,
            "bsipay_main": WALLET,
            "bsipay_main/inboxnya": INBOX,
        }[path]

    return fetch_page


@pytest.mark.asyncio
async def test_feature_flag_off_returns_503(monkeypatch):
    monkeypatch.setattr(settings, "BSIID_ENABLED", False)
    async with _client() as ac:
        res = await ac.get("/v1/bsiid/profile")
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "FEATURE_DISABLED"


@pytest.mark.asyncio
async def test_unlinked_returns_409(monkeypatch):
    monkeypatch.setattr(bsiid_client, "fetch_page", _fake_fetch())
    async with _client() as ac:
        res = await ac.get("/v1/bsiid/profile")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "BSIID_LINK_REQUIRED"


@pytest.mark.asyncio
async def test_needs_relink_returns_409(monkeypatch):
    await set_link("11111111", "bsiid", kind="password", secret="secret", status="needs_relink")
    monkeypatch.setattr(bsiid_client, "fetch_page", _fake_fetch())
    async with _client() as ac:
        res = await ac.get("/v1/bsiid/profile")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "BSIID_RELINK_REQUIRED"


@pytest.mark.asyncio
async def test_profile_endpoint_envelope(monkeypatch):
    await set_link("11111111", "bsiid", kind="password", secret="secret", status="linked")
    monkeypatch.setattr(bsiid_client, "fetch_page", _fake_fetch())
    async with _client() as ac:
        res = await ac.get("/v1/bsiid/profile")
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    data = body["data"]
    assert data["nim"] == "11111111"
    assert data["kampus"] == "UBSI Contoh"
    assert data["pengumuman"][0]["judul"].startswith("Pendaftaran Bimbingan")


@pytest.mark.asyncio
async def test_billing_payments_fees_wallet_endpoints(monkeypatch):
    await set_link("11111111", "bsiid", kind="password", secret="secret", status="linked")
    monkeypatch.setattr(bsiid_client, "fetch_page", _fake_fetch())
    async with _client() as ac:
        billing = (await ac.get("/v1/bsiid/billing")).json()["data"]
        payments = (await ac.get("/v1/bsiid/payments")).json()["data"]
        fees = (await ac.get("/v1/bsiid/fees")).json()["data"]
        wallet = (await ac.get("/v1/bsiid/wallet")).json()["data"]

    assert billing["saldo_ubsi"] == 1
    assert len(billing["angsuran"]) == 3
    assert billing["kip"]["total"] == 1

    assert len(payments["items"]) == 2
    assert payments["items"][0]["order_id"] == "111111111234567850001"

    assert len(fees["kategori"]) == 10
    open_slugs = [k["slug"] for k in fees["kategori"] if k["status"] == "BUKA"]
    assert open_slugs == ["wisuda", "admin-jaket-kip"]

    assert wallet["saldo_ubsi"] == 1
    assert wallet["motionpay"] == {"registered": False, "saldo": None}
    assert wallet["inbox"][0]["tanggal"] == "2022-09-27"


@pytest.mark.asyncio
async def test_cache_is_scoped_per_nim(monkeypatch):
    await set_link("11111111", "bsiid", kind="password", secret="secret", status="linked")
    await set_link("22222222", "bsiid", kind="password", secret="secret", status="linked")
    monkeypatch.setattr(bsiid_client, "fetch_page", _fake_fetch())
    async with _client("sesi-a") as ac_a, _client("sesi-b") as ac_b:
        a = (await ac_a.get("/v1/bsiid/profile")).json()["data"]
        b = (await ac_b.get("/v1/bsiid/profile")).json()["data"]
    assert a["nim"] == "11111111"
    assert b["nim"] == "22222222"


@pytest.mark.asyncio
async def test_dead_session_maps_to_relink_409(monkeypatch):
    await set_link("11111111", "bsiid", kind="password", secret="secret", status="linked")

    async def dead_fetch(nim, password, path):
        raise BsiidRelinkRequired("sesi mati")

    monkeypatch.setattr(bsiid_client, "fetch_page", dead_fetch)
    async with _client() as ac:
        res = await ac.get("/v1/bsiid/payments")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "BSIID_RELINK_REQUIRED"


@pytest.mark.asyncio
async def test_capabilities_reports_bsiid_beta():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        res = await ac.get("/v1/capabilities")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["bsiid"] == {"enabled": True, "beta": True}
    assert "siakad" in data
