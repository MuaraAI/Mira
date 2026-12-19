import asyncio
import html
import json
import logging
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any, Optional

import httpx
from fastapi import APIRouter, HTTPException, Path, Query, Request, status
from scrapling.fetchers import Fetcher
from scrapling.parser import Adaptor

from app.config import settings
from app.envelope import success_response, error_response
from app.cache import cache
from app.router_helper import cached_endpoint
from app.proxy import get_proxy
from app.session_store import session_store
from app.modules.studentv2 import parse_announcements, parse_schedule, studentv2_client
from app.channels_db import list_active_by_category


def _upstream_block_reason(nim: str) -> Optional[str]:
    """Alasan upstream menolak login untuk NIM ini (captcha/throttle), atau None."""
    from app.upstream_session import block_reason

    for module in ("studentv2", "elearning"):
        reason = block_reason(module, nim)
        if reason:
            return reason
    return None

logger = logging.getLogger("app.notifications")

# Pengingat H-1 (WIB): kirim pertama 19:00, reminder 21:00. Tambah jam di sini bila perlu.
H1_REMINDER_HOURS = (19, 21)

# Batas waktu satu kategori notifikasi. Loop per-NIM bersifat sekuensial dan tiap
# fetch upstream bisa 25 detik; tanpa batas ini satu NIM bermasalah menahan
# seluruh siklus sampai worker berikutnya menumpuk.
NOTIFY_CATEGORY_TIMEOUT = 180


def _h1_slot(now: Optional[datetime] = None) -> Optional[int]:
    """Slot pengingat H-1 yang sudah aktif (WIB). None = di luar jam pengingat."""
    from zoneinfo import ZoneInfo

    current = now or datetime.now(ZoneInfo("Asia/Jakarta"))
    eligible = [h for h in H1_REMINDER_HOURS if current.hour >= h]
    return eligible[-1] if eligible else None

# MyBest menulis tanggal ringkas ("25 Sep 2026") dan lengkap ("25 September 2026").
_ID_MONTHS = {
    "januari": 1, "jan": 1,
    "februari": 2, "feb": 2, "pebruari": 2,
    "maret": 3, "mar": 3,
    "april": 4, "apr": 4,
    "mei": 5,
    "juni": 6, "jun": 6,
    "juli": 7, "jul": 7,
    "agustus": 8, "agu": 8, "agt": 8, "agus": 8,
    "september": 9, "sep": 9, "sept": 9,
    "oktober": 10, "okt": 10,
    "november": 11, "nov": 11, "nopember": 11,
    "desember": 12, "des": 12,
}


def _parse_indonesian_date(raw: Optional[str]) -> Optional[date]:
    """Parse format tanggal Indonesia seperti '10 November 2026 - 10 November 2026'."""
    if not raw:
        return None
    first = raw.split("-")[0].strip()
    m = re.match(r"(\d{1,2})\s+([a-zA-Z]+)\s+(\d{4})", first)
    if not m:
        return None
    day, month_str, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
    month = _ID_MONTHS.get(month_str)
    if not month:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None

router = APIRouter(prefix="/v1/news", tags=["news"])

def clean_html_text(raw: str) -> str:
    """Strip tags and decode every HTML entity, including numeric entities."""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return " ".join(text.split()).strip()


def _embedded_author(p: dict[str, Any]) -> tuple[str, str]:
    authors = ((p.get("_embedded") or {}).get("author") or [])
    if authors and isinstance(authors[0], dict) and authors[0].get("name"):
        return clean_html_text(str(authors[0]["name"])), "embedded"
    return "Redaksi", "fallback"


def _embedded_terms(p: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {"categories": [], "tags": []}
    seen: dict[str, set[Any]] = {"categories": set(), "tags": set()}
    for group in ((p.get("_embedded") or {}).get("wp:term") or []):
        for term in group or []:
            if not isinstance(term, dict):
                continue
            taxonomy = term.get("taxonomy")
            key = "categories" if taxonomy == "category" else "tags" if taxonomy == "post_tag" else None
            if not key:
                continue
            term_id = term.get("id")
            if term_id in seen[key]:
                continue
            seen[key].add(term_id)
            grouped[key].append({
                "id": term_id,
                "name": clean_html_text(str(term.get("name") or "")),
                "slug": term.get("slug"),
                "link": term.get("link"),
            })
    return grouped


def _featured_image(p: dict[str, Any]) -> Optional[str]:
    media = ((p.get("_embedded") or {}).get("wp:featuredmedia") or [])
    if media and isinstance(media[0], dict):
        return media[0].get("source_url")
    return None


def _post_base(p: dict[str, Any], include_content: bool = False) -> dict[str, Any]:
    author, author_source = _embedded_author(p)
    result: dict[str, Any] = {
        "id": str(p.get("id", "")),
        "title": clean_html_text(((p.get("title") or {}).get("rendered") or "")),
        "slug": p.get("slug"),
        "date": p.get("date"),
        "date_gmt": p.get("date_gmt"),
        "modified": p.get("modified"),
        "link": p.get("link", ""),
        "status": p.get("status"),
        "type": p.get("type"),
        "sticky": bool(p.get("sticky")),
        "author": author,
        "author_id": p.get("author"),
        "author_source": author_source,
        "featured_image": _featured_image(p),
        "featured_media_id": p.get("featured_media"),
        "excerpt": clean_html_text(((p.get("excerpt") or {}).get("rendered") or "")),
    }
    result.update(_embedded_terms(p))
    if include_content:
        result["content"] = ((p.get("content") or {}).get("rendered") or "")
    return result


def parse_wp_posts(raw_posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_post_base(p) for p in raw_posts]


def parse_wp_post_detail(p: dict[str, Any]) -> dict[str, Any]:
    result = _post_base(p, include_content=True)
    if result["author_source"] == "fallback" and p.get("_author_fallback"):
        result["author"] = p["_author_fallback"]
        result["author_source"] = "html"
        if p.get("_author_url"):
            result["author_url"] = p["_author_url"]
    return result


def parse_post_html_author(raw_html: str) -> tuple[Optional[str], Optional[str]]:
    """Ambil author dari halaman artikel saat embedded REST author invalid."""
    if not raw_html:
        return None, None
    page = Adaptor(raw_html)
    name = None
    author_url = None
    for node in page.css(".post-author-name"):
        text = clean_html_text(node.get_all_text())
        if text:
            name = re.sub(r"^By\s+", "", text, flags=re.I).strip()
            break
    if not name:
        m = re.search(r'"author"\s*:\s*\{[^{}]*?"name"\s*:\s*"([^"]+)"', raw_html, re.S)
        if m:
            name = clean_html_text(m.group(1)) or None
    if not name:
        m = re.search(r'<meta[^>]+name=["\']author["\'][^>]+content=["\']([^"\']+)', raw_html, re.I)
        if m:
            name = clean_html_text(m.group(1)) or None
    for node in page.css(".post-author-url"):
        href = (node.attrib.get("href") or "").strip()
        if href:
            author_url = href
            break
    if not author_url:
        m = re.search(r'"author"\s*:\s*\{[^{}]*?"url"\s*:\s*"([^"]+)"', raw_html, re.S)
        if m:
            author_url = m.group(1)
    return name, author_url


def parse_posts_page(payload: dict[str, Any]) -> dict[str, Any]:
    raw_items = payload.get("items") or []
    items = parse_wp_posts(raw_items)
    page = int(payload.get("page") or 1)
    per_page = int(payload.get("per_page") or len(items) or 10)
    total = int(payload.get("total") or len(items))
    total_pages = int(payload.get("total_pages") or 0)
    if not total_pages and total:
        total_pages = (total + per_page - 1) // per_page
    return {
        "items": items,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
            "has_more": page < total_pages,
        },
    }


