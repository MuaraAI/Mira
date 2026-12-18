import asyncio
import html as html_lib
import json
import logging
import re
import urllib.parse
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Path, Query, status
from scrapling.fetchers import Fetcher, FetcherSession
from scrapling.parser import Adaptor

from app.config import settings
from app.envelope import error_response
from app.proxy import get_proxy
from app.router_helper import cached_endpoint

logger = logging.getLogger("app.repository")
router = APIRouter(prefix="/v1/repository", tags=["repository"])

BASE_URL = "https://repository.bsi.ac.id"
_ITEM_ID_RE = re.compile(r"/repo/(\d+)/")
_FILE_RE = re.compile(r"/repo/files/(\d+)/download/([^?#]+)")
_DATE_RE = re.compile(
    r"(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})(?:[,\s]+(\d{1,2}):(\d{2}))?"
)
_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T\s]+(\d{1,2}):(\d{2}))?")
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
_TOKEN_RE = re.compile(r"""var\s+searchToken\s*=\s*["']([^"']+)["']""")
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_BROWSE_PATHS = {
    "years": "tahun",
    "fields": "bidangilmu",
    "categories": "kategori",
    "units": "unitkerja",
    "authors": "author",
}
_BROWSE_ALIASES = {
    **{kind: kind for kind in _BROWSE_PATHS},
    **{path: kind for kind, path in _BROWSE_PATHS.items()},
}


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _element_text(element: Any) -> str:
    return _clean(element.get_all_text() if element is not None else "")


def _absolute_url(href: str) -> str:
    href = (href or "").strip().replace(" ", "%20")
    if not href:
        return ""
    return href if href.startswith("http") else f"{BASE_URL}{href}"


def _parse_date(value: str) -> tuple[Optional[str], Optional[int]]:
    text = _clean(value)
    iso_match = _ISO_DATE_RE.search(text)
    if iso_match:
        year = int(iso_match.group(1))
        date = f"{year:04d}-{int(iso_match.group(2)):02d}-{int(iso_match.group(3)):02d}"
        if iso_match.group(4) is not None:
            date += f"T{int(iso_match.group(4)):02d}:{int(iso_match.group(5)):02d}:00"
        return date, year
    match = _DATE_RE.search(text)
    if match:
        day = int(match.group(1))
        month = _MONTHS.get(match.group(2)[:3].lower())
        year = int(match.group(3))
        if month:
            date = f"{year:04d}-{month:02d}-{day:02d}"
            if match.group(4) is not None:
                date += f"T{int(match.group(4)):02d}:{int(match.group(5)):02d}:00"
            return date, year
    year_match = _YEAR_RE.search(text)
    return None, int(year_match.group(0)) if year_match else None


def _split_authors(value: str) -> list[str]:
    cleaned = _clean(value).lstrip(":").strip()
    if not cleaned:
        return []
    authors: list[str] = []
    for part in cleaned.split(";"):
        author = _clean(part)
        if author and author not in authors:
            authors.append(author)
    return authors


def _strip_html(value: str) -> str:
    return _clean(re.sub(r"<[^>]+>", " ", html_lib.unescape(value or "")))


def _parse_views(block: Any) -> Optional[int]:
    for icon in block.css("i.fa-eye"):
        match = re.search(r"\b(\d+)\b", _element_text(icon.parent if icon.parent else icon))
        if match:
            return int(match.group(1))
    return None


