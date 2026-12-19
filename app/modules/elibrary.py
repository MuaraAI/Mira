"""Elibrary UBSI: katalog publik (OPAC, detail, download) dan area member read-only."""

import asyncio
import json
import logging
import re
import time
import urllib.parse
from datetime import date
from html import unescape
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, status
from pydantic import BaseModel, Field
from scrapling.fetchers import Fetcher
from scrapling.parser import Adaptor

from app.config import settings
from app.deps import require_studentv2_creds
from app.envelope import error_response, success_response
from app.proxy import get_proxy
from app.retry import retry_async
from app.router_helper import cached_endpoint
from app.session_pool import SessionPool
from app.upstream_session import SHARED_HTTP_LIMITS, SHARED_SSL_CONTEXT, UpstreamSession

logger = logging.getLogger("app.elibrary")

router = APIRouter(prefix="/v1/elibrary", tags=["elibrary"])

BASE_URL = "https://elibrary.bsi.ac.id"

# Live collection routes and page sizes (verified 2026-12-18).
OPAC_RESULT_PATH = {
    "semua": "result",
    "buku": "result",
    "ta": "resultta",
    "skripsi": "resultskripsi",
    "jurnal": "resultjurnal",
    "prosiding": "resultprosiding",
    "ebook": "resultebook",
}
OPAC_PAGE_SIZE = {
    "semua": 10,
    "buku": 10,
    "ta": 5,
    "skripsi": 10,
    "jurnal": 5,
    "prosiding": 5,
    "ebook": 50,
}
OPAC_FILTER_PATH = {
    "library": "filter_buku_kampus",
    "year": "filter_tahun_buku",
    "publisher": "filter_penerbit_buku",
}
OPAC_FILTER_PAGE_SIZE = 10
ITEM_KIND_ALIASES = {
    "buku": "buku",
    "book": "buku",
    "readbook": "buku",
    "ta": "ta",
    "tugasakhir": "ta",
    "skripsi": "skripsi",
    "jurnal": "jurnal",
    "prosiding": "prosiding",
    "ebook": "ebook",
    "readebook": "ebook",
}
ITEM_KIND_PATH = {
    "buku": "readbook",
    "ta": "tugasakhir",
    "skripsi": "skripsi",
    "jurnal": "jurnal",
    "prosiding": "prosiding",
    "ebook": "readebook",
}
_OPAC_ITEM_RE = re.compile(r"/(readbook|tugasakhir|skripsi|jurnal|prosiding|readebook)/([^/?#]+)")