def parse_terms_page(payload: dict[str, Any]) -> dict[str, Any]:
    raw_items = payload.get("items") or []
    items = []
    for term in raw_items:
        if not isinstance(term, dict):
            continue
        items.append({
            "id": term.get("id"),
            "name": clean_html_text(str(term.get("name") or "")),
            "slug": term.get("slug"),
            "count": term.get("count"),
            "link": term.get("link"),
            "parent": term.get("parent"),
            "taxonomy": term.get("taxonomy"),
        })
    page = int(payload.get("page") or 1)
    per_page = int(payload.get("per_page") or len(items) or 10)
    total = int(payload.get("total") or len(items))
    total_pages = int(payload.get("total_pages") or 0)
    if not total_pages and total:
        total_pages = (total + per_page - 1) // per_page
    return {
        "items": items,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
            "has_more": page < total_pages,
        },
    }


class NewsClient:
    BASE_URL = "https://news.bsi.ac.id/wp-json/wp/v2"
    LIST_FIELDS = (
        "id,date,date_gmt,modified,slug,link,title,excerpt,author,categories,tags,"
        "featured_media,sticky,status,type,_links,_embedded"
    )

    @staticmethod
    def _decode_json(res: Any) -> Any:
        if hasattr(res, "json") and callable(res.json):
            return res.json()
        raw = res.body.decode("utf-8", "ignore") if isinstance(res.body, bytes) else str(res.body)
        return json.loads(raw)

    @staticmethod
    def _headers(res: Any) -> dict[str, str]:
        raw = getattr(res, "headers", {}) or {}
        try:
            return {str(k).lower(): str(v) for k, v in dict(raw).items()}
        except Exception:
            return {}

    def _request_json(self, path: str, params: Optional[dict[str, Any]] = None) -> tuple[Any, dict[str, str]]:
        query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = f"{self.BASE_URL}{path}" + (f"?{query}" if query else "")
        try:
            res = Fetcher.get(url, timeout=20, impersonate="chrome", proxy=get_proxy())
        except Exception as exc:
            logger.warning("Gagal mengambil berita: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Layanan berita kampus sedang mengalami gangguan atau timeout",
                    module="news",
                ),
            )
        headers = self._headers(res)
        if res.status == 200:
            return self._decode_json(res), headers
        if res.status == 400:
            try:
                body = self._decode_json(res)
                code = body.get("code") if isinstance(body, dict) else None
            except Exception:
                code = None
            if code == "rest_post_invalid_page_number":
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=error_response(
                        code="PAGE_OUT_OF_RANGE",
                        message="Halaman berita yang diminta berada di luar jumlah halaman yang tersedia.",
                        module="news",
                    ),
                )
        if res.status == 404:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=error_response(code="NOT_FOUND", message="Berita tidak ditemukan", module="news"),
            )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_ERROR",
                message=f"WordPress REST API mengembalikan status {res.status}",
                module="news",
            ),
        )

    def fetch_posts_page(
        self,
        search: Optional[str] = None,
        page: int = 1,
        per_page: int = 10,
        category_id: Optional[int] = None,
        tag_id: Optional[int] = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page": page,
            "per_page": per_page,
            "_embed": 1,
            "_fields": self.LIST_FIELDS,
        }
        if search:
            params["search"] = search
        if category_id:
            params["categories"] = category_id
        if tag_id:
            params["tags"] = tag_id
        raw, headers = self._request_json("/posts", params)
        items = raw if isinstance(raw, list) else []
        total = headers.get("x-wp-total", len(items))
        total_pages = headers.get("x-wp-totalpages", 1)
        return {
            "items": items,
            "page": page,
            "per_page": per_page,
            "total": int(total or len(items)),
            "total_pages": int(total_pages or 0),
        }

    def fetch_posts(self, search: Optional[str] = None, page: int = 1, per_page: int = 10) -> list[dict[str, Any]]:
        return self.fetch_posts_page(search=search, page=page, per_page=per_page)["items"]

    def fetch_post_detail(self, post_id: str) -> dict[str, Any]:
        raw, _ = self._request_json(f"/posts/{urllib.parse.quote(str(post_id))}", {"_embed": 1})
        if not isinstance(raw, dict):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message="Respons detail berita tidak valid", module="news"),
            )
        if _embedded_author(raw)[1] == "fallback":
            link = str(raw.get("link") or "")
            if link:
                author, author_url = self._fetch_html_author(link)
                if author:
                    raw["_author_fallback"] = author
                if author_url:
                    raw["_author_url"] = author_url
        return raw

    @staticmethod
    def _fetch_html_author(url: str) -> tuple[Optional[str], Optional[str]]:
        try:
            res = Fetcher.get(url, timeout=20, impersonate="chrome", proxy=get_proxy())
            if res.status != 200:
                return None, None
            raw = res.body.decode("utf-8", "ignore") if isinstance(res.body, bytes) else str(res.body)
            return parse_post_html_author(raw)
        except Exception as exc:
            logger.warning("Gagal mengambil author artikel news: %s", exc)
            return None, None

    def fetch_terms(
        self,
        resource: str,
        page: int = 1,
        per_page: int = 100,
        search: Optional[str] = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page": page,
            "per_page": per_page,
            "_fields": "id,count,description,link,name,slug,taxonomy,parent",
        }
        if search:
            params["search"] = search
        raw, headers = self._request_json(f"/{resource}", params)
        items = raw if isinstance(raw, list) else []
        total = headers.get("x-wp-total", len(items))
        total_pages = headers.get("x-wp-totalpages", 1)
        return {
            "items": items,
            "page": page,
            "per_page": per_page,
            "total": int(total or len(items)),
            "total_pages": int(total_pages or 0),
        }

    def fetch_categories(self, page: int = 1, per_page: int = 100, search: Optional[str] = None) -> dict[str, Any]:
        return self.fetch_terms("categories", page=page, per_page=per_page, search=search)

    def fetch_tags(self, page: int = 1, per_page: int = 100, search: Optional[str] = None) -> dict[str, Any]:
        return self.fetch_terms("tags", page=page, per_page=per_page, search=search)


news_client = NewsClient()