def _item_from_card(block: Any) -> Optional[dict[str, Any]]:
    link = None
    for anchor in block.css("h3 a, a[href*='/repo/']"):
        href = anchor.attrib.get("href") or ""
        if _ITEM_ID_RE.search(_absolute_url(href)):
            link = anchor
            break
    if link is None:
        return None

    href = link.attrib.get("href") or ""
    url = _absolute_url(href)
    id_match = _ITEM_ID_RE.search(url)
    if not id_match:
        return None

    title = _clean(link.attrib.get("title") or link.text)
    if not title:
        title = _clean(urllib.parse.unquote(url.rsplit("/", 1)[-1]).replace("-", " "))
    if len(title) <= 5:
        return None

    date_text = ""
    for icon in block.css("i.fa-calendar"):
        date_text = _clean(icon.text)
        if date_text:
            break
    if not date_text:
        date_text = _clean(block.css("div.post-date")[0].text) if block.css("div.post-date") else ""
    date, year = _parse_date(date_text)

    author_text = ""
    for author in block.css("small.text-muted"):
        author_text = _element_text(author)
        if author_text:
            break
    authors = _split_authors(author_text)

    abstract = ""
    if block.css("p"):
        abstract = _clean(block.css("p")[0].text)

    thumbnail = ""
    if block.css("img"):
        thumbnail = _absolute_url(block.css("img")[0].attrib.get("src") or "")

    return {
        "id": id_match.group(1),
        "title": title,
        "url": url,
        "year": year,
        "date": date,
        "authors": authors,
        "abstract": abstract,
        "views": _parse_views(block),
        "thumbnail": thumbnail,
    }


def parse_repository_items(html_text: str) -> list[dict[str, Any]]:
    """Item publikasi dari halaman repository kampus.

    Halaman live 2026 memakai tiga bentuk markup:
    - ``div.research-box1`` untuk hasil pencarian AJAX, halaman
      ``/repo/latest``, dan filter tahun/bidang ilmu/kategori;
    - ``div.single-item`` untuk carousel beranda;
    - ``li`` untuk sidebar "Kiriman Terbaru".
    Bila kartu ``research-box1`` ada, hanya kartu itu yang dipakai supaya
    sidebar dan item populer tidak ikut masuk hasil pencarian.
    """
    page = Adaptor(html_text)
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def add(item: Optional[dict[str, Any]]) -> None:
        if item and item["url"] not in seen_urls:
            seen_urls.add(item["url"])
            items.append(item)

    cards = page.css("div.research-box1")
    if cards:
        for card in cards:
            add(_item_from_card(card))
        return items

    for el in page.css("div.ep_view_blurb, p.ep_view_blurb, div.ep_search_results"):
        date, year = _parse_date(el.text)
        for anchor in el.css("a"):
            href = anchor.attrib.get("href") or ""
            url = _absolute_url(href)
            id_match = _ITEM_ID_RE.search(url) or re.search(r"/(?:viewitem|id/eprint)/(\d+)", url)
            if id_match:
                add(
                    {
                        "id": id_match.group(1),
                        "title": _clean(anchor.text),
                        "url": url,
                        "year": year,
                        "date": date,
                        "authors": [],
                        "abstract": "",
                        "views": None,
                        "thumbnail": "",
                    }
                )

    for block in page.css("div.single-item, li"):
        links: list[tuple[str, str, str]] = []
        for anchor in block.css("a"):
            href = anchor.attrib.get("href") or ""
            url = _absolute_url(href)
            if href and _ITEM_ID_RE.search(url):
                links.append((url, _clean(anchor.attrib.get("title") or anchor.text), href))
        if not links:
            continue
        counts: dict[str, int] = {}
        for url, _title, _href in links:
            counts[url] = counts.get(url, 0) + 1
        main_url = max(counts.items(), key=lambda pair: pair[1])[0]
        if main_url in seen_urls:
            continue
        titles = [title for url, title, _href in links if url == main_url and title]
        if not titles:
            continue
        title = max(titles, key=len)
        if "hits" in title.lower():
            continue
        date_text = ""
        if block.css("i.fa-calendar"):
            date_text = _clean(block.css("i.fa-calendar")[0].text)
        if not date_text and block.css("div.post-date"):
            date_text = _clean(block.css("div.post-date")[0].text)
        date, year = _parse_date(date_text or block.text)
        authors: list[str] = []
        if block.css("small.text-muted"):
            authors = _split_authors(block.css("small.text-muted")[0].text)
        abstract = _clean(block.css("p")[0].text) if block.css("p") else ""
        thumbnail = _absolute_url(block.css("img")[0].attrib.get("src") or "") if block.css("img") else ""
        id_match = _ITEM_ID_RE.search(main_url)
        if not id_match:
            continue
        add(
            {
                "id": id_match.group(1),
                "title": title,
                "url": main_url,
                "year": year,
                "date": date,
                "authors": authors,
                "abstract": abstract,
                "views": _parse_views(block),
                "thumbnail": thumbnail,
            }
        )

    return items


