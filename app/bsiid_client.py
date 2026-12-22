"""Klien HTTP BSI.ID E-KTM: login otomatis, CSRF, cookie terenkripsi, re-login.

Hanya endpoint baca (GET) yang dipakai setelah login; POST hanya untuk login
(`auth/login_v2ok`, fallback `auth/login` + `auth/login_front`).
"""
from __future__ import annotations

import logging
import re
from typing import Optional

import httpx

from app.account_links import mark_needs_relink
from app.campus_session_store import drop_cookies, load_cookies, store_cookies
from app.config import settings

logger = logging.getLogger("app.bsiid_client")

BSIID_SESSION_TTL_SECONDS = 7200
_CSRF_RE = re.compile(r'name=["\']csrf_test_name["\'][^>]*value=["\']([^"\']+)["\']', re.I)
_CAPTCHA_RE = re.compile(r"Berapa\s+hasil\s+dari\s*(\d+)\s*\+\s*(\d+)", re.I)


class BsiidError(Exception):
    """Gangguan upstream/format BSI.ID (bukan masalah kredensial)."""


class BsiidAuthError(BsiidError):
    """Kredensial BSI.ID ditolak."""


class BsiidRelinkRequired(BsiidError):
    """Sesi mati dan login ulang gagal; user harus menautkan ulang."""


def extract_csrf(html: str) -> Optional[str]:
    m = _CSRF_RE.search(html or "")
    return m.group(1) if m else None


def solve_captcha(html: str) -> Optional[int]:
    m = _CAPTCHA_RE.search(html or "")
    return int(m.group(1)) + int(m.group(2)) if m else None


_AUTH_MARKERS = (
    "DATA PRIBADI",
    "Riwayat Pembayaran",
    "Riwayat Bayar Angsuran",
    "menu-bayar-",
    "/auth/logout",
    "Khusus Mahasiswa Penerima KIP",
    "bsipay_main/inboxnya",
)


def _looks_like_login(html: str) -> bool:
    text = (html or "").strip()
    if not text:
        return True
    # Halaman privat sering tetap menyertakan modal login tersembunyi;
    # penanda area terautentikasi menang atas keberadaan input password.
    if any(marker in text for marker in _AUTH_MARKERS):
        return False
    low = text.lower()
    return 'name="password"' in low and ("login bsi.id" in low or "login ektm" in low)


class BsiidClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        ua: Optional[str] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        base = base_url or settings.BSIID_BASE_URL
        self.base_url = base.rstrip("/") + "/"
        self.ua = ua or settings.BSIID_WEBVIEW_UA
        self.transport = transport

    def _abs(self, path: str) -> str:
        return self.base_url + path.lstrip("/")

    def _client(self, cookies: Optional[dict[str, str]] = None) -> httpx.AsyncClient:
        headers = {
            "User-Agent": self.ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": self._abs("myktm/index"),
        }
        return httpx.AsyncClient(
            headers=headers,
            cookies=cookies or None,
            timeout=15.0,
            follow_redirects=True,
            transport=self.transport,
        )

    async def _profile_ok(self, client: httpx.AsyncClient) -> bool:
        try:
            res = await client.get(self._abs("mahasiswa/profile"))
        except httpx.HTTPError:
            return False
        if res.status_code != 200:
            return False
        html = res.text or ""
        if _looks_like_login(html):
            return False
        return "DATA PRIBADI" in html or "Nomor Induk" in html

    async def login(self, nim: str, password: str) -> bool:
        """Login ke BSI.ID. Raise BsiidAuthError bila kredensial ditolak."""
        try:
            async with self._client() as client:
                root = await client.get(self._abs(""))
                csrf = extract_csrf(root.text)
                if not csrf:
                    raise BsiidError("Token CSRF BSI.ID tidak ditemukan di halaman login")
                res = await client.post(
                    self._abs("auth/login_v2ok"),
                    data={
                        "csrf_test_name": csrf,
                        "username": nim,
                        "password": password,
                        "submit": "LOGIN",
                    },
                )
                ok = res.status_code < 400 and await self._profile_ok(client)

                if not ok:
                    ok = await self._login_with_captcha(client, nim, password)

                if not ok:
                    raise BsiidAuthError("Kredensial BSI.ID ditolak")

                cookies = {c.name: c.value for c in client.cookies.jar}
                store_cookies("bsiid", nim, cookies, ttl=BSIID_SESSION_TTL_SECONDS)
                return True
        except httpx.HTTPError as err:
            raise BsiidError(f"BSI.ID tidak bisa dihubungi: {type(err).__name__}") from err

    async def _login_with_captcha(self, client: httpx.AsyncClient, nim: str, password: str) -> bool:
        page = await client.get(self._abs("auth/login"))
        csrf = extract_csrf(page.text)
        if not csrf:
            return False
        res = await client.post(
            self._abs("auth/login"),
            data={
                "csrf_test_name": csrf,
                "username": nim,
                "password": password,
                "submit": "LOGIN",
            },
        )
        challenge = res.text or ""
        kode = solve_captcha(challenge)
        csrf2 = extract_csrf(challenge) or csrf
        if kode is None:
            front = await client.get(self._abs("auth/login_front"))
            challenge = front.text or ""
            kode = solve_captcha(challenge)
            csrf2 = extract_csrf(challenge) or csrf2
        if kode is None:
            return False
        res = await client.post(
            self._abs("auth/login_front"),
            data={
                "csrf_test_name": csrf2,
                "username": nim,
                "password": password,
                "kodenya": str(kode),
                "submit": "LOGIN",
            },
        )
        return res.status_code < 400 and await self._profile_ok(client)

    async def fetch_page(self, nim: str, password: str, path: str) -> str:
        """GET satu halaman privat. Re-login sekali bila sesi mati, lalu retry."""
        cookies = load_cookies("bsiid", nim)
        if not cookies:
            await self.login(nim, password)
            cookies = load_cookies("bsiid", nim) or {}
            if not cookies:
                await mark_needs_relink(nim, "bsiid")
                raise BsiidRelinkRequired("Sesi BSI.ID gagal disimpan")

        for attempt in range(2):
            try:
                async with self._client(cookies=cookies) as client:
                    res = await client.get(self._abs(path))
            except httpx.HTTPError as err:
                raise BsiidError(f"BSI.ID tidak bisa dihubungi: {type(err).__name__}") from err
            if res.status_code >= 400:
                raise BsiidError(f"BSI.ID membalas HTTP {res.status_code}")
            html = res.text or ""
            if not _looks_like_login(html):
                return html
            if attempt == 0:
                drop_cookies("bsiid", nim)
                try:
                    await self.login(nim, password)
                except BsiidAuthError as err:
                    await mark_needs_relink(nim, "bsiid")
                    raise BsiidRelinkRequired(
                        "Sesi BSI.ID berakhir dan kredensial tersimpan ditolak. Tautkan ulang akun BSI.ID."
                    ) from err
                except BsiidError:
                    raise
                cookies = load_cookies("bsiid", nim) or {}
                continue
            await mark_needs_relink(nim, "bsiid")
            raise BsiidRelinkRequired(
                "Sesi BSI.ID tetap tidak valid setelah login ulang. Tautkan ulang akun BSI.ID."
            )
        raise BsiidError("Gagal mengambil halaman BSI.ID")

    async def fetch_pages(self, nim: str, password: str, paths: list[str]) -> list[str]:
        return [await self.fetch_page(nim, password, path) for path in paths]


bsiid_client = BsiidClient()
