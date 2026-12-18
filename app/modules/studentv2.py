import asyncio
import hashlib
import logging
import re
import urllib.parse
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from lxml import html as lxml_html
from pydantic import BaseModel, Field
from scrapling.parser import Adaptor

logger = logging.getLogger("app.studentv2")

from app.config import settings
from app.account_links import mark_needs_relink_if_matches

from app.deps import require_studentv2_creds
from app.envelope import success_response, error_response
from app.cache import cache
from app.retry import retry_async
from app.session_pool import SessionPool
from app.upstream_session import (
    UpstreamSession,
    apply_session_cookies,
    classify_login_failure,
    is_logged_out_response,
)
from app.proxy import get_proxy
from app.router_helper import cached_endpoint
from app.ubsi_catalog import BRANCH_ALIASES as _BRANCH_ALIASES, BRANCH_NAMES

router = APIRouter(prefix="/v1/studentv2", tags=["studentv2"])

_BRANCH_PREFIX_RE = re.compile(
    r"^(?:ubsi|kampus(?:\s+(?:kota|kabupaten|utama))?)\s+",
    re.IGNORECASE,
)
_FALLBACK_BRANCH_RE = re.compile(r"^ubsi\s+cabang\s+(\d+)$", re.IGNORECASE)


def branch_display(code: Optional[str]) -> Optional[str]:
    """Terjemahkan kode SIAKAD ('30', '27'), 'UBSI Cabang 27', atau teks MyBest menjadi nama kanonis."""
    raw = " ".join((code or "").split())
    if not raw:
        return None
    fallback = _FALLBACK_BRANCH_RE.match(raw)
    if fallback and fallback.group(1) in BRANCH_NAMES:
        return BRANCH_NAMES[fallback.group(1)]
    if raw in BRANCH_NAMES:
        return BRANCH_NAMES[raw]
    if raw.isdigit():
        return f"UBSI Cabang {raw}"
    core = raw
    while True:
        stripped = _BRANCH_PREFIX_RE.sub("", core).strip()
        if stripped == core:
            break
        core = stripped
    alias = _BRANCH_ALIASES.get(core.lower())
    if alias:
        return alias
    if raw.lower().startswith("ubsi "):
        return f"UBSI {raw[5:].strip()}"
    return f"UBSI {core}" if core else None


_SIAKAD_CAPTCHA_RE = re.compile(r"""name=["']captcha["']|Kode CAPTCHA|data-login-captcha""", re.IGNORECASE)


def _mark_siakad_link_needs_relink(nim: str, attempted_password: str = "") -> None:
    """Tandai tautan kanonis SIAKAD perlu tautan ulang setelah password ditolak.

    `login` berjalan sinkron di worker thread tanpa event loop, jadi koroutin
    `mark_needs_relink` dijalankan pada loop sementara. Kegagalan penandaan
    hanya dicatat: hasil login tidak boleh berubah karenanya.
    """
    try:
        asyncio.run(mark_needs_relink_if_matches(nim, attempted_password))
    except Exception as exc:
        logger.warning("Gagal menandai needs_relink untuk %s: %s", nim, exc)


def _siakad_captcha_required(html: str) -> bool:
    """True jika halaman login SIAKAD meminta CAPTCHA (fitur baru kampus, Nov 2026)."""
    return bool(html and _SIAKAD_CAPTCHA_RE.search(html[:200_000]))


def class_label(
    profile: Optional[dict[str, Any]] = None,
    krs: Optional[dict[str, Any]] = None,
) -> Optional[str]:
    """Label kelas siap tampil: utamakan kelompok ujian KRS (mis. 15.1A.01.A), fallback kelas.lokal."""
    if krs:
        kelompok = (krs.get("kelompok_ujian") or "").strip()
        if kelompok:
            return kelompok
    if profile:
        kelas = (profile.get("kelas") or "").strip()
        lokal = (profile.get("lokal") or "").strip()
        if kelas and lokal:
            return f"{kelas}.{lokal}"
        return kelas or None
    return None

# Pure Parsers (Unit-tested against snapshot fixtures)

def parse_schedule(html: str) -> list[dict[str, Any]]:
    page = Adaptor(html)
    rows = page.css("table tr")
    results = []
    for row in rows[1:]:
        cols = [c.get_all_text().strip() for c in row.css("td")]
        if len(cols) >= 9:
            raw_dosen = cols[3].replace("\n", " ").strip()
            dosen_code = raw_dosen.split("/")[0].strip() if "/" in raw_dosen else (raw_dosen.split()[0] if raw_dosen.split() else "-")
            item_id = hashlib.sha256(f"{cols[4]}:{cols[1]}:{cols[2]}".encode()).hexdigest()[:12]
            results.append({
                "id": item_id,
                "kode": cols[4],
                "nama": cols[5],
                "hari": cols[1],
                "jam": cols[2],
                "sks": int(cols[6]) if cols[6].isdigit() else 0,
                "kelompok_praktek": cols[7] if cols[7] else None,
                "ruang": cols[8],
                "kode_dosen": dosen_code,
            })
    return results

def parse_grades(html: str) -> list[dict[str, Any]]:
    page = Adaptor(html)
    rows = page.css("table tr")
    results = []
    for row in rows[1:]:
        cols = [c.get_all_text().strip() for c in row.css("td")]
        if len(cols) >= 10:
            item_id = hashlib.sha256(cols[1].encode()).hexdigest()[:12]
            
            def to_float(val: str) -> Optional[float]:
                if not val or val == "-":
                    return None
                try:
                    return float(val)
                except ValueError:
                    return None

            results.append({
                "id": item_id,
                "kode": cols[1],
                "nama": cols[2],
                "sks": int(cols[3]) if cols[3].isdigit() else 0,
                "uts": to_float(cols[4]),
                "uas": to_float(cols[5]),
                "tugas": to_float(cols[6]),
                "absen": to_float(cols[7]),
                "total": to_float(cols[8]),
                "grade": cols[9] if cols[9] else None,
            })
    return results

def parse_grades_gate(html: str) -> Optional[str]:
    """Teks gerbang rilis SIAKAD (SweetAlert), mis. 'Nilai Murni dapat dilihat pada
    tanggal ... WIB'. None bila halaman memuat tabel nilai normal."""
    from html import unescape

    m = re.search(r"Swal\.fire\(\{[^}]*?text:\s*'([^']{5,300})'", html, re.S)
    return unescape(m.group(1).strip()) if m and "<table" not in html.lower() else None

def parse_grades_meta(html: str) -> dict[str, Any]:
    """Nilai + info gerbang rilis: {'items': [...], 'gate': teks | None}."""
    gate = parse_grades_gate(html)
    items = [] if gate else parse_grades(html)
    return {"items": items, "gate": gate}


def parse_nilai_uts(html: str) -> list[dict[str, Any]]:
    """Parse tabel nilai murni UTS berbasis OCR dari /mahasiswa/nilai-uts."""
    page = Adaptor(html)
    results: list[dict[str, Any]] = []
    for table in page.css("table"):
        headers = [" ".join(th.get_all_text().split()).lower() for th in table.css("thead th, tr th")]
        if "kode" not in headers or "keterangan" not in headers:
            continue

        def col(name: str) -> Optional[int]:
            return headers.index(name) if name in headers else None

        i_no, i_kode = col("no"), col("kode")
        i_nama, i_ket = col("mata kuliah"), col("keterangan")
        for row in table.css("tbody tr"):
            cells = row.css("td")
            if len(cells) < 4 or (len(cells) == 1 and cells[0].attrib.get("colspan")):
                continue
            values = [" ".join(cell.get_all_text().split()) for cell in cells]
            if i_kode is None or i_kode >= len(values) or not re.fullmatch(r"[A-Za-z0-9_-]+", values[i_kode]):
                continue
            keterangan = values[i_ket] if i_ket is not None and i_ket < len(values) else ""
            nilai_match = re.search(r"\bN\s*:\s*([\d.]+)", keterangan, re.IGNORECASE)
            try:
                nilai: Optional[float] = float(nilai_match.group(1)) if nilai_match else None
            except ValueError:
                nilai = None
            item_id = hashlib.sha256(
                f"{values[i_kode]}:{values[i_nama] if i_nama is not None and i_nama < len(values) else ''}".encode()
            ).hexdigest()[:12]
            results.append({
                "id": item_id,
                "no": values[i_no] if i_no is not None and i_no < len(values) else None,
                "kode": values[i_kode],
                "mata_kuliah": values[i_nama] if i_nama is not None and i_nama < len(values) else "",
                "keterangan": keterangan,
                "nilai": nilai,
            })
    return results


def parse_nilai_page(html: str) -> dict[str, Any]:
    """Nilai UTS/UAS/HER plus gate rilis bila halaman belum menampilkan tabel."""
    gate = parse_grades_gate(html)
    return {"items": [] if gate else parse_nilai_uts(html), "gate": gate}


def parse_kritik_saran(html: str) -> list[dict[str, Any]]:
    """Riwayat kritik/saran mahasiswa dari /mahasiswa/kritik-saran."""
    page = Adaptor(html)
    results: list[dict[str, Any]] = []
    for table in page.css("table"):
        headers = [" ".join(th.get_all_text().split()).lower() for th in table.css("thead th, tr th")]
        if not {"tanggal", "isi", "jawaban"}.issubset(headers):
            continue
        indexes = {name: headers.index(name) for name in headers}
        for row in table.css("tbody tr"):
            cells = row.css("td")
            if len(cells) < 3 or (len(cells) == 1 and cells[0].attrib.get("colspan")):
                continue
            values = [" ".join(cell.get_all_text().split()) for cell in cells]
            item = {
                "no": values[indexes["#"] ] if "#" in indexes and indexes["#"] < len(values) else None,
                "tanggal": values[indexes["tanggal"]] if indexes["tanggal"] < len(values) else "",
                "isi": values[indexes["isi"]] if indexes["isi"] < len(values) else "",
                "jawaban": values[indexes["jawaban"]] if indexes["jawaban"] < len(values) else "",
            }
            if not any(item[key] for key in ("tanggal", "isi", "jawaban")):
                continue
            item["id"] = hashlib.sha256(f"{item['tanggal']}:{item['isi']}".encode()).hexdigest()[:12]
            results.append(item)
    return results