@router.get("")
async def get_news(
    search: Optional[str] = Query(default=None, max_length=100, description="Kata kunci pencarian berita"),
    page: int = Query(default=1, ge=1, le=10000, description="Nomor halaman"),
    per_page: int = Query(default=10, ge=1, le=100, description="Jumlah item per halaman"),
    category_id: Optional[int] = Query(default=None, ge=1, description="ID kategori WordPress"),
    tag_id: Optional[int] = Query(default=None, ge=1, description="ID tag WordPress"),
):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="news",
        name="posts",
        fetch=lambda: loop.run_in_executor(
            None, news_client.fetch_posts_page, search, page, per_page, category_id, tag_id
        ),
        parse=parse_posts_page,
        ttl=settings.TTL_NEWS,
        cache_params={
            "search": search,
            "page": page,
            "per_page": per_page,
            "category_id": category_id,
            "tag_id": tag_id,
        },
    )


@router.get("/categories")
async def get_news_categories(
    page: int = Query(default=1, ge=1, le=10000),
    per_page: int = Query(default=100, ge=1, le=100),
    search: Optional[str] = Query(default=None, max_length=100),
):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="news",
        name="categories",
        fetch=lambda: loop.run_in_executor(None, news_client.fetch_categories, page, per_page, search),
        parse=parse_terms_page,
        ttl=settings.TTL_NEWS,
        cache_params={"page": page, "per_page": per_page, "search": search},
    )


@router.get("/tags")
async def get_news_tags(
    page: int = Query(default=1, ge=1, le=10000),
    per_page: int = Query(default=100, ge=1, le=100),
    search: Optional[str] = Query(default=None, max_length=100),
):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="news",
        name="tags",
        fetch=lambda: loop.run_in_executor(None, news_client.fetch_tags, page, per_page, search),
        parse=parse_terms_page,
        ttl=settings.TTL_NEWS,
        cache_params={"page": page, "per_page": per_page, "search": search},
    )


@router.get("/{post_id}")
async def get_news_detail(post_id: str = Path(..., pattern=r"^[0-9]+$")):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="news",
        name="detail",
        fetch=lambda: loop.run_in_executor(None, news_client.fetch_post_detail, post_id),
        parse=parse_wp_post_detail,
        ttl=settings.TTL_NEWS,
        cache_params={"post_id": post_id},
    )

# News and user notification dispatch (Discord, Telegram, Custom)

_DAY_NAMES = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")


def _h1_window_open(now: Optional[datetime] = None) -> bool:
    """Pengingat 'kuliah besok' hanya slot 19:00 & 21:00 WIB (tiap slot kirim sekali)."""
    return _h1_slot(now) is not None


def build_schedule_notification(
    courses: list[dict[str, Any]], now: Optional[datetime] = None
) -> Optional[dict[str, Any]]:
    """Build one H-1 payload from courses scheduled for tomorrow in WIB."""
    from zoneinfo import ZoneInfo

    current = now or datetime.now(ZoneInfo("Asia/Jakarta"))
    if current.tzinfo is None:
        current = current.replace(tzinfo=ZoneInfo("Asia/Jakarta"))
    tomorrow = _DAY_NAMES[(current.astimezone(ZoneInfo("Asia/Jakarta")).weekday() + 1) % 7]
    matches = [course for course in courses if str(course.get("hari", "")).strip().lower() == tomorrow.lower()]
    if not matches:
        return None
    lines = [
        f"- {course.get('nama', 'Mata kuliah')} | {course.get('jam', 'Jam belum tersedia')} | Ruang {course.get('ruang', '-') }"
        for course in matches
    ]
    return {
        "category": "matkul-besok",
        "title": f"Jadwal Kuliah Besok: {tomorrow}",
        "description": "\n".join(lines),
        "link": f"{settings.WEB_BASE_URL}/dashboard/jadwal",
    }


_QUIZ_DONE_MARKERS = ("cetak bukti", "ujian lewat", "sudah dikerjakan", "selesai")


def _quiz_is_actionable(quiz: dict[str, Any]) -> bool:
    """True hanya untuk kuis yang masih bisa dikerjakan.

    Kampus membiarkan riwayat kuis lama di /exercise. Status aksi jadi sinyal
    utama; periode ujian diperiksa sebagai jaring pengaman bila status kosong.
    """
    status = str(quiz.get("status_aksi") or "").strip().lower()
    if any(marker in status for marker in _QUIZ_DONE_MARKERS):
        return False
    deadline_text = str(quiz.get("ujian_selesai") or quiz.get("ujian_mulai") or "")
    deadline = _parse_indonesian_date(deadline_text)
    if deadline and deadline < datetime.now(ZoneInfo("Asia/Jakarta")).date():
        return False
    return True


async def _dispatch_user_channel(channel: dict[str, Any], payload: dict[str, Any]) -> bool:
    config = channel["config"]
    if channel["type"] == "discord":
        return await dispatch_discord_webhook(payload, config["url"])
    if channel["type"] == "telegram":
        return await dispatch_telegram_message(payload, config["bot_token"], config["chat_id"])
    return await dispatch_webhook_notification(payload, config["url"])