class BookingCreateRequest(BaseModel):
    book_id: str = Field(..., min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")
    library_code: str = Field(..., min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    pickup_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    title: Optional[str] = Field(default=None, max_length=300)
    author: Optional[str] = Field(default=None, max_length=300)


class ProposalCreateRequest(BaseModel):
    judul: str = Field(..., min_length=1, max_length=200)
    penulis: str = Field(..., min_length=1, max_length=200)
    penerbit: str = Field(..., min_length=1, max_length=200)
    tahun: str = Field(..., pattern=r"^\d{4}$")
    alasan: str = Field(..., min_length=1, max_length=500)


_MONTHS_ID = (
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)


def _format_indonesian_date(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=error_response(
                code="INVALID_PICKUP_DATE",
                message="pickup_date harus berformat YYYY-MM-DD.",
                module="elibrary",
            ),
        )
    return f"{parsed.day} {_MONTHS_ID[parsed.month - 1]} {parsed.year}"


def normalize_kind(kind: str) -> Optional[str]:
    return ITEM_KIND_ALIASES.get((kind or "").strip().lower())


def _clean_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _node_text(node: Any) -> str:
    if hasattr(node, "get_all_text"):
        return _clean_text(node.get_all_text())
    return _clean_text(getattr(node, "text", ""))


def _strip_cell(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = unescape(re.sub(r"<[^>]+>", " ", value))
    return _clean_text(text)


def _to_int(value: Any) -> Optional[int]:
    text = _clean_text(value)
    m = re.search(r"\d+", text)
    return int(m.group(0)) if m else None


def _absolute_url(url: str) -> str:
    url = (url or "").strip()
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if url.startswith("/"):
        return f"{BASE_URL}{url}"
    return url


def _unique(values: list[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        if value and value not in out:
            out.append(value)
    return out


# ---------------------------------------------------------------------------
# Public parsers
# ---------------------------------------------------------------------------

def _parse_keywords(container: Any) -> list[str]:
    values: list[str] = []
    for li in container.css("ul.list-inline-condensed li"):
        values.append(_clean_text(_node_text(li)))
    return _unique(values)


def _parse_search_container(container: Any, item: dict[str, Any]) -> None:
    kind = item["kind"]
    meta = [_clean_text(_node_text(li)) for li in container.css("ul.list-inline-separate li")]

    author = None
    for li in container.css("li"):
        if li.css("i.icon-user"):
            author = _clean_text(_node_text(li))
            break
    if not author and kind in ("ta", "skripsi", "ebook") and meta and not meta[0].isdigit():
        author = meta[0]
    if author:
        item["authors"] = [author]

    if kind in ("jurnal", "prosiding"):
        if len(meta) >= 1:
            item["publisher"] = meta[0]
        if len(meta) >= 2:
            item["category"] = meta[1]
        if len(meta) >= 3:
            item["isbn"] = meta[2]
        for text in meta:
            m = re.match(r"Eksemplar\s*:\s*(\d+)", text, re.I)
            if m:
                item["copies"] = int(m.group(1))
    else:
        for text in meta:
            lower = text.lower()
            if not text or text == author:
                continue
            if lower.startswith("edisi"):
                value = _clean_text(text.split(":", 1)[-1])
                item["edition"] = value if value and value != "-" else None
            elif lower.startswith("isbn"):
                value = _clean_text(text.split(":", 1)[-1])
                item["isbn"] = value if value and value != "-" else None
            elif lower.startswith("deskripsi"):
                value = _clean_text(text.split(":", 1)[-1])
                item["description"] = value if value and value != "-" else None
            elif lower.startswith("klasifikasi"):
                item["classification"] = _clean_text(text.split(":", 1)[-1]) or None
            elif lower.startswith("kode buku") or lower.startswith("kode ebook"):
                item["code"] = _clean_text(text.split(":", 1)[-1]) or None
            elif lower.startswith("eksemplar"):
                item["copies"] = _to_int(text.split(":", 1)[-1])
            elif lower.startswith("stok"):
                item["stock"] = _to_int(text.split(":", 1)[-1])
            elif re.fullmatch(r"\d{4}", text) and item["year"] is None:
                item["year"] = int(text)
            elif item["publisher"] is None:
                item["publisher"] = text

    block_text = _node_text(container)
    for regex_key, field in (
        (r"Kode\s+Buku\s*:\s*([^|]+)", "code"),
        (r"Kode\s+Ebook\s*:\s*([^|]+)", "code"),
        (r"Klasifikasi\s*:\s*([^|]+)", "classification"),
    ):
        m = re.search(regex_key, block_text, re.I)
        if m and item[field] is None:
            item[field] = _clean_text(m.group(1))

    m = re.search(r"Eksemplar\s*:\s*(\d+)", block_text, re.I)
    if m and item["copies"] is None:
        item["copies"] = int(m.group(1))
    m = re.search(r"Stok\s*:\s*(\d+)", block_text, re.I)
    if m and item["stock"] is None:
        item["stock"] = int(m.group(1))
    m = re.search(r"dilihat\s*:\s*(\d+)", block_text, re.I)
    if m:
        item["views"] = int(m.group(1))
    m = re.search(r"dipinjam\s*:\s*(\d+)", block_text, re.I)
    if m:
        item["borrowed_count"] = int(m.group(1))
    m = re.search(r"Tersedia di\s+(\d+)\s+perpustakaan", block_text, re.I)
    if m:
        item["libraries_count"] = int(m.group(1))

    blockquotes = container.css("blockquote")
    if blockquotes:
        blockquote = blockquotes[0]
        paragraphs = [_clean_text(_node_text(p)) for p in blockquote.css("p")]
        paragraphs = [re.sub(r"\s*Lihat Selengkapnya\s*$", "", p, flags=re.I) for p in paragraphs]
        paragraphs = [p for p in paragraphs if len(p) >= 20]
        if paragraphs:
            item["abstract"] = max(paragraphs, key=len)
    keywords = _parse_keywords(container)
    if keywords:
        item["keywords"] = keywords

    images = container.css("img")
    if not images and getattr(container, "parent", None) is not None:
        images = container.parent.css("img")
    for img in images:
        src = img.attrib.get("src") or img.attrib.get("data-src") or ""
        if src:
            item["cover_url"] = _absolute_url(src)
            break


def parse_opac_search(html: str) -> dict[str, Any]:
    page = Adaptor(html)
    full_text = _node_text(page)
    m_count = re.search(r"Ditemukan\s+(\d+)\s+hasil|(\d+)\s+Total Judul Buku", full_text, re.I)
    total_count = int(m_count.group(1) or m_count.group(2)) if m_count else 0

    seen_urls: set[str] = set()
    items: list[dict[str, Any]] = []
    for anchor in page.css("h4.media-heading a[href]"):
        href = (anchor.attrib.get("href") or "").strip()
        m = _OPAC_ITEM_RE.search(href)
        if not href or not m or href in seen_urls:
            continue
        seen_urls.add(href)
        kind = normalize_kind(m.group(1))
        if not kind:
            continue
        h4 = getattr(anchor, "parent", None)
        container = getattr(h4, "parent", None) if h4 is not None else None
        if container is None:
            container = h4 or anchor
        item: dict[str, Any] = {
            "kind": kind,
            "id": m.group(2),
            "title": _clean_text(anchor.attrib.get("title") or _node_text(anchor)),
            "url": href,
            "authors": [],
            "publisher": None,
            "year": None,
            "edition": None,
            "isbn": None,
            "description": None,
            "code": None,
            "classification": None,
            "copies": None,
            "stock": None,
            "libraries_count": None,
            "views": None,
            "borrowed_count": None,
            "keywords": [],
            "abstract": None,
            "cover_url": None,
            "category": None,
        }
        _parse_search_container(container, item)
        items.append(item)

    return {"total_count": total_count, "items": items}


def parse_book_detail(html: str) -> dict[str, Any]:
    page = Adaptor(html)
    data: dict[str, Any] = {
        "kode_buku": None,
        "kode_klasifikasi": None,
        "judul_buku": None,
        "edisi": None,
        "penulis": None,
        "penerbit": None,
        "bahasa": None,
        "tahun": None,
        "isbn": None,
        "tajuk_subjek": None,
        "deskripsi": None,
        "eksemplar": None,
        "stok": None,
        "petugas": None,
        "sinopsis": None,
        "kata_kunci": [],
        "tersedia_di": [],
        "opsi_perpustakaan": [],
        "cover_url": None,
    }

    key_map = {
        "kode buku": "kode_buku",
        "kode klasifikasi": "kode_klasifikasi",
        "judul buku": "judul_buku",
        "edisi": "edisi",
        "penulis": "penulis",
        "penerbit": "penerbit",
        "bahasa": "bahasa",
        "tahun": "tahun",
        "isbn": "isbn",
        "tajuk subjek": "tajuk_subjek",
        "deskripsi": "deskripsi",
        "eksemplar": "eksemplar",
        "stok": "stok",
        "petugas": "petugas",
    }

    for row in page.css("table tr"):
        cols = [_clean_text(c.text) for c in row.css("td, th")]
        if len(cols) < 2:
            continue
        raw_key = cols[0].lower().replace(":", "").strip()
        val = cols[-1]
        mapped = key_map.get(raw_key)
        if not mapped:
            continue
        if mapped in ("tahun", "eksemplar", "stok"):
            data[mapped] = int(val) if val.isdigit() else 0
        elif val == "-" or not val:
            data[mapped] = None
        else:
            data[mapped] = val

    synopsis = page.css("#css-animate-tab2")
    if synopsis:
        sinopsis_text = _clean_text(_node_text(synopsis[0]))
        data["sinopsis"] = sinopsis_text or None

    blockquotes = page.css("blockquote")
    if blockquotes:
        blockquote = blockquotes[0]
        data["kata_kunci"] = _parse_keywords(blockquote)
        for li in blockquote.css("ul.list-inline-separate li"):
            for part in _node_text(li).split(","):
                name = _clean_text(part)
                if name and name not in data["tersedia_di"]:
                    data["tersedia_di"].append(name)

    for select in page.css("select"):
        if select.attrib.get("id") != "perpus" and select.attrib.get("name") != "perpus":
            continue
        options = []
        for option in select.css("option"):
            code = (option.attrib.get("value") or "").strip()
            label = _node_text(option)
            if not code:
                continue
            m = re.match(r"(.+?)\s*\(Stok\s*:\s*(\d+)\)", label, re.I)
            if m:
                options.append({"kode": code, "nama": _clean_text(m.group(1)), "stok": int(m.group(2))})
            else:
                options.append({"kode": code, "nama": label, "stok": None})
        data["opsi_perpustakaan"] = options

    for img in page.css("img"):
        src = img.attrib.get("src") or img.attrib.get("data-src") or ""
        if "/assets/images/buku/" in src:
            data["cover_url"] = _absolute_url(src)
            break

    return data


def parse_ebook_detail(html: str) -> dict[str, Any]:
    page = Adaptor(html)
    full_text = _node_text(page)
    data: dict[str, Any] = {
        "kode_ebook": None,
        "judul": None,
        "penulis": None,
        "bahasa": None,
        "penerbit": None,
        "edisi": None,
        "tahun": None,
        "tajuk_subjek": None,
        "isbn": None,
        "deskripsi": None,
        "petugas_input": None,
        "tanggal_input": None,
        "dilihat": None,
        "baca_url": None,
        "pdf_url": None,
        "login_required": False,
    }
    mapping = {
        "kode ebook": "kode_ebook",
        "judul": "judul",
        "penulis": "penulis",
        "bahasa": "bahasa",
        "penerbit": "penerbit",
        "edisi": "edisi",
        "tahun": "tahun",
        "tajuk subjek": "tajuk_subjek",
        "isbn": "isbn",
        "deskripsi": "deskripsi",
        "petugas input": "petugas_input",
        "tanggal input": "tanggal_input",
    }
    for p in page.css("p.text-bold"):
        text = _node_text(p)
        if ":" not in text:
            continue
        key, value = text.split(":", 1)
        field = mapping.get(key.strip().lower())
        if field:
            data[field] = _clean_text(value) or None
    if data["tahun"] and str(data["tahun"]).isdigit():
        data["tahun"] = int(data["tahun"])
    m = re.search(r"Dilihat\s*:\s*(\d+)", full_text, re.I)
    if m:
        data["dilihat"] = int(m.group(1))
    for anchor in page.css("a[href]"):
        href = (anchor.attrib.get("href") or "").strip()
        text = _node_text(anchor)
        if not href:
            continue
        if "/pdfview/ViewerJS/" in href or "Baca E-Book" in text:
            data["baca_url"] = _absolute_url(href)
        m_pdf = re.search(r"https?://[^\"'\s#]+\.pdf|/assets/fileebook/[^\"'\s#]+\.pdf", href)
        if m_pdf:
            data["pdf_url"] = _absolute_url(m_pdf.group(0))
    if not data["pdf_url"]:
        m_pdf = re.search(r"https?://[^\"'\s#]+\.pdf|/assets/fileebook/[^\"'\s#]+\.pdf", full_text)
        if m_pdf:
            data["pdf_url"] = _absolute_url(m_pdf.group(0))
    data["login_required"] = bool(re.search(r"Sil(?:ah|a)?kan Login untuk mengakses Ebook", full_text, re.I))
    if data["baca_url"]:
        data["login_required"] = False
    return data


def _parse_thesis_info(page: Adaptor) -> dict[str, Any]:
    info: dict[str, Any] = {}
    container = None
    for heading in page.css("h5"):
        if "Detail Informasi" in _node_text(heading):
            container = getattr(heading, "parent", None)
            break
    if container is None:
        return info
    for li in container.css("ul.list li"):
        text = _node_text(li)
        if not text:
            continue
        if " - " in text and not any(
            text.lower().startswith(label) for label in ("prodi", "kampus", "tahun", "pembimbing", "kode", "status", "diinput", "terakhir", "dilihat")
        ):
            nim, nama = text.split(" - ", 1)
            info["nim"] = _clean_text(nim)
            info["nama"] = _clean_text(nama)
            continue
        if ":" not in text:
            continue
        key, value = text.split(":", 1)
        key = key.strip().lower()
        value = _clean_text(value)
        mapping = {
            "prodi": "prodi",
            "kampus": "kampus",
            "tahun": "tahun",
            "pembimbing": "pembimbing",
            "kode": "kode",
            "status akses": "status_akses",
            "diinput oleh": "diinput_oleh",
            "terakhir update": "terakhir_update",
            "dilihat": "dilihat",
        }
        field = mapping.get(key)
        if not field:
            continue
        if field == "tahun":
            info[field] = int(value) if value.isdigit() else None
        elif field == "dilihat":
            info[field] = _to_int(value)
        else:
            info[field] = value or None
    return info


def parse_thesis_detail(html: str, kind: str) -> dict[str, Any]:
    page = Adaptor(html)
    full_text = _node_text(page)
    title = None
    for heading in page.css("h1"):
        text = _node_text(heading)
        if text and not re.match(r"^(KATA PENGANTAR|ABSTRAK|DAFTAR|BAB)\b", text, re.I):
            title = text
            break
    if not title:
        for heading in page.css("h2"):
            text = _node_text(heading)
            if text and not re.match(r"^(Kata Kunci|DAFTAR|BAB)\b", text, re.I):
                title = text
                break
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        title = _clean_text(m.group(1)) if m else None

    data: dict[str, Any] = {
        "kind": kind,
        "judul": title,
        "nim": None,
        "nama": None,
        "prodi": None,
        "kampus": None,
        "tahun": None,
        "pembimbing": None,
        "kode": None,
        "status_akses": None,
        "diinput_oleh": None,
        "terakhir_update": None,
        "dilihat": None,
        "abstrak": None,
        "full_text_tersedia": False,
    }
    data.update(_parse_thesis_info(page))
    data["full_text_tersedia"] = bool(re.search(r"\bBAB\s+I\b", full_text, re.I) or re.search(r"\bABSTRAK\b", full_text))
    m_abs = re.search(r"(?:^|\n|\s)ABSTRAK\s+(.{40,4000}?)(?:\bKata Kunci\b|\bDAFTAR ISI\b|\bBAB I\b)", full_text, re.I | re.S)
    if m_abs:
        data["abstrak"] = _clean_text(m_abs.group(1)) or None
    return data


def parse_serial_detail(html: str, kind: str) -> dict[str, Any]:
    page = Adaptor(html)
    data: dict[str, Any] = {
        "kind": kind,
        "nama": None,
        "issn_isbn": None,
        "kategori": None,
        "publisher": None,
        "website": None,
        "kode": None,
        "disimpan_di": [],
        "diinput_oleh": None,
        "terakhir_update": None,
        "dilihat": None,
    }
    container = None
    for heading in page.css("h5"):
        if "Detail Informasi" in _node_text(heading):
            container = getattr(heading, "parent", None)
            break
    if container is None:
        return data
    mapping = {
        "nama": "nama",
        "issn/isbn": "issn_isbn",
        "kategori": "kategori",
        "publisher": "publisher",
        "website": "website",
        "kode": "kode",
        "disimpan di perpus": "disimpan_di",
        "diinput oleh": "diinput_oleh",
        "terakhir update": "terakhir_update",
        "dilihat": "dilihat",
    }
    for node in container.css("p, li"):
        text = _node_text(node)
        if ":" not in text:
            continue
        key, value = text.split(":", 1)
        field = mapping.get(key.strip().lower())
        if not field:
            continue
        value = _clean_text(value)
        if field == "dilihat":
            data[field] = _to_int(value)
        elif field == "disimpan_di":
            data[field] = [part.strip() for part in value.split(",") if part.strip()]
        else:
            data[field] = value or None
    return data


def parse_item_detail(html: str, kind: str) -> dict[str, Any]:
    normalized = normalize_kind(kind)
    if normalized == "buku":
        data = parse_book_detail(html)
    elif normalized == "ebook":
        data = parse_ebook_detail(html)
    elif normalized in ("ta", "skripsi"):
        data = parse_thesis_detail(html, normalized)
    elif normalized in ("jurnal", "prosiding"):
        data = parse_serial_detail(html, normalized)
    else:
        raise ValueError(f"Unsupported elibrary kind: {kind}")
    data.setdefault("kind", normalized)
    return data


def parse_downloads(payload: Any) -> dict[str, Any]:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}
    rows = payload.get("data") if isinstance(payload, dict) else []
    items: list[dict[str, Any]] = []
    for row in rows or []:
        if isinstance(row, list):
            cells = [_clean_text(c) if not isinstance(c, str) or "<" not in c else _strip_cell(c) for c in row]
            action = str(row[-1]) if row else ""
            m = re.search(r'href=["\']([^"\']+)', action)
            items.append({
                "no": _to_int(cells[0]) if cells else None,
                "nama": cells[1] if len(cells) > 1 else None,
                "kategori": cells[2] if len(cells) > 2 else None,
                "tanggal_update": cells[3] if len(cells) > 3 else None,
                "url": _absolute_url(m.group(1)) if m else None,
            })
        elif isinstance(row, dict):
            items.append({k: _strip_cell(v) for k, v in row.items()})
    total = payload.get("recordsTotal") if isinstance(payload, dict) else len(items)
    return {"total_count": int(total or 0), "items": items}


def parse_member_dashboard(html: str) -> dict[str, Any]:
    page = Adaptor(html)
    full_text = _node_text(page)
    activities = []
    for li in page.css("ul.list-feed li")[:20]:
        waktu_el = li.css(".text-muted")
        waktu = _node_text(waktu_el[0]) if waktu_el else None
        full = _node_text(li)
        text = full
        if waktu and text.startswith(waktu):
            text = _clean_text(text[len(waktu):])
        activities.append({"waktu": waktu, "teks": text})
    m = re.search(r"tahun\s+(\d{4})", full_text)
    return {
        "belum_pernah_pinjam": bool(re.search(r"belum pernah melakukan peminjaman", full_text, re.I)),
        "tahun_grafik": int(m.group(1)) if m else None,
        "aktivitas": activities,
    }


def parse_member_profile(html: str) -> dict[str, Any]:
    page = Adaptor(html)
    allowed = {
        "NIM": "nim",
        "Nama Lengkap": "nama",
        "Kode Kampus": "kode_kampus",
        "Kode Prodi": "kode_prodi",
        "Kelas": "kelas",
    }
    data: dict[str, Any] = {value: None for value in allowed.values()}
    for label in page.css("label.control-label"):
        label_text = _node_text(label)
        field = allowed.get(label_text)
        if not field:
            continue
        parent = getattr(label, "parent", None)
        if parent is None:
            continue
        inputs = parent.css("input")
        if inputs:
            data[field] = (inputs[0].attrib.get("value") or "").strip() or None
        else:
            data[field] = _node_text(parent) or None
    return data


def parse_member_questionnaire(html: str) -> dict[str, Any]:
    text = _node_text(Adaptor(html))
    active = not bool(re.search(r"Belum Dibuka|tidak ada periode pengisian kuesioner", text, re.I))
    return {"aktif": active, "pesan": text[:300] if not active else None}


def _parse_table(html: str) -> tuple[list[str], list[dict[str, Any]]]:
    page = Adaptor(html)
    for table in page.css("table"):
        headers = [_node_text(th) for th in table.css("th")]
        rows: list[dict[str, Any]] = []
        for tr in table.css("tbody tr"):
            cells = [_node_text(td) for td in tr.css("td")]
            if not cells or (len(cells) == 1 and len(headers) > 1):
                continue
            if headers and len(cells) >= len(headers):
                rows.append({headers[i]: cells[i] for i in range(len(headers))})
            else:
                rows.append({str(i): c for i, c in enumerate(cells)})
        if headers or rows:
            return headers, rows
    return [], []


def parse_reference_services(html: str) -> dict[str, Any]:
    headers, rows = _parse_table(html)
    page = Adaptor(html)
    return {
        "columns": headers,
        "items": rows,
        "form_tersedia": bool(page.css("#formReferensi")),
    }


def _action_ids(row: Any) -> tuple[list[str], list[str], list[str]]:
    """Ambil ID tombol detail/delete dari sel HTML upstream."""
    values: list[Any]
    if isinstance(row, list):
        values = row
    elif isinstance(row, dict):
        values = list(row.values())
    else:
        values = [row]
    ids: list[str] = []
    detail_ids: list[str] = []
    delete_ids: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        for tag in re.findall(r"<[^>]+>", value):
            m_id = re.search(r"""\bid=["']([^"']+)""", tag, re.I)
            if not m_id:
                continue
            action_id = m_id.group(1)
            if action_id not in ids:
                ids.append(action_id)
            classes = re.search(r"""class=["']([^"']+)""", tag, re.I)
            class_text = classes.group(1) if classes else ""
            if "detailbuku_data" in class_text or "detail_data" in class_text:
                if action_id not in detail_ids:
                    detail_ids.append(action_id)
            if "delete_" in class_text:
                if action_id not in delete_ids:
                    delete_ids.append(action_id)
    return ids, detail_ids, delete_ids


def parse_datatable(payload: Any, fields: Optional[list[str]] = None) -> dict[str, Any]:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            payload = {}
    rows = payload.get("data") if isinstance(payload, dict) else []
    items: list[dict[str, Any]] = []
    for row in rows or []:
        ids, detail_ids, delete_ids = _action_ids(row)
        if isinstance(row, dict):
            item = {k: _strip_cell(v) for k, v in row.items()}
        elif isinstance(row, list):
            cells = [_strip_cell(c) for c in row]
            if fields and len(cells) >= len(fields):
                item = {fields[i]: cells[i] for i in range(len(fields))}
                if len(cells) > len(fields):
                    item["extra"] = cells[len(fields):]
            else:
                item = {"cells": cells}
        else:
            item = {"value": _strip_cell(row)}
        if detail_ids:
            item["id"] = detail_ids[0]
            item["detail_id"] = detail_ids[0]
        elif ids:
            item["id"] = ids[0]
        if delete_ids:
            item["delete_id"] = delete_ids[0]
            item["delete_pid"] = delete_ids[0].split("-", 1)[0]
        items.append(item)
    total = payload.get("recordsTotal") if isinstance(payload, dict) else len(items)
    filtered = payload.get("recordsFiltered") if isinstance(payload, dict) else len(items)
    return {"total": int(total or 0), "filtered": int(filtered or 0), "items": items}


def _field_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", _clean_text(value).lower()).strip("_")


def parse_member_record_detail(html: str) -> dict[str, Any]:
    """Parse modal detail member menjadi map field yang stabil."""
    page = Adaptor(html)
    fields: dict[str, str] = {}
    for row in page.css("table tr"):
        cells = [_clean_text(c.text) for c in row.css("td, th")]
        if len(cells) < 2:
            continue
        key = _field_key(cells[0].rstrip(":"))
        value = _clean_text(cells[-1])
        if key and value:
            fields[key] = value
    for node in page.css("p, li"):
        text = _node_text(node)
        if ":" not in text:
            continue
        key, value = text.split(":", 1)
        key = _field_key(key)
        value = _clean_text(value)
        if key and value and key not in fields:
            fields[key] = value
    return {"fields": fields, "text": _node_text(page)[:3000]}


# ---------------------------------------------------------------------------
# Upstream client
# ---------------------------------------------------------------------------

class ElibraryClient(UpstreamSession):
    BASE_URL = BASE_URL
    MODULE = "elibrary"
    HOST_LABEL = "elibrary.bsi.ac.id"
    PROBE_PATH = "/member/homeuser"
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Origin": BASE_URL,
        "Referer": f"{BASE_URL}/loginmember",
    }

    def __init__(self, proxy: Optional[str] = None):
        self._proxy = proxy
        self._client: Optional[httpx.Client] = None
        self._logged_in = False
        self._login_failure: Optional[str] = None
        self._init_upstream_session()

    def get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            self._client = httpx.Client(
                headers=self.HEADERS,
                follow_redirects=True,
                timeout=30.0,
                proxy=self._proxy,
                verify=SHARED_SSL_CONTEXT,
                limits=SHARED_HTTP_LIMITS,
            )
        return self._client

    def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
            self._logged_in = False

    def _fetch_public(self, url: str, error_message: str) -> str:
        for attempt in range(3):
            try:
                res = Fetcher.get(url, timeout=60, impersonate="chrome", proxy=get_proxy())
                if res.status == 200:
                    body = res.body if isinstance(res.body, bytes) else str(res.body).encode("utf-8")
                    return body.decode("utf-8", "ignore")
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_TIMEOUT",
                message=error_message,
                module="elibrary",
            ),
        )

    def fetch_search(self, q: str, opsi: str = "buku", page: int = 1) -> str:
        path = OPAC_RESULT_PATH.get(opsi, "result")
        page_size = OPAC_PAGE_SIZE.get(opsi, 10)
        offset = (page - 1) * page_size
        query = urllib.parse.quote_plus(q)
        url = f"{self.BASE_URL}/opac/{path}/?q={query}&o={urllib.parse.quote_plus(opsi)}&pg={offset}"
        return self._fetch_public(
            url,
            "Layanan perpustakaan kampus sedang mengalami gangguan atau timeout. Silakan coba beberapa saat lagi.",
        )

    def fetch_filter(
        self,
        kind: str,
        page: int = 1,
        library: str = "",
        year_from: str = "",
        year_to: str = "",
        publisher: str = "",
    ) -> str:
        path = OPAC_FILTER_PATH.get(kind)
        if not path:
            raise HTTPException(
                status_code=422,
                detail=error_response(
                    code="INVALID_FILTER_KIND",
                    message="Jenis filter tidak dikenal. Gunakan library, year, atau publisher.",
                    module="elibrary",
                ),
            )
        offset = (page - 1) * OPAC_FILTER_PAGE_SIZE
        params: dict[str, str] = {"pg": str(offset)}
        if kind == "library":
            if not library:
                raise HTTPException(
                    status_code=422,
                    detail=error_response(
                        code="FILTER_VALUE_REQUIRED",
                        message="Parameter library wajib diisi untuk filter perpustakaan.",
                        module="elibrary",
                    ),
                )
            params["lib"] = library
        elif kind == "year":
            if not re.fullmatch(r"\d{4}", year_from or "") or not re.fullmatch(r"\d{4}", year_to or ""):
                raise HTTPException(
                    status_code=422,
                    detail=error_response(
                        code="FILTER_VALUE_REQUIRED",
                        message="year_from dan year_to wajib berupa tahun empat digit.",
                        module="elibrary",
                    ),
                )
            if year_from > year_to:
                raise HTTPException(
                    status_code=422,
                    detail=error_response(
                        code="INVALID_FILTER_RANGE",
                        message="year_from tidak boleh lebih besar dari year_to.",
                        module="elibrary",
                    ),
                )
            params["from"] = year_from
            params["to"] = year_to
        else:
            if not publisher:
                raise HTTPException(
                    status_code=422,
                    detail=error_response(
                        code="FILTER_VALUE_REQUIRED",
                        message="Parameter publisher wajib diisi untuk filter penerbit.",
                        module="elibrary",
                    ),
                )
            params["pub"] = publisher
        url = f"{self.BASE_URL}/opac/{path}/?{urllib.parse.urlencode(params)}"
        return self._fetch_public(
            url,
            "Filter katalog perpustakaan sedang tidak bisa diambil. Silakan coba beberapa saat lagi.",
        )

    def fetch_item(self, kind: str, item_id: str) -> str:
        normalized = normalize_kind(kind)
        if not normalized:
            raise HTTPException(
                status_code=422,
                detail=error_response(
                    code="INVALID_ITEM_KIND",
                    message="Jenis koleksi tidak dikenal. Gunakan buku, ta, skripsi, jurnal, prosiding, atau ebook.",
                    module="elibrary",
                ),
            )
        path = ITEM_KIND_PATH[normalized]
        url = f"{self.BASE_URL}/{path}/{item_id}/detail.html"
        return self._fetch_public(
            url,
            f"Gagal mengambil detail koleksi {item_id}. Silakan coba beberapa saat lagi.",
        )

    def fetch_book(self, book_id: str) -> str:
        return self.fetch_item("buku", book_id)

    def fetch_downloads(self, page: int = 1, per_page: int = 20, search: str = "") -> str:
        start = max(0, (page - 1) * per_page)
        payload = {
            "draw": 1,
            "start": start,
            "length": per_page,
            "search[value]": search or "",
            "order[0][column]": 0,
            "order[0][dir]": "asc",
        }
        for attempt in range(3):
            try:
                res = Fetcher.post(
                    f"{self.BASE_URL}/homepage/datadownload",
                    data=payload,
                    timeout=60,
                    impersonate="chrome",
                    proxy=get_proxy(),
                )
                if res.status == 200:
                    body = res.body if isinstance(res.body, bytes) else str(res.body).encode("utf-8")
                    return body.decode("utf-8", "ignore")
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_TIMEOUT",
                message="Daftar file perpustakaan sedang tidak bisa diambil. Silakan coba beberapa saat lagi.",
                module="elibrary",
            ),
        )

    def login(self, nim: str, password: str) -> bool:
        self._login_failure = "unknown"
        client = self.get_client()
        try:
            resp = client.post(
                f"{self.BASE_URL}/member/authuser",
                data={"email": nim, "password": password},
                follow_redirects=False,
            )
        except Exception as err:
            logger.warning("elibrary login exception for %s: %s", nim, err)
            return False
        if resp.status_code == 429:
            self._login_failure = "throttled"
            return False
        location = resp.headers.get("location", "")
        if resp.status_code in (301, 302, 303, 307, 308) and "login" not in location.lower():
            self._mark_logged_in(nim)
            return True
        if "loginmember" in location.lower() or "loginForm" in resp.text:
            self._login_failure = "credentials"
        return False

    def fetch_page(self, path: str, nim: str, password: str) -> str:
        return self.authed_request("GET", path, nim, password).text

    def post_json(self, path: str, nim: str, password: str, data: Optional[dict[str, Any]] = None) -> Any:
        resp = self.authed_request(
            "POST",
            path,
            nim,
            password,
            data=data or {},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        try:
            return resp.json()
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Respons data perpustakaan tidak valid.",
                    module="elibrary",
                ),
            )

    def post_text(self, path: str, nim: str, password: str, data: Optional[dict[str, Any]] = None) -> str:
        return self.authed_request(
            "POST",
            path,
            nim,
            password,
            data=data or {},
            headers={"X-Requested-With": "XMLHttpRequest"},
        ).text

    def post_action(self, path: str, nim: str, password: str, data: Optional[dict[str, Any]] = None) -> Any:
        resp = self.authed_request(
            "POST",
            path,
            nim,
            password,
            data=data or {},
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message=f"Aksi perpustakaan ditolak upstream (HTTP {resp.status_code}).",
                    module="elibrary",
                ),
            )
        try:
            payload = resp.json()
        except ValueError:
            payload = {
                "status_code": resp.status_code,
                "message": _clean_text(resp.text)[:500] or "Aksi perpustakaan diterima.",
            }
        if isinstance(payload, dict) and payload.get("success") is False:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message=str(payload.get("message") or "Aksi perpustakaan ditolak."),
                    module="elibrary",
                ),
            )
        return payload