def _select_options(page: Adaptor, name: str) -> list[dict[str, str]]:
    nodes = page.css(f"select[name='{name}']")
    if not nodes:
        return []
    options = []
    for option in nodes[0].css("option"):
        value = option.attrib.get("value", "")
        label = " ".join(option.get_all_text().split())
        if value or label:
            options.append({"value": value, "label": label})
    return options


def _document_links(page: Adaptor) -> list[dict[str, str]]:
    seen = set()
    results = []
    for anchor in page.css("a[href]"):
        href = (anchor.attrib.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:")):
            continue
        lower = href.lower()
        if not any(marker in lower for marker in (".pdf", "/mhs_download/", "download")):
            continue
        if href in seen:
            continue
        seen.add(href)
        title = " ".join(anchor.get_all_text().split()) or href.rsplit("/", 1)[-1]
        results.append({"title": title, "url": href})
    return results


def parse_perubahan_ujian_page(html: str) -> dict[str, Any]:
    """Filter dan hasil dokumen perubahan ujian."""
    page = Adaptor(html)
    return {
        "filters": {
            "jenis_ujian": _select_options(page, "jenis_ujian"),
            "periode": _select_options(page, "periode"),
            "kampus": _select_options(page, "kampus"),
        },
        "items": _document_links(page),
    }


def parse_sk_akreditasi_page(html: str) -> dict[str, Any]:
    """Opsi program studi dan dokumen SK/sertifikat akreditasi."""
    page = Adaptor(html)
    return {
        "options": _select_options(page, "universitas"),
        "items": _document_links(page),
    }


def parse_surat_history(html: str) -> list[dict[str, Any]]:
    """Riwayat pengajuan surat keterangan/surat riset."""
    page = Adaptor(html)
    results: list[dict[str, Any]] = []
    for table in page.css("table"):
        headers = [" ".join(th.get_all_text().split()).lower() for th in table.css("thead th, tr th")]
        if "tanggal" not in headers or "keterangan" not in headers:
            continue
        indexes = {name: headers.index(name) for name in headers}
        for row in table.css("tbody tr"):
            cells = row.css("td")
            if len(cells) < 3 or (len(cells) == 1 and cells[0].attrib.get("colspan")):
                continue
            values = [" ".join(cell.get_all_text().split()) for cell in cells]
            def pick(name: str) -> Optional[str]:
                index = indexes.get(name)
                return values[index] if index is not None and index < len(values) else None
            item = {
                "no": pick("no.") or pick("no"),
                "tanggal": pick("tanggal"),
                "nomor_surat": pick("nomor surat"),
                "keterangan": pick("keterangan"),
                "proses": pick("proses"),
                "respon_baak": pick("respon baak"),
            }
            if not any(item.values()):
                continue
            item["id"] = hashlib.sha256(
                f"{item.get('tanggal')}:{item.get('nomor_surat')}:{item.get('keterangan')}".encode()
            ).hexdigest()[:12]
            links = [a.attrib.get("href") for a in row.css("a[href]") if a.attrib.get("href")]
            item["link"] = links[0] if links else None
            results.append(item)
    return results


def _kws(text: Any) -> str:
    return " ".join((text or "").split())


def parse_kuesioner_surveys(html: str) -> list[dict[str, Any]]:
    """Daftar survei dari /mahasiswa/kuesioner beserta periode & statusnya."""
    page = Adaptor(html)
    surveys: list[dict[str, Any]] = []
    seen: set[str] = set()
    for a in page.css("a[href*='/mahasiswa/kuesioner/']"):
        href = (a.attrib.get("href") or "").strip()
        path = urllib.parse.urlparse(href).path.rstrip("/")
        slug = path.rsplit("/", 1)[-1] if path else ""
        if not re.fullmatch(r"[a-z0-9-]+", slug) or slug in seen:
            continue
        seen.add(slug)
        ctx = ""
        node = a
        for _ in range(5):
            node = node.parent
            if node is None:
                break
            ctx = _kws(node.get_all_text())
            if len(ctx) >= 40:
                break
        m = re.search(
            r"Kuesioner\s+(.+?)\s+Dibuka:\s*(\d{2}\s+\w+\s+\d{4})\s*-\s*Ditutup:\s*(\d{2}\s+\w+\s+\d{4})(?:\s+Periode)?\s*(Dibuka|Ditutup)",
            ctx,
        )
        cta = _kws(a.get_all_text()) or None
        if m:
            surveys.append({
                "slug": slug,
                "title": f"Kuesioner {m.group(1).strip()}",
                "path": f"/mahasiswa/kuesioner/{slug}",
                "status": "open" if m.group(4) == "Dibuka" else "closed",
                "opened_at": _kws(m.group(2)),
                "closed_at": _kws(m.group(3)),
                "cta": cta,
            })
        else:
            surveys.append({
                "slug": slug,
                "title": _kws(a.get_all_text()) or slug,
                "path": f"/mahasiswa/kuesioner/{slug}",
                "status": "open" if cta else "unknown",
                "opened_at": None,
                "closed_at": None,
                "cta": cta,
            })
    return surveys


def _kuesioner_option_label(inp: Any, scale: list[str], idx: int) -> str:
    """Label opsi dari label.form-check-label/label pembungkus terdekat."""
    node = inp.parent
    for _ in range(3):
        if node is None:
            break
        if getattr(node, "tag", "") == "label":
            text = _kws(node.get_all_text())
            if text:
                return text
        for lab in node.css("label.form-check-label"):
            text = _kws(lab.get_all_text())
            if text:
                return text
        node = node.parent
    if idx < len(scale):
        return scale[idx]
    return ""


def _kuesioner_questions_from_table(
    table: Any, section: str, out: list[dict[str, Any]], seen_inputs: set[tuple[str, str, str]]
) -> None:
    rows = table.css("tr")
    scale: list[str] = []
    for tr in rows[:3]:
        cells = tr.css("td, th")
        texts = [_kws(c.get_all_text()) for c in cells]
        filled = [t for t in texts if t]
        if len(filled) >= 3 and not tr.css("input"):
            if filled[0].lower().startswith(("pernyataan", "persepsi")):
                filled = filled[1:]
            scale = [re.sub(r"\s*\(\d+\)\s*$", "", t).strip() for t in filled[-5:]]
            if len(scale) >= 2:
                break

    sub = ""
    for tr in rows:
        cells = tr.css("td, th")
        if not cells:
            continue
        texts = [_kws(c.get_all_text()) for c in cells]
        cell_inputs: list[tuple[Any, int]] = []
        for ci, cell in enumerate(cells):
            for inp in cell.css("input"):
                if (inp.attrib.get("type") or "text").lower() != "hidden":
                    cell_inputs.append((inp, ci))
        textareas = tr.css("textarea")
        if not cell_inputs and not textareas:
            if len(cells) == 1 and texts[0]:
                sub = texts[0]
            continue

        spread = len(cells) > 1
        groups: dict[str, list[tuple[Any, int]]] = {}
        order: list[str] = []
        for inp, ci in cell_inputs:
            nm = inp.attrib.get("name") or ""
            if nm not in groups:
                groups[nm] = []
                order.append(nm)
            groups[nm].append((inp, ci))

        for nm in order:
            pairs = groups[nm]
            inps = [p[0] for p in pairs]
            types = {(i.attrib.get("type") or "text").lower() for i in inps}
            for i in inps:
                seen_inputs.add((nm, i.attrib.get("value", ""), (i.attrib.get("type") or "text").lower()))
            required = any("required" in i.attrib for i in inps)
            if types == {"text"}:
                out.append({
                    "code": nm, "kind": "text", "section": section, "sub": sub,
                    "statement": texts[0] if texts else nm, "required": required, "options": [],
                })
                continue
            options: list[dict[str, str]] = []
            for idx, (inp, ci) in enumerate(pairs):
                label = ""
                if spread and scale and 1 <= ci <= len(scale):
                    label = scale[ci - 1]
                if not label:
                    label = _kuesioner_option_label(inp, scale, idx)
                value = inp.attrib.get("value", "")
                options.append({"value": value, "label": label or value, "field_name": nm})
            if spread:
                statement = texts[0] if texts else nm
            else:
                statement = texts[0] if texts else nm
                cut_candidates = [statement.find(o["label"]) for o in options if o["label"] and statement.find(o["label"]) >= 0]
                if cut_candidates:
                    statement = statement[: min(cut_candidates)].strip(" .-")
            if "checkbox" in types:
                kind = "choice_multi"
                code = nm[:-2] if nm.endswith("[]") else nm
            elif all(o["value"].isdigit() and 1 <= int(o["value"]) <= 5 for o in options):
                kind = "likert"
                code = nm
            else:
                kind = "choice"
                code = nm
            out.append({
                "code": code, "kind": kind, "section": section, "sub": sub,
                "statement": statement, "required": required, "options": options,
            })
        for ta in textareas:
            nm = ta.attrib.get("name") or ""
            if nm:
                seen_inputs.add((nm, "", "textarea"))
                out.append({
                    "code": nm, "kind": "textarea", "section": section, "sub": sub,
                    "statement": texts[0] if texts and texts[0] else section or nm,
                    "required": "required" in ta.attrib, "options": [],
                })


def _kuesioner_questions_from_block(
    div: Any,
    section: str,
    out: list[dict[str, Any]],
    seen_textareas: set[str],
    seen_inputs: set[tuple[str, str, str]],
) -> None:
    label_els = div.css("label.form-label")
    statement = _kws(label_els[0].get_all_text()) if label_els else ""
    inputs = [
        i for i in div.css("input")
        if (i.attrib.get("type") or "text").lower() != "hidden"
    ]
    groups: dict[str, list[Any]] = {}
    order: list[str] = []
    for inp in inputs:
        nm = inp.attrib.get("name") or ""
        if nm not in groups:
            groups[nm] = []
            order.append(nm)
        groups[nm].append(inp)
        seen_inputs.add((nm, inp.attrib.get("value", ""), (inp.attrib.get("type") or "text").lower()))

    # Gabungkan checkbox bernama f53_1, f53_2, ... menjadi satu pertanyaan multi.
    checkbox_names = [n for n in order if (groups[n][0].attrib.get("type") or "").lower() == "checkbox"]
    merged_prefix: dict[str, list[str]] = {}
    for nm in checkbox_names:
        m = re.fullmatch(r"(.+)_(\d+)", nm)
        if m:
            merged_prefix.setdefault(m.group(1), []).append(nm)

    emitted: set[str] = set()
    for nm in order:
        if nm in emitted:
            continue
        inps = groups[nm]
        kind_inp = (inps[0].attrib.get("type") or "text").lower()
        m_merge = re.fullmatch(r"(.+)_(\d+)", nm) if kind_inp == "checkbox" else None
        if m_merge and len(merged_prefix.get(m_merge.group(1), [])) >= 2:
            prefix = m_merge.group(1)
            member_names = merged_prefix[prefix]
            for member in member_names:
                emitted.add(member)
            options = []
            required = False
            for idx, member in enumerate(member_names):
                for inp in groups[member]:
                    required = required or "required" in inp.attrib
                    value = inp.attrib.get("value", "")
                    options.append({
                        "value": value,
                        "label": _kuesioner_option_label(inp, [], idx) or value,
                        "field_name": member,
                    })
            block_text = _kws(div.get_all_text())
            stmt = statement or block_text
            out.append({
                "code": prefix, "kind": "choice_multi", "section": section, "sub": "",
                "statement": stmt, "required": required, "options": options,
            })
            continue
        required = any("required" in i.attrib for i in inps)
        if kind_inp == "text":
            stmt = statement or section or nm
            lab = _kuesioner_option_label(inps[0], [], 0)
            if lab and lab.lower() not in stmt.lower():
                stmt = f"{stmt} ({lab})"
            out.append({
                "code": nm, "kind": "text", "section": section, "sub": "",
                "statement": stmt, "required": required, "options": [],
            })
            continue
        options = []
        for idx, inp in enumerate(inps):
            value = inp.attrib.get("value", "")
            options.append({
                "value": value,
                "label": _kuesioner_option_label(inp, [], idx) or value,
                "field_name": nm,
            })
        stmt = statement
        if not stmt:
            stmt = _kws(div.get_all_text())
            cut_candidates = [stmt.find(o["label"]) for o in options if o["label"] and stmt.find(o["label"]) >= 0]
            if cut_candidates:
                stmt = stmt[: min(cut_candidates)].strip(" .-")
        if kind_inp == "checkbox":
            kind = "choice_multi"
            code = nm[:-2] if nm.endswith("[]") else nm
        elif all(o["value"].isdigit() and 1 <= int(o["value"]) <= 5 for o in options):
            kind = "likert"
            code = nm
        else:
            kind = "choice"
            code = nm
        out.append({
            "code": code, "kind": kind, "section": section, "sub": "",
            "statement": stmt or section or nm, "required": required, "options": options,
        })

    for ta in div.css("textarea"):
        nm = ta.attrib.get("name") or ""
        if nm and nm not in seen_textareas:
            seen_textareas.add(nm)
            seen_inputs.add((nm, "", "textarea"))
            out.append({
                "code": nm, "kind": "textarea", "section": section, "sub": "",
                "statement": statement or section or nm,
                "required": "required" in ta.attrib, "options": [],
            })


def parse_kuesioner_form(html: str) -> dict[str, Any]:
    """Struktur lengkap form kuesioner SIAKAD (internal, termasuk input hidden).

    Dipakai submit_kuesioner; nilai _token/profil tidak boleh diteruskan ke klien.
    """
    empty = {"available": False, "action": "", "inputs": {}, "questions": []}
    if not html or "<form" not in html.lower():
        return empty
    page = Adaptor(html)
    forms = [f for f in page.css("form") if "kuesioner" in (f.attrib.get("action") or "")]
    if not forms:
        return empty
    form = forms[0]
    action = form.attrib.get("action", "")
    if action.startswith("https://"):
        action = urllib.parse.urlparse(action).path or action
    elif action and not action.startswith("/"):
        action = f"/{action}"

    inputs: dict[str, str] = {}
    for inp in form.css("input"):
        if (inp.attrib.get("type") or "").lower() == "hidden" and inp.attrib.get("name"):
            inputs[inp.attrib["name"]] = inp.attrib.get("value", "")

    questions: list[dict[str, Any]] = []
    seen_textareas: set[str] = set()
    seen_inputs: set[tuple[str, str, str]] = set()
    section = ""
    for el in form.css("h6, table, div.mb-3, textarea"):
        if el.tag == "h6":
            section = _kws(el.get_all_text())
        elif el.tag == "table":
            _kuesioner_questions_from_table(el, section, questions, seen_inputs)
        elif el.tag == "div":
            if el.css("table"):
                continue
            ancestor = el.parent
            nested = False
            for _ in range(3):
                if ancestor is None:
                    break
                if "mb-3" in ((ancestor.attrib.get("class") or "") if getattr(ancestor, "attrib", None) else ""):
                    nested = True
                    break
                ancestor = ancestor.parent
            if nested:
                continue
            _kuesioner_questions_from_block(el, section, questions, seen_textareas, seen_inputs)
        elif el.tag == "textarea":
            nm = el.attrib.get("name") or ""
            if nm and nm not in seen_textareas:
                seen_textareas.add(nm)
                seen_inputs.add((nm, "", "textarea"))
                questions.append({
                    "code": nm, "kind": "textarea", "section": section, "sub": "",
                    "statement": section or nm, "required": "required" in el.attrib, "options": [],
                })

    # Pass kedua: field di luar <table>/div.mb-3 (section-card, td.kuesioner-header,
    # div.ms-3/form-check) yang belum ter-emit pass pertama.
    all_fields = form.css("input, textarea")
    section_at: list[str] = []
    _sec = ""
    for el in form.css("*"):
        if el.tag == "h6":
            _sec = _kws(el.get_all_text())
        if el.tag in ("input", "textarea"):
            section_at.append(_sec)

    def _statement_for(first_inp: Any, option_labels: list[str], fallback: str) -> str:
        node = first_inp.parent
        for _ in range(7):
            if node is None:
                break
            block_text = _kws(node.get_all_text())
            if len(block_text) <= 600:
                labs = node.css("label.form-label")
                if labs:
                    return _kws(labs[0].get_all_text())
                for p in node.css("p"):
                    p_text = _kws(p.get_all_text())
                    if p_text and len(p_text) <= 600:
                        cut_candidates = [
                            p_text.find(lab) for lab in option_labels if lab and p_text.find(lab) >= 0
                        ]
                        stmt = p_text[: min(cut_candidates)].strip(" .-") if cut_candidates else p_text
                        return stmt or p_text
            node = node.parent
        return fallback

    groups2: dict[str, list[tuple[int, Any]]] = {}
    order2: list[str] = []
    for idx, inp in enumerate(all_fields):
        ftype = (inp.attrib.get("type") or ("textarea" if inp.tag == "textarea" else "text")).lower()
        if ftype == "hidden":
            continue
        nm = inp.attrib.get("name") or ""
        if not nm or (nm, inp.attrib.get("value", ""), ftype) in seen_inputs:
            continue
        if nm not in groups2:
            groups2[nm] = []
            order2.append(nm)
        groups2[nm].append((idx, inp))

    emitted2: set[str] = set()
    for nm in order2:
        if nm in emitted2:
            continue
        pairs2 = groups2[nm]
        first_idx, first_inp = pairs2[0]
        fsec = section_at[first_idx] if first_idx < len(section_at) else ""
        ftype0 = (first_inp.attrib.get("type") or ("textarea" if first_inp.tag == "textarea" else "text")).lower()
        for _idx, _inp in pairs2:
            seen_inputs.add((nm, _inp.attrib.get("value", ""), (_inp.attrib.get("type") or ftype0).lower()))
        if ftype0 == "textarea":
            if nm not in seen_textareas:
                seen_textareas.add(nm)
                questions.append({
                    "code": nm, "kind": "textarea", "section": fsec, "sub": "",
                    "statement": _statement_for(first_inp, [], fsec or nm),
                    "required": "required" in first_inp.attrib, "options": [],
                })
            continue
        if ftype0 == "checkbox":
            m_merge = re.fullmatch(r"(.+)_(\d+)", nm)
            member_names = [nm]
            if m_merge:
                prefix = m_merge.group(1)
                siblings = [
                    n for n in order2
                    if re.fullmatch(re.escape(prefix) + r"_(\d+)", n)
                    and (groups2[n][0][1].attrib.get("type") or "").lower() == "checkbox"
                ]
                if len(siblings) >= 2:
                    member_names = siblings
            options2: list[dict[str, str]] = []
            required2 = False
            first_member_inp = groups2[member_names[0]][0][1]
            for member in member_names:
                emitted2.add(member)
                for _iidx, _minp in groups2[member]:
                    seen_inputs.add((member, _minp.attrib.get("value", ""), "checkbox"))
                    required2 = required2 or "required" in _minp.attrib
                    value2 = _minp.attrib.get("value", "")
                    options2.append({
                        "value": value2,
                        "label": _kuesioner_option_label(_minp, [], 0) or value2,
                        "field_name": member if len(member_names) > 1 else nm,
                    })
            code2 = re.sub(r"_\d+$", "", nm) if len(member_names) > 1 else (nm[:-2] if nm.endswith("[]") else nm)
            questions.append({
                "code": code2, "kind": "choice_multi", "section": fsec, "sub": "",
                "statement": _statement_for(first_member_inp, [o["label"] for o in options2], fsec or code2),
                "required": required2, "options": options2,
            })
            continue
        if ftype0 == "text":
            stmt2 = _statement_for(first_inp, [], fsec or nm)
            lab2 = _kuesioner_option_label(first_inp, [], 0)
            if lab2 and lab2.lower() not in stmt2.lower():
                stmt2 = f"{stmt2} ({lab2})"
            questions.append({
                "code": nm, "kind": "text", "section": fsec, "sub": "",
                "statement": stmt2, "required": "required" in first_inp.attrib, "options": [],
            })
            continue
        options2 = []
        required2 = False
        for idx2, (_iidx, inp2) in enumerate(pairs2):
            required2 = required2 or "required" in inp2.attrib
            value2 = inp2.attrib.get("value", "")
            options2.append({
                "value": value2,
                "label": _kuesioner_option_label(inp2, [], idx2) or value2,
                "field_name": nm,
            })
        kind2 = "likert" if all(o["value"].isdigit() and 1 <= int(o["value"]) <= 5 for o in options2) else "choice"
        questions.append({
            "code": nm, "kind": kind2, "section": fsec, "sub": "",
            "statement": _statement_for(first_inp, [o["label"] for o in options2], fsec or nm),
            "required": required2, "options": options2,
        })

    return {"available": True, "action": action, "inputs": inputs, "questions": questions}


def parse_kuesioner(html: str) -> dict[str, Any]:
    """Versi publik form kuesioner untuk UI: hanya pertanyaan, tanpa _token/profil."""
    form = parse_kuesioner_form(html)
    if not form["available"]:
        return {"available": False, "sections": []}
    sections: list[dict[str, Any]] = []
    by_title: dict[str, dict[str, Any]] = {}
    for q in form["questions"]:
        title = q["section"] or "Kuesioner"
        bucket = by_title.get(title)
        if bucket is None:
            bucket = {"title": title, "questions": []}
            by_title[title] = bucket
            sections.append(bucket)
        bucket["questions"].append({
            "code": q["code"],
            "kind": q["kind"],
            "statement": q["statement"],
            "sub": q.get("sub") or None,
            "required": q["required"],
            "options": [{"value": o["value"], "label": o["label"]} for o in q["options"]],
        })
    return {"available": True, "sections": sections}


def _extract_kuesioner_error(html: str) -> Optional[str]:
    if not html or "<" not in html:
        return None
    page = Adaptor(html)
    parts: list[str] = []
    for sel in (".alert-danger", ".invalid-feedback", ".text-danger"):
        for node in page.css(sel):
            text = _kws(node.get_all_text())
            if text and text not in parts:
                parts.append(text)
    if not parts:
        from html import unescape

        for m in re.finditer(r"Swal\.fire\(\{(.*?)\}\)", html, re.S):
            block = m.group(1)
            if "error" not in block.lower():
                continue
            tm = re.search(r"(?:text|title):\s*'([^']+)'", block)
            if tm:
                parts.append(unescape(tm.group(1).strip()))
                break
    return "; ".join(parts)[:300] or None


async def _invalidate_studentv2_grades_cache(nim: str) -> None:
    try:
        keys = [
            f"{cache.make_key('studentv2', 'grades-meta', nim=nim)}:fresh",
            f"{cache.make_key('studentv2', 'grades-meta', nim=nim)}:lgg",
        ]
        client = await cache.get_client()
        await client.delete(*keys)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gagal membersihkan cache nilai studentv2 untuk NIM %s: %s", nim, exc)


async def submit_kuesioner(
    nim: str,
    password: str,
    survey: str,
    answers: dict[str, Any],
) -> dict[str, Any]:
    """Kirim jawaban kuesioner SIAKAD. Input hidden asli diambil ulang dari form."""
    if not re.fullmatch(r"[a-z0-9-]+", survey or ""):
        logger.info("submit_kuesioner validation_error survey=%s detail=slug_tidak_valid", survey)
        return {"success": False, "status": "VALIDATION_ERROR", "message": f"Survei tidak dikenal: {survey}"}
    path = f"/mahasiswa/kuesioner/{survey}"
    html = await studentv2_client.fetch_page(path, nim, password)
    form = parse_kuesioner_form(html)
    if not form["available"]:
        logger.warning("submit_kuesioner form_not_found survey=%s", survey)
        return {"success": False, "status": "FORM_NOT_FOUND", "message": "Form kuesioner tidak tersedia untuk survei ini."}

    by_code = {q["code"]: q for q in form["questions"]}
    normalized: dict[str, Any] = {}
    for key, value in (answers or {}).items():
        code = key[:-2] if isinstance(key, str) and key.endswith("[]") else key
        if code in by_code:
            normalized[code] = value
    unknown = [k for k in (answers or {}) if (k[:-2] if isinstance(k, str) and k.endswith("[]") else k) not in by_code]
    if unknown:
        logger.info("submit_kuesioner validation_error survey=%s unknown=%s", survey, ",".join(sorted(unknown)))
        return {
            "success": False, "status": "VALIDATION_ERROR",
            "message": f"Pertanyaan tidak dikenal: {', '.join(sorted(unknown))}",
        }

    missing: list[str] = []
    invalid: list[str] = []
    for q in form["questions"]:
        code = q["code"]
        if code not in normalized:
            if q["required"]:
                missing.append(code)
            continue
        value = normalized[code]
        if q["kind"] == "choice_multi":
            selected = value if isinstance(value, (list, tuple)) else [value]
            allowed = {o["value"] for o in q["options"]}
            if any(str(v) not in allowed for v in selected):
                invalid.append(code)
        elif q["kind"] in ("likert", "choice"):
            allowed = {o["value"] for o in q["options"]}
            if str(value) not in allowed:
                invalid.append(code)
    if missing:
        logger.info("submit_kuesioner validation_error survey=%s missing=%s", survey, ",".join(missing))
        return {
            "success": False, "status": "VALIDATION_ERROR",
            "message": f"Jawaban kuesioner belum lengkap. Pertanyaan wajib yang belum dijawab: {', '.join(missing)}.",
            "missing": missing,
        }
    if invalid:
        logger.info("submit_kuesioner validation_error survey=%s invalid=%s", survey, ",".join(invalid))
        return {
            "success": False, "status": "VALIDATION_ERROR",
            "message": f"Jawaban tidak valid untuk pertanyaan: {', '.join(invalid)}.",
            "invalid": invalid,
        }

    payload: dict[str, Any] = dict(form["inputs"])
    for code, value in normalized.items():
        q = by_code[code]
        if q["kind"] == "choice_multi":
            selected = [str(v) for v in (value if isinstance(value, (list, tuple)) else [value])]
            shared = [o for o in q["options"] if o["field_name"].endswith("[]")]
            if shared:
                payload[shared[0]["field_name"]] = selected
            else:
                for opt in q["options"]:
                    if opt["value"] in selected:
                        payload[opt["field_name"]] = opt["value"]
        elif q["kind"] in ("text", "textarea"):
            payload[code] = str(value).strip()
        else:
            payload[code] = str(value)

    try:
        resp = await studentv2_client.post_page(path, nim, password, data=payload)
        status_code = getattr(resp, "status_code", None)
        resp_text = resp.text if isinstance(getattr(resp, "text", None), str) else ""
        location = ""
        try:
            location = resp.headers.get("location", "") or ""
        except Exception:  # noqa: BLE001
            location = ""
        if status_code not in (200, 302) or "/login" in location:
            logger.warning("submit_kuesioner upstream_error survey=%s status=%s", survey, status_code)
            return {
                "success": False, "status": "ERROR",
                "message": "Gagal mengirim kuesioner: sesi SIAKAD kedaluwarsa atau upstream menolak pengiriman.",
            }
        post_err = _extract_kuesioner_error(resp_text)
        if post_err:
            logger.warning("submit_kuesioner rejected survey=%s err=%s", survey, post_err[:200])
            return {"success": False, "status": "REJECTED", "message": f"Kuesioner ditolak SIAKAD: {post_err}"}
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("Gagal mengirim kuesioner %s untuk NIM %s: %s", survey, nim, exc)
        return {"success": False, "status": "ERROR", "message": "Pengiriman kuesioner ke SIAKAD gagal."}

    after_html = await studentv2_client.fetch_page(path, nim, password)
    upstream_err = _extract_kuesioner_error(after_html)
    if upstream_err:
        logger.warning("submit_kuesioner rejected survey=%s err=%s", survey, upstream_err[:200])
        return {"success": False, "status": "REJECTED", "message": f"Kuesioner ditolak SIAKAD: {upstream_err}"}
    after_form = parse_kuesioner_form(after_html)
    markers = ("terima kasih", "berhasil terkirim", "sudah mengisi", "telah mengisi", "kuesioner selesai")
    completed = (
        not after_form["available"]
        or any(marker in resp_text.lower() for marker in markers)
        or any(marker in after_html.lower() for marker in markers)
    )
    if not completed:
        logger.warning("submit_kuesioner unverified survey=%s", survey)
        return {
            "success": False, "status": "UNVERIFIED",
            "message": "SIAKAD belum mencatat jawaban kuesioner ini. Lengkapi semua pertanyaan yang belum terisi (termasuk yang wajib) lalu kirim ulang.",
        }
    await _invalidate_studentv2_grades_cache(nim)
    logger.info("submit_kuesioner ok survey=%s", survey)
    return {
        "success": True, "status": "Terkirim",
        "message": "Kuesioner berhasil dikirim. Nilai yang sebelumnya tergerbang kini dapat dibuka.",
    }


def parse_news(html: str, limit: int = 100) -> list[dict[str, Any]]:
    page = Adaptor(html)
    rows = page.css("table tr")
    results = []
    for row in rows[1:]:
        cols = [c.get_all_text().strip() for c in row.css("td")]
        links = [a.attrib.get("href") for a in row.css("a") if a.attrib.get("href")]
        if len(cols) >= 4 and links:
            item_id = hashlib.sha256(cols[1].encode()).hexdigest()[:12]
            results.append({
                "id": item_id,
                "title": cols[1],
                "pdf_url": links[0],
                "date": cols[3],
            })
            if len(results) >= limit:
                break
    return results

def parse_announcements(html: str) -> list[dict[str, Any]]:
    page = Adaptor(html)
    results = []
    links = page.css('a[href*="pengumuman_dalam_"]')
    seen_urls = set()
    for a in links:
        title = " ".join(a.get_all_text().split()).strip()
        url = a.attrib.get("href", "").strip()
        if title and url and url not in seen_urls:
            seen_urls.add(url)
            item_id = hashlib.sha256(url.encode()).hexdigest()[:12]
            results.append({
                "id": item_id,
                "title": title,
                "pdf_url": url,
            })
    return results

def parse_profile(html: str) -> dict[str, Any]:
    """Parse biodata dan status akademik mahasiswa dari /mahasiswa/data-pribadi."""
    page = Adaptor(html)
    profile: dict[str, Any] = {}
    # Hanya data akademik. Data pribadi di halaman SIAKAD (tempat/tanggal lahir,
    # alamat, RT/RW, kelurahan, kecamatan, kode pos, telepon, agama, jenis
    # kelamin, kondisi biaya) sengaja TIDAK dipetakan: tidak satu pun fitur Mira
    # membutuhkannya, dan mengambilnya berarti menyimpan data pribadi mahasiswa
    # tanpa alasan.
    key_map = {
        "nim": "nim",
        "nama": "nama",
        "email": "email",
        "program_studi": "program_studi",
        "tahun_masuk": "tahun_masuk",
        "pilihan_waktu": "pilihan_waktu",
        "lokasi_cabang": "lokasi_cabang",
        "kelas": "kelas",
        "lokal": "lokal",
        "semester_aktif": "semester_aktif",
        "kondisi_aktif": "status_aktif",
    }
    for row in page.css("form .row"):
        label = row.css("label")
        input_el = row.css("input")
        if label and input_el:
            raw_k = re.sub(r"[\s/]+", "_", label[0].get_all_text().strip().lower()).strip("_")
            mapped = key_map.get(raw_k)
            if not mapped:
                # Allowlist, bukan blocklist: label baru dari kampus tidak
                # otomatis tersimpan (dulu semua label ikut, termasuk data pribadi).
                continue
            profile[mapped] = input_el[0].attrib.get("value", "").strip()

    # Terjemahkan kode cabang menjadi nama tampilan sekali di sumber (dipakai API, stats, social).
    if profile.get("lokasi_cabang"):
        profile["lokasi_cabang"] = branch_display(profile["lokasi_cabang"])

    return profile

def parse_khs(html: str) -> dict[str, Any]:
    """Parse Kartu Hasil Studi (KHS) dan kumulatif IPK dari /mahasiswa/khs."""
    page = Adaptor(html)
    khs: dict[str, Any] = {"items": [], "total_mutu": 0.0, "total_sks": 0, "ipk": 0.0}
    tables = page.css("table")
    if tables:
        t = tables[0]
        for r in t.css("tr"):
            cols = [c.get_all_text().strip() for c in r.css("td")]
            if len(cols) >= 6 and cols[0].isdigit():
                khs["items"].append({
                    "no": int(cols[0]),
                    "kode": cols[1],
                    "mata_kuliah": cols[2],
                    "sks": int(cols[3]) if cols[3].isdigit() else 0,
                    "nilai": cols[4],
                    "mutu": float(cols[5]) if cols[5].replace(".", "").isdigit() else 0.0,
                    "keterangan": cols[6] if len(cols) > 6 else "",
                })
            elif "TOTAL MUTU" in r.get_all_text():
                tds = r.css("td")
                for j, td in enumerate(tds):
                    if "TOTAL MUTU" in td.get_all_text() and j + 1 < len(tds):
                        val_text = tds[j + 1].get_all_text().strip()
                        nums = re.findall(r"(\d+(?:\.\d+)?)", val_text)
                        if len(nums) >= 3:
                            khs["total_mutu"] = float(nums[0])
                            khs["total_sks"] = int(float(nums[1]))
                            khs["ipk"] = float(nums[2])
                        elif len(nums) == 2:
                            khs["total_sks"] = int(float(nums[0]))
                            khs["ipk"] = float(nums[1])
                        elif len(nums) == 1:
                            khs["ipk"] = float(nums[0])

    return khs

def parse_khs_semester(html: str) -> dict[str, Any]:
    """KHS satu semester + IPS dari `/mahasiswa/khs-semester`.

    Struktur tabel sama dengan `/khs` (parse_khs dipakai ulang), bedanya ringkasan
    memakai INDEKS PRESTASI SEMESTER (IPS), bukan IPK kumulatif. Halaman juga
    memuat daftar semester yang bisa dipilih.
    """
    data = parse_khs(html)
    page = Adaptor(html)

    semesters: list[dict[str, Any]] = []
    select = page.css("select[name='semester']")
    if select:
        for opt in select[0].css("option"):
            value = (opt.attrib.get("value") or "").strip()
            if not value:
                continue
            semesters.append({
                "semester": int(value) if value.isdigit() else value,
                "label": " ".join(opt.get_all_text().split()),
                "selected": "selected" in opt.attrib,
            })

    # Ringkasan kampus menaruh tiga angka berurutan (total mutu, total SKS, IPS)
    # di sel sebelah kanan label, jadi angka pertama bukan IPS: ambil yang terakhir.
    ips: Optional[float] = None
    for row in page.css("tr"):
        cells = row.css("td")
        for index, cell in enumerate(cells):
            if "INDEKS PRESTASI SEMESTER" not in " ".join(cell.get_all_text().split()).upper():
                continue
            if index + 1 < len(cells):
                numbers = re.findall(r"\d+(?:\.\d+)?", cells[index + 1].get_all_text())
                if numbers:
                    ips = float(numbers[-1])
            break
        if ips is not None:
            break

    data["ips"] = ips
    data["semesters"] = semesters
    data["semester"] = next(
        (item["semester"] for item in semesters if item["selected"]),
        semesters[0]["semester"] if semesters else None,
    )
    return data

def parse_krs(html: str) -> dict[str, Any]:
    """Parse Kartu Rencana Studi (KRS) aktif dari /mahasiswa/krs."""
    page = Adaptor(html)
    krs: dict[str, Any] = {
        "items": [],
        "total_sks": 0,
        "semester": 1,
        "kelompok_ujian": None,
        "can_print": False,
        "cetak_url": "/v1/studentv2/krs/print",
    }
    k_text = page.get_all_text()
    m_sem = re.search(r"Semester\s*(\d+)", k_text)
    if m_sem:
        krs["semester"] = int(m_sem.group(1))
    m_kel = re.search(r"Kelompok Ujian\s*([A-Za-z0-9\.]+)", k_text)
    if m_kel:
        krs["kelompok_ujian"] = m_kel.group(1)

    tables = page.css("table")
    if tables:
        for r in tables[0].css("tr"):
            cols = [c.get_all_text().strip() for c in r.css("td")]
            if len(cols) >= 4 and cols[0].isdigit():
                krs["items"].append({
                    "no": int(cols[0]),
                    "kode": cols[1],
                    "mata_kuliah": cols[2],
                    "sks": int(cols[3]) if cols[3].isdigit() else 0,
                })
            elif len(cols) >= 2 and "Total SKS" in cols[0]:
                krs["total_sks"] = int(cols[1]) if cols[1].isdigit() else 0
    if krs["items"]:
        krs["can_print"] = True

    return krs

def parse_uts(html: str) -> dict[str, Any]:
    """Parse informasi jadwal & tautan soal ruang UTS dari /mahasiswa/uts."""
    page = Adaptor(html)
    uts: dict[str, Any] = {
        "title": "Ruang Ujian Tengah Semester",
        "jadwal_online_url": None,
        "soal_offline_url": None,
        "gate": None,
    }
    # Periksa apakah ada pesan gerbang rilis / sweetalert
    m_gate = re.search(r"Swal\.fire\(\{[^}]*?text:\s*'([^']{5,300})'", html, re.S)
    if m_gate:
        uts["gate"] = m_gate.group(1).strip()

    for a in page.css("a"):
        h = a.attrib.get("href", "")
        t = a.get_all_text().strip().lower()
        if "drive.google.com" in h or ("offline" in t and "soal" in t):
            uts["soal_offline_url"] = h
        elif "uts-jadwal" in h or ("online" in t and ("jadwal" in t or "lihat" in t)):
            uts["jadwal_online_url"] = h
    return uts

def parse_uas(html: str) -> dict[str, Any]:
    """Parse informasi jadwal & tautan soal ruang UAS dari /mahasiswa/uas."""
    page = Adaptor(html)
    uas: dict[str, Any] = {
        "title": "Ruang Ujian Akhir Semester",
        "jadwal_online_url": None,
        "soal_offline_url": None,
        "gate": None,
    }
    m_gate = re.search(r"Swal\.fire\(\{[^}]*?text:\s*'([^']{5,300})'", html, re.S)
    if m_gate:
        uas["gate"] = m_gate.group(1).strip()

    for a in page.css("a"):
        h = a.attrib.get("href", "")
        t = a.get_all_text().strip().lower()
        if "drive.google.com" in h or ("offline" in t and "soal" in t):
            uas["soal_offline_url"] = h
        elif "uas-jadwal" in h or ("online" in t and ("jadwal" in t or "lihat" in t)):
            uas["jadwal_online_url"] = h
    return uas

def parse_calendar(html: str) -> dict[str, Any]:
    """Parse tautan berkas resmi kalender akademik dari /mahasiswa/kalender."""
    page = Adaptor(html)
    pdf_url = None
    for a in page.css("a"):
        h = a.attrib.get("href", "").strip()
        if ".pdf" in h.lower() and ("kalender" in h.lower() or "upload_file" in h.lower()):
            pdf_url = h
            break
    return {
        "title": "Kalender Akademik Universitas Bina Sarana Informatika",
        "pdf_url": pdf_url,
    }

def parse_prodi_contacts(html: str) -> list[dict[str, Any]]:
    """Parse daftar kontak email resmi Dekan dan Kaprodi dari /mahasiswa/email-prodi."""
    page = Adaptor(html)
    contacts = []
    tables = page.css("table")
    if tables:
        for r in tables[0].css("tr")[1:]:
            cols = [c.get_all_text().strip() for c in r.css("td")]
            if len(cols) >= 5:
                contacts.append({
                    "no": int(cols[0]) if cols[0].isdigit() else cols[0],
                    "prodi": cols[1],
                    "jenjang": cols[2],
                    "kaprodi": cols[3],
                    "email": cols[4],
                })
    return contacts

def parse_certificates(html: str) -> list[dict[str, Any]]:
    """Parse data sertifikat kegiatan mahasiswa dari /mahasiswa/dokumen-saya."""
    page = Adaptor(html)
    certificates = []
    tables = page.css("table")
    for t in tables:
        for r in t.css("tr")[1:]:
            cols = [c.get_all_text().strip() for c in r.css("td")]
            links = [a.attrib.get("href") for a in r.css("a") if a.attrib.get("href")]
            if len(cols) >= 3 and not any("belum memiliki" in c.lower() for c in cols):
                certificates.append({
                    "nama_kegiatan": cols[1],
                    "tanggal": cols[2] if len(cols) > 2 else "",
                    "file_url": links[0] if links else (cols[3] if len(cols) > 3 else None),
                })
    return certificates

def parse_lecturers(html: str, search: Optional[str] = None) -> list[dict[str, Any]]:
    """Parse direktori kode dan nama dosen dari /mahasiswa/jadwal-mengajar."""
    page = Adaptor(html)
    lecturers = []
    tables = page.css("table")
    if tables:
        for r in tables[0].css("tr")[1:]:
            cols = [c.get_all_text().strip() for c in r.css("td")]
            if len(cols) >= 3:
                kode = cols[1]
                nama = cols[2]
                if search:
                    q = search.lower().strip()
                    if q not in kode.lower() and q not in nama.lower():
                        continue
                lecturers.append({
                    "kode": kode,
                    "nama": nama,
                })
    return lecturers

# Authenticated Client Session

class StudentV2Client(UpstreamSession):
    BASE_URL = "https://students.bsi.ac.id"
    MODULE = "studentv2"
    HOST_LABEL = "students.bsi.ac.id"
    PROBE_PATH = "/mahasiswa/beranda"
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Origin": "https://students.bsi.ac.id",
        "Referer": "https://students.bsi.ac.id/login",
    }

    def __init__(self, proxy: Optional[str] = None):
        self._proxy = proxy
        self._client: Optional[httpx.Client] = None
        self._logged_in: bool = False
        self._init_upstream_session()

    def get_client(self) -> httpx.Client:
        if self._client is None or self._client.is_closed:
            from app.upstream_session import SHARED_HTTP_LIMITS, SHARED_SSL_CONTEXT

            self._client = httpx.Client(
                headers=self.HEADERS,
                follow_redirects=True,
                timeout=25.0,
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

    def login(
        self,
        nim: str,
        password: str,
        captcha: Optional[str] = None,
        session: Optional[dict[str, Any]] = None,
    ) -> bool:
        """Login SIAKAD. `session` + `captcha` dipakai jalur relay CAPTCHA user."""
        client = self.get_client()
        login_url = f"{self.BASE_URL}/login"
        self._login_failure = "unknown"
        try:
            if session:
                # Pakai cookie + token dari sesi tempat CAPTCHA dibuat.
                # Cookie harus berdomain, bukan host-only: kalau tidak, dua
                # ci_session terkirim dan kampus memakai sesi lama.
                apply_session_cookies(client, session.get("cookies") or {}, self.BASE_URL)
                token = str(session.get("token") or "")
                if not token:
                    self._login_failure = "captcha"
                    return False
            else:
                r1 = client.get(login_url)
                if r1.status_code == 429:
                    self._login_failure = "throttled"
                    logger.warning("SIAKAD login throttled for %s (429)", nim)
                    return False
                m = re.search(r'name=["\']_token["\']\s+value=["\']([^"\']+)["\']', r1.text)
                if not m:
                    return False
                token = m.group(1)
                if _siakad_captcha_required(r1.text) and captcha is None:
                    return self._ocr_login(nim, password)

            payload: dict[str, str] = {
                "_token": token,
                "username": nim,
                "password": password,
                "remember": "on",
            }
            if captcha is not None:
                payload["captcha"] = str(captcha)
            r2 = client.post(login_url, data=payload)
            if "mahasiswa/beranda" in str(r2.url) or "students.bsi.ac.id/mahasiswa" in str(r2.url) or "studentv2.bsi.ac.id/mahasiswa" in str(r2.url):
                self._mark_logged_in(nim)
                return True
            if r2.status_code == 429:
                self._login_failure = "throttled"
                self._login_errors = []
            else:
                # Tanpa kode CAPTCHA yang benar login tidak akan lolos; penyebab dibaca dari pesan error kampus.
                self._login_failure, self._login_errors = classify_login_failure(
                    r2.text, _siakad_captcha_required(r2.text)
                )
            if self._login_failure == "captcha":
                # Warning: level info dibuang default logging, pesan kampus harus terlihat di pm2 logs.
                logger.warning(
                    "SIAKAD login butuh CAPTCHA untuk %s (pesan kampus: %s)",
                    nim,
                    "; ".join(self._login_errors) or "-",
                )
            else:
                logger.warning(
                    "SIAKAD login rejected for %s: ended at %s (status %s, reason %s, pesan kampus: %s)",
                    nim, r2.url, r2.status_code, self._login_failure, "; ".join(self._login_errors) or "-",
                )
                if self._login_failure == "credentials":
                    # Password ditolak kampus: tautan kanonis SIAKAD tidak berlaku lagi.
                    _mark_siakad_link_needs_relink(nim, password)
            return False
        except Exception as err:
            logger.error("SIAKAD login exception for %s: %s", nim, err)
            return False

    def _ocr_login(self, nim: str, password: str) -> bool:
        """Login latar SIAKAD dengan menyelesaikan CAPTCHA gambar memakai OCR otomatis."""
        from app.captcha_autosolver import candidate_session_sync

        attempts = 5
        login_url = f"{self.BASE_URL}/login"
        self._login_errors = []
        for attempt in range(attempts):
            try:
                challenge = candidate_session_sync("siakad", nim)
            except Exception as err:
                logger.warning("CAPTCHA SIAKAD gagal dibuat untuk %s: %s", nim, err)
                self._login_failure = "captcha"
                self._login_errors = []
                return False
            if not challenge:
                self._login_failure = "captcha"
                return False
            session, candidates = challenge
            if not candidates:
                self._login_failure = "captcha"
                logger.info(
                    "OCR CAPTCHA SIAKAD kosong percobaan %s/%s nim=%s",
                    attempt + 1,
                    attempts,
                    nim,
                )
                continue
            token = str(session.get("token") or "")
            if not token:
                self._login_failure = "captcha"
                continue
            client = self.get_client()
            apply_session_cookies(client, session.get("cookies") or {}, self.BASE_URL)
            r2 = client.post(
                login_url,
                data={
                    "_token": token,
                    "username": nim,
                    "password": password,
                    "remember": "on",
                    "captcha": candidates[0],
                },
            )
            final_url = str(r2.url)
            if (
                "mahasiswa/beranda" in final_url
                or "students.bsi.ac.id/mahasiswa" in final_url
                or "studentv2.bsi.ac.id/mahasiswa" in final_url
            ):
                self._mark_logged_in(nim)
                return True
            if r2.status_code == 429:
                self._login_failure = "throttled"
                self._login_errors = []
                return False
            reason, errors = classify_login_failure(r2.text, _siakad_captcha_required(r2.text))
            self._login_failure, self._login_errors = reason, errors
            logger.info(
                "OCR SIAKAD percobaan %s/%s nim=%s alasan=%s pesan=%s",
                attempt + 1,
                attempts,
                nim,
                reason,
                (errors[0][:80] if errors else "-"),
            )
            if reason == "credentials":
                _mark_siakad_link_needs_relink(nim, password)
                return False
            if reason != "captcha":
                return False
        if not self._login_failure or self._login_failure == "unknown":
            self._login_failure = "captcha"
        return False

    def fetch_page(self, path: str, nim: str, password: str) -> str:
        # Sesi upstream sliding 45 menit; login ulang hanya saat kampus balas halaman login.
        return self.authed_request("GET", path, nim, password).text

    def fetch_json(
        self,
        path: str,
        nim: str,
        password: str,
        method: str = "GET",
        json_body: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> Any:
        req_headers = dict(self.HEADERS)
        req_headers.update(headers or {})
        resp = self.authed_request(
            method,
            path,
            nim,
            password,
            headers=req_headers,
            json=json_body,
        )
        if resp.status_code == 204:
            return None
        if resp.status_code != 200 or is_logged_out_response(resp):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message=f"Endpoint SIAKAD mengembalikan status {resp.status_code}",
                    module="studentv2",
                ),
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message="Respons SIAKAD bukan JSON", module="studentv2"),
            ) from exc

    def submit_form(
        self,
        page_path: str,
        action_marker: str,
        values: dict[str, Any],
        nim: str,
        password: str,
        action_path: Optional[str] = None,
    ) -> httpx.Response:
        page = self.authed_request("GET", page_path, nim, password)
        if page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka form SIAKAD", module="studentv2"),
            )
        tree = lxml_html.fromstring(page.text)
        forms = tree.xpath(f".//form[contains(@action, '{action_marker}')]")
        if not forms:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(code="FORM_NOT_FOUND", message="Form SIAKAD tidak ditemukan", module="studentv2"),
            )
        form = forms[0]
        payload: dict[str, Any] = {}
        for inp in form.xpath(".//input[@name]"):
            if (inp.attrib.get("type") or "").lower() in ("submit", "button", "file"):
                continue
            payload[inp.attrib["name"]] = inp.attrib.get("value", "")
        payload.update(values)
        if action_path is None:
            action = form.attrib.get("action", "")
            action_path = urllib.parse.urlparse(action).path or action_marker
        resp = self.get_client().post(
            self.resolve_url(action_path),
            data=payload,
            headers=self.HEADERS,
        )
        if resp.status_code not in (200, 302) or is_logged_out_response(resp):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="SUBMIT_FAILED",
                    message=f"SIAKAD menolak pengajuan (status {resp.status_code})",
                    module="studentv2",
                ),
            )
        return resp

    def lookup_mahasiswa(self, target_nim: str, nim: str, password: str) -> dict[str, Any]:
        page = self.authed_request("GET", "/mahasiswa/surat-riset/template", nim, password)
        if page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka form surat riset", module="studentv2"),
            )
        tree = lxml_html.fromstring(page.text)
        tokens = tree.xpath("//meta[@name='csrf-token']/@content")
        headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/json",
        }
        if tokens:
            headers["X-CSRF-TOKEN"] = tokens[0]
        resp = self.get_client().post(
            self.resolve_url("/mahasiswa/get-mahasiswa-by-nim"),
            json={"nim": target_nim},
            headers={**self.HEADERS, **headers},
        )
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="LOOKUP_FAILED",
                    message=f"Gagal mencari mahasiswa (status {resp.status_code})",
                    module="studentv2",
                ),
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="LOOKUP_FAILED", message="Respons lookup bukan JSON", module="studentv2"),
            ) from exc
        return data if isinstance(data, dict) else {"data": data}