async def _produce_user_category(
    category: str, assignment_fetch_cache: Optional[dict[str, tuple[str, str]]] = None
) -> int:
    from app.notifier import deliver
    from app.pwa_push_db import list_nims_with_category

    channels = await list_active_by_category(category)
    # Penerima = pemilik webhook channel + pelanggan push PWA yang mengaktifkan kategori ini.
    try:
        pwa_nims = [str(n) for n in await list_nims_with_category(category)]
    except Exception:
        logger.exception("Gagal membaca pelanggan push PWA untuk kategori %s", category)
        pwa_nims = []
    nims: list[str] = []
    for nim in [str(c["nim"]) for c in channels] + pwa_nims:
        if nim not in nims:
            nims.append(nim)
    if not nims:
        return 0
    sent = 0
    for nim in nims:
        slot_suffix = ""  # hanya matkul-besok yang di-suffix slot pengingat
        credentials = await session_store.get_credentials_for_nim(nim)
        if not credentials:
            from app.api_keys_db import get_credentials_for_nim
            credentials = await get_credentials_for_nim(nim)
        if not credentials:
            continue
        _, student_password, elearning_password = credentials
        try:
            payload = None
            claims_committed = False
            dedupe_key = ""
            content_key = ""
            dedupe_owned = False
            content_owned = False
            claimed_quiz_ids: list[str] = []
            claimed_task_ids: list[str] = []
            claimed_keys: list[str] = []

            async def _release_claimed_items():
                from app.notifier import _release as _release_claim

                for qid in claimed_quiz_ids:
                    await _release_claim(f"ubsi:notify:quizseen:{nim}:{qid}")
                for tid in claimed_task_ids:
                    await _release_claim(f"ubsi:notify:taskseen:{nim}:{tid}")
                for claimed_key in claimed_keys:
                    await _release_claim(claimed_key)
            # Kampus bisa memblokir login (CAPTCHA baru / 429). Jangan menembak terus:
            # cukup lewati NIM ini sampai cooldown selesai, tanpa spam traceback.
            blocked = _upstream_block_reason(nim)
            if blocked:
                logger.info("Skip notifikasi NIM %s kategori %s: %s", nim, category, blocked)
                continue
            if category == "matkul-besok":
                h1_slot = _h1_slot()
                if h1_slot is None:
                    continue
                slot_suffix = f":h{h1_slot}"
                sch_data = None
                if student_password:
                    try:
                        raw = await studentv2_client.fetch_page("/mahasiswa/jadwal-kuliah", nim, student_password)
                        sch_data = parse_schedule(raw)
                    except Exception as exc:
                        logger.debug("Fetch jadwal SIAKAD untuk matkul-besok gagal (nim=%s): %s", nim, exc)
                if not sch_data and elearning_password:
                    try:
                        from app.modules.elearning import parse_courses, pooled_elearning_client

                        raw = await pooled_elearning_client.fetch_page("/sch", nim, elearning_password)
                        sch_data = parse_courses(raw)
                    except Exception as exc:
                        logger.debug("Fetch jadwal Elearning fallback untuk matkul-besok gagal (nim=%s): %s", nim, exc)
                if sch_data:
                    payload = build_schedule_notification(sch_data)
            elif category == "pengumuman-siakad":
                if not student_password:
                    continue
                try:
                    raw = await studentv2_client.fetch_page("/mahasiswa/beranda", nim, student_password)
                    announcements = parse_announcements(raw)
                except Exception as exc:
                    logger.debug("Fetch pengumuman SIAKAD gagal (nim=%s): %s", nim, exc)
                    continue
                from app.notifier import _claim as _claim_ann

                # Kirim sekali per pengumuman. Siklus pertama per NIM hanya mencatat
                # pengumuman yang sudah ada (baseline) supaya tidak mengirim yang basi.
                baseline = await _claim_ann(f"ubsi:notify:baseline:{nim}:{category}", 365 * 24 * 3600)
                # Setelah baseline: klaim satu pengumuman per siklus. Dulu semua yang
                # baru diklaim padahal hanya yang pertama dikirim, sisanya hilang.
                fresh: list[tuple[dict[str, Any], str]] = []
                for ann in announcements:
                    ann_key = f"ubsi:notify:annseen:{nim}:{ann.get('id') or ann.get('title')}"
                    if await _claim_ann(ann_key, 90 * 24 * 3600):
                        fresh.append((ann, ann_key))
                        if not baseline:
                            break
                if fresh and not baseline:
                    latest, ann_key = fresh[0]
                    claimed_keys.append(ann_key)
                    payload = {
                        "category": category,
                        "title": f"Pengumuman SIAKAD: {latest['title']}",
                        "description": "Ada pengumuman akademik baru di SIAKAD UBSI.",
                        "link": latest.get("pdf_url") or f"{settings.WEB_BASE_URL}/dashboard/berita",
                    }
                    slot_suffix = f":{ann_key.rsplit(':', 1)[-1]}"
            elif category in ("quiz-tugas", "tugas-baru"):
                from app.modules.elearning import parse_assignments, parse_courses, parse_quiz, pooled_elearning_client
                from app.notifier import _claim, _release

                # quiz-tugas dan tugas-baru baca halaman sama: fetch sekali per siklus per NIM
                if assignment_fetch_cache is not None and nim in assignment_fetch_cache:
                    raw_quiz, raw_assignments = assignment_fetch_cache[nim]
                else:
                    raw_quiz = await pooled_elearning_client.fetch_page("/exercise", nim, elearning_password)
                    raw_assignments = await pooled_elearning_client.fetch_page("/sch", nim, elearning_password)
                    if assignment_fetch_cache is not None:
                        assignment_fetch_cache[nim] = (raw_quiz, raw_assignments)
                # Klaim kuis dan tugas HARUS dipisah per jenis. Versi lama
                # mengklaim keduanya dalam satu aliran lalu memilih payload dengan
                # if/elif: saat kuis dan tugas baru muncul bersamaan, tugas sudah
                # terkunci 14 hari tetapi tidak pernah dikirim.
                async def _new_tasks() -> list[dict[str, Any]]:
                    unsubmitted_tasks: list[dict[str, Any]] = []
                    for course in parse_courses(raw_assignments):
                        token_assignment = course.get("token_assignment")
                        if token_assignment:
                            task_html = await pooled_elearning_client.fetch_page(f"/assignment/{token_assignment}", nim, elearning_password)
                            assigned = parse_assignments(task_html)
                            tasks = assigned.get("tasks", [])
                            submissions = assigned.get("submissions", [])
                            # Kumpulkan id/nomor tugas yang SUDAH dikumpulkan mahasiswa
                            submitted_ids = {
                                str(s.get("tugas_id") or s.get("id") or s.get("judul") or "").strip()
                                for s in submissions if s
                            }
                            for t in tasks:
                                tid = str(t.get("id") or t.get("judul") or "").strip()
                                # Abaikan tugas yang sudah dikumpulkan
                                if tid and tid in submitted_ids:
                                    continue
                                unsubmitted_tasks.append(t)

                    # Filter hanya tugas BARU yang belum pernah dinotifikasikan
                    new_tasks: list[dict[str, Any]] = []
                    for t in unsubmitted_tasks:
                        tid = t.get("id") or t.get("judul")
                        if not tid:
                            continue
                        if await _claim(f"ubsi:notify:taskseen:{nim}:{tid}", 14 * 24 * 3600):
                            claimed_task_ids.append(str(tid))
                            new_tasks.append(t)
                    return new_tasks

                def _task_payload(tasks: list[dict[str, Any]]) -> dict[str, Any]:
                    names = ", ".join(str(t.get("judul")) for t in tasks[:3])
                    more = f" +{len(tasks) - 3} lainnya" if len(tasks) > 3 else ""
                    return {
                        "category": category,
                        "title": f"Tugas Baru ({len(tasks)})",
                        "description": f"Tugas baru di MyBest: {names}{more}. Selesaikan sebelum batas pengumpulan.",
                        "link": f"{settings.WEB_BASE_URL}/dashboard/tugas",
                    }

                if category == "quiz-tugas":
                    # Kuis BARU per item (id = hash paket:waktu), bukan agregat jumlah:
                    # agregat salah dua arah (kuis baru + lama hilang = angka sama -> diam).
                    new_quizzes: list[dict[str, Any]] = []
                    for q in parse_quiz(raw_quiz):
                        qid = q.get("id")
                        if not qid:
                            continue
                        # Kuis yang sudah selesai/lewat bukan kabar baru: MyBest tetap
                        # menampilkan riwayatnya ("Cetak Bukti", "Ujian Lewat") selamanya,
                        # jadi tanpa filter ini riwayat lama terkirim sebagai "Kuis Baru"
                        # setiap kali TTL claim habis.
                        if not _quiz_is_actionable(q):
                            continue
                        if await _claim(f"ubsi:notify:quizseen:{nim}:{qid}", 7 * 24 * 3600):
                            claimed_quiz_ids.append(qid)
                            new_quizzes.append(q)
                    # "quiz-tugas" berarti tugas DAN kuis: klaim keduanya agar
                    # pengguna yang hanya memilih kategori ini tetap dapat kabar
                    # tugas. Klaim tetap terpisah supaya tidak saling menelan.
                    new_tasks = await _new_tasks()
                    if new_quizzes and new_tasks:
                        q_names = ", ".join(str(q.get("paket")) for q in new_quizzes[:3])
                        q_more = f" +{len(new_quizzes) - 3} lainnya" if len(new_quizzes) > 3 else ""
                        t_names = ", ".join(str(t.get("judul")) for t in new_tasks[:3])
                        t_more = f" +{len(new_tasks) - 3} lainnya" if len(new_tasks) > 3 else ""
                        payload = {
                            "category": category,
                            "title": f"Kuis Baru ({len(new_quizzes)}) & Tugas Baru ({len(new_tasks)})",
                            "description": (
                                f"Kuis baru di MyBest: {q_names}{q_more}. "
                                f"Tugas baru: {t_names}{t_more}. Kerjakan sebelum tenggat."
                            ),
                            "link": f"{settings.WEB_BASE_URL}/dashboard/tugas",
                        }
                    elif new_quizzes:
                        names = ", ".join(str(q.get("paket")) for q in new_quizzes[:3])
                        more = f" +{len(new_quizzes) - 3} lainnya" if len(new_quizzes) > 3 else ""
                        payload = {
                            "category": category,
                            "title": f"Kuis Baru ({len(new_quizzes)})",
                            "description": f"Kuis baru di MyBest: {names}{more}. Kerjakan sebelum waktu ujiannya berakhir.",
                            "link": f"{settings.WEB_BASE_URL}/dashboard/kuis",
                        }
                    elif new_tasks:
                        payload = _task_payload(new_tasks)
                else:
                    new_tasks = await _new_tasks()
                    if new_tasks:
                        payload = _task_payload(new_tasks)
                if claimed_quiz_ids or claimed_task_ids:
                    import hashlib as _hl

                    batch = ",".join(sorted(claimed_quiz_ids + claimed_task_ids))
                    slot_suffix = ":items:" + _hl.sha1(batch.encode(), usedforsecurity=False).hexdigest()[:12]
            elif category == "nilai-keluar":
                if not student_password:
                    continue
                from app.modules.studentv2 import parse_grades

                from app.notifier import _claim as _claim_grade

                try:
                    raw_grades = await studentv2_client.fetch_page("/mahasiswa/nilai-murni", nim, student_password)
                    grades = parse_grades(raw_grades)
                except Exception as exc:
                    logger.debug("Fetch nilai-keluar SIAKAD gagal (nim=%s): %s", nim, exc)
                    continue
                # Satu kabar per mata kuliah, bukan "nilai terbaru" tiap hari:
                # tanpa dedupe per mata kuliah, nilai yang sama dikirim berulang
                # sampai kampus menambah nilai baru.
                for target in grades:
                    if not target.get("grade"):
                        continue
                    kode = str(target.get("kode") or "").strip()
                    if not kode:
                        continue
                    grade_key = f"ubsi:notify:gradeseen:{nim}:{kode}:{target['grade']}"
                    if not await _claim_grade(grade_key, 30 * 24 * 3600):
                        continue
                    claimed_keys.append(grade_key)
                    payload = {
                        "category": category,
                        "title": f"Nilai Dirilis: {target['nama']}",
                        "description": f"Nilai akhir mata kuliah {target['nama']} ({kode}) telah dirilis di SIAKAD: Grade {target['grade']} (Total: {target.get('total')}).",
                        "link": f"{settings.WEB_BASE_URL}/dashboard/nilai",
                    }
                    slot_suffix = f":{kode}:{target['grade']}"
                    break
            elif category == "jadwal-ujian":
                from app.modules.elearning import parse_exam_types, parse_exam_schedule, pooled_elearning_client

                from app.notifier import _claim as _claim_exam

                exam_payload = None
                found_exams = False  # ujiankampusa punya jadwal (meski sudah lewat): jangan fallback ke SIAKAD

                # 1. Cek portal ujian daring resmi ujiankampusa via MyBest
                if elearning_password:
                    try:
                        raw_dash = await pooled_elearning_client.fetch_page("/halaman-ujian", nim, elearning_password)
                        types_data = parse_exam_types(raw_dash)
                        candidate_types = [
                            t for t in types_data.get("types", []) if t["key"] in ("uts", "uas", "latihan")
                        ]
                        for t in candidate_types:
                            url = f"https://ujiankampusa.bsi.ac.id/jadwal/{t['token']}"
                            raw_sched = await pooled_elearning_client.fetch_cross_host(url, nim, elearning_password)
                            parsed_sched = parse_exam_schedule(raw_sched)
                            exams = parsed_sched.get("exams", [])
                            if not exams:
                                continue
                            found_exams = True

                            from zoneinfo import ZoneInfo
                            now_wib = datetime.now(ZoneInfo("Asia/Jakarta"))
                            today_d = now_wib.date()
                            tomorrow_d = today_d + timedelta(days=1)

                            today_exams = []
                            tomorrow_exams = []
                            upcoming = []
                            for ex in exams:
                                ex_date = _parse_indonesian_date(ex.get("tanggal_ujian"))
                                if ex_date and ex_date >= today_d:
                                    upcoming.append((ex_date, ex))
                                if ex_date == today_d:
                                    today_exams.append(ex)
                                elif ex_date == tomorrow_d:
                                    tomorrow_exams.append(ex)

                            t_label = t["key"].upper()
                            if today_exams:
                                first_ex = today_exams[0]
                                room_str = f" di Ruang {first_ex['no_ruang']}" if first_ex.get("no_ruang") else ""
                                exam_payload = {
                                    "category": category,
                                    "title": f"Ujian Hari Ini ({t_label}): {first_ex['mata_kuliah']}",
                                    "description": f"Hari ini ada ujian {first_ex['mata_kuliah']} jam {first_ex.get('waktu', '-')}{room_str}. Pastikan siap tepat waktu.",
                                    "link": f"{settings.WEB_BASE_URL}/dashboard/ujian",
                                }
                                slot_suffix = f":today:{first_ex.get('kode_mtk', '0')}"
                                break
                            elif tomorrow_exams:
                                first_ex = tomorrow_exams[0]
                                room_str = f" di Ruang {first_ex['no_ruang']}" if first_ex.get("no_ruang") else ""
                                exam_payload = {
                                    "category": category,
                                    "title": f"Pengingat Ujian Besok ({t_label}): {first_ex['mata_kuliah']}",
                                    "description": f"Besok ada ujian {first_ex['mata_kuliah']} jam {first_ex.get('waktu', '-')}{room_str}. Persiapkan materi & kartu ujian.",
                                    "link": f"{settings.WEB_BASE_URL}/dashboard/ujian",
                                }
                                slot_suffix = f":tomorrow:{first_ex.get('kode_mtk', '0')}"
                                break
                            elif upcoming:
                                # Pengumuman rilis jadwal: sekali per jadwal, hanya bila masih ada ujian ke depan.
                                upcoming.sort(key=lambda pair: pair[0])
                                first_date = upcoming[0][1].get("tanggal_ujian", "").split(" - ")[0]
                                release_key = f"ubsi:notify:examrelease:{nim}:{t['key']}:{upcoming[0][0].isoformat()}:{len(exams)}"
                                if not await _claim_exam(release_key, 120 * 24 * 3600):
                                    continue
                                claimed_keys.append(release_key)
                                exam_payload = {
                                    "category": category,
                                    "title": f"Jadwal {t_label} Telah Diumumkan ({len(exams)} Mata Kuliah)",
                                    "description": f"Jadwal ujian {t_label} telah terbit di ujiankampusa dengan {len(exams)} mata kuliah (mulai {first_date}). Buka menu Ujian untuk cek jadwal & ruang.",
                                    "link": f"{settings.WEB_BASE_URL}/dashboard/ujian",
                                }
                                slot_suffix = f":release:{t['key']}:{len(exams)}"
                                break
                    except Exception as exc:
                        logger.debug("Fetch jadwal-ujian ujiankampusa gagal (nim=%s): %s", nim, exc)

                if exam_payload:
                    payload = exam_payload
                elif student_password and not found_exams:
                    # 2. Fallback cek SIAKAD jika ujiankampusa tidak ada jadwal
                    from app.modules.studentv2 import parse_uts, parse_uas
                    try:
                        raw_uts = await studentv2_client.fetch_page("/mahasiswa/uts", nim, student_password)
                        raw_uas = await studentv2_client.fetch_page("/mahasiswa/uas", nim, student_password)
                        uts = parse_uts(raw_uts)
                        uas = parse_uas(raw_uas)
                    except Exception as exc:
                        logger.debug("Fetch jadwal-ujian SIAKAD gagal (nim=%s): %s", nim, exc)
                        continue

                    uts_released = False
                    uas_released = False
                    if uts.get("jadwal_online_url"):
                        try:
                            raw_uts_sch = await studentv2_client.fetch_page("/mahasiswa/uts-jadwal", nim, student_password)
                            uts_released = "<table" in raw_uts_sch.lower() and "belum dapat dilihat" not in raw_uts_sch.lower()
                        except Exception:
                            uts_released = False
                    if uas.get("jadwal_online_url"):
                        try:
                            raw_uas_sch = await studentv2_client.fetch_page("/mahasiswa/uas-jadwal", nim, student_password)
                            uas_released = "<table" in raw_uas_sch.lower() and "belum dapat dilihat" not in raw_uas_sch.lower()
                        except Exception:
                            uas_released = False

                    # SIAKAD tidak memberi tanggal: umumkan sekali per semester; siklus pertama hanya baseline.
                    siakad_baseline = await _claim_exam(f"ubsi:notify:baseline:{nim}:{category}", 365 * 24 * 3600)
                    release_kind = "uts" if (uts_released or uts.get("soal_offline_url")) else (
                        "uas" if (uas_released or uas.get("soal_offline_url")) else ""
                    )
                    siakad_key = f"ubsi:notify:examrelease:{nim}:siakad:{release_kind}"
                    if not release_kind or not await _claim_exam(siakad_key, 120 * 24 * 3600) or siakad_baseline:
                        release_kind = ""
                    else:
                        claimed_keys.append(siakad_key)
                    if release_kind == "uts":
                        payload = {
                            "category": category,
                            "title": "Jadwal & Ruang UTS Telah Diumumkan",
                            "description": "Informasi jadwal ruang ujian tengah semester (UTS) telah dirilis di SIAKAD. Periksa jadwal dan persiapan ujian Anda.",
                            "link": f"{settings.WEB_BASE_URL}/dashboard/ujian",
                        }
                    elif release_kind == "uas":
                        payload = {
                            "category": category,
                            "title": "Jadwal & Ruang UAS Telah Diumumkan",
                            "description": "Informasi jadwal ruang ujian akhir semester (UAS) telah dirilis di SIAKAD. Periksa jadwal dan persiapan ujian Anda.",
                            "link": f"{settings.WEB_BASE_URL}/dashboard/ujian",
                        }
            if not payload:
                await _release_claimed_items()
                continue
            from zoneinfo import ZoneInfo
            from app.notifier import _claim, _release

            now_wib = datetime.now(ZoneInfo("Asia/Jakarta"))
            date_key = now_wib.date().isoformat()
            dedupe_key = f"ubsi:notify:sent:{nim}:{category}:{date_key}" + slot_suffix
            # Klaim atomik (SET NX) sebelum deliver: anti dobel saat 2 worker bangun bareng
            if not await _claim(dedupe_key, 172800):
                await _release_claimed_items()
                continue
            dedupe_owned = True
            import hashlib
            content_key = "ubsi:notify:content:%s:%s:%s" % (
                nim, hashlib.sha1((payload["title"] + payload["description"]).encode(), usedforsecurity=False).hexdigest()[:16], date_key
            ) + slot_suffix
            if not await _claim(content_key, 172800):
                await _release(dedupe_key)
                await _release_claimed_items()
                continue  # kategori berbeda dengan isi sama (mis. quiz-tugas dan tugas-baru): kirim sekali
            content_owned = True
            matching = [item for item in channels if str(item["nim"]) == nim]
            try:
                delivered = await deliver(
                    nim, category, payload["title"], payload["description"], payload["link"],
                    tag=category if category not in ("quiz-tugas", "tugas-baru") else "tugas-kuis",
                    ttl=21600, channels=matching,
                )
            except Exception:
                await _release(dedupe_key)
                await _release(content_key)
                await _release_claimed_items()
                raise
            if delivered:
                claims_committed = True
                sent += 1
            else:
                # Gagal total: lepas klaim supaya slot berikutnya bisa mencoba lagi
                await _release(dedupe_key)
                await _release(content_key)
                await _release_claimed_items()
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            err = detail.get("error") if isinstance(detail.get("error"), dict) else {}
            code = str(err.get("code") or detail.get("code") or "")
            if code in ("AUTH_CAPTCHA_REQUIRED", "UPSTREAM_THROTTLED", "AUTH_FAILED", "AUTH_EXPIRED"):
                logger.warning("Notifikasi NIM %s kategori %s dilewati: %s", nim, category, code)
            else:
                logger.exception("User notification producer failed for NIM %s category %s", nim, category)
        except Exception:
            logger.exception("User notification producer failed for NIM %s category %s", nim, category)
        finally:
            # Klaim item (kuis/tugas/nilai) jangan tertahan 7-30 hari kalau
            # produksi gagal atau dibatalkan timeout: lepas selama belum terkirim.
            if not claims_committed:
                try:
                    await _release_claimed_items()
                    if dedupe_owned:
                        await _release(dedupe_key)
                    if content_owned:
                        await _release(content_key)
                except Exception:
                    logger.warning("Gagal melepas klaim notifikasi NIM %s kategori %s", nim, category)
    return sent


