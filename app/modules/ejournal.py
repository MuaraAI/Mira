import asyncio
import html as html_lib
import logging
import re
from typing import Any, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Path, Query, status
from lxml import etree, html
from scrapling.fetchers import Fetcher
from scrapling.parser import Adaptor

from app.config import settings
from app.envelope import error_response
from app.proxy import get_proxy
from app.router_helper import cached_endpoint

logger = logging.getLogger("app.ejournal")
router = APIRouter(prefix="/v1/ejournal", tags=["ejournal"])

OAI_NS = {
    "oai": "http://www.openarchives.org/OAI/2.0/",
    "dc": "http://purl.org/dc/elements/1.1/",
}
_MOJIBAKE_MARKERS = ("â€", "Ã", "Â", "ðŸ", "ï¬")
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s,;]+")
_ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dXx]$")
_ARTICLE_ID_RE = re.compile(r":article/(\d+)$")
_LIGATURE_TRANSLATION = str.maketrans({"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})


class OAIError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _sloppy_cp1252_encode(text: str) -> Optional[bytes]:
    out = bytearray()
    for char in text:
        try:
            out.extend(char.encode("cp1252"))
        except UnicodeEncodeError:
            codepoint = ord(char)
            if codepoint > 0xFF:
                return None
            out.append(codepoint)
    return bytes(out)


def _repair_text(value: Optional[str]) -> str:
    if value is None:
        return ""
    text = html_lib.unescape(str(value)).translate(_LIGATURE_TRANSLATION)
    if not text:
        return ""
    if any(marker in text for marker in _MOJIBAKE_MARKERS):
        encoded = _sloppy_cp1252_encode(text)
        if encoded is not None:
            try:
                fixed = encoded.decode("utf-8")
            except UnicodeDecodeError:
                fixed = ""
            if fixed and fixed != text:
                text = fixed
    return " ".join(text.split()).strip()


def _dc_values(record: Any, tag: str) -> list[str]:
    values: list[str] = []
    for node in record.xpath(f".//dc:{tag}", namespaces=OAI_NS):
        value = _repair_text("".join(node.itertext()))
        if value:
            values.append(value)
    return values


def _parse_keywords(subjects: list[str]) -> list[str]:
    keywords: list[str] = []
    seen: set[str] = set()
    for subject in subjects:
        cleaned = re.sub(r"^(?:kata\s+kunci|keywords?)\s*:\s*", "", subject, flags=re.IGNORECASE)
        for part in re.split(r"[;,]", cleaned):
            keyword = part.strip(" .")
            key = keyword.casefold()
            if keyword and key not in seen:
                seen.add(key)
                keywords.append(keyword)
    return keywords


def _parse_oai_record(record: Any) -> Optional[dict[str, Any]]:
    header = record.find("oai:header", OAI_NS)
    if header is None or header.get("status") == "deleted":
        return None
    metadata = record.find("oai:metadata", OAI_NS)
    if metadata is None:
        return None

    identifier = _repair_text(header.findtext("oai:identifier", namespaces=OAI_NS))
    datestamp = _repair_text(header.findtext("oai:datestamp", namespaces=OAI_NS))
    set_specs = [
        _repair_text(node.text)
        for node in header.xpath("oai:setSpec", namespaces=OAI_NS)
        if _repair_text(node.text)
    ]
    set_spec = set_specs[0] if set_specs else ""
    journal_slug = set_spec.split(":", 1)[0].lower() if set_spec else ""
    article_match = _ARTICLE_ID_RE.search(identifier)
    article_id = article_match.group(1) if article_match else identifier

    titles = _dc_values(record, "title")
    authors = _dc_values(record, "creator")
    subjects = _dc_values(record, "subject")
    descriptions = _dc_values(record, "description")
    publishers = _dc_values(record, "publisher")
    dates = _dc_values(record, "date")
    types = _dc_values(record, "type")
    formats = _dc_values(record, "format")
    identifiers = _dc_values(record, "identifier")
    relations = _dc_values(record, "relation")
    sources = _dc_values(record, "source")
    languages = _dc_values(record, "language")
    rights = _dc_values(record, "rights")

    doi = ""
    for value in identifiers + sources + relations:
        match = _DOI_RE.search(value)
        if match:
            doi = match.group(0).rstrip(".")
            break

    view_url = next((value for value in identifiers if value.startswith("http") and "doi.org" not in value), "")
    pdf_url = next((value for value in relations if value.startswith("http")), "")
    if not pdf_url:
        pdf_url = next((value for value in identifiers if value.startswith("http") and "/pdf" in value), "")

    source_parts = [part.strip() for part in sources[0].split(";")] if sources else []
    journal_name = source_parts[0] if source_parts else ""
    issue = source_parts[1] if len(source_parts) > 1 else ""
    pages = source_parts[2] if len(source_parts) > 2 else ""
    issns = [source for source in sources if _ISSN_RE.fullmatch(source)]

    return {
        "id": article_id,
        "identifier": identifier,
        "datestamp": datestamp,
        "journal_slug": journal_slug,
        "set_spec": set_spec,
        "title": titles[0] if titles else "",
        "authors": authors,
        "subjects": subjects,
        "keywords": _parse_keywords(subjects),
        "abstract": descriptions[0] if descriptions else "",
        "publisher": publishers[0] if publishers else "",
        "date": dates[0] if dates else "",
        "types": types,
        "formats": formats,
        "language": languages[0] if languages else "",
        "url": view_url,
        "doi": doi,
        "pdf_url": pdf_url,
        "sources": sources,
        "journal_name": journal_name,
        "issue": issue,
        "pages": pages,
        "issns": issns,
        "rights": rights[0] if rights else "",
    }


def parse_oai_records(xml_text: str) -> dict[str, Any]:
    try:
        root = etree.fromstring(xml_text.encode("utf-8"))
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise OAIError("badXml", f"Respons OAI tidak valid: {exc}") from exc

    error = root.find("oai:error", OAI_NS)
    if error is not None:
        message = _repair_text("".join(error.itertext()))
        raise OAIError(error.get("code") or "badArgument", message or "OAI request gagal")

    items: list[dict[str, Any]] = []
    for record in root.xpath(".//oai:record", namespaces=OAI_NS):
        parsed = _parse_oai_record(record)
        if parsed:
            items.append(parsed)

    token_node = root.find(".//oai:resumptionToken", OAI_NS)
    token = _repair_text("".join(token_node.itertext())) if token_node is not None else ""
    total: Optional[int] = None
    if token_node is not None and token_node.get("completeListSize"):
        try:
            total = int(token_node.get("completeListSize", ""))
        except ValueError:
            total = None
    return {"items": items, "resumption_token": token, "total": total}


def parse_oai_article_detail(xml_text: str) -> dict[str, Any]:
    parsed = parse_oai_records(xml_text)
    if not parsed["items"]:
        raise OAIError("idDoesNotExist", "Artikel tidak ditemukan")
    return parsed["items"][0]


def paginate_articles(
    items: list[dict[str, Any]],
    page: int,
    per_page: int,
    search: Optional[str] = None,
) -> dict[str, Any]:
    if search:
        needle = _repair_text(search).casefold()
        filtered = []
        for item in items:
            haystack = " ".join(
                [
                    item.get("title", ""),
                    item.get("abstract", ""),
                    item.get("journal_name", ""),
                    item.get("issue", ""),
                    item.get("doi", ""),
                    *item.get("authors", []),
                    *item.get("subjects", []),
                    *item.get("keywords", []),
                ]
            ).casefold()
            if needle in haystack:
                filtered.append(item)
        items = filtered

    total = len(items)
    start = (page - 1) * per_page
    page_items = items[start : start + per_page]
    total_pages = (total + per_page - 1) // per_page if total else 0
    return {
        "items": page_items,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
            "has_more": start + len(page_items) < total,
        },
    }


def parse_journal_catalog(html_str: str) -> list[dict[str, Any]]:
    tree = html.fromstring(html_str)
    h3_nodes = tree.xpath("//h3")

    journals = []
    seen_slugs = set()

    if h3_nodes:
        content = h3_nodes[0].getparent()
        current_title = None

        for elem in content:
            if elem.tag == "h3":
                current_title = elem.text_content().strip()
            elif current_title:
                for a in elem.xpath(".//a/@href"):
                    m = re.search(
                        r"(?:ejournal\.bsi\.ac\.id|jurnal\.bsi\.ac\.id)/(?:ejurnal/)?(?:index\.php/)?([a-zA-Z0-9_\-]+)/?$",
                        a,
                    )
                    if m:
                        slug = m.group(1).lower()
                        if slug not in ("index", "user", "about", "search", "login", "register", "help") and slug not in seen_slugs:
                            seen_slugs.add(slug)
                            journals.append({
                                "name": current_title,
                                "slug": slug,
                                "url": a if a.startswith("http") else f"https://ejournal.bsi.ac.id{a}",
                            })
                            current_title = None
                            break

    # Fallback for simple link lists or fixture HTML
    if not journals:
        page = Adaptor(html_str)
        for a in page.css('a[href*="/ejurnal/index.php/"]'):
            href = a.attrib.get("href", "").strip()
            title = " ".join(a.text.split()).strip()
            m = re.search(r"/ejurnal/index\.php/([^/#\?]+)/?", href)
            if m:
                slug = m.group(1).lower()
                if slug not in seen_slugs and slug not in ("index", "about", "search"):
                    seen_slugs.add(slug)
                    display_name = title if title and len(title) > 2 else f"Jurnal {slug.capitalize()}"
                    journals.append({
                        "name": display_name,
                        "slug": slug,
                        "url": href if href.startswith("http") else f"https://ejournal.bsi.ac.id{href}",
                    })

    return journals


class EJournalClient:
    BASE_URL = "https://ejournal.bsi.ac.id"
    OAI_URL = f"{BASE_URL}/index.php/index/oai"
    JURNAL_OAI_URL = "https://jurnal.bsi.ac.id/index.php/index/oai"
    OAI_URL_BY_SLUG = {
        "paradigma": JURNAL_OAI_URL,
        "insantek": JURNAL_OAI_URL,
        "justian": JURNAL_OAI_URL,
    }
    OAI_MAX_PAGES = 50

    def fetch_catalog(self) -> str:
        # Homepage tetap bisa diakses lewat path OAI yang tidak terkena challenge Cloudflare.
        url = f"{self.BASE_URL}/ejurnal/oai?verb=Identify"
        try:
            res = Fetcher.get(url, timeout=30, impersonate="chrome", proxy=get_proxy())
            if res.status == 200:
                body = res.body if isinstance(res.body, bytes) else str(res.body).encode("utf-8")
                return body.decode("utf-8", "ignore")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message=f"Status {res.status}", module="ejournal"),
            )
        except Exception as e:
            if isinstance(e, HTTPException):
                raise e
            logger.warning("Gagal mengambil katalog e-journal: %s", e)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Layanan e-journal kampus sedang mengalami gangguan atau timeout",
                    module="ejournal",
                ),
            )

    def _fetch_oai_xml(self, params: dict[str, Any], oai_url: Optional[str] = None) -> str:
        url = f"{oai_url or self.OAI_URL}?{urlencode(params)}"
        try:
            res = Fetcher.get(url, timeout=30, impersonate="chrome", proxy=get_proxy())
        except Exception as e:
            logger.warning("Gagal mengambil OAI e-journal: %s", e)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Layanan e-journal kampus sedang mengalami gangguan atau timeout",
                    module="ejournal",
                ),
            )
        if res.status != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message=f"Status {res.status}", module="ejournal"),
            )
        body = res.body if isinstance(res.body, bytes) else str(res.body).encode("utf-8")
        return body.decode("utf-8", "ignore")

    @staticmethod
    def _map_oai_error(exc: OAIError, code: str, message: str) -> HTTPException:
        if exc.code in {"badArgument", "idDoesNotExist", "noRecordsMatch", "cannotDisseminateFormat"} or "No matching records" in exc.message:
            return HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=error_response(code=code, message=message, module="ejournal"),
            )
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(code="UPSTREAM_ERROR", message="Respons OAI e-journal tidak valid", module="ejournal"),
        )

    def fetch_journal_articles(self, slug: str) -> dict[str, Any]:
        slug = slug.strip().lower()
        oai_url = self.OAI_URL_BY_SLUG.get(slug, self.OAI_URL)
        items: list[dict[str, Any]] = []
        token: Optional[str] = None
        pages = 0

        while True:
            if token:
                params: dict[str, Any] = {"verb": "ListRecords", "resumptionToken": token}
            else:
                params = {
                    "verb": "ListRecords",
                    "metadataPrefix": "oai_dc",
                    "set": f"{slug}:ART",
                }
            try:
                page = parse_oai_records(self._fetch_oai_xml(params, oai_url=oai_url))
            except OAIError as exc:
                raise self._map_oai_error(
                    exc,
                    "JOURNAL_NOT_FOUND",
                    "Jurnal tidak ditemukan atau tidak memiliki artikel.",
                ) from exc

            items.extend(page["items"])
            pages += 1
            token = page["resumption_token"]
            if not token or pages >= self.OAI_MAX_PAGES:
                break

        if not items:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=error_response(
                    code="JOURNAL_NOT_FOUND",
                    message="Jurnal tidak ditemukan atau tidak memiliki artikel.",
                    module="ejournal",
                ),
            )
        items.sort(key=lambda item: (item.get("date", ""), item.get("id", "")), reverse=True)
        journal_name = items[0].get("journal_name", "")
        return {
            "journal": slug,
            "journal_name": journal_name,
            "items": items,
            "total": len(items),
        }

    def fetch_article_detail(self, article_id: str, journal: Optional[str] = None) -> dict[str, Any]:
        identifier = f"oai:ojs.pkp.sfu.ca:article/{article_id}"
        params = {"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier}
        # ID artikel tidak unik antar host OJS: jurnal yang diketahui hanya mencoba host miliknya.
        hosts = (
            (self.OAI_URL_BY_SLUG.get(journal, self.OAI_URL),)
            if journal
            else (self.OAI_URL, self.JURNAL_OAI_URL)
        )
        last_error: Optional[OAIError] = None
        for oai_url in hosts:
            try:
                return parse_oai_article_detail(self._fetch_oai_xml(params, oai_url=oai_url))
            except OAIError as exc:
                last_error = exc
        assert last_error is not None
        raise self._map_oai_error(last_error, "ARTICLE_NOT_FOUND", "Artikel e-journal tidak ditemukan.") from last_error


ejournal_client = EJournalClient()


@router.get("/journals")
async def get_journals():
    loop = asyncio.get_running_loop()
    return await cached_endpoint(
        module="ejournal",
        name="catalog",
        fetch=lambda: loop.run_in_executor(None, ejournal_client.fetch_catalog),
        parse=parse_journal_catalog,
        ttl=settings.TTL_LIBRARY,
    )


async def _require_known_journal(slug: str) -> None:
    """Tolak slug di luar katalog agar slug acak tidak memicu crawl OAI ke kampus."""
    if slug in EJournalClient.OAI_URL_BY_SLUG:
        return
    try:
        catalog = (await get_journals())["data"]
    except HTTPException:
        return  # katalog gagal diambil: jangan blokir slug yang mungkin valid
    if catalog and slug not in {j.get("slug") for j in catalog}:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error_response(
                code="JOURNAL_NOT_FOUND",
                message="Jurnal tidak ditemukan atau tidak memiliki artikel.",
                module="ejournal",
            ),
        )