class PooledStudentV2Client:
    """Fasade client dengan pool sesi per-NIM.

    Dua NIM berbeda yang memanggil bersamaan tidak lagi saling menimpa sesi:
    setiap NIM mendapat instance StudentV2Client sendiri di dalam pool, dan
    sesi idle ditutup oleh evict_idle.
    """

    def __init__(self, ttl_seconds: int = 900):
        self._pool = SessionPool(lambda nim=None: StudentV2Client(proxy=get_proxy(seed=nim)), ttl_seconds=ttl_seconds)

    async def fetch_page(self, path: str, nim: str, password: str) -> str:
        client = self._pool.get(nim)

        def _fetch_once() -> str:
            return client.fetch_page(path, nim, password)

        try:
            return await retry_async(_fetch_once, attempts=3, base_delay=1.0)
        except HTTPException as exc:
            # Login expired → buang sesi supaya request berikutnya login ulang
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict) and detail.get("code") == "AUTH_EXPIRED":
                self._pool.invalidate(nim)
            raise

    async def fetch_json(
        self,
        path: str,
        nim: str,
        password: str,
        method: str = "GET",
        json_body: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> Any:
        client = self._pool.get(nim)
        return await retry_async(
            lambda: client.fetch_json(path, nim, password, method, json_body, headers),
            attempts=1,
            base_delay=1.0,
        )

    async def submit_form(
        self,
        page_path: str,
        action_marker: str,
        values: dict[str, Any],
        nim: str,
        password: str,
        action_path: Optional[str] = None,
    ) -> httpx.Response:
        client = self._pool.get(nim)
        return await retry_async(
            lambda: client.submit_form(page_path, action_marker, values, nim, password, action_path),
            attempts=1,
            base_delay=1.0,
        )

    async def lookup_mahasiswa(self, target_nim: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(
            lambda: client.lookup_mahasiswa(target_nim, nim, password),
            attempts=1,
            base_delay=1.0,
        )

    async def post_page(
        self, path: str, nim: str, password: str, data: Optional[dict[str, Any]] = None
    ) -> httpx.Response:
        client = self._pool.get(nim)

        def _post_once() -> httpx.Response:
            return client.authed_request("POST", path, nim, password, data=data)

        try:
            return await retry_async(_post_once, attempts=3, base_delay=1.0)
        except HTTPException as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict) and detail.get("code") == "AUTH_EXPIRED":
                self._pool.invalidate(nim)
            raise

    async def evict_idle(self) -> int:
        return await self._pool.evict_idle()

    async def close(self) -> None:
        await self._pool.close()


studentv2_client = PooledStudentV2Client()

# API Routes

@router.get("/schedule")
async def get_schedule(
    creds: tuple[str, str] = Depends(require_studentv2_creds),
    request: Request = None,  # type: ignore[assignment]
):
    nim, password = creds

    async def _elearning_schedule():
        """Alias: jadwal dari MyBest saat SIAKAD gagal (skema sama dengan parse_schedule)."""
        from app.modules.elearning import parse_courses, pooled_elearning_client

        el_pass = getattr(request.state, "elearning_pass", "") if request is not None else ""
        if not el_pass:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=error_response(
                    code="AUTH_FAILED", message="Kredensial MyBest tidak tersedia", module="elearning"
                ),
            )
        raw = await pooled_elearning_client.fetch_page("/exercise", nim, el_pass)
        return parse_courses(raw)


    return await cached_endpoint(
        module="studentv2",
        name="schedule",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/jadwal-kuliah", nim, password),
        parse=parse_schedule,
        ttl=settings.TTL_SCHEDULE,
        cache_params={"nim": nim},
        fallback=_elearning_schedule,
        fallback_module="elearning",
    )