async def poll_user_notifications() -> int:
    """Produce account-scoped notifications from existing authenticated data sources."""
    total = 0
    assignment_fetch_cache: dict[str, tuple[str, str]] = {}  # nim -> (raw_quiz, raw_assignments)
    # Kategori yang butuh SIAKAD dilewati saat SIAKAD mati: dulu keduanya hanya
    # `continue` per NIM setelah fetch gagal, jadi UI menjanjikan kabar yang
    # tidak akan pernah datang.
    categories = ["matkul-besok", "quiz-tugas", "tugas-baru", "jadwal-ujian"]
    if settings.SIAKAD_ENABLED:
        categories += ["pengumuman-siakad", "nilai-keluar"]
    for category in categories:
        # Satu kategori crash tidak boleh membunuh kategori berikutnya
        try:
            total += await asyncio.wait_for(
                _produce_user_category(category, assignment_fetch_cache),
                timeout=NOTIFY_CATEGORY_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.warning("Kategori notifikasi %s melewati batas waktu %ss", category, NOTIFY_CATEGORY_TIMEOUT)
        except Exception:
            logger.exception("Kategori notifikasi %s gagal diproses", category)
        finally:
            if category == "tugas-baru":
                assignment_fetch_cache.clear()
    return total


async def dispatch_webhook_notification(
    post: dict[str, Any], webhook_url: str, event: str = "news.published"
) -> bool:
    """Kirim generic JSON payload ke custom webhook URL."""
    if not await asyncio.to_thread(is_safe_webhook_url, webhook_url):
        logger.warning("Unsafe custom webhook URL blocked at dispatch: %s", webhook_url)
        return False
    payload = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": post,
    }
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
            res = await client.post(webhook_url, json=payload)
            return res.is_success
    except Exception:
        return False