def parse_repository_files(html_text: str) -> list[dict[str, Any]]:
    """Berkas PDF dari pencarian repository tipe ``file``."""
    page = Adaptor(html_text)
    files: list[dict[str, Any]] = []
    seen: set[str] = set()

    for block in page.css("div.courses-box3"):
        anchor = None
        for candidate in block.css("h3.item-title a, a[href*='/repo/files/']"):
            if _FILE_RE.search(candidate.attrib.get("href") or ""):
                anchor = candidate
                break
        if anchor is None:
            continue
        url = _absolute_url(anchor.attrib.get("href") or "")
        match = _FILE_RE.search(url)
        if not match:
            continue
        file_id = match.group(1)
        if file_id in seen:
            continue
        seen.add(file_id)

        filename = _clean(anchor.text) or urllib.parse.unquote(match.group(2))
        info = _element_text(block)
        created_match = re.search(r"Created at\s*:\s*(.*?)(?=Terakhir unduh|diunduh|$)", info, re.I)
        last_match = re.search(r"Terakhir unduh\s*:\s*(.*?)(?=diunduh|$)", info, re.I)
        download_match = re.search(r"diunduh\s*:\s*(\d+)x", info, re.I)
        thumbnail = _absolute_url(block.css("img")[0].attrib.get("src") or "") if block.css("img") else ""

        files.append(
            {
                "file_id": file_id,
                "filename": filename,
                "url": url,
                "thumbnail": thumbnail,
                "created_at": _clean(created_match.group(1)) if created_match else "",
                "last_downloaded_at": _clean(last_match.group(1)) if last_match else "",
                "downloads": int(download_match.group(1)) if download_match else None,
            }
        )

    return files


def _extract_total_pages(html_text: str) -> int:
    page_numbers = [int(number) for number in re.findall(r"[?&]page=(\d+)", html_text)]
    return max(page_numbers) if page_numbers else 1


def _normalize_browse_kind(kind: str) -> str:
    canonical = _BROWSE_ALIASES.get(_clean(kind).lower())
    if not canonical:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=error_response(
                code="INVALID_BROWSE_KIND",
                message="Jenis browse harus salah satu: years, fields, categories, units, authors",
                module="repository",
            ),
        )
    return canonical


def parse_repository_listing(html_text: str, page: int = 1) -> dict[str, Any]:
    """Daftar item + metadata pagination dari halaman HTML repository."""
    items = parse_repository_items(html_text)
    total_pages = _extract_total_pages(html_text)
    return {
        "page": page,
        "total_pages": total_pages,
        "has_more": page < total_pages,
        "items": items,
    }