@router.get("/grades")
async def get_grades(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="grades-meta",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/nilai-murni", nim, password),
        parse=parse_grades_meta,
        ttl=settings.TTL_GRADES,
        cache_params={"nim": nim},
    )


class KritikSaranPayload(BaseModel):
    jenisnya: str = Field(..., min_length=1, max_length=50, description="Jenis kendala, mis. nilai atau pembayaran")
    bentuk: str = Field(..., pattern=r"^(saran|kendala)$", description="Bentuk masukan")
    saran: str = Field(..., min_length=1, max_length=2000, description="Isi kendala, kritik, atau saran")


class MahasiswaLookupPayload(BaseModel):
    nim: str = Field(..., pattern=r"^\d{5,15}$", description="NIM mahasiswa yang dicari")


def _nilai_endpoint(path: str, name: str):
    @router.get(f"/{name.replace('_', '-')}")
    async def _handler(creds: tuple[str, str] = Depends(require_studentv2_creds)):
        nim, password = creds
        return await cached_endpoint(
            module="studentv2",
            name=name,
            fetch=lambda: studentv2_client.fetch_page(path, nim, password),
            parse=parse_nilai_page,
            ttl=settings.TTL_GRADES,
            cache_params={"nim": nim},
        )

    return _handler


_nilai_uts_endpoint = _nilai_endpoint("/mahasiswa/nilai-uts", "nilai-uts")
_nilai_uas_endpoint = _nilai_endpoint("/mahasiswa/nilai-uas", "nilai-uas")
_nilai_her_endpoint = _nilai_endpoint("/mahasiswa/nilai-her", "nilai-her")