async def dispatch_discord_webhook(post: dict[str, Any], webhook_url: str) -> bool:
    """Kirim rich embed ke Discord Webhook."""
    title = (post.get("title") or "Berita Baru UBSI")[:256]
    description = (post.get("description") or post.get("excerpt") or "")[:4000]
    author_name = (post.get("author") or "Redaksi")[:256]

    embed: dict[str, Any] = {
        "title": title,
        "url": post.get("link", ""),
        "description": description,
        "color": 0x2DD4BF,  # Teal #2DD4BF
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "footer": {"text": f"Oleh: {author_name} • UBSI News Portal"},
    }
    if post.get("featured_image"):
        embed["image"] = {"url": post["featured_image"]}

    payload = {
        "username": "UBSI News",
        "avatar_url": f"{settings.WEB_BASE_URL}/assets/images/brand-logos/logo_bsi.png",
        "embeds": [embed],
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            res = await client.post(webhook_url, json=payload)
            return res.is_success
    except Exception:
        return False

async def dispatch_telegram_message(post: dict[str, Any], bot_token: str, chat_id: str) -> bool:
    """Kirim pesan HTML dengan foto (jika ada) ke Telegram via Bot API."""
    raw_title = post.get("title", "Berita Kampus UBSI")
    raw_excerpt = post.get("description") or post.get("excerpt", "")
    raw_author = post.get("author", "Redaksi")
    date = post.get("date", "")
    link = post.get("link", "https://news.bsi.ac.id")
    image_url = post.get("featured_image")

    # Escape karakter khusus HTML agar Telegram Bot API tidak melempar 400 Bad Request
    safe_link = html.escape(str(link), quote=True)
    title = html.escape(raw_title, quote=True)
    excerpt = html.escape(raw_excerpt, quote=True)
    author = html.escape(raw_author, quote=True)

    caption = (
        f"📰 <b><a href=\"{safe_link}\">{title}</a></b>\n\n"
        f"{excerpt}\n\n"
        f"✍️ <i>{author}</i> • 📅 {date}\n"
        f"🔗 <a href=\"{safe_link}\">Baca Selengkapnya di Portal Berita</a>"
    )

    base_url = f"https://api.telegram.org/bot{bot_token}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if image_url:
                res = await client.post(
                    f"{base_url}/sendPhoto",
                    json={
                        "chat_id": chat_id,
                        "photo": image_url,
                        "caption": caption[:1024],
                        "parse_mode": "HTML",
                    },
                )
                if res.is_success:
                    return True
            # Fallback sendMessage jika tanpa gambar atau sendPhoto gagal
            res2 = await client.post(
                f"{base_url}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": caption[:4096],
                    "parse_mode": "HTML",
                    "disable_web_page_preview": False,
                },
            )
            return res2.is_success
    except Exception:
        return False