def parse_repository_facets(html_text: str, kind: str) -> list[dict[str, Any]]:
    """Daftar facet (tahun, bidang ilmu, kategori, unit kerja, penulis)."""
    page = Adaptor(html_text)
    path = _BROWSE_PATHS[_normalize_browse_kind(kind)]
    facets: list[dict[str, Any]] = []

    for block in page.css("div.courses-box3"):
        anchors = block.css("h3.item-title a") or block.css("a[href*='/repo/']")
        if not anchors:
            continue
        anchor = anchors[0]
        url = _absolute_url(anchor.attrib.get("href") or "")
        if f"/repo/{path}/" not in url:
            continue

        name = _clean(anchor.text) or urllib.parse.unquote(url.rsplit("/", 1)[-1]).replace("-", " ")
        description = ""
        if block.css("p.item-content"):
            description = _strip_html(_element_text(block.css("p.item-content")[0]))
        meta = [_element_text(item) for item in block.css("ul.courses-info li")]
        if not meta and block.css("ul.courses-info"):
            meta = [_element_text(block.css("ul.courses-info")[0])]
        meta = [item for item in meta if item]

        count = None
        count_match = re.search(
            r"(\d[\d,]*)\s+(?:hits|repository|tulisan)",
            " ".join([description, *meta]),
            re.I,
        )
        if count_match:
            count = int(count_match.group(1).replace(",", ""))

        if kind == "years" or path == "tahun":
            year_match = re.search(rf"/repo/{path}/(\d+)/(\d+)", url)
            if not year_match:
                continue
            start, end = int(year_match.group(1)), int(year_match.group(2))
            facets.append(
                {
                    "id": f"{start}-{end}",
                    "name": name,
                    "url": url,
                    "description": description,
                    "meta": meta,
                    "count": count,
                    "start": start,
                    "end": end,
                }
            )
            continue

        value_match = re.search(rf"/repo/{path}/([^/?#]+)", url)
        if not value_match:
            continue
        raw_value = value_match.group(1)
        value = urllib.parse.unquote_plus(raw_value) if kind == "authors" else raw_value
        facets.append(
            {
                "id": value,
                "name": name,
                "url": url,
                "description": description,
                "meta": meta,
                "count": count,
            }
        )

    return facets


def parse_repository_facet_listing(html_text: str, kind: str, page: int = 1) -> dict[str, Any]:
    canonical = _normalize_browse_kind(kind)
    total_pages = _extract_total_pages(html_text)
    return {
        "kind": canonical,
        "page": page,
        "total_pages": total_pages,
        "has_more": page < total_pages,
        "items": parse_repository_facets(html_text, canonical),
    }


def parse_repository_search_payload(payload: Any) -> dict[str, Any]:
    """Respons AJAX ``/repo/search-q`` menjadi daftar item atau berkas."""
    data = json.loads(payload) if isinstance(payload, str) else payload
    if not isinstance(data, dict):
        raise ValueError("Respons pencarian repository bukan objek JSON")

    kind = data.get("type") or "item"
    html_text = data.get("html") or ""
    items = parse_repository_files(html_text) if kind == "file" else parse_repository_items(html_text)
    page = int(data.get("current_page") or 1)
    total_pages = int(data.get("last_page") or 1)
    return {
        "query": data.get("keysearch"),
        "type": kind,
        "page": page,
        "total_pages": total_pages,
        "has_more": page < total_pages,
        "items": items,
    }


def _meta_values(page: Any, name: str) -> list[str]:
    values: list[str] = []
    for meta in page.css("meta"):
        meta_name = meta.attrib.get("name") or meta.attrib.get("property")
        if meta_name == name:
            value = _clean(html_lib.unescape(meta.attrib.get("content") or ""))
            if value:
                values.append(value)
    return values


def _first_meta(page: Any, *names: str) -> str:
    for name in names:
        values = _meta_values(page, name)
        if values:
            return values[0]
    return ""


def _parse_keywords(page: Any) -> list[str]:
    raw = _first_meta(page, "keywords", "citation_keywords")
    keywords: list[str] = []
    for chunk in re.split(r"[,;]", raw):
        value = re.sub(r"^Kata Kunci\s*:\s*", "", chunk.strip(), flags=re.I)
        if value and value not in keywords:
            keywords.append(value)
    return keywords