class PooledElibraryClient:
    """Per-NIM pool untuk sesi member elibrary (cookie ci_session)."""

    def __init__(self, ttl_seconds: int = 900):
        self._pool = SessionPool(
            lambda nim=None: ElibraryClient(proxy=get_proxy(seed=nim)),
            ttl_seconds=ttl_seconds,
        )

    async def _run(self, nim: str, fn, attempts: int = 3):
        try:
            return await retry_async(fn, attempts=attempts, base_delay=1.0)
        except HTTPException as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict) and detail.get("code") in ("AUTH_EXPIRED", "AUTH_FAILED"):
                self._pool.invalidate(nim)
            raise

    async def fetch_page(self, path: str, nim: str, password: str) -> str:
        def _call():
            return self._pool.get(nim).fetch_page(path, nim, password)
        return await self._run(nim, _call)

    async def post_json(self, path: str, nim: str, password: str, data: Optional[dict[str, Any]] = None) -> Any:
        def _call():
            return self._pool.get(nim).post_json(path, nim, password, data=data)
        return await self._run(nim, _call)

    async def post_text(self, path: str, nim: str, password: str, data: Optional[dict[str, Any]] = None) -> str:
        def _call():
            return self._pool.get(nim).post_text(path, nim, password, data=data)
        return await self._run(nim, _call)

    async def post_action(self, path: str, nim: str, password: str, data: Optional[dict[str, Any]] = None) -> Any:
        def _call():
            return self._pool.get(nim).post_action(path, nim, password, data=data)
        # Mutasi (booking/usulan/hapus): tanpa retry agar timeout tidak bikin submit ganda.
        return await self._run(nim, _call, attempts=1)

    async def evict_idle(self) -> int:
        return await self._pool.evict_idle()

    async def close(self) -> None:
        await self._pool.close()