async def broadcast_news_article(post: dict[str, Any]) -> dict[str, bool]:
    """Fan-out berita ke channel admin (env) + channel user terdaftar."""
    tasks: dict[str, Any] = {}

    if settings.DISCORD_WEBHOOK_URL:
        tasks["discord"] = dispatch_discord_webhook(post, settings.DISCORD_WEBHOOK_URL)
    if settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID:
        tasks["telegram"] = dispatch_telegram_message(post, settings.TELEGRAM_BOT_TOKEN, settings.TELEGRAM_CHAT_ID)
    if settings.NEWS_WEBHOOK_URL:
        tasks["custom"] = dispatch_webhook_notification(post, settings.NEWS_WEBHOOK_URL)

    # Channel per-user (dashboard login BSI) dengan kategori berita-kampus
    try:
        from app.channels_db import list_active_by_category

        user_channels = await list_active_by_category("berita-kampus")
        for channel in user_channels:
            config = channel["config"]
            channel_key = f"user:{channel['id']}"
            if channel["type"] == "discord":
                tasks[channel_key] = dispatch_discord_webhook(post, config["url"])
            elif channel["type"] == "telegram":
                tasks[channel_key] = dispatch_telegram_message(
                    post, config["bot_token"], config["chat_id"]
                )
            else:
                tasks[channel_key] = dispatch_webhook_notification(post, config["url"])
    except Exception:
        # SQLite down / belum ada tabel: tetap kirim ke channel admin
        pass

    # PWA push sengaja TIDAK dikirim per artikel: portal kampus menerbitkan
    # beberapa artikel per jam, dan push per artikel jadi spam. Ringkasannya
    # dikirim sekali sehari lewat `_send_news_digest()`.

    if not tasks:
        return {}

    keys = list(tasks.keys())
    results = await asyncio.gather(*tasks.values(), return_exceptions=True)
    return {k: (bool(r) and not isinstance(r, Exception)) for k, r in zip(keys, results)}

NEWS_DIGEST_HOUR = 19  # WIB: satu ringkasan berita per hari


def _news_digest_due(now: Optional[datetime] = None) -> bool:
    """True setelah jam digest, sekali per hari (dedupe di Redis oleh pemanggil)."""
    current = now or datetime.now(ZoneInfo("Asia/Jakarta"))
    if current.tzinfo is None:
        current = current.replace(tzinfo=ZoneInfo("Asia/Jakarta"))
    return current.astimezone(ZoneInfo("Asia/Jakarta")).hour >= NEWS_DIGEST_HOUR


async def _send_news_digest(posts: list[dict[str, Any]]) -> int:
    """Ringkasan berita harian: maksimal tiga judul terbaru, sekali per hari."""
    if not posts:
        return 0
    from app.pwa_webpush import dispatch_pwa_to_category

    titles = [str(p.get("title") or "").strip() for p in posts[:3]]
    titles = [t for t in titles if t]
    if not titles:
        return 0
    body = " | ".join(titles)
    if len(posts) > len(titles):
        body += f" (+{len(posts) - len(titles)} artikel lain)"
    return await dispatch_pwa_to_category(
        "berita-kampus",
        {
            "title": "Ringkasan Berita Kampus Hari Ini",
            "body": body[:200],
            "url": f"{settings.WEB_BASE_URL}/dashboard/berita",
            "tag": "berita-kampus-digest",
        },
        ttl=86400,
    )