def parse_repository_item_detail(html_text: str) -> dict[str, Any]:
    """Detail satu item repository dari halaman ``viewitem``."""
    page = Adaptor(html_text)
    title = _first_meta(page, "citation_title", "DC.Title")
    if not title:
        heading = page.css("h1, h2.title-default-left-bold")
        title = _clean(heading[0].text) if heading else ""

    authors: list[str] = []
    for name in ("citation_author", "DC.Creator.PersonalName", "DC.Creator"):
        for value in _meta_values(page, name):
            author = _split_authors(value)
            for item in author:
                if item not in authors:
                    authors.append(item)
    if not authors:
        for anchor in page.css("a[target='_author']"):
            for author in _split_authors(anchor.text):
                if author not in authors:
                    authors.append(author)

    abstract = _strip_html(_first_meta(page, "DCTERMS.abstract"))
    if not abstract:
        paragraphs = page.css(".news-box p")
        if paragraphs:
            candidate = _element_text(paragraphs[0])
            if candidate and candidate != title:
                abstract = candidate
    date, year = _parse_date(_first_meta(page, "DC.Date.created", "citation_date", "DCTERMS.issued"))
    if not year:
        year_text = _first_meta(page, "DCTERMS.issued")
        year_match = re.search(r"\b(19|20)\d{2}\b", year_text)
        year = int(year_match.group(0)) if year_match else None

    url = _first_meta(page, "DC.Identifier.URI", "citation_abstract_html_url")
    id_text = _first_meta(page, "DC.Identifier")
    id_match = re.search(r"\d+", id_text or url)
    views: Optional[int] = None
    for icon in page.css("i.fa-eye"):
        match = re.search(r"\b(\d+)\b", _element_text(icon.parent if icon.parent else icon))
        if match:
            views = int(match.group(1))
            break

    files: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for block in page.css("div.news-event-area li"):
        anchor = None
        for candidate in block.css("a[href*='/repo/files/']"):
            if _FILE_RE.search(candidate.attrib.get("href") or ""):
                anchor = candidate
                break
        if anchor is None:
            continue
        file_url = _absolute_url(anchor.attrib.get("href") or "")
        match = _FILE_RE.search(file_url)
        if not match or match.group(1) in seen_files:
            continue
        seen_files.add(match.group(1))
        info = _element_text(block)
        last_match = re.search(
            r"Terakhir download\s+(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}(?:[,\s]+\d{1,2}:\d{2})?)",
            info,
            re.I,
        )
        download_match = re.search(r"diunduh\s+(\d+)x", info, re.I)
        size_match = re.search(r"Ukuran\s+([\d.,]+\s*[KMG]B)", info, re.I)
        paragraph = block.css("p")
        files.append(
            {
                "file_id": match.group(1),
                "filename": _clean(anchor.text) or urllib.parse.unquote(match.group(2)),
                "url": file_url,
                "alternative_name": _clean(paragraph[0].text) if paragraph else "",
                "size": size_match.group(1) if size_match else "",
                "downloads": int(download_match.group(1)) if download_match else None,
                "last_downloaded_at": _clean(last_match.group(1)) if last_match else "",
                "thumbnail": _absolute_url(block.css("img")[0].attrib.get("src") or "")
                if block.css("img")
                else "",
            }
        )

    thumbnail = ""
    for image in page.css("img[src*='/repo/'], img[src*='/thumb']"):
        src = image.attrib.get("src") or ""
        if "thumb" in src:
            thumbnail = _absolute_url(src)
            break

    pages = ""
    first_page = _first_meta(page, "citation_firstpage")
    last_page = _first_meta(page, "citation_lastpage")
    if first_page or last_page:
        pages = f"{first_page or ''}-{last_page or ''}".strip("-")

    return {
        "id": id_match.group(0) if id_match else "",
        "title": title,
        "url": _absolute_url(url),
        "year": year,
        "date": date,
        "authors": authors,
        "abstract": abstract,
        "keywords": _parse_keywords(page),
        "field": _first_meta(page, "DC.Subject"),
        "category": _first_meta(page, "DC.Type.articleType"),
        "publisher": _first_meta(page, "citation_publisher"),
        "language": _first_meta(page, "DC.Language", "citation_language"),
        "pages": pages,
        "views": views,
        "thumbnail": thumbnail,
        "files": files,
    }