elibrary_client = ElibraryClient()
pooled_elibrary_client = PooledElibraryClient()

# ---------------------------------------------------------------------------
# API Routes: public mode
# ---------------------------------------------------------------------------

@router.get("/search")
async def search_books(
    q: str = Query(..., min_length=1, max_length=100, description="Kata kunci pencarian"),
    opsi: str = Query(
        default="buku",
        pattern=r"^(semua|buku|ta|skripsi|jurnal|prosiding|ebook)$",
        description="Kategori: semua, buku, ta, skripsi, jurnal, prosiding, ebook",
    ),
    page: int = Query(default=1, ge=1, le=5000, description="Nomor halaman"),
):
    page_size = OPAC_PAGE_SIZE.get(opsi, 10)
    loop = asyncio.get_running_loop()

    def _parse(html: str) -> dict[str, Any]:
        data = parse_opac_search(html)
        data.update({
            "page": page,
            "page_size": page_size,
            "has_more": page * page_size < data["total_count"],
        })
        return data

    return await cached_endpoint(
        module="elibrary",
        name="search",
        fetch=lambda: loop.run_in_executor(None, elibrary_client.fetch_search, q, opsi, page),
        parse=_parse,
        ttl=settings.TTL_LIBRARY,
        cache_params={"q": q, "opsi": opsi, "page": page},
    )