@router.get("/kritik-saran")
async def get_kritik_saran(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    nim, password = creds
    html = await studentv2_client.fetch_page("/mahasiswa/kritik-saran", nim, password)
    return success_response(data=parse_kritik_saran(html))


@router.post("/kritik-saran")
async def post_kritik_saran(
    body: KritikSaranPayload,
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    await studentv2_client.submit_form(
        page_path="/mahasiswa/kritik-saran",
        action_marker="/mahasiswa/simpan-saran",
        values={"jenisnya": body.jenisnya, "bentuk": body.bentuk, "saran": body.saran},
        nim=nim,
        password=password,
    )
    return success_response(data={"status": "success", "message": "Kritik/saran berhasil dikirim ke SIAKAD"})


@router.get("/download-perubahan-ujian")
async def get_download_perubahan_ujian(
    jenis_ujian: Optional[str] = Query(default=None, max_length=30),
    periode: Optional[str] = Query(default=None, max_length=60),
    kampus: Optional[str] = Query(default=None, max_length=80),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    filters = {k: v for k, v in (("jenis_ujian", jenis_ujian), ("periode", periode), ("kampus", kampus)) if v}
    if filters:
        path = "/download-perubahan-ujian/hasil?" + urllib.parse.urlencode(filters)
    else:
        path = "/mahasiswa/download-perubahan-ujian"
    html = await studentv2_client.fetch_page(path, nim, password)
    return success_response(data=parse_perubahan_ujian_page(html))


@router.get("/sk-akreditasi")
async def get_sk_akreditasi(
    universitas: Optional[str] = Query(default=None, max_length=120),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    path = "/mahasiswa/sk-akreditasi"
    if universitas:
        path += "?" + urllib.parse.urlencode({"universitas": universitas})
    html = await studentv2_client.fetch_page(path, nim, password)
    return success_response(data=parse_sk_akreditasi_page(html))


@router.get("/info-pkl")
async def get_info_pkl(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    nim, password = creds
    data = await studentv2_client.fetch_json(
        "/mahasiswa/beranda/info-pkl",
        nim,
        password,
        headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
    )
    return success_response(data=data)


@router.get("/lecturer-schedule/{kode}")
async def get_lecturer_schedule(
    kode: str = Path(..., pattern=r"^[A-Za-z0-9_-]{1,20}$"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    data = await studentv2_client.fetch_json(
        f"/get-jadwal-dosen/{kode}",
        nim,
        password,
        headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
    )
    return success_response(data=data)


@router.post("/mahasiswa-by-nim")
async def lookup_mahasiswa_by_nim(
    body: MahasiswaLookupPayload,
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    result = await studentv2_client.lookup_mahasiswa(body.nim, nim, password)
    return success_response(data=result)


@router.get("/surat-keterangan-bsi")
async def get_surat_keterangan_bsi(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    nim, password = creds
    html = await studentv2_client.fetch_page("/mahasiswa/surat-keterangan-bsi", nim, password)
    return success_response(data=parse_surat_history(html))


@router.get("/surat-keterangan")
async def get_surat_keterangan(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    nim, password = creds
    html = await studentv2_client.fetch_page("/mahasiswa/surat-keterangan", nim, password)
    return success_response(data=parse_surat_history(html))

@router.get("/kuesioner")
async def get_kuesioner_surveys(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    nim, password = creds
    html = await studentv2_client.fetch_page("/mahasiswa/kuesioner", nim, password)
    return success_response(data={"surveys": parse_kuesioner_surveys(html)})


@router.get("/kuesioner/form")
async def get_kuesioner_form(
    survey: str = Query(..., pattern=r"^[a-z0-9-]+$", description="Slug survei, mis. 'layanan' atau 'visi-misi'"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    html = await studentv2_client.fetch_page(f"/mahasiswa/kuesioner/{survey}", nim, password)
    return success_response(data=parse_kuesioner(html))


class KuesionerSubmitRequest(BaseModel):
    survey: str = Field(..., pattern=r"^[a-z0-9-]+$", description="Slug survei, mis. 'layanan'")
    answers: dict[str, Any] = Field(
        ...,
        description="Jawaban per kode pertanyaan dari GET /v1/studentv2/kuesioner/form, mis. {'f21': 5, 'f22': ['1','3']}",
    )


@router.post("/kuesioner/submit")
async def post_kuesioner_submit(
    body: KuesionerSubmitRequest,
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    nim, password = creds
    result = await submit_kuesioner(nim, password, body.survey, body.answers)
    if not result.get("success"):
        return error_response(
            code=result.get("status", "KUESIONER_FAILED"),
            message=result.get("message", "Gagal mengirim kuesioner."),
            module="studentv2",
        )
    return success_response(data=result)


@router.get("/news")
async def get_news(
    limit: int = Query(default=50, ge=1, le=200),
    creds: tuple[str, str] = Depends(require_studentv2_creds)
):
    nim, password = creds

    def _parse(html: str):
        return parse_news(html, limit=limit)

    return await cached_endpoint(
        module="studentv2",
        name="news",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/berita", nim, password),
        parse=_parse,
        ttl=settings.TTL_NEWS,
        cache_params={"nim": nim, "limit": limit},
    )

@router.get("/announcements")
async def get_announcements(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="announcements",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/beranda", nim, password),
        parse=parse_announcements,
        ttl=settings.TTL_NEWS,
        cache_params={"nim": nim},
    )


@router.get("/dashboard")
async def get_dashboard(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Ambil jadwal + nilai + berita + pengumuman sekaligus secara paralel.

    Total waktu respons = halaman upstream paling lambat, bukan jumlah
    keempatnya. Data yang sudah ada di cache tidak memicu fetch ulang.
    """
    nim, password = creds

    async def _section(name: str, path: str, parser, ttl: int):
        cache_key = cache.make_key("studentv2", name, nim=nim)
        fresh = await cache.get_fresh(cache_key)
        if fresh is not None:
            return name, success_response(data=fresh, cached=True), cache_key
        try:
            html = await studentv2_client.fetch_page(
                path,
                nim,
                password,
            )
            data = parser(html)
            await cache.set(cache_key, data, ttl=ttl)
            return name, success_response(data=data, cached=False), cache_key
        except Exception as e:
            lgg_result = await cache.get_lgg(cache_key)
            if lgg_result:
                lgg_data, _ = lgg_result
                return name, success_response(data=lgg_data, cached=True, stale=True), cache_key
            if isinstance(e, HTTPException):
                raise e
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message=str(e), module="studentv2")
            )

    results = await asyncio.gather(
        _section("schedule", "/mahasiswa/jadwal-kuliah", parse_schedule, settings.TTL_SCHEDULE),
        _section("grades", "/mahasiswa/nilai-murni", parse_grades, settings.TTL_GRADES),
        _section("news", "/mahasiswa/berita", parse_news, settings.TTL_NEWS),
        _section("announcements", "/mahasiswa/beranda", parse_announcements, settings.TTL_NEWS),
        return_exceptions=True,
    )

    dashboard: dict[str, Any] = {}
    all_cached = True
    errors: list[str] = []
    for item in results:
        if isinstance(item, Exception):
            errors.append(str(item))
            continue
        name, response, _ = item
        dashboard[name] = response["data"]
        if not response.get("cached"):
            all_cached = False

    if not dashboard and errors:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(code="UPSTREAM_ERROR", message="; ".join(errors), module="studentv2")
        )

    return success_response(data=dashboard, cached=all_cached)

@router.get("/profile")
async def get_profile(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Biodata lengkap dan status akademik mahasiswa dari SIAKAD."""
    nim, password = creds
    # Nama cache sengaja baru: entri `profile` lama masih memuat data pribadi
    # (tempat lahir, alamat, telepon) dari sebelum parser dipangkas. Kunci cache
    # diturunkan dari nama, jadi entri lama tidak akan pernah terbaca lagi.
    res = await cached_endpoint(
        module="studentv2",
        name="profile-academic",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/data-pribadi", nim, password),
        parse=parse_profile,
        ttl=settings.TTL_LIBRARY,
        cache_params={"nim": nim},
    )
    # Record branch & program for public stats (privacy-preserving HMAC hash)
    try:
        from app.stats import record_profile
        data = res.get("data") or {}
        await record_profile(
            nim=nim,
            branch=data.get("lokasi_cabang"),
            program=data.get("program_studi"),
        )
    except Exception:
        pass
    await _remember_profile_email(nim, (res.get("data") or {}).get("email"))
    return res


async def _remember_profile_email(nim: str, email: Optional[str]) -> None:
    """Simpan HMAC email profil agar lupa password bisa menolak NIM dan email yang tidak cocok."""
    try:
        from app.login_guard import login_guard
        from app.password_reset import remember_nim_email

        await remember_nim_email(await login_guard.get_client(), nim, email)
    except Exception:
        pass

@router.get("/khs")
async def get_khs(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Kartu Hasil Studi (KHS) dan kumulatif IPK semester."""
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="khs",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/khs", nim, password),
        parse=parse_khs,
        ttl=settings.TTL_GRADES,
        cache_params={"nim": nim},
    )

@router.get("/khs-semester")
async def get_khs_semester(
    semester: Optional[str] = Query(default=None, description="Nomor semester; kosong = default halaman"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    """KHS satu semester beserta IPS dan daftar semester yang tersedia."""
    nim, password = creds
    path = "/mahasiswa/khs-semester"
    if semester:
        path = f"{path}?semester={urllib.parse.quote(str(semester))}"
    return await cached_endpoint(
        module="studentv2",
        name="khs-semester",
        fetch=lambda: studentv2_client.fetch_page(path, nim, password),
        parse=parse_khs_semester,
        ttl=settings.TTL_GRADES,
        cache_params={"nim": nim, "semester": semester or "default"},
    )


@router.get("/krs")
async def get_krs(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Kartu Rencana Studi (KRS) aktif dan kelompok ujian."""
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="krs",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/krs", nim, password),
        parse=parse_krs,
        ttl=settings.TTL_SCHEDULE,
        cache_params={"nim": nim},
    )
@router.get("/krs/print")
async def get_krs_print(
    format: str = Query("html", pattern=r"^(html|json)$", description="Format output: html (siap cetak/render) atau json (envelope data)"),
    download: bool = Query(False, description="Paksa unduh berkas HTML sebagai attachment"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    """Cetak Kartu Rencana Studi (KRS) / Kartu Ujian fisik resmi dari SIAKAD (/mahasiswa/krs/true).

    Dokumen ini memuat logo resmi UBSI, barcode security print key, kelompok ujian,
    daftar mata kuliah yang diambil semester ini, serta kolom paraf pengawas UTS dan UAS.
    """
    nim, password = creds

    async def _fetch():
        html = await studentv2_client.fetch_page("/mahasiswa/krs/true", nim, password)
        if "Cetak KRS" not in html and "Kartu Rencana Studi" not in html:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPSTREAM_ERROR",
                    message="Gagal memuat dokumen cetak KRS dari SIAKAD kampus",
                    module="studentv2",
                ),
            )
        return html

    cache_key = cache.make_key("studentv2", "krs_print", nim=nim)
    cached_html = await cache.get_fresh(cache_key)
    if cached_html is None:
        async with cache.get_lock(f"lock:{cache_key}"):
            cached_html = await cache.get_fresh(cache_key)
            if cached_html is None:
                cached_html = await _fetch()
                await cache.set(cache_key, cached_html, ttl=settings.TTL_SCHEDULE)

    if format == "json":
        return success_response(
            data={
                "html": cached_html,
                "nim": nim,
                "title": "Cetak Kartu Rencana Studi (KRS)",
                "url": "/v1/studentv2/krs/print",
            }
        )

    disposition = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": f'{disposition}; filename="KRS_{nim}.html"',
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "private, max-age=3600",
    }
    return Response(content=cached_html, media_type="text/html; charset=utf-8", headers=headers)

@router.get("/uts")
async def get_uts(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Informasi jadwal ujian online dan unduhan soal ruang UTS."""
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="uts",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/uts", nim, password),
        parse=parse_uts,
        ttl=settings.TTL_SCHEDULE,
        cache_params={"nim": nim},
    )


@router.get("/uas")
async def get_uas(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Informasi jadwal ujian online dan unduhan soal ruang UAS (Ujian Akhir Semester)."""
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="uas",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/uas", nim, password),
        parse=parse_uas,
        ttl=settings.TTL_SCHEDULE,
        cache_params={"nim": nim},
    )


@router.get("/calendar")
async def get_calendar(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Unduh dan cek berkas PDF Kalender Akademik resmi BSI."""
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="calendar",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/kalender", nim, password),
        parse=parse_calendar,
        ttl=settings.TTL_LIBRARY,
        cache_params={"nim": nim},
    )


@router.get("/prodi-contacts")
async def get_prodi_contacts(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Daftar kontak email resmi Dekanat Fakultas dan Ketua Program Studi (Kaprodi) seluruh kampus UBSI."""
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="prodi_contacts",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/email-prodi", nim, password),
        parse=parse_prodi_contacts,
        ttl=settings.TTL_LIBRARY,
        cache_params={"nim": nim},
    )


@router.get("/certificates")
async def get_certificates(creds: tuple[str, str] = Depends(require_studentv2_creds)):
    """Daftar sertifikat kegiatan, course, dan TOEFL mahasiswa yang tercatat di SIAKAD."""
    nim, password = creds
    return await cached_endpoint(
        module="studentv2",
        name="certificates",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/dokumen-saya", nim, password),
        parse=parse_certificates,
        ttl=settings.TTL_LIBRARY,
        cache_params={"nim": nim},
    )


@router.get("/lecturers")
async def get_lecturers(
    search: Optional[str] = Query(default=None, max_length=100, description="Pencarian kode atau nama dosen"),
    creds: tuple[str, str] = Depends(require_studentv2_creds),
):
    """Direktori seluruh dosen BSI beserta kode inisial dosen."""
    nim, password = creds
    norm_search = (search or "").strip()[:100]
    res = await cached_endpoint(
        module="studentv2",
        name="lecturers",
        fetch=lambda: studentv2_client.fetch_page("/mahasiswa/jadwal-mengajar", nim, password),
        parse=lambda html: parse_lecturers(html, search=None),
        ttl=settings.TTL_LIBRARY,
        cache_params={"nim": nim},
    )
    if norm_search and isinstance(res, dict) and isinstance(res.get("data"), list):
        q = norm_search.lower()
        res = {
            **res,
            "data": [
                item
                for item in res["data"]
                if q in str(item.get("kode", "")).lower() or q in str(item.get("nama", "")).lower()
            ],
        }
    return res
