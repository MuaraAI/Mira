"""Info repositori GitHub (rilis + kontributor) untuk halaman Tentang.

Diambil sekali oleh server dan di-cache Redis, jadi semua pengguna berbagi satu
kuota API publik GitHub milik VPS (bukan kuota bersama build Vercel). Bila GitHub
gagal, cached_endpoint menyajikan data bagus terakhir (LKG).
"""
import asyncio
from typing import Any

import httpx
from fastapi import APIRouter

from app.router_helper import cached_endpoint

router = APIRouter(prefix="/v1", tags=["GitHub"])

REPO_API = "https://api.github.com/repos/MuaraAI/Mira"
GITHUB_TTL_SECONDS = 600  # rilis baru tampil paling lambat 10 menit
_HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "mira-api"}


def _clean(text: str) -> str:
    return text.replace(" \u2014 ", ": ").replace("\u2014", ": ")


async def fetch_github_raw() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0, headers=_HEADERS) as client:
        rel, con = await asyncio.gather(
            client.get(f"{REPO_API}/releases", params={"per_page": 20}),
            client.get(f"{REPO_API}/contributors", params={"per_page": 30}),
        )
        rel.raise_for_status()
        con.raise_for_status()
        return {"releases": rel.json(), "contributors": con.json()}


def parse_github(raw: dict[str, Any]) -> dict[str, Any]:
    releases = [
        {
            "tag": r["tag_name"],
            "name": _clean(r.get("name") or r["tag_name"]),
            "url": r.get("html_url") or "",
            "published_at": r.get("published_at") or "",
            "body": _clean(r.get("body") or ""),
        }
        for r in raw.get("releases") or []
        if isinstance(r, dict) and r.get("tag_name") and not r.get("draft") and not r.get("prerelease")
    ]
    contributors = sorted(
        (
            {
                "login": c["login"],
                "avatar_url": c.get("avatar_url") or "",
                "profile_url": c.get("html_url") or "",
                "contributions": int(c.get("contributions") or 0),
            }
            for c in raw.get("contributors") or []
            if isinstance(c, dict) and c.get("type") == "User" and c.get("login") and (c.get("contributions") or 0) > 0
        ),
        key=lambda c: -c["contributions"],
    )
    return {"releases": releases, "contributors": contributors}


@router.get("/github")
async def get_github_info():
    """Rilis dan kontributor repo MuaraAI/Mira. Publik, cache 10 menit + fallback data terakhir."""
    return await cached_endpoint(
        module="github",
        name="repo",
        fetch=fetch_github_raw,
        parse=parse_github,
        ttl=GITHUB_TTL_SECONDS,
        cache_params={},
    )