@router.get("/filter/{kind}")
async def filter_books(
    kind: str = Path(..., pattern=r"^(library|year|publisher)$"),
    library: str = Query(default="", max_length=100, description="Filter nama perpustakaan"),
    year_from: str = Query(default="", max_length=4, description="Tahun awal (YYYY)"),
    year_to: str = Query(default="", max_length=4, description="Tahun akhir (YYYY)"),
    publisher: str = Query(default="", max_length=100, description="Filter nama penerbit"),
    page: int = Query(default=1, ge=1, le=5000, description="Nomor halaman"),
):
    if kind not in OPAC_FILTER_PATH:
        raise HTTPException(
            status_code=422,
            detail=error_response(
                code="INVALID_FILTER_KIND",
                message="Jenis filter tidak dikenal. Gunakan library, year, atau publisher.",
                module="elibrary",
            ),
        )
    loop = asyncio.get_running_loop()

    def _parse(html: str) -> dict[str, Any]:
        data = parse_opac_search(html)
        data.update({
            "page": page,
            "page_size": OPAC_FILTER_PAGE_SIZE,
            "has_more": page * OPAC_FILTER_PAGE_SIZE < data["total_count"],
            "filter": {
                "kind": kind,
                "library": library or None,
                "year_from": year_from or None,
                "year_to": year_to or None,
                "publisher": publisher or None,
            },
        })
        return data

    return await cached_endpoint(
        module="elibrary",
        name="filter",
        fetch=lambda: loop.run_in_executor(
            None,
            elibrary_client.fetch_filter,
            kind,
            page,
            library,
            year_from,
            year_to,
            publisher,
        ),
        parse=_parse,
        ttl=settings.TTL_LIBRARY,
        cache_params={
            "kind": kind,
            "page": page,
            "library": library,
            "year_from": year_from,
            "year_to": year_to,
            "publisher": publisher,
        },
    )