async def poll_news_webhook() -> int:
    """Cek artikel berita baru dan broadcast ke seluruh channel aktif."""
    from app.channels_db import list_active_by_category

    user_channels = []
    try:
        user_channels = await list_active_by_category("berita-kampus")
    except Exception:
        pass

    # PWA push subscribers juga dihitung sebagai channel (tanpa webhook eksternal)
    pwa_has_subscribers = False
    try:
        from app.pwa_push_db import list_nims_with_category

        pwa_has_subscribers = bool(await list_nims_with_category("berita-kampus"))
    except Exception:
        pass

    has_channel = bool(
        settings.DISCORD_WEBHOOK_URL
        or (settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID)
        or settings.NEWS_WEBHOOK_URL
        or user_channels
        or pwa_has_subscribers
    )
    if not has_channel:
        return 0

    redis = await cache.get_client()
    key_seen = "ubsi:news:seen_ids"

    loop = asyncio.get_running_loop()
    try:
        raw_posts = await loop.run_in_executor(None, news_client.fetch_posts, None, 1, 5)
        posts = parse_wp_posts(raw_posts)
    except Exception:
        logger.exception("Gagal fetch/parse berita di poll_news_webhook")
        return 0

    if not posts:
        return 0

    # Cold start: seed IDs tanpa mengirim spam
    exists = await redis.exists(key_seen)
    if not exists:
        ids = [p["id"] for p in posts if p.get("id")]
        if ids:
            await redis.sadd(key_seen, *ids)
            await redis.expire(key_seen, 86400 * 30)
        return 0

    dispatched_count = 0
    for p in reversed(posts):
        p_id = p.get("id")
        if not p_id:
            continue
        claimed = await redis.sadd(key_seen, p_id)
        if claimed:
            results = await broadcast_news_article(p)
            if any(results.values()):
                dispatched_count += 1
            else:
                await redis.srem(key_seen, p_id)

    # Satu ringkasan push per hari, bukan satu push per artikel.
    if _news_digest_due():
        from app.notifier import _claim as _claim_digest

        today = datetime.now(ZoneInfo("Asia/Jakarta")).date().isoformat()
        if await _claim_digest(f"ubsi:news:digest:{today}", 2 * 86400):
            dispatched_count += await _send_news_digest(posts)

    return dispatched_count

async def news_webhook_worker():
    interval = max(30, int(settings.NEWS_WEBHOOK_INTERVAL))
    while True:
        try:
            # Kunci "running" (bukan per siklus): kalau satu siklus lebih lama dari
            # interval, worker kedua tidak boleh memulai siklus baru dan menumpuk
            # scrape/push dobel. Kunci dilepas saat selesai; TTL hanya jaring aman
            # kalau proses mati di tengah jalan.
            from app.notifier import _claim, _release

            lock_key = "ubsi:worker:news:running"
            if await _claim(lock_key, max(interval * 2, 300)):
                try:
                    await poll_news_webhook()
                    await poll_user_notifications()
                finally:
                    await _release(lock_key)
        except Exception:
            logger.exception("Notification worker iteration failed")
        await asyncio.sleep(interval)

def is_safe_webhook_url(url_str: str) -> bool:
    """Allow HTTPS public webhook targets and reject every private resolution."""
    import ipaddress
    import socket

    try:
        parsed = urllib.parse.urlparse(url_str)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return False
        hostname = parsed.hostname.rstrip(".").lower()
        if hostname == "localhost" or hostname.endswith(".localhost"):
            return False
        addresses = {info[4][0] for info in socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)}
        return bool(addresses) and all(
            (ip := ipaddress.ip_address(address)).is_global
            and not ip.is_private
            and not ip.is_loopback
            and not ip.is_link_local
            and not ip.is_reserved
            and not ip.is_multicast
            for address in addresses
        )
    except (OSError, ValueError):
        return False

@router.post("/webhook/test")
async def test_news_webhook(
    request: Request,
    channel: str = Query(default="all", pattern=r"^(all|discord|telegram|custom)$", description="Channel target: all, discord, telegram, custom"),
    target_url: Optional[str] = Query(default=None, description="URL target override (khusus custom/discord)"),
    telegram_bot_token: Optional[str] = Query(default=None, description="Bot token override (khusus telegram)"),
    telegram_chat_id: Optional[str] = Query(default=None, description="Chat ID override (khusus telegram)")
):
    """Kirim payload uji coba ke Discord, Telegram, atau Custom Webhook."""
    if not getattr(request.state, "is_master", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=error_response(
                code="FORBIDDEN",
                message="Endpoint uji coba webhook hanya dapat diakses menggunakan Master Key",
                module="news"
            )
        )

    if target_url and not await asyncio.to_thread(is_safe_webhook_url, target_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="INVALID_URL",
                message="target_url tidak valid atau mengarah ke alamat jaringan privat yang dilarang (anti-SSRF)",
                module="news"
            )
        )
    sample_post = {
        "id": "test_99999",
        "title": "Uji Coba Notifikasi Berita Kampus UBSI",
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "link": "https://news.bsi.ac.id/sample-article",
        "author": "Redaksi UBSI API",
        "featured_image": "https://news.bsi.ac.id/wp-content/uploads/2026/09/banner.jpg",
        "excerpt": "Ini adalah payload contoh verifikasi koneksi broadcast webhook multi-channel dari UBSI API.",
    }

    results: dict[str, Any] = {}
    if channel in ("all", "discord"):
        discord_url = target_url or settings.DISCORD_WEBHOOK_URL
        if discord_url:
            ok = await dispatch_discord_webhook(sample_post, discord_url)
            results["discord"] = {"configured": True, "success": ok}
        else:
            results["discord"] = {"configured": False, "message": "DISCORD_WEBHOOK_URL belum disetel"}

    if channel in ("all", "telegram"):
        tg_token = telegram_bot_token or settings.TELEGRAM_BOT_TOKEN
        tg_chat = telegram_chat_id or settings.TELEGRAM_CHAT_ID
        if tg_token and tg_chat:
            ok = await dispatch_telegram_message(sample_post, tg_token, tg_chat)
            results["telegram"] = {"configured": True, "success": ok, "chat_id": tg_chat}
        else:
            results["telegram"] = {"configured": False, "message": "TELEGRAM_BOT_TOKEN atau TELEGRAM_CHAT_ID belum disetel"}

    if channel in ("all", "custom"):
        custom_url = target_url or settings.NEWS_WEBHOOK_URL
        if custom_url:
            ok = await dispatch_webhook_notification(sample_post, custom_url)
            results["custom"] = {"configured": True, "success": ok}
        else:
            results["custom"] = {"configured": False, "message": "NEWS_WEBHOOK_URL belum disetel"}

    any_configured = any(r.get("configured") for r in results.values())
    if not any_configured:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="CONFIG_MISSING",
                message=f"Tidak ada konfigurasi aktif untuk channel '{channel}'. Setel di .env atau kirim parameter target_url.",
                module="news"
            )
        )

    return success_response(data={"message": f"Pengujian broadcast channel '{channel}' selesai", "results": results})
