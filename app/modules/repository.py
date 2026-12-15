import asyncio
import logging
import re
import urllib.parse
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from scrapling.fetchers import Fetcher
from scrapling.parser import Adaptor

from app.config import settings
from app.envelope import error_response
from app.router_helper import cached_endpoint
from app.proxy import get_proxy

logger = logging.getLogger("app.repository")
router = APIRouter(prefix="/v1/repository", tags=["repository"])

def parse_repository_items(html: str) -> list[dict[str, Any]]:
    """Item publikasi dari halaman repository kampus.

    Situs live (2026) tidak lagi memakai markup EPrints `ep_view_blurb`:
    beranda memakai wrapper `lecturers1-item-wrapper`/`news-content-holder`
    dan hasil pencarian `/repo/cari` memakai `<li>` + `latest-research-content`.
    Parser lama jatuh ke fallback semua link `/repo/` sehingga facet bidang
    ilmu ("... 1968738x hits") ikut terambil sebagai item. Item hanya diambil
    dari blok item yang href-nya berpola `/repo/<id>/`.
    """
    page = Adaptor(html)
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _absolute(href: str) -> str:
        return href if href.startswith("http") else f"https://repository.bsi.ac.id{href}"

    def _add(href: str, title: str, year: Any = None) -> None:
        href = href.strip()
        title = " ".join(title.split()).strip()
        url = _absolute(href)
        m_id = re.search(r"/repo/(\d+)/", url) or re.search(r"/(?:viewitem|id/eprint)/(\d+)", url)
        if not href or not title or len(title) <= 5 or url in seen_urls or not m_id:
            return
        seen_urls.add(url)
        items.append({"id": m_id.group(1), "title": title, "url": url, "year": year})

    # Markup EPrints legacy (snapshot lama tetap didukung).
    for el in page.css("div.ep_view_blurb, p.ep_view_blurb, div.ep_search_results"):
        m_year = re.search(r"\((\d{4})\)", el.text)
        year = int(m_year.group(1)) if m_year else None
        for a in el.css("a"):
            _add(a.attrib.get("href", ""), a.text, year)

    # Blok item live: <li> hasil cari dan wrapper item di beranda.
    for block in page.css("li, div.single-item"):
        links: list[tuple[str, str]] = []
        for a in block.css("a"):
            href = (a.attrib.get("href") or "").strip()
            url = _absolute(href)
            if href and re.search(r"/repo/\d+/", url):
                links.append((url, " ".join((a.text or "").split()).strip()))
        if not links:
            continue
        counts: dict[str, int] = {}
        for url, _t in links:
            counts[url] = counts.get(url, 0) + 1
        main_url = max(counts.items(), key=lambda kv: kv[1])[0]
        if main_url in seen_urls:
            continue
        titles = [t for u, t in links if u == main_url and t]
        if not titles:
            continue
        title = max(titles, key=len)
        if "hits" in title.lower():
            continue
        m_year = re.search(r"\((\d{4})\)", block.text)
        _add(main_url, title, int(m_year.group(1)) if m_year else None)

    return items

class RepositoryClient:
    BASE_URL = "https://repository.bsi.ac.id"

    def fetch_recent(self) -> str:
        url = f"{self.BASE_URL}/"
        try:
            res = Fetcher.get(url, timeout=30, impersonate="chrome", proxy=get_proxy())
            if res.status == 200:
                body = res.body if isinstance(res.body, bytes) else str(res.body).encode("utf-8")
                return body.decode("utf-8", "ignore")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message=f"Status {res.status}", module="repository")
            )
        except Exception as e:
            if isinstance(e, HTTPException):
                raise e
            logger.warning("Gagal mengambil repositori terbaru: %s", e)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message="Layanan repository kampus sedang mengalami gangguan atau timeout", module="repository")
            )

    def fetch_search(self, q: str) -> str:
        safe_q = urllib.parse.quote_plus(q)
        urls = [
            f"{self.BASE_URL}/repo/cari?q={safe_q}",
            f"{self.BASE_URL}/cgi/search/simple?q={safe_q}",
            f"{self.BASE_URL}/index.php/repo/search?q={safe_q}",
        ]
        last_status: Any = None
        for url in urls:
            try:
                res = Fetcher.get(url, timeout=30, impersonate="chrome", proxy=get_proxy())
            except Exception as e:
                logger.warning("Gagal mencari di repositori (%s): %s", url, e)
                continue
            if res.status == 200:
                body = res.body if isinstance(res.body, bytes) else str(res.body).encode("utf-8")
                return body.decode("utf-8", "ignore")
            last_status = res.status
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_ERROR",
                message=f"Repository search error (status terakhir {last_status})",
                module="repository",
            ),
        )

repository_client = RepositoryClient()

@router.get("/recent")
async def get_recent_repository():
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="repository",
        name="recent",
        fetch=lambda: loop.run_in_executor(None, repository_client.fetch_recent),
        parse=parse_repository_items,
        ttl=settings.TTL_LIBRARY,
    )

@router.get("/search")
async def search_repository(q: str = Query(..., min_length=1, max_length=100, description="Kata kunci pencarian")):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="repository",
        name="search",
        fetch=lambda: loop.run_in_executor(None, repository_client.fetch_search, q),
        parse=parse_repository_items,
        ttl=settings.TTL_LIBRARY,
        cache_params={"q": q},
    )