@router.get("/book/{book_id}")
async def get_book_detail(book_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]+$")):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="elibrary",
        name="book",
        fetch=lambda: loop.run_in_executor(None, elibrary_client.fetch_book, book_id),
        parse=parse_book_detail,
        ttl=settings.TTL_LIBRARY,
        cache_params={"book_id": book_id},
    )


@router.get("/item/{kind}/{item_id}")
async def get_item_detail(
    kind: str = Path(..., pattern=r"^[A-Za-z0-9_-]+$"),
    item_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]+$"),
):
    normalized = normalize_kind(kind)
    if not normalized:
        raise HTTPException(
            status_code=422,
            detail=error_response(
                code="INVALID_ITEM_KIND",
                message="Jenis koleksi tidak dikenal. Gunakan buku, ta, skripsi, jurnal, prosiding, atau ebook.",
                module="elibrary",
            ),
        )
    loop = asyncio.get_running_loop()

    def _parse(html: str) -> dict[str, Any]:
        data = parse_item_detail(html, normalized)
        data["kind"] = normalized
        data["id"] = item_id
        return data

    return await cached_endpoint(
        module="elibrary",
        name="item",
        fetch=lambda: loop.run_in_executor(None, elibrary_client.fetch_item, normalized, item_id),
        parse=_parse,
        ttl=settings.TTL_LIBRARY,
        cache_params={"kind": normalized, "item_id": item_id},
    )


