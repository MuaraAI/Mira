from pathlib import Path

import httpx
import pytest

from app import bsiid_client as client_mod
from app.bsiid_client import (
    BsiidAuthError,
    BsiidClient,
    BsiidError,
    BsiidRelinkRequired,
    extract_csrf,
    solve_captcha,
)

FIXTURES = Path(__file__).parent / "fixtures"
PROFILE_HTML = (FIXTURES / "bsiid_profile.html").read_text(encoding="utf-8")
PAYMENTS_HTML = (FIXTURES / "bsiid_payments.html").read_text(encoding="utf-8")
ROOT_HTML = '<html><form><input type="hidden" name="csrf_test_name" value="csrf-1"></form></html>'
CAPTCHA_HTML = (
    '<html><form action="auth/login_front">'
    '<input type="hidden" name="csrf_test_name" value="csrf-2">'
    "Berapa hasil dari 4 + 6 ?"
    '<input name="kodenya" type="name">'
    "</form></html>"
)


@pytest.fixture
def fake_store(monkeypatch):
    store: dict[tuple[str, str], dict[str, str]] = {}
    relinked: list[tuple[str, str]] = []

    def store_cookies(module, nim, cookies, ttl=7200):
        store[(module, nim)] = dict(cookies)

    def load_cookies(module, nim):
        return dict(store[(module, nim)]) if (module, nim) in store else None

    def drop_cookies(module, nim):
        store.pop((module, nim), None)

    async def mark_needs_relink(nim, provider):
        relinked.append((nim, provider))

    monkeypatch.setattr(client_mod, "store_cookies", store_cookies)
    monkeypatch.setattr(client_mod, "load_cookies", load_cookies)
    monkeypatch.setattr(client_mod, "drop_cookies", drop_cookies)
    monkeypatch.setattr(client_mod, "mark_needs_relink", mark_needs_relink)
    return store, relinked


def test_extract_csrf_and_solve_captcha():
    assert extract_csrf(ROOT_HTML) == "csrf-1"
    assert solve_captcha(CAPTCHA_HTML) == 10
    assert solve_captcha("<html></html>") is None