class RepositoryClient:
    BASE_URL = BASE_URL

    @staticmethod
    def _decode(response: Any) -> str:
        body = response.body
        return body.decode("utf-8", "ignore") if isinstance(body, bytes) else str(body)

    def _html(self, url: str, not_found: bool = False) -> str:
        try:
            response = Fetcher.get(url, timeout=30, impersonate="chrome", proxy=get_proxy())
        except Exception as exc:
            logger.warning("Gagal mengambil repository %s: %s", url, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Layanan repository kampus sedang mengalami gangguan atau timeout",
                    module="repository",
                ),
            ) from exc
        if response.status == 200:
            return self._decode(response)
        if not_found and response.status == 404:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=error_response(code="NOT_FOUND", message="Item repository tidak ditemukan", module="repository"),
            )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_ERROR", message=f"Status {response.status}", module="repository"
            ),
        )

    def fetch_recent(self, page: int = 1) -> str:
        return self._html(f"{self.BASE_URL}/repo/latest?page={page}")

    def fetch_item(self, item_id: str) -> str:
        return self._html(f"{self.BASE_URL}/index.php/repo/viewitem/{item_id}", not_found=True)

    def fetch_browse_facets(self, kind: str, page: int = 1) -> str:
        canonical = _normalize_browse_kind(kind)
        return self._html(f"{self.BASE_URL}/repo/{_BROWSE_PATHS[canonical]}?page={page}")

    def fetch_browse_items(self, kind: str, value: str, page: int = 1) -> str:
        canonical = _normalize_browse_kind(kind)
        path = _BROWSE_PATHS[canonical]
        cleaned = _clean(value)
        if canonical == "years":
            year_match = re.fullmatch(r"(\d{1,12})-(\d{1,12})", cleaned)
            if not year_match:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=error_response(
                        code="INVALID_BROWSE_VALUE",
                        message="Range tahun harus berformat YYYY-YYYY",
                        module="repository",
                    ),
                )
            target = f"{year_match.group(1)}/{year_match.group(2)}"
        elif canonical == "authors":
            if not cleaned:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=error_response(
                        code="INVALID_BROWSE_VALUE",
                        message="Nama penulis tidak boleh kosong",
                        module="repository",
                    ),
                )
            target = urllib.parse.quote_plus(cleaned, safe="")
        else:
            if not re.fullmatch(r"\d+", cleaned):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=error_response(
                        code="INVALID_BROWSE_VALUE",
                        message="ID browse harus berupa angka",
                        module="repository",
                    ),
                )
            target = cleaned
        return self._html(f"{self.BASE_URL}/repo/{path}/{target}?page={page}", not_found=True)

    def fetch_search(self, q: str, kind: str = "item", page: int = 1) -> dict[str, Any]:
        """Cari repository lewat AJAX resmi, termasuk cookie dan search token.

        Halaman ``/repo/cari`` hanya shell. Hasil sebenarnya diambil browser
        lewat ``/repo/search-q/{q}?type=item|file&page=N`` dengan cookie sesi
        dan header ``X-Search-Token`` dari halaman shell.
        """
        keyword = _clean(q)
        if not keyword:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=error_response(code="INVALID_QUERY", message="Kata kunci pencarian tidak boleh kosong", module="repository"),
            )

        bootstrap_url = f"{self.BASE_URL}/repo/cari?q={urllib.parse.quote_plus(keyword)}"
        ajax_url = f"{self.BASE_URL}/repo/search-q/{urllib.parse.quote(keyword, safe='')}"
        headers = {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": bootstrap_url,
        }

        try:
            with FetcherSession(impersonate="chrome", timeout=30, proxy=get_proxy()) as session:
                for attempt in range(2):
                    bootstrap = session.get(bootstrap_url, headers={"Accept": "text/html,application/xhtml+xml"})
                    if bootstrap.status != 200:
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=error_response(
                                code="UPSTREAM_ERROR",
                                message=f"Status halaman pencarian {bootstrap.status}",
                                module="repository",
                            ),
                        )
                    token_match = _TOKEN_RE.search(html_lib.unescape(self._decode(bootstrap)))
                    if not token_match:
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=error_response(
                                code="UPSTREAM_ERROR",
                                message="Token pencarian repository tidak ditemukan",
                                module="repository",
                            ),
                        )
                    response = session.get(
                        ajax_url,
                        params={"type": kind, "page": page},
                        headers={**headers, "X-Search-Token": token_match.group(1)},
                    )
                    if response.status in (403, 419) and attempt == 0:
                        continue
                    if response.status != 200:
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=error_response(
                                code="UPSTREAM_ERROR",
                                message=f"Status pencarian repository {response.status}",
                                module="repository",
                            ),
                        )
                    try:
                        payload = json.loads(self._decode(response))
                    except json.JSONDecodeError as exc:
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=error_response(
                                code="UPSTREAM_ERROR",
                                message="Respons pencarian repository bukan JSON",
                                module="repository",
                            ),
                        ) from exc
                    message = str(payload.get("message") or "").lower() if isinstance(payload, dict) else ""
                    if "token" in message:
                        if attempt == 0:
                            continue
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=error_response(
                                code="UPSTREAM_ERROR",
                                message="Token pencarian repository ditolak",
                                module="repository",
                            ),
                        )
                    if isinstance(payload, dict):
                        return payload
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=error_response(
                            code="UPSTREAM_ERROR",
                            message="Format pencarian repository tidak dikenali",
                            module="repository",
                        ),
                    )
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Gagal mencari repository %s: %s", keyword, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Pencarian repository kampus sedang mengalami gangguan atau timeout",
                    module="repository",
                ),
            ) from exc

        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(code="UPSTREAM_ERROR", message="Token pencarian repository ditolak", module="repository"),
        )