@router.get("/journals/{slug}/articles")
async def get_journal_articles(
    slug: str = Path(..., pattern=r"^[A-Za-z0-9_-]+$"),
    page: int = Query(default=1, ge=1, le=10000, description="Nomor halaman"),
    per_page: int = Query(default=10, ge=1, le=100, description="Artikel per halaman"),
    search: Optional[str] = Query(default=None, max_length=100, description="Filter judul, penulis, abstrak, atau kata kunci"),
):
    loop = asyncio.get_running_loop()
    normalized_slug = slug.lower()
    await _require_known_journal(normalized_slug)
    response = await cached_endpoint(
        module="ejournal",
        name="journal-articles",
        fetch=lambda: loop.run_in_executor(None, ejournal_client.fetch_journal_articles, normalized_slug),
        parse=lambda payload: payload,
        ttl=settings.TTL_LIBRARY,
        cache_params={"slug": normalized_slug},
    )
    payload = response["data"]
    response["data"] = {
        "journal": normalized_slug,
        "journal_name": payload.get("journal_name", ""),
        **paginate_articles(payload.get("items", []), page, per_page, search),
    }
    return response


@router.get("/articles/{article_id}")
async def get_journal_article(
    article_id: str = Path(..., pattern=r"^\d+$"),
    journal: Optional[str] = Query(
        default=None,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Slug jurnal (journal_slug) agar ID artikel dicari di host OJS yang benar",
    ),
):
    loop = asyncio.get_running_loop()
    slug = journal.lower() if journal else None
    return await cached_endpoint(
        module="ejournal",
        name="article",
        fetch=lambda: loop.run_in_executor(None, ejournal_client.fetch_article_detail, article_id, slug),
        parse=lambda payload: payload,
        ttl=settings.TTL_LIBRARY,
        cache_params={"article_id": article_id, "journal": slug or ""},
    )