@pytest.mark.asyncio
async def test_login_v2ok_success_stores_cookies(fake_store):
    store, relinked = fake_store
    calls: list[tuple[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.url.path == "/ubsi/":
            return httpx.Response(200, text=ROOT_HTML)
        if request.url.path == "/ubsi/auth/login_v2ok":
            assert request.content.decode().find("username=12345678") >= 0
            return httpx.Response(
                200, text="", headers={"set-cookie": "ektmmyid_=sesi-abc; Path=/; HttpOnly"}
            )
        if request.url.path == "/ubsi/mahasiswa/profile":
            return httpx.Response(200, text=PROFILE_HTML)
        return httpx.Response(404)

    client = BsiidClient(transport=httpx.MockTransport(handler))
    assert await client.login("12345678", "rahasia") is True
    assert store[("bsiid", "12345678")] == {"ektmmyid_": "sesi-abc"}
    assert relinked == []
    assert all(method != "POST" or path in ("/ubsi/auth/login_v2ok", "/ubsi/auth/login", "/ubsi/auth/login_front") for method, path in calls)


@pytest.mark.asyncio
async def test_login_falls_back_to_captcha_when_v2ok_rejected(fake_store):
    store, _ = fake_store
    posted_kodenya: list[str] = []
    state = {"profile_calls": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ubsi/":
            return httpx.Response(200, text=ROOT_HTML)
        if request.url.path == "/ubsi/auth/login_v2ok":
            return httpx.Response(200, text="")
        if request.url.path == "/ubsi/mahasiswa/profile":
            state["profile_calls"] += 1
            # Percobaan pertama lewat login_v2ok belum terautentikasi.
            if state["profile_calls"] == 1:
                return httpx.Response(200, text='<input name="password"><h1>LOGIN BSI.ID</h1>')
            return httpx.Response(200, text=PROFILE_HTML)
        if request.url.path == "/ubsi/auth/login":
            if request.method == "GET":
                return httpx.Response(200, text=CAPTCHA_HTML)
            return httpx.Response(200, text=CAPTCHA_HTML)
        if request.url.path == "/ubsi/auth/login_front":
            body = request.content.decode()
            k = body.split("kodenya=")[1].split("&")[0]
            posted_kodenya.append(k)
            return httpx.Response(
                200, text="", headers={"set-cookie": "ektmmyid_=sesi-captcha; Path=/; HttpOnly"}
            )
        return httpx.Response(404)

    client = BsiidClient(transport=httpx.MockTransport(handler))
    assert await client.login("12345678", "rahasia") is True
    assert posted_kodenya == ["10"]
    assert store[("bsiid", "12345678")]["ektmmyid_"] == "sesi-captcha"


@pytest.mark.asyncio
async def test_login_rejected_raises_auth_error(fake_store):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ubsi/":
            return httpx.Response(200, text=ROOT_HTML)
        if request.url.path == "/ubsi/auth/login_v2ok":
            return httpx.Response(200, text="")
        if request.url.path == "/ubsi/mahasiswa/profile":
            return httpx.Response(200, text='<input name="password"><h1>LOGIN BSI.ID</h1>')
        if request.url.path in ("/ubsi/auth/login", "/ubsi/auth/login_front"):
            return httpx.Response(200, text='<input name="password"><h1>LOGIN BSI.ID</h1>')
        return httpx.Response(404)

    client = BsiidClient(transport=httpx.MockTransport(handler))
    with pytest.raises(BsiidAuthError):
        await client.login("12345678", "salah")


@pytest.mark.asyncio
async def test_fetch_page_relogins_once_on_dead_session(fake_store):
    store, relinked = fake_store
    store[("bsiid", "12345678")] = {"ektmmyid_": "lama"}
    login_posts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_posts
        path = request.url.path
        if path == "/ubsi/mahasiswa/riwayat_bayar":
            # Request pertama pakai cookie lama -> halaman login.
            if request.headers.get("cookie", "").find("ektmmyid_=baru") < 0:
                return httpx.Response(200, text='<input name="password"><h1>LOGIN BSI.ID</h1>')
            return httpx.Response(200, text=PAYMENTS_HTML)
        if path == "/ubsi/":
            return httpx.Response(200, text=ROOT_HTML)
        if path == "/ubsi/auth/login_v2ok":
            login_posts += 1
            return httpx.Response(
                200, text="", headers={"set-cookie": "ektmmyid_=baru; Path=/; HttpOnly"}
            )
        if path == "/ubsi/mahasiswa/profile":
            return httpx.Response(200, text=PROFILE_HTML)
        return httpx.Response(404)

    client = BsiidClient(transport=httpx.MockTransport(handler))
    html = await client.fetch_page("12345678", "rahasia", "/mahasiswa/riwayat_bayar")
    assert "Riwayat Pembayaran" in html
    assert login_posts == 1
    assert relinked == []


@pytest.mark.asyncio
async def test_fetch_page_marks_needs_relink_when_relogin_fails(fake_store):
    _store, relinked = fake_store
    _store[("bsiid", "12345678")] = {"ektmmyid_": "lama"}

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/ubsi/mahasiswa/riwayat_bayar":
            return httpx.Response(200, text='<input name="password"><h1>LOGIN BSI.ID</h1>')
        if path == "/ubsi/":
            return httpx.Response(200, text=ROOT_HTML)
        if path in ("/ubsi/auth/login_v2ok", "/ubsi/auth/login", "/ubsi/auth/login_front"):
            return httpx.Response(200, text="")
        if path == "/ubsi/mahasiswa/profile":
            return httpx.Response(200, text='<input name="password"><h1>LOGIN BSI.ID</h1>')
        return httpx.Response(404)

    client = BsiidClient(transport=httpx.MockTransport(handler))
    with pytest.raises(BsiidRelinkRequired):
        await client.fetch_page("12345678", "rahasia", "/mahasiswa/riwayat_bayar")
    assert relinked == [("12345678", "bsiid")]


@pytest.mark.asyncio
async def test_fetch_page_http_error_raises_upstream_error(fake_store):
    _store, _ = fake_store
    _store[("bsiid", "12345678")] = {"ektmmyid_": "ada"}

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="error")

    client = BsiidClient(transport=httpx.MockTransport(handler))
    with pytest.raises(BsiidError):
        await client.fetch_page("12345678", "rahasia", "/mahasiswa/profile")