@router.get("/downloads")
async def list_downloads(
    page: int = Query(default=1, ge=1, le=200),
    per_page: int = Query(default=20, ge=1, le=100),
    search: str = Query(default="", max_length=100),
):
    loop = asyncio.get_running_loop()

    def _parse(raw: str) -> dict[str, Any]:
        data = parse_downloads(raw)
        data.update({
            "page": page,
            "page_size": per_page,
            "has_more": page * per_page < data["total_count"],
        })
        return data

    return await cached_endpoint(
        module="elibrary",
        name="downloads",
        fetch=lambda: loop.run_in_executor(None, elibrary_client.fetch_downloads, page, per_page, search),
        parse=_parse,
        ttl=settings.TTL_LIBRARY,
        cache_params={"page": page, "per_page": per_page, "search": search},
    )


# ---------------------------------------------------------------------------
# API Routes: member mode (read-only)
# ---------------------------------------------------------------------------

async def _member_get(path: str, creds: tuple[str, str], parser) -> dict[str, Any]:
    nim, password = creds
    raw = await pooled_elibrary_client.fetch_page(path, nim, password)
    return success_response(data=parser(raw))


async def _member_record_detail(
    path: str,
    record_id: str,
    record_type: str,
    creds: tuple[str, str],
) -> dict[str, Any]:
    nim, password = creds
    raw = await pooled_elibrary_client.post_text(path, nim, password, data={"id": record_id})
    data = parse_member_record_detail(raw)
    data.update({"id": record_id, "type": record_type})
    return success_response(data=data)


async def _member_table(
    path: str,
    creds: tuple[str, str],
    fields: list[str],
    page: int,
    per_page: int,
    search: str,
) -> dict[str, Any]:
    nim, password = creds
    payload = {
        "draw": 1,
        "start": max(0, (page - 1) * per_page),
        "length": per_page,
        "search[value]": search or "",
        "order[0][column]": 0,
        "order[0][dir]": "asc",
    }
    raw = await pooled_elibrary_client.post_json(path, nim, password, data=payload)
    data = parse_datatable(raw, fields)
    data.update({
        "page": page,
        "page_size": per_page,
        "has_more": page * per_page < data["total"],
    })
    return success_response(data=data)