repository_client = RepositoryClient()


@router.get("/recent")
async def get_recent_repository(page: int = Query(default=1, ge=1, le=10000, description="Nomor halaman")):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="repository",
        name="recent",
        fetch=lambda: loop.run_in_executor(None, repository_client.fetch_recent, page),
        parse=lambda html_text: parse_repository_listing(html_text, page),
        ttl=settings.TTL_LIBRARY,
        cache_params={"page": page},
    )


@router.get("/search")
async def search_repository(
    q: str = Query(..., min_length=1, max_length=100, description="Kata kunci pencarian"),
    kind: str = Query(default="item", alias="type", pattern=r"^(item|file)$", description="item atau file"),
    page: int = Query(default=1, ge=1, le=10000, description="Nomor halaman"),
):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="repository",
        name="search",
        fetch=lambda: loop.run_in_executor(None, repository_client.fetch_search, q, kind, page),
        parse=parse_repository_search_payload,
        ttl=settings.TTL_LIBRARY,
        cache_params={"q": _clean(q), "type": kind, "page": page},
        allow_stale=False,
    )


@router.get("/item/{item_id}")
async def get_repository_item(item_id: str = Path(..., pattern=r"^\d+$")):
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="repository",
        name="item",
        fetch=lambda: loop.run_in_executor(None, repository_client.fetch_item, item_id),
        parse=parse_repository_item_detail,
        ttl=settings.TTL_LIBRARY,
        cache_params={"item_id": item_id},
    )


@router.get("/browse/{kind}")
async def browse_repository(
    kind: str,
    value: Optional[str] = Query(default=None, alias="id", max_length=300, description="ID facet yang dipilih"),
    page: int = Query(default=1, ge=1, le=10000, description="Nomor halaman"),
):
    canonical = _normalize_browse_kind(kind)
    loop = asyncio.get_running_loop()
    cleaned = _clean(value) if value is not None else ""

    if not cleaned:
        return await cached_endpoint(
            module="repository",
            name="browse-facets",
            fetch=lambda: loop.run_in_executor(None, repository_client.fetch_browse_facets, canonical, page),
            parse=lambda html_text: parse_repository_facet_listing(html_text, canonical, page),
            ttl=settings.TTL_LIBRARY,
            cache_params={"kind": canonical, "page": page},
        )

    def parse_items(html_text: str) -> dict[str, Any]:
        result = parse_repository_listing(html_text, page)
        result["kind"] = canonical
        result["value"] = cleaned
        return result

    return await cached_endpoint(
        module="repository",
        name="browse-items",
        fetch=lambda: loop.run_in_executor(None, repository_client.fetch_browse_items, canonical, cleaned, page),
        parse=parse_items,
        ttl=settings.TTL_LIBRARY,
        cache_params={"kind": canonical, "value": cleaned, "page": page},
    )