@router.get("/me")
async def member_dashboard(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    return await _member_get("/member/homeuser", creds, parse_member_dashboard)


@router.get("/me/profile")
async def member_profile(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    return await _member_get("/member/datauser", creds, parse_member_profile)


@router.get("/me/loans")
async def member_loans(
    page: int = Query(default=1, ge=1, le=200),
    per_page: int = Query(default=20, ge=1, le=100),
    search: str = Query(default="", max_length=100),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    return await _member_table(
        "/member/riwayatpinjam/datalaporanpinjam",
        creds,
        ["nib", "tgl_pinjam", "tgl_harus_kembali", "petugas_pinjam", "tgl_kembali", "telat", "denda", "petugas_kembali"],
        page,
        per_page,
        search,
    )


@router.get("/me/bookings")
async def member_bookings(
    page: int = Query(default=1, ge=1, le=200),
    per_page: int = Query(default=20, ge=1, le=100),
    search: str = Query(default="", max_length=100),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    return await _member_table(
        "/member/bookingmhs/databooking",
        creds,
        ["kode_booking", "nim", "kode_buku", "tgl_booking", "tgl_ambil", "perpustakaan", "aksi"],
        page,
        per_page,
        search,
    )


@router.get("/me/fines")
async def member_fines(
    page: int = Query(default=1, ge=1, le=200),
    per_page: int = Query(default=20, ge=1, le=100),
    search: str = Query(default="", max_length=100),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    return await _member_table(
        "/member/keterlambatanmhs/datapinjaman",
        creds,
        ["nib", "tgl_pinjam", "tgl_harus_kembali", "telat", "denda"],
        page,
        per_page,
        search,
    )


@router.get("/me/proposals")
async def member_proposals(
    page: int = Query(default=1, ge=1, le=200),
    per_page: int = Query(default=20, ge=1, le=100),
    search: str = Query(default="", max_length=100),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    return await _member_table(
        "/member/usulanbukumhs/dataAdmin",
        creds,
        ["no", "judul", "penulis", "penerbit", "tahun", "tgl_entry", "alasan", "aksi"],
        page,
        per_page,
        search,
    )


@router.get("/me/loans/{record_id}")
async def member_loan_detail(
    record_id: str = Path(..., pattern=r"^[A-Za-z0-9._-]+$"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    return await _member_record_detail(
        "/member/riwayatpinjam/fetchdetail", record_id, "loan", creds
    )


@router.get("/me/bookings/{record_id}")
async def member_booking_detail(
    record_id: str = Path(..., pattern=r"^[A-Za-z0-9._-]+$"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    return await _member_record_detail(
        "/member/bookingmhs/fetchdetail", record_id, "booking", creds
    )


@router.get("/me/proposals/{record_id}")
async def member_proposal_detail(
    record_id: str = Path(..., pattern=r"^[A-Za-z0-9._-]+$"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    return await _member_record_detail(
        "/member/usulanbukumhs/fetchdetail", record_id, "proposal", creds
    )


@router.post("/me/bookings")
async def member_create_booking(
    payload: BookingCreateRequest,
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    title = payload.title
    author = payload.author
    if not title or not author:
        info = await pooled_elibrary_client.post_json(
            "/homepage/fetchCekpinjam",
            nim,
            password,
            data={"id": payload.book_id},
        )
        if not isinstance(info, dict):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Data buku untuk booking tidak valid.",
                    module="elibrary",
                ),
            )
        title = title or info.get("judul") or info.get("title")
        author = author or info.get("penulis") or info.get("author")
    if not title or not author:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_ERROR",
                message="Judul atau penulis buku tidak ditemukan untuk booking.",
                module="elibrary",
            ),
        )
    action = await pooled_elibrary_client.post_action(
        "/homepage/cekpeminjaman",
        nim,
        password,
        data={
            "jud": str(title),
            "penu": str(author),
            "daterange": _format_indonesian_date(payload.pickup_date),
            "perpus": payload.library_code,
            "idbook": payload.book_id,
            "ambil": payload.pickup_date,
        },
    )
    return success_response(data={
        "book_id": payload.book_id,
        "library_code": payload.library_code,
        "pickup_date": payload.pickup_date,
        "upstream": action,
    })


@router.delete("/me/bookings/{booking_id}")
async def member_delete_booking(
    booking_id: str = Path(..., pattern=r"^[A-Za-z0-9._-]+$"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    action = await pooled_elibrary_client.post_action(
        f"/member/bookingmhs/hapus/{booking_id}",
        nim,
        password,
        data={"delete": booking_id},
    )
    return success_response(data={
        "booking_id": booking_id,
        "upstream": action,
    })


@router.post("/me/proposals")
async def member_create_proposal(
    payload: ProposalCreateRequest,
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    action = await pooled_elibrary_client.post_action(
        "/member/usulanbukumhs/add",
        nim,
        password,
        data={
            "judul": payload.judul,
            "penulis": payload.penulis,
            "penerbit": payload.penerbit,
            "tahun": payload.tahun,
            "alasan": payload.alasan,
        },
    )
    return success_response(data={
        "judul": payload.judul,
        "upstream": action,
    })


@router.delete("/me/proposals/{proposal_id}")
async def member_delete_proposal(
    proposal_id: str = Path(..., pattern=r"^[A-Za-z0-9._-]+$"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    action = await pooled_elibrary_client.post_action(
        f"/member/usulanbukumhs/hapususulanbuku/{proposal_id}",
        nim,
        password,
        data={"delete": proposal_id},
    )
    return success_response(data={
        "proposal_id": proposal_id,
        "upstream": action,
    })


@router.get("/me/reference-services")
async def member_reference_services(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    return await _member_get("/member/layanan_referensi_mhs", creds, parse_reference_services)


@router.get("/me/questionnaire/status")
async def member_questionnaire_status(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    return await _member_get("/member/kuesioner_mhs", creds, parse_member_questionnaire)


@router.get("/me/ebook/{ebook_id}")
async def member_ebook(
    ebook_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]+$"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    raw = await pooled_elibrary_client.fetch_page(f"/readebook/{ebook_id}/detail.html", nim, password)
    data = parse_ebook_detail(raw)
    data["kind"] = "ebook"
    data["id"] = ebook_id
    return success_response(data=data)
