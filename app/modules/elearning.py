import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
import statistics
import time
from typing import Any, Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, Field
from lxml import html as lxml_html
from scrapling.parser import Adaptor

logger = logging.getLogger("app.elearning")

_ASSIGNMENT_FETCH_CONCURRENCY = 4
_ASSIGNMENT_FETCH_ATTEMPTS = 2
_ASSIGNMENTS_PARTIAL_TTL = 60
# Anggaran waktu total daftar tugas: mata kuliah yang belum selesai diperlakukan gagal
# (pakai data terakhir + failed_courses), supaya satu matkul lambat tidak menahan semuanya.
_ASSIGNMENTS_BUDGET_SECONDS = 15.0
_PRESENCE_REKAP_TTL = 10
# Batas percobaan login latar saat CAPTCHA/verifikasi ditolak kampus.
MAX_CAPTCHA_ATTEMPTS = 3

from app.config import settings
from app.deps import require_elearning_creds
from app.envelope import success_response, error_response
from app.session_pool import SessionPool
from app.upstream_session import (
    UpstreamSession,
    apply_session_cookies,
    classify_login_failure,
    is_logged_out_response,
)
from app.retry import retry_async
from app.proxy import get_proxy
from app.cache import WIB, cache
from app.file_cache import serve_cached
from app.router_helper import _upstream_message, cached_endpoint

router = APIRouter(prefix="/v1/elearning", tags=["elearning"])

# Pure Parsers (Unit-tested against snapshot fixtures)

def solve_captcha(question_text: str) -> Any:
    # 1. New SVG text captcha (<text ...>X</text>)
    svg_texts = re.findall(r"<text[^>]*>([^<]+)</text>", question_text)
    if svg_texts:
        return "".join(svg_texts).strip()

    # 2. Legacy math pattern ("12 + 5")
    m = re.search(r"(\d+)\s*\+\s*(\d+)", question_text)
    if m:
        return int(m.group(1)) + int(m.group(2))

    raise ValueError(f"Tidak dapat menemukan pola captcha di: {question_text[:100]}")

# Login MyBest Nov 2026 memakai puzzle geser (`sc-box`/`sc-piece` + hidden
# `captcha_token`); bentuk lama `captcha_answer` tetap dikenali agar snapshot
# lama/HTML cache terbaca sebagai form CAPTCHA, bukan error kredensial.
_ELEARNING_CAPTCHA_FORM_RE = re.compile(
    r"""name=["']captcha_token["']|id=["']sc-(?:box|piece|handle)["']"""
    r"""|name=["']captcha_answer["']|reload-captcha""",
    re.IGNORECASE,
)


def _elearning_captcha_form(html: str) -> bool:
    """True jika halaman login MyBest memuat form verifikasi keamanan."""
    return bool(html and _ELEARNING_CAPTCHA_FORM_RE.search(html[:200_000]))


_TOKEN_FIELD_RE = re.compile(r"""name=["']_token["']\s+value=["']([^"']+)["']""")


def parse_courses(html: str) -> list[dict[str, Any]]:
    if "jadwal tidak tersedia" in html.lower():
        return []
    page = Adaptor(html)
    plans = page.css("div.pricing-plan")
    cards = page.css("div.jadwal-card")
    if not plans and not cards:
        # Strategi terakhir tahan-redesign: buru link absen langsung dari pola konten.
        fallback = _parse_courses_linkscan(page)
        if fallback:
            return fallback
        raise ValueError("HTML_STRUCTURE_CHANGED: elearning course cards not found")
    courses = []

    # MyBest memisahkan kartu menjadi dua seksi: "Jadwal Kuliah Hari Ini (Kamis)"
    # dan "Jadwal Kuliah Hari Lainnya". Kartu seksi pertama tidak memuat hari di
    # dalamnya (hanya jam), jadi harinya harus diambil dari judul seksi. Tanpa ini
    # semua kelas hari ini punya `hari: ""` dan dashboard menganggap tidak ada
    # jadwal maupun sesi absen.
    # Judul seksi nyata: <span class="section-divider-title">... Jadwal Kuliah Hari Ini (Kamis)</span>.
    # Komentar HTML juga memuat frasa serupa ("BAGIAN 1 ... (ATAS)"), jadi judul
    # seksi dicari lewat elemen, bukan regex teks bebas.
    today_day = None
    for title in page.css(".section-divider-title"):
        text = " ".join(title.get_all_text().split())
        match = re.search(r"Hari Ini\s*\(([A-Za-z]+)\)", text, re.IGNORECASE)
        if match:
            today_day = match.group(1)
            break

    for card in cards:
        # Layout MyBest baru (jadwal-card): title, pill kelas, info-row label/val, footer links.
        info: dict[str, str] = {}
        for row in card.css(".jadwal-info-row"):
            lab = row.css(".jadwal-info-label")
            val = row.css(".jadwal-info-val")
            if lab and val:
                key = lab[0].get_all_text().strip().strip(":").strip().lower()
                info[key] = val[0].get_all_text().strip()

        title_el = card.css(".jadwal-title")
        nama = title_el[0].get_all_text().strip() if title_el else ""

        # "Hari & Jam: Selasa, 09:10-10:50" -> hari + jam. Dicari berdasarkan POLA (nama hari, jam),
        # bukan posisi kata: header kartu berbunyi "Kelas Teori Selasa", sehingga mengambil kata
        # ke-2 menghasilkan "Teori" dan mapel hari ini tidak dikenali.
        hari, jam = _split_schedule(info.get("hari & jam", ""))
        hdr = card.css(".jadwal-header")
        header_full = " ".join(hdr[0].get_all_text().split()) if hdr else ""
        if not hari:
            hari, header_jam = _split_schedule(header_full)
            jam = jam or header_jam
        if not jam:
            _, jam = _split_schedule(" ".join(card.get_all_text().split()))
        if not hari and today_day and "other-day" not in (card.attrib.get("class") or ""):
            hari = today_day

        pill_el = card.css(".jadwal-kelas-pill")
        pill = pill_el[0].get_all_text().split(":")[-1].strip() if pill_el else ""

        card_text = " ".join(card.get_all_text().split())
        header_text = " ".join((card.css(".jadwal-header")[0].get_all_text().split()) if card.css(".jadwal-header") else [])

        m_sks = re.search(r"(\d+)", info.get("sks", ""))
        sks = int(m_sks.group(1)) if m_sks else 0

        kel_praktek = info.get("kel praktek", "").strip() or None
        kode_gabung = info.get("kode gabung", "").strip() or (pill if "gabung" in header_text.lower() else None)
        if not kode_gabung and pill.startswith(("KG.", "DG.")):
            kode_gabung = pill

        def extract_token(pattern: str) -> Optional[str]:
            for a in card.css("a"):
                href = a.attrib.get("href", "")
                if pattern in href:
                    return href.split(pattern)[-1]
            return None

        token_absen = extract_token("/absen-mhs/")
        token_diskusi = extract_token("/form-diskusimhs/")
        token_learning = extract_token("/learning/")
        token_assignment = extract_token("/assignment/")

        kode_mtk = info.get("kode mtk", "")
        item_id = hashlib.sha256(f"{kode_mtk}:{hari}:{jam}:{info.get('ruang', '')}".encode()).hexdigest()[:12]

        kampus = info.get("kampus", "").strip() or None

        courses.append({
            "id": item_id,
            "kode": kode_mtk,
            "nama": nama,
            "sks": sks,
            "hari": hari,
            "jam": jam,
            "ruang": info.get("ruang", ""),
            "kampus": kampus,
            "kode_dosen": info.get("dosen", "-"),
            "kelompok_praktek": kel_praktek,
            "kode_gabung": kode_gabung,
            "kelas": pill,
            "jadwal": {
                "hari": hari,
                "jam": jam,
                "ruang": info.get("ruang", ""),
            },
            "tokens": {
                "absen": token_absen,
                "diskusi": token_diskusi,
                "learning": token_learning,
                "assignment": token_assignment,
            },
            "token_absen": token_absen,
            "token_diskusi": token_diskusi,
            "token_learning": token_learning,
            "token_assignment": token_assignment,
        })

    for pl in plans:
        title_el = pl.css(".pricing-title")
        nama = title_el[0].get_all_text().strip() if title_el else ""

        save_el = pl.css(".pricing-save")
        schedule_text = save_el[0].get_all_text().strip() if save_el else ""
        hari, jam = "", ""
        if " - " in schedule_text:
            parts = schedule_text.split(" - ", 1)
            hari, jam = parts[0].strip(), parts[1].strip()
        else:
            hari = schedule_text

        card_text = " ".join(pl.get_all_text().split())
        
        m_dosen = re.search(r"Kode Dosen\s*:\s*([A-Za-z0-9]+)", card_text)
        dosen_code = m_dosen.group(1).strip() if m_dosen else "-"

        m_mtk = re.search(r"Kode MTK\s*:\s*([A-Za-z0-9]+)", card_text)
        kode_mtk = m_mtk.group(1).strip() if m_mtk else ""

        m_sks = re.search(r"SKS\s*:\s*(\d+)", card_text)
        sks = int(m_sks.group(1)) if m_sks else 0

        m_ruang = re.search(r"No Ruang\s*:\s*([A-Za-z0-9\-]+)", card_text)
        ruang = m_ruang.group(1).strip() if m_ruang else ""

        m_kel = re.search(r"Kel Praktek\s*:\s*(?!Kode\b)([A-Za-z0-9\.\-]+)", card_text)
        kel_praktek = m_kel.group(1).strip() if m_kel else None

        m_gabung = re.search(r"Kode Gabung\s*:\s*([A-Za-z0-9\.\-]+)", card_text)
        kode_gabung = m_gabung.group(1).strip() if m_gabung else None

        # Extract encrypted tokens
        def extract_token(pattern: str) -> Optional[str]:
            for a in pl.css("a"):
                href = a.attrib.get("href", "")
                if pattern in href:
                    return href.split(pattern)[-1]
            return None

        token_absen = extract_token("/absen-mhs/")
        token_diskusi = extract_token("/form-diskusimhs/")
        token_learning = extract_token("/learning/")
        token_assignment = extract_token("/assignment/")

        item_id = hashlib.sha256(f"{kode_mtk}:{hari}:{jam}:{ruang}".encode()).hexdigest()[:12]

        courses.append({
            "id": item_id,
            "kode": kode_mtk,
            "nama": nama,
            "sks": sks,
            "hari": hari,
            "jam": jam,
            "ruang": ruang,
            "kode_dosen": dosen_code,
            "kelompok_praktek": kel_praktek,
            "kode_gabung": kode_gabung,
            "jadwal": {
                "hari": hari,
                "jam": jam,
                "ruang": ruang,
            },
            "tokens": {
                "absen": token_absen,
                "diskusi": token_diskusi,
                "learning": token_learning,
                "assignment": token_assignment,
            },
            "token_absen": token_absen,
            "token_diskusi": token_diskusi,
            "token_learning": token_learning,
            "token_assignment": token_assignment,
        })

    return courses

_LINKSCAN_DAYS = r"(Senin|Selasa|Rabu|Kamis|Jumat|Sabtu|Minggu)"

_DAY_NAME_RE = re.compile(r"\b(Senin|Selasa|Rabu|Kamis|Jum'?at|Sabtu|Minggu)\b", re.IGNORECASE)
_TIME_RANGE_RE = re.compile(r"(\d{1,2})[:.](\d{2})\s*[-–]\s*(\d{1,2})[:.](\d{2})")


def _split_schedule(text: str) -> tuple[str, str]:
    """Ambil (hari, jam) dari teks jadwal bebas format: "Selasa, 09:10-10:50", "Selasa 09.10 - 10.50",
    "Kelas Teori Selasa". Hari dibakukan ("jum'at" -> "Jumat"), jam jadi "HH:MM-HH:MM"; kosong bila tidak ada."""
    day = _DAY_NAME_RE.search(text or "")
    hari = day.group(1).replace("'", "").capitalize() if day else ""
    t = _TIME_RANGE_RE.search(text or "")
    jam = f"{int(t.group(1)):02d}:{t.group(2)}-{int(t.group(3)):02d}:{t.group(4)}" if t else ""
    return hari, jam


def _parse_courses_linkscan(page: "Adaptor") -> list[dict[str, Any]]:
    """Strategi terakhir tahan-redesign: buru link absen langsung, lalu naik ke ancestor
    yang memuat konteks kartu (Kode MTK dkk). Konteks diambil dari pola KONTEN
    (label teks), bukan class markup - jadi tetap jalan walau HTML dirombak total."""
    courses: list[dict[str, Any]] = []
    seen: set[str] = set()
    for a in page.css('a[href*="/absen-mhs/"]'):
        href = a.attrib.get("href", "")
        token = href.split("/absen-mhs/")[-1]
        if not token or token in seen:
            continue
        seen.add(token)

        node, card_text, scope = a, "", a
        for _ in range(8):
            node = getattr(node, "parent", None)
            if node is None:
                break
            text = node.get_all_text()
            if "Kode MTK" in text or len(text) > 2500:
                card_text, scope = text, node
                break
        if not card_text:
            continue
        card_text = " ".join(card_text.split())

        hari, jam = "", ""
        m_sched = re.search(_LINKSCAN_DAYS + r"[,.]?\s*(\d{1,2}[:.]\d{2}\s*[-–]\s*\d{1,2}[:.]\d{2})", card_text)
        if m_sched:
            hari, jam = m_sched.group(1), m_sched.group(2).replace(".", ":")
        m_kode = re.search(r"Kode MTK\s*:?\s*(\d+)", card_text)
        kode_mtk = m_kode.group(1) if m_kode else ""
        m_sks = re.search(r"SKS\s*:?\s*(\d+)", card_text)
        sks = int(m_sks.group(1)) if m_sks else 0
        m_ruang = re.search(r"Ruang\s*:?\s*([A-Z0-9][A-Z0-9\-]*)", card_text)
        ruang = m_ruang.group(1) if m_ruang else ""
        m_dosen = re.search(r"Dosen\s*:?\s*([A-Z]{2,6})\b", card_text)
        dosen = m_dosen.group(1) if m_dosen else "-"
        m_kp = re.search(r"Kel\s*Praktek\s*:?\s*([A-Z0-9.\-]{4,})\b", card_text)
        kel_praktek = m_kp.group(1) if m_kp else None
        m_kg = re.search(r"(?:Kode\s*Gabung|Kelas)\s*:?\s*(KG\.[A-Z0-9.\-]{4,})\b", card_text)
        kode_gabung = m_kg.group(1) if m_kg else None
        m_nama = re.search(r"([A-Z][A-Z &'`\-]{4,}(?:\s+[IVX]+|\s+\d{1,2})?)\s+Kelas\s*:", card_text)
        nama = m_nama.group(1).strip() if m_nama else ""

        item_id = hashlib.sha256(f"{kode_mtk}:{hari}:{jam}:{ruang}".encode()).hexdigest()[:12]

        def _sib_token(pattern: str) -> Optional[str]:
            """Link saudara dalam lingkup kartu yang sama ( climb ancestor )."""
            try:
                for sibling in scope.css(f'a[href*="{pattern}"]'):
                    h = sibling.attrib.get("href", "")
                    if pattern in h:
                        return h.split(pattern)[-1]
            except Exception:
                pass
            return None

        courses.append({
            "id": item_id,
            "kode": kode_mtk,
            "nama": nama,
            "sks": sks,
            "hari": hari,
            "jam": jam,
            "ruang": ruang,
            "kode_dosen": dosen,
            "kelompok_praktek": kel_praktek,
            "kode_gabung": kode_gabung,
            "jadwal": {"hari": hari, "jam": jam, "ruang": ruang},
            "tokens": {
                "absen": token,
                "diskusi": _sib_token("/form-diskusimhs/"),
                "learning": _sib_token("/learning/"),
                "assignment": _sib_token("/assignment/"),
            },
            "token_absen": token,
            "token_diskusi": _sib_token("/form-diskusimhs/"),
            "token_learning": _sib_token("/learning/"),
            "token_assignment": _sib_token("/assignment/"),
        })
    return courses

def parse_assignments(html: str) -> dict[str, list[dict[str, Any]]]:
    page = Adaptor(html)
    tables = page.css("table")
    tasks = []
    submissions = []

    # Table 0: Tasks
    if len(tables) >= 1:
        for r in tables[0].css("tr")[1:]:
            cols = [c.get_all_text().strip() for c in r.css("td")]
            if len(cols) >= 8:
                item_id = hashlib.sha256(f"{cols[1]}:{cols[3]}:{cols[5]}".encode()).hexdigest()[:12]

                # 1. Direct download links
                soal_links = [
                    a.attrib.get("href")
                    for a in r.css("a")
                    if any(x in a.attrib.get("href", "").lower() for x in ("/storage/soal", "/soal", ".pdf", ".zip", ".docx", ".rar"))
                ]
                file_soal_url = soal_links[0] if soal_links else None

                # 2. Form download (POST /download-file-tugas with id & file)
                file_soal_id = None
                file_soal_name = None
                dl_forms = r.css("form[action*='download-file-tugas']")
                if dl_forms:
                    inp_id = dl_forms[0].css("input[name='id']")
                    inp_file = dl_forms[0].css("input[name='file']")
                    if inp_id and inp_id[0].attrib.get("value"):
                        file_soal_id = inp_id[0].attrib["value"]
                    if inp_file and inp_file[0].attrib.get("value"):
                        file_soal_name = inp_file[0].attrib["value"]
                    if not file_soal_url and file_soal_id and file_soal_name:
                        file_soal_url = f"/v1/elearning/assignments/download?id={file_soal_id}&file={file_soal_name}"

                # 3. Upload & send links (/assignment/send/ or /upload-tugas/)
                action_links = [
                    a.attrib.get("href")
                    for a in r.css("a")
                    if any(k in a.attrib.get("href", "") for k in ("upload-tugas", "form-tugas", "/assignment/send/"))
                ]
                upload_url = action_links[0] if action_links else None
                token_tugas = None
                token_send = None
                if upload_url:
                    m = re.search(r"/(?:upload-tugas|form-tugas|assignment/send)/([^/?#]+)", upload_url)
                    extracted = m.group(1) if m else upload_url.rstrip("/").split("/")[-1]
                    token_tugas = extracted
                    token_send = extracted

                tasks.append({
                    "id": item_id,
                    "kode": cols[1],
                    "kelas": cols[2],
                    "judul": cols[3],
                    "deskripsi": cols[4],
                    "pertemuan": cols[5],
                    "mulai": cols[6],
                    "selesai": cols[7],
                    "file_soal_url": file_soal_url,
                    "file_soal_id": file_soal_id,
                    "file_soal_name": file_soal_name,
                    "upload_url": upload_url,
                    "send_url": upload_url,
                    "token_tugas": token_tugas,
                    "token_send": token_send,
                })

    # Table 1: Submissions
    if len(tables) >= 2:
        for r in tables[1].css("tr")[1:]:
            cols = [c.get_all_text().strip() for c in r.css("td")]
            links = [a.attrib.get("href") for a in r.css("a") if a.attrib.get("href")]
            if len(cols) >= 7:
                item_id = hashlib.sha256(f"{cols[1]}:{cols[2]}:{cols[3]}".encode()).hexdigest()[:12]
                val_nilai = float(cols[6]) if cols[6] and cols[6].replace(".", "").isdigit() else None
                # MyBest menampilkan 0 untuk tugas yang belum diperiksa dosen: bukan nilai sungguhan,
                # jangan dihitung sebagai "sudah dinilai" maupun menurunkan rata-rata.
                if val_nilai is not None and val_nilai <= 0:
                    val_nilai = None
                submissions.append({
                    "id": item_id,
                    "kode": cols[1],
                    "judul": cols[2],
                    "pertemuan": cols[3],
                    "link_tugas": links[0] if links else cols[4],
                    "komentar_dosen": cols[5] if cols[5] else None,
                    "nilai": val_nilai,
                    "status_penilaian": "Sudah Dinilai" if val_nilai is not None else "Menunggu Penilaian",
                    "created": cols[7] if len(cols) > 7 else None,
                    "updated": cols[8] if len(cols) > 8 else None,
                })

    return {"tasks": tasks, "submissions": submissions}

_STATUS_BUTTON_SELECTOR = "div.col-xl-3 button, button.btn-warning, button.btn-success, button.btn-info, button.btn-danger, center button"
_NON_STATUS_BUTTONS = {"", "kirim", "×", "close", "tutup"}
_ABSEN_FORM_SELECTOR = "form[action*='simpan-absen'], form[action*='mhs-absen'], form[action*='absen']"
_KOMENTAR_FORM_SELECTOR = "form[action*='komentar-mhs']"
_KUESIONER_FORM_SELECTOR = "form[action*='kuisoner-mpd'], form[action*='kuesioner-mpd']"
_KUESIONER_GATE_MARKER = "harus mengisi kuesioner"
_KUESIONER_FALLBACK_LABELS = {
    5: "Sangat Setuju",
    4: "Setuju",
    3: "Cukup Setuju",
    2: "Tidak Setuju",
    1: "Sangat Tidak Setuju",
}


def _has_questionnaire_gate(page: Any) -> bool:
    """Banner gate MyBest: kuesioner wajib diisi sebelum presensi dibuka."""
    text = " ".join((page.get_all_text() or "").split()).lower()
    return _KUESIONER_GATE_MARKER in text


def _kuesioner_code(field_name: str) -> Optional[str]:
    """Normalisasi nama field kuesioner ke kode kanonis: answers[f31]/cf31 -> f31."""
    name = (field_name or "").strip()
    m = re.search(r"\[([^\]]+)\]", name)
    core = (m.group(1) if m else name).strip()
    m2 = re.fullmatch(r"(?:c)?f(\d{1,2})", core)
    return f"f{m2.group(1)}" if m2 else None


def _clean_section_title(text: str) -> str:
    cleaned = " ".join((text or "").split()).replace(" — ", ": ").replace("—", ":")
    m = re.match(r"\(?\s*(F\d)\s*\)?\s*[:.\-]?\s*(.*)", cleaned)
    if m:
        rest = m.group(2).strip(" :")
        return f"{m.group(1)}: {rest}" if rest else m.group(1)
    return cleaned


def _clean_statement(text: str) -> str:
    cleaned = " ".join((text or "").split())
    return re.sub(r"\s*\(\s*F\d+(?:-\d+)?\s*\)\s*$", "", cleaned).strip()

def _session_status_button(page: Any) -> Optional[str]:
    """Teks tombol status sesi absen; abaikan tombol form/modal seperti "Kirim"."""
    for b in page.css(_STATUS_BUTTON_SELECTOR):
        text = " ".join(b.get_all_text().split())
        if text.lower() not in _NON_STATUS_BUTTONS:
            return text
    return None


def _extract_absen_profile_fields(page: Adaptor) -> tuple[Optional[str], Optional[str]]:
    """Ambil (kelas, prodi) dari form tersembunyi/modal halaman /absen-mhs/{token}."""
    kelas_inp = page.css("input[name='kelas']")
    prodi_inp = page.css("input[name='prodi']")
    kelas = " ".join((kelas_inp[0].attrib.get("value") or "").split()) if kelas_inp else ""
    prodi = " ".join((prodi_inp[0].attrib.get("value") or "").split()) if prodi_inp else ""
    return (kelas or None), (prodi or None)


_REGULAR_CLASS_BRANCH_RE = re.compile(r"^(?:DPG\.)?\d{2}\.\d[A-Z]\.(\d{2})(?:\.[A-Z0-9]+)?$", re.IGNORECASE)
_MERGED_CLASS_BRANCH_RE = re.compile(r"^(?:KG|DG)\.\d+\.(\d{2})\.[A-Z0-9]+$", re.IGNORECASE)


def extract_branch_from_kelas(kelas: Optional[str]) -> Optional[str]:
    """Turunkan nama cabang UBSI dari kode kelas MyBest (mis. 19.1C.05, DPG.15.1C.30.A, KG.101.03.C)."""
    from app.modules.studentv2 import branch_display

    raw = " ".join((kelas or "").split())
    if not raw:
        return None
    for pattern in (_REGULAR_CLASS_BRANCH_RE, _MERGED_CLASS_BRANCH_RE):
        m = pattern.match(raw)
        if m:
            return branch_display(m.group(1))
    return None


def extract_branch_from_courses(courses: list[dict[str, Any]]) -> Optional[str]:
    """Ambil cabang kampus mahasiswa dari daftar mata kuliah MyBest (/sch).

    Memprioritaskan field `kampus` langsung (menghindari anomali kode kelas), lalu fallback
    ke kode cabang pada `kelas` / `kelompok_praktek` / `kode_gabung`.
    """
    from app.modules.studentv2 import branch_display

    if not courses:
        return None
    ordered = sorted(courses, key=lambda c: bool(c.get("kode_gabung")))
    for c in ordered:
        kampus = (c.get("kampus") or "").strip()
        if kampus:
            resolved = branch_display(kampus)
            if resolved:
                return resolved
    for c in ordered:
        for field in ("kelas", "kelompok_praktek", "kode_gabung"):
            resolved = extract_branch_from_kelas(c.get(field))
            if resolved:
                return resolved
    return None


def parse_presence(html: str) -> dict[str, Any]:
    page = Adaptor(html)
    tiles = page.css("div.info-tiles")
    info: dict[str, str] = {}
    for t in tiles:
        detail = t.css(".stats-detail")
        if detail:
            val = detail[0].css("h5")
            label = detail[0].css("p")
            if val and label:
                info[label[0].text.strip().lower()] = val[0].text.strip()

    status_sesi = _session_status_button(page)
    # MyBest 2026: saat dosen membuka absen, tombol status ("Belum Mulai"/"Sudah Selesai") hilang dan
    # diganti form absen (/mhs-absen, /simpan-absen) atau /komentar-mhs (tombolnya bisa cuma "Kirim").
    if (page.css(_ABSEN_FORM_SELECTOR) or page.css(_KOMENTAR_FORM_SELECTOR)) and not (
        status_sesi and any(m in status_sesi.lower() for m in ("selesai", "sudah", "telah", "hadir"))
    ):
        status_sesi = "Absen Masuk"

    tables = page.css("table")
    records = []

    target_table = None
    for t in tables:
        h_text = " ".join([c.get_all_text().strip() for c in t.css("th")])
        rows_text = " ".join(r.get_all_text().lower() for r in t.css("tr")[1:])
        if (
            "status absen" in h_text.lower()
            or "pertemuan" in h_text.lower()
            or any(marker in rows_text for marker in ("hadir", "tidak hadir", "alpa", "izin", "sakit"))
        ):
            target_table = t
            break
    if target_table is None and tables:
        candidates = [t for t in tables if len(t.css("tr")) > 1]
        target_table = candidates[-1] if candidates else None

    if target_table:
        h_text = " ".join([c.get_all_text().strip() for c in target_table.css("th")])
        if not h_text and len(target_table.css("tr")) <= 1:
            target_table = None

    if target_table:
        headers = [" ".join(th.get_all_text().split()).lower() for th in target_table.css("th")]
        def value(cols: list[str], *names: str, fallback: int = 0) -> str:
            for name in names:
                if name in headers:
                    idx = headers.index(name)
                    if idx < len(cols):
                        return cols[idx]
            return cols[fallback] if fallback < len(cols) else ""

        for r in target_table.css("tr"):
            cells = r.css("td, th")
            cols = [" ".join(c.get_all_text().split()) for c in cells]
            row_text = " ".join(cols).lower()
            if not cols or "status absen" in row_text or len(cols) < 5:
                continue
            header_offset = 1 if len(headers) == len(cols) + 1 else 0
            row_headers = headers[header_offset:]
            def row_value(*names: str, fallback: int = 0) -> str:
                for name in names:
                    if name in row_headers:
                        idx = row_headers.index(name)
                        return cols[idx] if idx < len(cols) else ""
                return cols[fallback] if fallback < len(cols) else ""

            status = row_value("status absen", "status", fallback=0)
            tanggal = row_value("tanggal", "date", fallback=1)
            matakuliah = row_value("matakuliah", "mata kuliah", fallback=2)
            pertemuan = row_value("pertemuan", fallback=3)
            rangkuman = row_value("rangkuman", "materi", fallback=4)
            berita_acara = row_value("berita acara", "bap", fallback=5)
            item_id = hashlib.sha256(f"{tanggal}:{pertemuan}".encode()).hexdigest()[:12]
            records.append({
                "id": item_id,
                "status_absen": status,
                "tanggal": tanggal,
                "matakuliah": matakuliah,
                "pertemuan": pertemuan,
                "rangkuman": rangkuman or None,
                "berita_acara": berita_acara or None,
            })

    can_submit = bool(status_sesi) and (
        "absen" in status_sesi.lower() or "masuk" in status_sesi.lower()
    ) and not any(
        marker in status_sesi.lower() for marker in ("selesai", "belum", "tutup", "sudah", "telah", "hadir")
    )

    modal_kelas, modal_prodi = _extract_absen_profile_fields(page)
    return {
        "kode_mtk": info.get("kode mtk"),
        "matakuliah": info.get("matakuliah") or info.get("mata kuliah"),
        "kelas": info.get("kelas") or modal_kelas,
        "prodi": modal_prodi,
        "dosen": info.get("dosen"),
        "ruang": info.get("ruang"),
        "hari": info.get("hari"),
        "jam_masuk": info.get("jam masuk"),
        "jam_keluar": info.get("jam keluar"),
        "status_sesi": status_sesi,
        "can_submit": can_submit,
        "questionnaire_required": _has_questionnaire_gate(page),
        "questionnaire_available": bool(page.css(_KUESIONER_FORM_SELECTOR)),
        "total_kehadiran": len(records),
        "riwayat": records,
    }


_PRESENCE_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})|(\d{1,2})[-/](\d{1,2})[-/](\d{4})")


def _record_date(value: str) -> Optional[tuple[int, int, int]]:
    m = _PRESENCE_DATE.search(value or "")
    if not m:
        return None
    if m.group(1):
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return int(m.group(6)), int(m.group(5)), int(m.group(4))


def annotate_presence(presence: dict[str, Any], now: Optional[datetime] = None) -> dict[str, Any]:
    """Tandai apakah mahasiswa sudah absen hari ini (dari rekap) supaya UI tidak menyebutnya "belum dibuka"."""

    now = now or datetime.now(WIB)
    today = (now.year, now.month, now.day)
    present_today = any(
        _record_date(r.get("tanggal", "")) == today and "hadir" in (r.get("status_absen") or "").lower()
        and "tidak" not in (r.get("status_absen") or "").lower()
        for r in presence.get("riwayat") or []
    )
    status = (presence.get("status_sesi") or "").lower()
    if not present_today and any(k in status for k in ("sudah absen", "sudah hadir", "telah absen", "telah hadir")):
        present_today = True
    presence["present_today"] = present_today
    if present_today:
        presence["can_submit"] = False
        presence["status_sesi"] = "Sudah Absen"
    return presence


def parse_presence_rekap(raw_json: str | bytes) -> list[dict[str, Any]]:
    """Parse DataTables server-side JSON dari /rekap-side/{token}."""
    text = raw_json.decode("utf-8", "ignore") if isinstance(raw_json, bytes) else str(raw_json)
    try:
        obj = json.loads(text)
    except Exception:
        return []

    items = obj.get("data") or []
    records = []
    for it in items:
        raw_sts = it.get("status_hadir") or ""
        clean_sts = re.sub(r"<[^>]+>", "", str(raw_sts)).strip() or "Hadir"
        tgl = str(it.get("tgl_ajar_masuk") or "")
        pertemuan = str(it.get("pertemuan") or "")
        item_id = str(it.get("id") or hashlib.sha256(f"{tgl}:{pertemuan}".encode()).hexdigest()[:12])
        records.append({
            "id": item_id,
            "status_absen": clean_sts,
            "tanggal": tgl,
            "matakuliah": str(it.get("nm_mtk") or ""),
            "pertemuan": pertemuan,
            "rangkuman": it.get("rangkuman"),
            "berita_acara": it.get("berita_acara"),
            "dosen": it.get("kd_dosen"),
            "ruang": it.get("no_ruang"),
        })
    return records

def parse_materials(html: str) -> list[dict[str, Any]]:
    page = Adaptor(html)
    materials = []

    # 1. Materi Tambahan / Tatap Muka Dosen dari Tabel
    tables = page.css("table")
    if tables:
        for r in tables[0].css("tr")[1:]:
            cols = [c.get_all_text().strip() for c in r.css("td")]
            if len(cols) >= 5:
                item_id = hashlib.sha256(f"{cols[1]}:{cols[3]}".encode()).hexdigest()[:12]

                # Cek form POST download-file-materi
                file_id = None
                file_name = None
                forms = r.css("form[action*='download-file-materi']")
                if forms:
                    inp_id = forms[0].css("input[name='id']")
                    inp_file = forms[0].css("input[name='file']")
                    if inp_id and inp_id[0].attrib.get("value"):
                        file_id = inp_id[0].attrib["value"]
                    if inp_file and inp_file[0].attrib.get("value"):
                        file_name = inp_file[0].attrib["value"]

                # Cek anchor tag
                links = [a.attrib.get("href") for a in r.css("a") if a.attrib.get("href")]
                file_url = links[0] if links else None
                if not file_url and file_id and file_name:
                    file_url = f"/v1/elearning/materials/download?id={file_id}&file={file_name}"

                materials.append({
                    "id": item_id,
                    "kode": cols[1],
                    "kelas": cols[2],
                    "judul": cols[3],
                    "deskripsi": cols[4],
                    "file_url": file_url,
                    "file_id": file_id,
                    "file_name": file_name,
                    "kategori": "materi_dosen",
                    "update": cols[6] if len(cols) > 6 else None,
                })

    # 2. Paket Berkas Standar Resmi Kampus (Silabus, RPS, Slide, Modul, RTM)
    seen_urls = {m["file_url"] for m in materials if m.get("file_url")}
    for a in page.css("a"):
        h = a.attrib.get("href", "").strip()
        if h and any(ext in h.lower() for ext in [".zip", ".pdf", ".rar", "silabus", "bahan_ajar"]):
            if h not in seen_urls:
                seen_urls.add(h)
                cat = "bahan_ajar"
                title = "Bahan Ajar"
                desc = "Berkas resmi perkuliahan"
                if "/silabus/" in h.lower():
                    cat = "silabus"
                    title = "Silabus Mata Kuliah (ZIP)"
                    desc = "Garis besar pokok bahasan mata kuliah satu semester"
                elif "/rps/" in h.lower():
                    cat = "rps"
                    title = "Rencana Pembelajaran Semester / RPS (ZIP)"
                    desc = "Capaian pembelajaran lulusan (CPL) dan referensi dosen"
                elif "/slide/" in h.lower():
                    cat = "slide"
                    title = "Slide Presentasi Dosen P1-P14 (ZIP)"
                    desc = "Kumpulan slide materi tatap muka mingguan dosen"
                elif "/modul/" in h.lower():
                    cat = "modul"
                    title = "Modul Praktikum & Teori (ZIP)"
                    desc = "Panduan praktikum laboratorium dan studi kasus"
                elif "/rtm/" in h.lower():
                    cat = "rtm"
                    title = "Rencana Tugas Mahasiswa / RTM (ZIP)"
                    desc = "Pedoman tugas dan rubrik penilaian resmi"

                item_id = hashlib.sha256(h.encode()).hexdigest()[:12]
                materials.append({
                    "id": item_id,
                    "kode": None,
                    "kelas": None,
                    "judul": title,
                    "deskripsi": desc,
                    "file_url": h,
                    "file_id": None,
                    "file_name": None,
                    "kategori": cat,
                    "update": None,
                })

    return materials

_VIDEO_URL_RE = re.compile(
    r"youtube|youtu\.be|vimeo|dailymotion|facebook\.com/.+/videos|\.mp4|\.m3u8",
    re.IGNORECASE,
)


def parse_feedback_form(html: str) -> dict[str, Any]:
    """Ambil field form `/komentar-mhs` (komentar pengajaran dosen).

    Form ini muncul di halaman /absen-mhs saat dosen membuka sesi. Field hidden
    `_token`, `pertemuan`, dan `id` wajib diikutsertakan supaya pengiriman
    komentar sekaligus mencatat kehadiran, seperti tombol "Kirim" di kampus.
    """
    page = Adaptor(html)
    forms = page.css("form[action*='komentar-mhs']")
    if not forms:
        return {"available": False, "action": "/komentar-mhs", "inputs": {}}
    form = forms[0]
    action = form.attrib.get("action", "/komentar-mhs")
    if action.startswith("https://"):
        from urllib.parse import urlparse

        action = urlparse(action).path or "/komentar-mhs"
    elif not action.startswith("/"):
        action = f"/{action}"
    inputs: dict[str, str] = {}
    for inp in form.css("input"):
        name = inp.attrib.get("name")
        kind = (inp.attrib.get("type") or "text").lower()
        if not name or kind in {"radio", "checkbox", "submit", "button"}:
            continue
        inputs[name] = inp.attrib.get("value", "")
    return {"available": True, "action": action, "inputs": inputs}


def parse_questionnaire_form(html: str) -> dict[str, Any]:
    """Ambil struktur lengkap form `/store/kuisoner-mpd` (internal, termasuk input profil).

    Dipakai submit_questionnaire; nilai _token/profil tidak boleh diteruskan
    ke klien. Nama field live `answers[f31]`, snapshot lama `cf31`; keduanya
    dinormalisasi ke kode kanonis f31..f54 (+ f6 untuk textarea masukan).
    """
    page = Adaptor(html)
    forms = page.css(_KUESIONER_FORM_SELECTOR)
    if not forms:
        return {
            "available": False,
            "action": "/store/kuisoner-mpd",
            "inputs": {},
            "groups": [],
            "comment_field": None,
            "comment_label": None,
            "likert_labels": [],
        }
    form = forms[0]
    action = form.attrib.get("action", "/store/kuisoner-mpd")
    if action.startswith("https://"):
        from urllib.parse import urlparse

        action = urlparse(action).path or "/store/kuisoner-mpd"
    elif not action.startswith("/"):
        action = f"/{action}"

    headers = [" ".join(th.get_all_text().split()) for th in form.css("th")]
    likert_labels = headers[1:] if len(headers) > 1 else []

    inputs: dict[str, str] = {}
    for inp in form.css("input"):
        name = inp.attrib.get("name")
        kind = (inp.attrib.get("type") or "text").lower()
        if name and kind != "radio":
            inputs[name] = inp.attrib.get("value", "")

    groups: list[dict[str, Any]] = []
    current_section = ""
    for tr in form.css("tr"):
        row_text = " ".join(tr.get_all_text().split())
        radios = tr.css("input[type='radio']")
        if not radios:
            if re.match(r"\(?\s*F\d\b", row_text) or "Kemampuan" in row_text or "Perilaku" in row_text:
                current_section = _clean_section_title(row_text)
            continue
        by_name: dict[str, list] = {}
        for inp in radios:
            by_name.setdefault(inp.attrib.get("name", ""), []).append(inp)
        for field_name, inps in by_name.items():
            code = _kuesioner_code(field_name)
            if not code:
                continue
            options = []
            for idx, inp in enumerate(inps):
                value = inp.attrib.get("value", "")
                label = likert_labels[idx] if idx < len(likert_labels) else ""
                if not label and value.isdigit():
                    label = _KUESIONER_FALLBACK_LABELS.get(int(value), "")
                options.append({"value": value, "label": label})
            groups.append(
                {
                    "code": code,
                    "field_name": field_name,
                    "section": current_section,
                    "statement": _clean_statement(row_text),
                    "required": any("required" in inp.attrib for inp in inps),
                    "options": options,
                }
            )

    comment_field: Optional[str] = None
    comment_label: Optional[str] = None
    for ta in form.css("textarea"):
        name = ta.attrib.get("name", "")
        code = _kuesioner_code(name)
        if comment_field is not None and code != "f6":
            continue
        label = ""
        for tr in form.css("tr"):
            if any(t.attrib.get("name") == name for t in tr.css("textarea")):
                label = " ".join(tr.get_all_text().split())
                break
        cleaned = label.replace(" — ", ": ").replace("—", ":")
        cleaned = re.sub(r"^\(?\s*F6\s*\)?\s*[:.\-]?\s*", "", cleaned).strip()
        comment_field = name
        comment_label = cleaned or "Berikan masukan untuk program studi mengenai mata kuliah dan dosen"
        if code == "f6":
            break

    return {
        "available": True,
        "action": action,
        "inputs": inputs,
        "groups": groups,
        "comment_field": comment_field,
        "comment_label": comment_label,
        "likert_labels": likert_labels,
    }


def parse_questionnaire(html: str) -> dict[str, Any]:
    """Versi publik form kuesioner untuk UI: hanya pertanyaan, tanpa _token/profil."""
    page = Adaptor(html)
    form = parse_questionnaire_form(html)
    if not form["available"]:
        return {"available": False, "required": False, "sections": [], "comment": None}
    sections: list[dict[str, Any]] = []
    by_section: dict[str, dict[str, Any]] = {}
    for g in form["groups"]:
        title = g["section"] or "Pernyataan Mengenai Dosen"
        bucket = by_section.get(title)
        if bucket is None:
            bucket = {"title": title, "questions": []}
            by_section[title] = bucket
            sections.append(bucket)
        bucket["questions"].append(
            {
                "code": g["code"],
                "statement": g["statement"],
                "required": g["required"],
                "options": g["options"],
            }
        )
    comment = None
    if form["comment_field"]:
        comment = {
            "code": "f6",
            "label": form["comment_label"]
            or "Berikan masukan untuk program studi mengenai mata kuliah dan dosen",
        }
    return {
        "available": True,
        "required": _has_questionnaire_gate(page),
        "sections": sections,
        "comment": comment,
    }


def parse_learning_media(html: str) -> dict[str, list[dict[str, Any]]]:
    """Ambil video (#profile) dan dokumen slide (#contact) dari halaman /learning."""
    page = Adaptor(html)
    videos: list[dict[str, Any]] = []
    slides: list[dict[str, Any]] = []

    profile = page.css("#profile")
    seen: set[str] = set()
    if profile:
        for node in profile[0].css("iframe[src], video[src], source[src], a[href]"):
            url = (node.attrib.get("src") or node.attrib.get("href") or "").strip()
            if not url or url in seen or not _VIDEO_URL_RE.search(url):
                continue
            seen.add(url)
            label = " ".join(node.get_all_text().split())
            title = label or node.attrib.get("title") or node.attrib.get("aria-label") or "Video Pembelajaran"
            thumb = None
            match = re.search(r"(?:v=|youtu\.be/|embed/)([A-Za-z0-9_-]{11})", url)
            if match and "youtu" in url.lower():
                thumb = f"https://img.youtube.com/vi/{match.group(1)}/hqdefault.jpg"
            videos.append(
                {
                    "id": hashlib.sha256(url.encode()).hexdigest()[:12],
                    "judul": title,
                    "url": url,
                    "thumb": thumb,
                    "kategori": "video_pembelajaran",
                }
            )

    contact = page.css("#contact")
    if contact:
        for card in contact[0].css(".doc-block"):
            titles = card.css(".doc-title")
            descs = card.css(".doc-desc")
            icons = card.css(".doc-icon img")
            links = card.css("a[href]")
            title = " ".join(titles[0].get_all_text().split()) if titles else "Dokumen"
            desc = " ".join(descs[0].get_all_text().split()) if descs else ""
            href = links[0].attrib.get("href", "") if links else ""
            icon = icons[0].attrib.get("src", "") if icons else None
            key = title.lower()
            category = "slide"
            if "silabus" in key:
                category = "silabus"
            elif "rps" in key:
                category = "rps"
            elif "modul" in key:
                category = "modul"
            elif "rtm" in key:
                category = "rtm"
            slides.append(
                {
                    "id": hashlib.sha256(f"{title}:{href}".encode()).hexdigest()[:12],
                    "judul": title,
                    "deskripsi": desc,
                    "url": href,
                    "icon": icon,
                    "kategori": category,
                }
            )

    return {"video": videos, "slide": slides}


def parse_discussions(html: str) -> dict[str, Any]:
    """Ekstraksi daftar topik forum diskusi perkuliahan MyBest."""
    page = Adaptor(html)
    threads = []

    # Meta form create new task
    form_create = page.css("form[action*='tambah-diskusimhs']")
    meta = {}
    if form_create:
        for inp in form_create[0].css("input"):
            name = inp.attrib.get("name")
            val = inp.attrib.get("value", "")
            if name in ("kd_lokal", "kd_mtk"):
                meta[name] = val

    for block in page.css("div.task-block"):
        name_el = block.css("div.task-name")
        judul = name_el[0].get_all_text().strip() if name_el else ""

        desc_el = block.css("div.task-desc")
        isi = desc_el[0].get_all_text().strip() if desc_el else ""

        author_badge = block.css("span.badge-info")
        penulis = author_badge[0].get_all_text().strip() if author_badge else ""

        date_badge = block.css("span.badge-primary")
        tanggal = date_badge[0].get_all_text().strip() if date_badge else ""

        del_inp = block.css("input[name='id_chat']")
        id_chat = del_inp[0].attrib.get("value") if del_inp else None
        delete_token = None
        delete_form = block.css("form[action*='/hapus-diskusimhs/']")
        if delete_form:
            token_inp = delete_form[0].css("input[name='id']")
            if token_inp:
                delete_token = token_inp[0].attrib.get("value")

        attachments = []
        for attachment_form in block.css("form[action*='download-file-diskusimhs']"):
            fields = {}
            for inp in attachment_form.css("input[name]"):
                name = inp.attrib.get("name")
                if name:
                    fields[name] = inp.attrib.get("value", "")
            if fields:
                attachments.append(fields)

        kom_link_el = block.css("a[href*='/form-komentarmhs/']")
        kom_href = kom_link_el[0].attrib.get("href") if kom_link_el else None
        token_komentar = None
        if kom_href:
            m_kom = re.search(r"/form-komentarmhs/([^/?#]+)", kom_href)
            token_komentar = m_kom.group(1) if m_kom else kom_href.rstrip("/").split("/")[-1]

        count_badge = block.css("a[href*='/form-komentarmhs/'] span.badge")
        count_raw = count_badge[0].get_all_text().strip() if count_badge else "0"
        total_komentar = int(count_raw) if count_raw.isdigit() else 0

        threads.append({
            "id_chat": id_chat,
            "judul": judul,
            "isi": isi,
            "penulis": penulis,
            "tanggal": tanggal,
            "token_komentar": token_komentar,
            "total_komentar": total_komentar,
            "delete_token": delete_token,
            "attachments": attachments,
        })

    return {
        "meta": meta,
        "threads": threads,
    }

def parse_discussion_comments(html: str) -> list[dict[str, Any]]:
    """Ekstraksi thread komentar pada topik forum diskusi perkuliahan MyBest."""
    page = Adaptor(html)
    comments = []

    for li in page.css("li.chat-left, li.chat-right"):
        is_me = "chat-right" in li.attrib.get("class", "")

        avatar_name = li.css(".chat-avatar .chat-name")
        nim_user = avatar_name[0].get_all_text().strip() if avatar_name else None

        text_name = li.css(".chat-text .chat-name")
        nama = text_name[0].get_all_text().strip() if text_name else None

        p_el = li.css(".chat-text p")
        komentar = p_el[0].get_all_text().strip() if p_el else ""

        time_el = li.css(".chat-hour")
        tanggal = time_el[0].get_all_text().strip() if time_el else ""

        comments.append({
            "nim": nim_user,
            "nama": nama,
            "komentar": komentar,
            "tanggal": tanggal,
            "is_self": is_me,
        })

    return comments

def parse_elearning_profile(html: str) -> dict[str, Any]:
    """Ekstraksi informasi profil dan kontak akun MyBest."""
    page = Adaptor(html)
    name_inp = page.css("input[name='name']")
    name = name_inp[0].attrib.get("value", "").strip() if name_inp else ""
    email_inp = page.css("input[name='email']")
    email = email_inp[0].attrib.get("value", "").strip() if email_inp else ""

    nim = ""
    nim_matches = page.css(".user-identifier")
    if nim_matches:
        raw_nim = " ".join(nim_matches[0].get_all_text().split())
        match = re.search(r"\bNIM\s*[:.]?\s*(\d{5,})", raw_nim, re.IGNORECASE)
        if match:
            nim = match.group(1)
    if not nim:
        summary = page.css(".user-summary")
        if summary:
            match = re.search(r"\bNIM\s*[:.]?\s*(\d{5,})", " ".join(summary[0].get_all_text().split()), re.IGNORECASE)
            if match:
                nim = match.group(1)

    return {
        "nama": name,
        "email": email,
        "nim": nim or None,
        "profile_update_available": bool(page.css("form[action*='/foto-profil/update']")),
    }

_MONTHS_ID = {
    "jan": 1, "januari": 1, "january": 1,
    "feb": 2, "februari": 2, "february": 2, "pebruari": 2,
    "mar": 3, "maret": 3, "march": 3,
    "apr": 4, "april": 4,
    "mei": 5, "may": 5,
    "jun": 6, "juni": 6, "june": 6,
    "jul": 7, "juli": 7, "july": 7,
    "agu": 8, "agt": 8, "agus": 8, "agustus": 8, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "okt": 10, "oktober": 10, "oct": 10, "october": 10,
    "nov": 11, "nopember": 11, "november": 11,
    "des": 12, "desember": 12, "dec": 12, "december": 12,
}
_DATE_NUMERIC_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b|\b(\d{1,2})[-/](\d{1,2})[-/](\d{4})\b")
_DATE_WORDS_RE = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(\d{4})\b")
_ABSEN_HREF_RE = re.compile(r"^(?:https?://elearning\.bsi\.ac\.id)?/(absen[a-z0-9-]{0,40})/([^/?#\s]+)", re.IGNORECASE)
_DAY_BY_WEEKDAY = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]


def _parse_date_any(text: str) -> Optional[str]:
    """Tanggal pertama di teks bebas -> "YYYY-MM-DD" ("2026-11-05", "05-11-2026", "5 November 2026", "Kamis, 05 Nov 2026")."""
    raw = text or ""
    m = _DATE_NUMERIC_RE.search(raw)
    parts: Optional[tuple[int, int, int]] = None
    if m:
        parts = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m.group(1) else (int(m.group(6)), int(m.group(5)), int(m.group(4)))
    else:
        for w in _DATE_WORDS_RE.finditer(raw):
            month = _MONTHS_ID.get(w.group(2).lower())
            if month:
                parts = (int(w.group(3)), month, int(w.group(1)))
                break
    if not parts:
        return None
    try:
        return datetime(parts[0], parts[1], parts[2]).strftime("%Y-%m-%d")
    except ValueError:
        return None


def _absen_link(node: Any) -> tuple[Optional[str], Optional[str]]:
    """(path, token) dari link absen pertama di dalam node, mis. ("absen-mhs", "eyJ...")."""
    for a in node.css("a[href]"):
        m = _ABSEN_HREF_RE.match((a.attrib.get("href") or "").strip())
        if m:
            return m.group(1).lower(), m.group(2)
    return None, None


def _makeup_record(fields: dict[str, str], text: str, node: Any) -> Optional[dict[str, Any]]:
    """Satu kuliah pengganti dari label->nilai yang dikenali plus teks mentah kartu/baris."""

    def pick(*names: str) -> str:
        usable = {k: v.strip() for k, v in fields.items() if v and v.strip() and v.strip() != "-"}
        for name in names:
            if name in usable:
                return usable[name]
            for key, val in usable.items():
                if key.startswith(name + " ") or key.startswith(name + "_"):
                    return val
        return ""

    jadwal_text = pick("jadwal pengganti", "tanggal pengganti", "jadwal", "tanggal", "waktu", "hari") or text
    tanggal = _parse_date_any(pick("tanggal pengganti", "tgl pengganti", "jadwal pengganti", "tanggal", "tgl", "jadwal", "waktu")) or _parse_date_any(text)
    hari, jam = _split_schedule(jadwal_text)
    if not jam:
        jam_masuk = pick("jam masuk", "mulai")
        jam_keluar = pick("jam keluar", "selesai")
        if jam_masuk and jam_keluar:
            _, jam = _split_schedule(f"{jam_masuk}-{jam_keluar}")
        if not jam:
            _, jam = _split_schedule(pick("jam") or text)
    if tanggal:
        hari = _DAY_BY_WEEKDAY[datetime.strptime(tanggal, "%Y-%m-%d").weekday()]
    elif not hari:
        hari, _ = _split_schedule(text)

    nama = pick("mata kuliah", "matakuliah", "nama mtk", "nama matakuliah", "mtk")
    kode = pick("kode mtk", "kode matakuliah", "kode mk", "kode")
    if not nama and not kode:
        return None
    absen_path, absen_token = _absen_link(node)
    ruang = pick("ruang pengganti", "no ruang", "ruang", "ruangan")
    dosen = pick("kode dosen", "dosen")
    keterangan = pick("keterangan", "alasan", "status", "ket")
    item_id = hashlib.sha256(f"{kode}:{nama}:{tanggal or jadwal_text}:{jam}".encode()).hexdigest()[:12]
    return {
        "id": item_id,
        "kode": kode or "-",
        "mata_kuliah": nama or "-",
        "jadwal": " ".join(jadwal_text.split()) or "-",
        "tanggal": tanggal,
        "hari": hari or None,
        "jam": jam or None,
        "ruang": ruang or None,
        "dosen": dosen or None,
        "kelas": pick("kelas") or None,
        "keterangan": keterangan,
        "token_absen": absen_token,
        "absen_path": absen_path,
    }


def parse_makeup_classes(html: str) -> list[dict[str, Any]]:
    """Jadwal kuliah pengganti (make-up classes) dari MyBest `/kuliah-pengganti`.

    Tahan beberapa layout: kartu `jadwal-card` (label/nilai), `pricing-plan` lama, dan tabel
    dengan header. Tanggal dibakukan ke ISO supaya dashboard bisa memprioritaskan kuliah
    pengganti hari ini; link absen (`/absen-.../{token}`) ikut diambil untuk absen pengganti.
    """
    page = Adaptor(html)
    records: list[dict[str, Any]] = []

    # Layout MyBest 2026: div.kp-card > .kp-header (.kp-badge-type, .kp-title, .kp-kelas-pill)
    # + .kp-body (.kp-info-row: .kp-info-label / .kp-info-val) + .kp-footer (link /absen-mhs-pengganti/{token}).
    for card in page.css("div.kp-card, div.jadwal-card, div.pricing-plan"):
        fields: dict[str, str] = {}
        for row in card.css(".kp-info-row, .jadwal-info-row"):
            lab = row.css(".kp-info-label, .jadwal-info-label")
            val = row.css(".kp-info-val, .jadwal-info-val")
            if lab and val:
                key = " ".join(lab[0].get_all_text().split()).strip(":").strip().lower()
                fields[key] = " ".join(val[0].get_all_text().split())
        pill = card.css(".kp-kelas-pill strong, .jadwal-kelas-pill")
        if pill:
            fields.setdefault("kelas", pill[0].get_all_text().split(":")[-1].strip())
        text = " ".join(card.get_all_text().split())
        for m in re.finditer(r"(Kode MTK|Kode Dosen|No Ruang|Ruang|Tanggal|Jam|Kelas)\s*:\s*([^:]+?)(?=\s+[A-Z][A-Za-z ]{1,20}\s*:|$)", text):
            fields.setdefault(m.group(1).lower(), m.group(2).strip())
        title = card.css(".kp-title, .jadwal-title, .pricing-title")
        if title:
            fields.setdefault("mata kuliah", title[0].get_all_text().strip())
        rec = _makeup_record(fields, text, card)
        if rec:
            badge = card.css(".kp-badge-type")
            rec["jenis"] = " ".join(badge[0].get_all_text().split()) if badge else None
            rec["tanggal_asal"] = _parse_date_any(fields.get("tgl asal", "") or fields.get("tanggal asal", ""))
            m_sks = re.search(r"\d+", fields.get("sks", ""))
            rec["sks"] = int(m_sks.group(0)) if m_sks else None
            rec["kelompok_praktek"] = fields.get("kel praktek") or None
            for name, marker in (("diskusi", "/form-diskusimhs/"), ("learning", "/learning/"), ("assignment", "/assignment/")):
                rec[f"token_{name}"] = next(
                    (a.attrib.get("href", "").split(marker)[-1] for a in card.css("a[href]") if marker in a.attrib.get("href", "")),
                    None,
                )
            records.append(rec)

    if not records:
        for table in page.css("table"):
            headers = [" ".join(th.get_all_text().split()).lower() for th in table.css("th")]
            for row in table.css("tr"):
                cells = row.css("td")
                if len(cells) < 3:
                    continue
                cols = [" ".join(c.get_all_text().split()) for c in cells]
                if headers and len(headers) >= len(cols):
                    offset = len(headers) - len(cols)
                    fields = {h: cols[i - offset] for i, h in enumerate(headers) if i >= offset and h}
                else:
                    # Tanpa header: urutan lama Kode | Mata Kuliah | Jadwal | Keterangan.
                    fields = {"kode": cols[0], "mata kuliah": cols[1], "jadwal": cols[2]}
                    if len(cols) > 3:
                        fields["keterangan"] = cols[3]
                rec = _makeup_record(fields, " ".join(cols), row)
                if rec:
                    records.append(rec)

    seen: set[str] = set()
    unique = []
    for rec in records:
        if rec["id"] not in seen:
            seen.add(rec["id"])
            unique.append(rec)
    return unique

def parse_toefl(html: str) -> list[dict[str, Any]]:
    """Daftar materi dan jadwal TOEFL dari MyBest `/toefl`.

    Tabel `copy-print-csv` memakai header: No, Kode Mtk, Kategori, Materi,
    Judul Materi, Dosen, Waktu, Ujian Mulai, Ujian Selesai, Aksi. Akun tanpa
    materi TOEFL mengembalikan tabel kosong, jadi parser harus tahan tbody
    kosong dan hanya memilih tabel yang punya kolom khas TOEFL.
    """
    page = Adaptor(html)
    key_by_header = {
        "no": "no",
        "kode mtk": "kode_mtk",
        "kategori": "kategori",
        "materi": "materi",
        "judul materi": "judul_materi",
        "dosen": "dosen",
        "waktu": "waktu",
        "ujian mulai": "ujian_mulai",
        "ujian selesai": "ujian_selesai",
        "aksi": "aksi",
    }
    records: list[dict[str, Any]] = []

    for table in page.css("table"):
        headers = [" ".join(th.get_all_text().split()).lower() for th in table.css("thead th, tr th")]
        if not headers:
            continue
        # Tabel lain di MyBest (jadwal, kuis) tidak punya kombinasi ini.
        if "kategori" not in headers or "judul materi" not in headers:
            continue
        for row in table.css("tbody tr"):
            cells = row.css("td")
            if not cells:
                continue
            rec: dict[str, Any] = {}
            for index, cell in enumerate(cells):
                if index >= len(headers):
                    break
                key = key_by_header.get(headers[index])
                if not key:
                    continue
                text = " ".join(cell.get_all_text().split())
                if key == "no":
                    rec["no"] = int(text) if text.isdigit() else (text or None)
                elif key == "aksi":
                    rec["aksi"] = text or None
                    rec["aksi_url"] = None
                    links = [a.attrib.get("href") for a in cell.css("a[href]")]
                    if links:
                        href = links[0]
                        rec["aksi_url"] = (
                            href if href.startswith("http") else f"https://elearning.bsi.ac.id{href}"
                        )
                else:
                    rec[key] = text or None
            if not any(value for key, value in rec.items() if key != "no"):
                continue
            rec.setdefault("id", hashlib.sha256(
                "|".join(
                    str(rec.get(field) or "")
                    for field in ("kode_mtk", "judul_materi", "waktu", "ujian_mulai")
                ).encode("utf-8")
            ).hexdigest()[:12])
            records.append(rec)
    return records

def get_official_guides() -> list[dict[str, str]]:
    """Daftar buku panduan resmi MyBest perkuliahan mahasiswa UBSI."""
    return [
        {
            "judul": "Buku Panduan MyBest Mahasiswa",
            "kategori": "Panduan Umum",
            "url": "https://elearning.bsi.ac.id/storage/Panduan%20MyBest%20Mahasiswa.pdf",
            "format": "PDF",
        },
        {
            "judul": "Panduan Ujian Online Mahasiswa UBSI",
            "kategori": "Ujian Online",
            "url": "https://elearning.bsi.ac.id/storage/PANDUAN_UJIAN_ONLINE_MHS_UBSI.pdf",
            "format": "PDF",
        },
        {
            "judul": "Panduan Kuis MyBest Mahasiswa",
            "kategori": "Kuis Perkuliahan",
            "url": "https://elearning.bsi.ac.id/storage/Panduan%20Kuis%20MyBest%20Mahasiswa.pdf",
            "format": "PDF",
        },
    ]

_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_EXAM_DATE = rf"\d{{1,2}}\s+{_MONTHS}\s+\d{{4}}"
_EXAM_TIME = r"\d{1,2}[:.]\d{2}(?::\d{2})?"


def _split_exam_period(raw: str) -> tuple[str, str]:
    """Pisahkan "20 Nov 2026 10:30 WIB — 11:30 WIB" menjadi mulai/selesai."""
    text = " ".join((raw or "").split())
    if not text:
        return "", ""

    iso_dates = re.findall(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?", text)
    if len(iso_dates) >= 2:
        return iso_dates[0], iso_dates[1]

    parts = re.split(r"\s*(?:—|–|\s-\s|\bs\s*/\s*d\b|\bs\.d\.\b)\s*", text, maxsplit=1)
    if len(parts) == 2:
        left, right = parts
        left_match = re.search(rf"({_EXAM_DATE})\s+({_EXAM_TIME})", left, re.I)
        if left_match:
            start = f"{left_match.group(1)} {left_match.group(2).replace('.', ':')}"
            right_full = re.search(rf"({_EXAM_DATE})\s+({_EXAM_TIME})", right, re.I)
            if right_full:
                end = f"{right_full.group(1)} {right_full.group(2).replace('.', ':')}"
            else:
                right_time = re.search(rf"({_EXAM_TIME})", right)
                end = (
                    f"{left_match.group(1)} {right_time.group(1).replace('.', ':')}"
                    if right_time
                    else start
                )
            return start, end
        if len(iso_dates) == 1:
            right_time = re.search(rf"({_EXAM_TIME})", right)
            if right_time:
                return iso_dates[0], f"{iso_dates[0].split(' ')[0]} {right_time.group(1)}"

    return text, text


def _quiz_status(label: Optional[str]) -> Optional[str]:
    text = (label or "").strip().lower()
    if not text:
        return None
    if "cetak" in text or "selesai" in text:
        return "selesai"
    if "lewat" in text:
        return "lewat"
    if "belum" in text:
        return "menunggu"
    if "mulai" in text or "kerjakan" in text or "lanjut" in text:
        return "aktif"
    return None


def _quiz_path(action_url: Optional[str]) -> Optional[str]:
    match = re.search(r"/(exercise-show|halaman-ujian)/[^?#]+", action_url or "")
    return match.group(0).rstrip("/") if match else None


def parse_quiz(html: str) -> list[dict[str, Any]]:
    """Ekstraksi jadwal kuis perkuliahan MyBest LMS (mendukung format 6 kolom 2026 dan 8 kolom lama)."""
    page = Adaptor(html)
    quizzes: list[dict[str, Any]] = []
    rows = page.css("table tr")
    for r in rows[1:]:
        tds = r.css("td")
        if len(tds) < 5:
            continue
        cols = [" ".join(c.get_all_text().split()) for c in tds]

        # Lewati baris kosong / placeholder ("Belum Ada Jadwal Kuis" / "No data available")
        row_text = " ".join(cols).lower()
        if "belum ada" in row_text or "tidak ada" in row_text or "no data" in row_text:
            continue

        action_btn = r.css("td:last-child a, td:last-child button")
        action_url = action_btn[0].attrib.get("href") if action_btn and action_btn[0].attrib.get("href") not in (None, "", "#") else None

        token_ujian = None
        token_bukti = None
        if action_url:
            if "/cetak-ujian-pdf/" in action_url:
                token_bukti = action_url.split("/cetak-ujian-pdf/", 1)[1].split("?", 1)[0].rstrip("/")
            else:
                m_tok = re.search(r"/(?:halaman-ujian|mulai-ujian|ujian|exercise-show)/([^?#]+)", action_url)
                token_ujian = m_tok.group(1).rstrip("/") if m_tok else action_url.rstrip("/").split("/")[-1]

            if action_url.startswith("/"):
                action_url = f"https://elearning.bsi.ac.id{action_url}"

        if len(cols) >= 7:
            # Layout lama 7-8 kolom: No, Kode Mtk, Paket, Dosen, Waktu, Ujian Mulai, Ujian Selesai, Aksi
            paket = cols[2]
            ujian_mulai_raw, ujian_selesai_raw = cols[5], cols[6]
            ujian_mulai, period_end = _split_exam_period(ujian_mulai_raw)
            _, ujian_selesai = (
                (ujian_mulai, period_end)
                if ujian_selesai_raw.strip() == ujian_mulai_raw.strip()
                else _split_exam_period(ujian_selesai_raw)
            )
            status_aksi = action_btn[0].get_all_text().strip() if action_btn else (cols[7] if len(cols) >= 8 else None)
            item_id = hashlib.sha256(f"{paket}:{ujian_mulai}".encode()).hexdigest()[:12]
            quizzes.append({
                "id": item_id,
                "kode_mtk": cols[1] if cols[1] else None,
                "paket": paket,
                "dosen": cols[3] if cols[3] else None,
                "waktu": cols[4] if cols[4] else None,
                "ujian_mulai": ujian_mulai,
                "ujian_selesai": ujian_selesai,
                "status_aksi": status_aksi,
                "action_url": action_url,
                "token_ujian": token_ujian,
                "token_bukti": token_bukti,
                "status": _quiz_status(status_aksi),
                "quiz_url": _quiz_path(action_url),
            })
        elif len(cols) >= 5:
            # Layout baru 6 kolom (MyBest 2026): No, Mata Kuliah & Paket, Dosen, Durasi, Periode Ujian, Aksi
            raw_mtk_paket = cols[1]
            m_kode = re.search(r"\b(\d{2,4})\b", raw_mtk_paket)
            kode_mtk = m_kode.group(1) if m_kode else None

            # Ekstrak paket (mis. LATIHAN, KUIS 1, dll) atau fallback kata terakhir
            m_paket = re.search(r"\b(LATIHAN|KUIS[^\n\r]*|UJIAN[^\n\r]*)\b", raw_mtk_paket, re.I)
            paket = m_paket.group(0).strip() if m_paket else (" ".join(raw_mtk_paket.split()[-2:]) if raw_mtk_paket else "Kuis")

            dosen = cols[2] if len(cols) > 2 and cols[2] else None
            waktu = cols[3] if len(cols) > 3 and cols[3] else None

            # Periode ujian: "20 Nov 2026 10:30 WIB — 11:30 WIB" atau rentang ISO.
            raw_periode = cols[4] if len(cols) > 4 else ""
            ujian_mulai, ujian_selesai = _split_exam_period(raw_periode)

            status_aksi = action_btn[0].get_all_text().strip() if action_btn else (cols[5] if len(cols) > 5 else None)
            item_id = hashlib.sha256(f"{paket}:{ujian_mulai}:{kode_mtk}".encode()).hexdigest()[:12]
            quizzes.append({
                "id": item_id,
                "kode_mtk": kode_mtk,
                "paket": paket,
                "dosen": dosen,
                "waktu": waktu,
                "ujian_mulai": ujian_mulai,
                "ujian_selesai": ujian_selesai,
                "status_aksi": status_aksi,
                "action_url": action_url,
                "token_ujian": token_ujian,
                "token_bukti": token_bukti,
                "status": _quiz_status(status_aksi),
                "quiz_url": _quiz_path(action_url),
            })
    return quizzes

def parse_exam_types(html: str) -> dict[str, Any]:
    """Peta jenis ujian dari dashboard ujiankampusa (halaman /halaman-ujian MyBest).

    Sidebar dan Quick Timetable memuat set link yang sama -> dedupe by token.
    Token Laravel encrypted dirender fresh per halaman; simpan apa adanya.
    """
    page = Adaptor(html)
    seen: dict[str, dict[str, Any]] = {}
    for a in page.css('a[href*="/jadwal/"]'):
        href = a.attrib.get("href", "")
        # Ambil substring setelah /jadwal/ (bukan regex charclass): token upstream
        # bisa ter-encode dengan karakter seperti % yang memotong charclass.
        if "/jadwal/" not in href:
            continue
        token = href.split("/jadwal/", 1)[1].split("?", 1)[0].rstrip("/")
        if not token:
            continue
        label = " ".join((a.get_all_text() or "").split())
        if not label:
            continue
        key = _exam_type_key(label)
        # Token dirender berbeda per lokasi link (sidebar vs quick-tile), jadi
        # dedupe by KEY dan ambil token kemunculan pertama; deskripsi diambil
        # dari atribut title Quick Timetable bila tersedia.
        if not key:
            continue
        description = (a.attrib.get("title") or "").strip() or None
        if key in seen:
            if description and not seen[key].get("description"):
                seen[key]["description"] = description
            continue
        seen[key] = {
            "key": key,
            "label": label,
            "description": description,
            "token": token,
        }
    if not seen:
        # Halaman login / struktur berubah: bukan empty state yang valid.
        raise ValueError("exam dashboard marker missing: tidak ada link /jadwal/")
    # Token dipakai internal oleh fetch_exam_schedule; endpoint /exams
    # membuangnya sebelum menulis response (lihat get_exams).
    return {"types": list(seen.values())}


_EXAM_TYPE_KEYS = {
    "latihan": "latihan",
    "uts": "uts",
    "uas": "uas",
    "uts pengganti": "uts-pengganti",
    "uas pengganti": "uas-pengganti",
    "her": "her",
    "her pengganti": "her-pengganti",
    "her khusus": "her-khusus",
}


def _exam_type_key(label: str) -> Optional[str]:
    norm = label.lower().replace("jadwal", "").strip()
    return _EXAM_TYPE_KEYS.get(norm)


def _exam_identity(page: Adaptor, full_text: str) -> dict[str, Optional[str]]:
    ident = [a.get_all_text().strip() for a in page.css("ul.app-actions li a")]
    ident = [x for x in ident if x]
    kelas = None
    if len(ident) >= 3 and re.fullmatch(r"\d{1,3}\.\d[A-Z]\.\d{1,3}", ident[2]):
        kelas = ident[2]
    if len(ident) < 2:
        # Markup live 2026: identitas jadi teks polos di header.g-topbar,
        # urutannya "... Informatika {NIM} {NAMA} {KELAS} {IP}".
        ident = []
        for header in page.css("header.g-topbar, header"):
            header_text = " ".join((header.get_all_text() or "").split())
            m_ident = re.search(
                r"\b(\d{8,12})\b\s+(.+?)\s+(\d{1,3}\.\d[A-Z]\.\d{1,3})\b",
                header_text,
            )
            if m_ident:
                ident = [m_ident.group(1), m_ident.group(2).strip()]
                kelas = m_ident.group(3)
                break
    if len(ident) < 2:
        # Fallback sapaan "Halo, {NAMA}" + NIM di awal halaman.
        m_nim = re.search(r"\b(\d{8,12})\b", full_text[:3000])
        m_halo = re.search(r"Halo,\s*(.+)", full_text)
        if m_nim and m_halo:
            words: list[str] = []
            for tok in re.findall(r"[A-Za-z][A-Za-z.'\-]*", m_halo.group(1)):
                if tok.lower() in {"jadwal", "dashboard", "quick", "profil", "keluar", "logout", "menu", "ujian"}:
                    break
                words.append(tok)
                if len(words) >= 4:
                    break
            if words:
                ident = [m_nim.group(1), " ".join(words)]
    return {
        "nim": ident[0] if len(ident) > 0 else None,
        "nama": ident[1] if len(ident) > 1 else None,
        "kelas": kelas,
    }


def _meta_server_time_ms(page: Adaptor) -> Optional[int]:
    meta = page.css('meta[name="server-time"]')
    if not meta:
        return None
    raw = (meta[0].attrib.get("content") or "").strip()
    return int(raw) if raw.isdigit() else None


def _exam_time_parts(raw: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    if not raw:
        return None, None, None
    match = re.search(
        r"\b(Senin|Selasa|Rabu|Kamis|Jumat|Sabtu|Minggu)\s*[·\-–—]\s*(\d{1,2}[:.]\d{2})\s*[–\-—]\s*(\d{1,2}[:.]\d{2})",
        raw,
    )
    return match.groups() if match else (None, None, None)


def _exam_date_parts(raw: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if not raw:
        return None, None
    parts = [part.strip() for part in re.split(r"\s+[–—\-]\s+", raw) if part.strip()]
    if len(parts) >= 2:
        return parts[0], parts[1]
    return (parts[0], parts[0]) if parts else (None, None)


def _exam_catatan(text: str) -> Optional[str]:
    match = re.search(r"Absensi dilakukan melalui dosen pengawas\.?", text)
    return match.group(0) if match else None


def _parse_exam_article_cards(scope: Any) -> list[dict[str, Any]]:
    exams: list[dict[str, Any]] = []
    for plan in scope.css("article.jadwal-card"):
        text = " ".join((plan.get_all_text() or "").split())

        def _m(pattern: str) -> Optional[str]:
            m = re.search(pattern, text)
            return m.group(1).strip() if m else None

        titles = plan.css("h3")
        title = " ".join((titles[0].get_all_text() or "").split()).strip() if titles else None
        head_p = plan.css(".jc-head p")
        header_text = " ".join((head_p[0].get_all_text() or "").split()) if head_p else ""
        header_match = re.match(r"\s*(\d{3})\s*·\s*(.+?)\s*$", header_text)
        kode_mtk = header_match.group(1) if header_match else (
            _m(r"^\s*(\d{3})\s*·") or _m(r"\b(\d{3})\s*·\s*(?:LATIHAN|UTS|UAS|HER)")
        )
        jenis_ujian = header_match.group(2) if header_match else None
        if not title:
            title = _m(r"\d{3}\s*·\s*(.+?)\s+(?:Selesai|Berlangsung|Belum Dimulai|Aktif)\b")

        cetak = plan.css('a[href*="/cetak-ujian-pdf/"]')
        cetak_url = cetak[0].attrib.get("href") if cetak else None
        token_bukti = None
        if cetak_url and "/cetak-ujian-pdf/" in cetak_url:
            token_bukti = cetak_url.split("/cetak-ujian-pdf/", 1)[1].split("?", 1)[0].rstrip("/")
        enter_link = plan.css('a[href^="/exercise-show/"]')
        pill = plan.css("span.jc-pill")
        pill_text = " ".join((pill[0].get_all_text() or "").split()).strip() if pill else None
        status = pill_text or (
            " ".join((enter_link[0].get_all_text() or "").split()) if enter_link else
            _m(r"\b(Selesai|Sedang Berlangsung|Berlangsung|Belum Dimulai|Aktif)\b")
        )
        waktu = _m(r"\b((?:Senin|Selasa|Rabu|Kamis|Jumat|Sabtu|Minggu)\s*[·\-–—]\s*[\d.:]+\s*[–\-—]\s*[\d.:]+)")
        tanggal_ujian = _m(r"Tanggal\s*·\s*(.+?)\s+Waktu Ujian")
        hari, jam_mulai, jam_selesai = _exam_time_parts(waktu)
        tanggal_mulai, tanggal_selesai = _exam_date_parts(tanggal_ujian)
        exams.append({
            "id": plan.attrib.get("id"),
            "data_state": plan.attrib.get("data-state"),
            "mata_kuliah": title,
            "jenis_ujian": jenis_ujian,
            "waktu": waktu,
            "hari": hari,
            "jam_mulai": jam_mulai,
            "jam_selesai": jam_selesai,
            "kode_dosen": _m(r"Kode Dosen\s*·\s*(\S+)"),
            "kode_mtk": kode_mtk,
            "jenis_mtk": _m(r"Jenis MTK\s*·\s*([^·]+?)\s*·\s*SKS"),
            "sks": _m(r"SKS\s*(\d+)"),
            "no_ruang": _m(r"No Ruang\s*·\s*(\S+)"),
            "tanggal_ujian": tanggal_ujian,
            "tanggal_mulai": tanggal_mulai,
            "tanggal_selesai": tanggal_selesai,
            "durasi_menit": _m(r"Waktu Ujian\s*·\s*(\d+)"),
            "soal_pg": _m(r"Soal PG\s*(\d+)"),
            "soal_essay": _m(r"Soal Essay\s*(\d+)"),
            "status": status,
            "catatan": _exam_catatan(text),
            "can_enter": bool(enter_link),
            "cetak_bukti_url": cetak_url,
            "token_bukti": token_bukti,
        })
    return exams


def parse_exam_schedule(html: str) -> dict[str, Any]:
    """Jadwal ujian satu jenis dari halaman /jadwal/{token} ujiankampusa.

    Markup live 2026 memakai article.jadwal-card dengan h3 judul, header
    "{kode} · {jenis ujian}", dan data-state pbl/cetak. Fixture lama
    div.pricing-plan tetap didukung sebagai fallback. Empty-state valid lewat
    marker "Jadwal Ujian Tidak Tersedia".
    URL masuk ujian SENGAJA tidak diekspos: verifikasi IP/browser hanya jalan
    di browser resmi, dan kita tidak ingin jadi pintu otomatisasi ujian.
    """
    page = Adaptor(html)
    full_text = " ".join((page.get_all_text() or "").split())
    identity = _exam_identity(page, full_text)

    exams: list[dict[str, Any]] = _parse_exam_article_cards(page)

    for plan in page.css("div.pricing-plan"):
        titles = plan.css(".pricing-title")
        saves = plan.css(".pricing-save")
        title = titles[0] if titles else None
        save = saves[0] if saves else None
        fields: dict[str, str] = {}
        for h5 in plan.css("h5"):
            text = " ".join((h5.get_all_text() or "").split())
            if ":" in text:
                k, _, v = text.partition(":")
                fields[k.replace("icon", "").strip().lower()] = v.strip()

        # Pintu masuk ujian identik dengan link /exercise-show/ (bukan gaya tombol:
        # restyle upstream tidak boleh mengubah arti status).
        enter_link = plan.css('a[href^="/exercise-show/"]')
        status_text = " ".join((enter_link[0].get_all_text() or "").split()) if enter_link else None
        cetak = plan.css('a[href*="/cetak-ujian-pdf/"]')
        cetak_url = cetak[0].attrib.get("href") if cetak else None
        token_bukti = None
        if cetak_url and "/cetak-ujian-pdf/" in cetak_url:
            token_bukti = cetak_url.split("/cetak-ujian-pdf/", 1)[1].split("?", 1)[0].rstrip("/")

        def _digits(value: Optional[str]) -> Optional[str]:
            if not value:
                return value
            m = re.match(r"\s*(\d+)", value)
            return m.group(1) if m else value

        waktu = " ".join((save.get_all_text() or "").split()) if save else None
        tanggal_ujian = fields.get("tanggal ujian")
        hari, jam_mulai, jam_selesai = _exam_time_parts(waktu)
        tanggal_mulai, tanggal_selesai = _exam_date_parts(tanggal_ujian)
        exams.append({
            "id": None,
            "data_state": None,
            "mata_kuliah": title.get_all_text().strip() if title else None,
            "jenis_ujian": None,
            "waktu": waktu,
            "hari": hari,
            "jam_mulai": jam_mulai,
            "jam_selesai": jam_selesai,
            "kode_dosen": fields.get("kode dosen"),
            "kode_mtk": fields.get("kode mtk"),
            "jenis_mtk": fields.get("jenis mtk"),
            "sks": fields.get("sks"),
            "no_ruang": fields.get("no ruang"),
            "tanggal_ujian": tanggal_ujian,
            "tanggal_mulai": tanggal_mulai,
            "tanggal_selesai": tanggal_selesai,
            "durasi_menit": _digits(fields.get("waktu ujian")),
            "soal_pg": _digits(fields.get("jumlah soal pg")),
            "soal_essay": _digits(fields.get("jumlah soal essay")),
            "status": status_text,
            "catatan": None,
            "can_enter": bool(enter_link),
            "cetak_bukti_url": cetak_url,
            "token_bukti": token_bukti,
        })

    # Empty-state valid HARUS terdeteksi positif: halaman kosong menampilkan
    # "Jadwal Ujian Tidak Tersedia". Markup berubah -> error, bukan cache kosong.
    page_text = page.get_all_text() or ""
    valid_empty = "Jadwal Ujian Tidak Tersedia" in page_text
    if not exams and not valid_empty:
        raise ValueError("exam schedule marker missing: kartu dan empty-state tidak ditemukan")

    return {
        "identity": identity,
        "exams": exams,
        "is_empty": not exams,
        "empty_marker": True,  # lolos pengecekan marker di atas
        "server_time_ms": _meta_server_time_ms(page),
    }


def parse_exam_dashboard(html: str) -> dict[str, Any]:
    """Ringkasan dashboard ujian: identitas, tipe ujian, agenda hari ini."""
    page = Adaptor(html)
    full_text = " ".join((page.get_all_text() or "").split())
    types = parse_exam_types(html)["types"]
    today_exams = _parse_exam_article_cards(page)
    today_empty = "Tidak ada jadwal untuk hari ini" in full_text
    return {
        "identity": _exam_identity(page, full_text),
        "types": types,
        "today_exams": today_exams,
        "today_empty": today_empty,
        "server_time_ms": _meta_server_time_ms(page),
    }


def inspect_session_status(html: str) -> dict[str, Any]:
    """Inspeksi status kelas dan informasi ruang dari halaman /absen-mhs/{token}."""
    page = Adaptor(html)
    tiles = page.css("div.info-tiles")
    info: dict[str, str] = {}
    for t in tiles:
        detail = t.css(".stats-detail")
        if detail:
            val = detail[0].css("h5")
            label = detail[0].css("p")
            if val and label:
                info[" ".join(label[0].get_all_text().split()).lower()] = " ".join(val[0].get_all_text().split())

    # In MyBest (2026 revamp), attendance check-in works via TWO possible forms:
    # 1. Dedicated attendance form: <form action="simpan-absen|mhs-absen|absen">
    # 2. Feedback-based attendance form: <form action="komentar-mhs"> (when no dedicated absen form exists)
    # Prefer the dedicated absen form when both appear on the page so attendance is never bypassed.
    absen_form = page.css(_ABSEN_FORM_SELECTOR)
    komentar_form = page.css(_KOMENTAR_FORM_SELECTOR)
    target_form = absen_form[0] if absen_form else (komentar_form[0] if komentar_form else None)
    can_submit = bool(target_form)

    status_raw = _session_status_button(page) or ("Absen Masuk" if can_submit else "Tidak Diketahui")

    form_action = None
    form_inputs: dict[str, str] = {}
    if target_form is not None:
        form_action = target_form.attrib.get("action", "/komentar-mhs")
        if form_action and form_action.startswith("https://"):
            # Normalize absolute action URL to relative path
            from urllib.parse import urlparse
            parsed = urlparse(form_action)
            form_action = parsed.path or form_action
        elif form_action and not form_action.startswith("/"):
            form_action = f"/{form_action}"
        form_inputs = {
            inp.attrib.get("name"): inp.attrib.get("value", "")
            for inp in target_form.css("input")
            if inp.attrib.get("name")
        }

    modal_kelas, modal_prodi = _extract_absen_profile_fields(page)
    return {
        "status_raw": status_raw,
        "can_submit": can_submit,
        "kode_mtk": info.get("kode mtk"),
        "matakuliah": info.get("mata kuliah") or info.get("matakuliah"),
        "kelas": info.get("kelas") or modal_kelas,
        "prodi": modal_prodi,
        "dosen": info.get("dosen"),
        "ruang": info.get("ruang"),
        "hari": info.get("hari"),
        "jam_masuk": info.get("jam masuk"),
        "jam_keluar": info.get("jam keluar"),
        "form_action": form_action,
        "form_inputs": form_inputs,
        "questionnaire_required": _has_questionnaire_gate(page),
    }

def parse_quiz_questions(html: str) -> dict[str, Any]:
    """Ekstraksi daftar soal, sisa waktu, dan opsi jawaban dari halaman kuis/ujian."""
    page = Adaptor(html)
    csrf = page.css("meta[name='csrf-token']")
    csrf_token = csrf[0].attrib.get("content") if csrf else None

    waktu_akhir = page.css("#waktu-akhir")
    waktu_akhir_str = waktu_akhir[0].get_all_text().strip() if waktu_akhir else None

    timer_el = page.css("#demo, .timer")
    timer_str = timer_el[0].get_all_text().strip() if timer_el else None

    max_soal_el = page.css("#maxsoal")
    total_soal = (
        int(max_soal_el[0].attrib.get("data-max", 0))
        if max_soal_el and str(max_soal_el[0].attrib.get("data-max", "")).isdigit()
        else 0
    )

    spans = page.css("span.no_soal")
    soal_list = []
    for s in spans:
        no_str = s.attrib.get("data-no", "0")
        s_id = s.attrib.get("data-id", "")
        soal_list.append({
            "no": int(no_str) if no_str.isdigit() else 0,
            "id_soal": s_id,
            "jenis": "pg",
        })
    # MyBest merender soal essay sebagai span.no_soal_essay terpisah.
    # data-id di sini adalah id_soal_esay yang dipakai /get-soal_essay.
    for s in page.css("span.no_soal_essay"):
        no_str = s.attrib.get("data-no", "0")
        s_id = s.attrib.get("data-id", "")
        kelas = (s.attrib.get("class") or "").split()
        soal_list.append({
            "no": int(no_str) if no_str.isdigit() else 0,
            "id_soal": s_id,
            "jenis": "essay",
            "tersimpan": "soal_terjawab" in kelas,
        })

    if soal_list:
        total_soal = len(soal_list)

    # Question text
    soal_el = page.css(".soal") or page.css("#soal-text")
    pertanyaan = soal_el[0].get_all_text().strip() if soal_el else ""
    if not pertanyaan:
        wrap_el = page.css("#wrap-soal")
        pertanyaan = wrap_el[0].get_all_text().strip() if wrap_el else ""

    # Options: key dari badge, teks dari .pilihan, payload dari data-jawab
    opsi_list = []
    for j in page.css(".jawab"):
        id_s = j.attrib.get("data-id")
        data_jawab = j.attrib.get("data-jawab", "")
        badge = j.css(".option-badge")
        label = j.css(".pilihan")
        full_text = " ".join(j.get_all_text().split())
        key = (badge[0].get_all_text().strip() if badge else full_text[:1]).strip().rstrip(".")
        text = " ".join(label[0].get_all_text().split()) if label else full_text
        opsi_list.append({
            "key": key if key in ("A", "B", "C", "D", "E") else str(len(opsi_list) + 1),
            "text": text,
            "id_soal": id_s,
            "data_jawab": data_jawab,
        })

    # Fragment essay dari /get-soal_essay memakai textarea #jawab_essay + tombol #simpan-essay.
    essay_save_btn = page.css("#simpan-essay")
    essay_textarea = page.css("#jawab_essay")
    current_soal: Optional[dict[str, Any]] = None
    if essay_save_btn or essay_textarea:
        id_soal_esay = (
            essay_save_btn[0].attrib.get("data-id") if essay_save_btn else None
        ) or (soal_list[0]["id_soal"] if soal_list else None)
        current_soal = {
            "jenis": "essay",
            "id_soal": id_soal_esay,
            "id_soal_esay": id_soal_esay,
            "id_soal_pg": essay_save_btn[0].attrib.get("data-soal") if essay_save_btn else None,
            "pertanyaan": pertanyaan,
            "opsi": [],
            "jawaban": essay_textarea[0].get_all_text() if essay_textarea else "",
        }
    else:
        # data-id pada .jawab adalah id_soal yang dipakai /get-soal dan /jawaban
        current_soal_id = (
            opsi_list[0]["id_soal"]
            if opsi_list and opsi_list[0].get("id_soal")
            else (soal_list[0]["id_soal"] if soal_list else None)
        )
        if pertanyaan or opsi_list:
            current_soal = {
                "jenis": "pg",
                "id_soal": current_soal_id,
                "pertanyaan": pertanyaan,
                "opsi": opsi_list,
            }

    finish_el = page.css("a.btn-finish-exam") or page.css("#selesai")
    finish_url = finish_el[0].attrib.get("href") if finish_el else None

    return {
        "csrf_token": csrf_token,
        "waktu_akhir": waktu_akhir_str,
        "sisa_waktu": timer_str,
        "total_soal": total_soal,
        "daftar_soal": soal_list,
        "finish_url": finish_url,
        "current_soal": current_soal,
    }

# Rekap Nilai (Per Pertemuan)

def _pertemuan_sort_key(pertemuan: str) -> int:
    digits = [int(n) for n in re.findall(r"\d+", str(pertemuan))]
    return digits[0] if digits else 999

def summarize_grades(
    submissions: list[dict[str, Any]],
    quizzes: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Rekap status & statistik nilai tugas (dan kuis) per pertemuan.

    submissions: hasil parse_assignments()["submissions"] (satu mata kuliah
    atau gabungan beberapa matkul, dibedakan lewat kolom "kode").
    quizzes: hasil parse_quiz() opsional untuk pelengkap status ujian.
    """
    quizzes = quizzes or []

    by_pertemuan: dict[str, list[dict[str, Any]]] = {}
    for s in submissions:
        by_pertemuan.setdefault(s.get("pertemuan") or "-", []).append(s)

    pertemuan_rows = []
    for pert, items in by_pertemuan.items():
        graded = [s["nilai"] for s in items if isinstance(s.get("nilai"), (int, float))]
        pertemuan_rows.append({
            "pertemuan": pert,
            "total_tugas": len(items),
            "sudah_dinilai": len(graded),
            "belum_dinilai": len(items) - len(graded),
            "rata_nilai": round(statistics.fmean(graded), 2) if graded else None,
            "nilai_max": max(graded) if graded else None,
            "nilai_min": min(graded) if graded else None,
            "items": items,
        })
    pertemuan_rows.sort(key=lambda r: _pertemuan_sort_key(r["pertemuan"]))

    all_graded = [s["nilai"] for s in submissions if isinstance(s.get("nilai"), (int, float))]
    by_course: dict[str, list[float]] = {}
    for s in submissions:
        nilai = s.get("nilai")
        if isinstance(nilai, (int, float)):
            by_course.setdefault(s.get("kode") or "-", []).append(nilai)

    return {
        "total_tugas": len(submissions),
        "sudah_dinilai": len(all_graded),
        "belum_dinilai": len(submissions) - len(all_graded),
        "rata_nilai": round(statistics.fmean(all_graded), 2) if all_graded else None,
        "nilai_max": max(all_graded) if all_graded else None,
        "nilai_min": min(all_graded) if all_graded else None,
        "per_matkul": {
            kode: {
                "total_tugas": len(nilais),
                "rata_nilai": round(statistics.fmean(nilais), 2),
            }
            for kode, nilais in sorted(by_course.items())
        },
        "per_pertemuan": pertemuan_rows,
        "kuis": [
            {
                "paket": q.get("paket"),
                "kode_mtk": q.get("kode_mtk"),
                "dosen": q.get("dosen"),
                "ujian_mulai": q.get("ujian_mulai"),
                "ujian_selesai": q.get("ujian_selesai"),
            }
            for q in quizzes
        ],
    }

# Authenticated Scrapling Client

class ElearningClient(UpstreamSession):
    BASE_URL = "https://elearning.bsi.ac.id"
    MODULE = "elearning"
    HOST_LABEL = "elearning.bsi.ac.id"
    PROBE_PATH = "/exercise"
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Origin": "https://elearning.bsi.ac.id",
        "Referer": "https://elearning.bsi.ac.id/login",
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
        """Login MyBest.

        `session` + `captcha` dipakai jalur yang sudah menyelesaikan verifikasi
        lebih dulu; tanpa itu, puzzle geser diselesaikan sendiri
        (`app/elearning_captcha.py`) karena MyBest Nov 2026 mengganti teks-gambar
        dengan `captcha_token` hasil `/verify-captcha`.
        """
        client = self.get_client()
        login_url = f"{self.BASE_URL}/login"
        self._login_failure = "unknown"
        try:
            if session:
                # Tantangan sudah dibuat pada sesi yang sama: pakai ulang cookie +
                # token supaya captcha_token tetap valid. Cookie wajib berdomain;
                # entri host-only membuat dua mybest_session terkirim dan kampus
                # memakai sesi lama (login seolah gagal CAPTCHA).
                apply_session_cookies(client, session.get("cookies") or {}, self.BASE_URL)
                token = str(session.get("token") or "")
                if not token or not captcha:
                    self._login_failure = "captcha"
                    return False
            else:
                r1 = client.get(login_url)
                if r1.status_code == 429:
                    self._login_failure = "throttled"
                    logger.warning("Elearning login throttled for %s (429)", nim)
                    return False
                if not _TOKEN_FIELD_RE.search(r1.text):
                    return False
                if captcha is None:
                    # Tanpa jawaban reagent: selesaikan puzzle geser sendiri.
                    return self._puzzle_login(nim, password)
                m = _TOKEN_FIELD_RE.search(r1.text)
                token = m.group(1)

            payload = {
                "_token": token,
                "username": nim,
                "password": password,
                "captcha_token": str(captcha),
            }
            r2 = client.post(login_url, data=payload)
            final_url = str(r2.url)
            # Login sukses jika TIDAK lagi di halaman login dan status 200 (Laravel redirect ke intended page)
            is_login_page = "/login" in final_url and _elearning_captcha_form(r2.text)
            if not is_login_page and r2.status_code == 200:
                self._mark_logged_in(nim)
                return True
            if "dashboard" in final_url or "elearning.bsi.ac.id/user" in final_url:
                self._mark_logged_in(nim)
                return True
            if r2.status_code == 429:
                self._login_failure = "throttled"
                self._login_errors = []
            else:
                self._login_failure, self._login_errors = classify_login_failure(
                    r2.text, _elearning_captcha_form(r2.text)
                )
            if self._login_failure == "captcha":
                # Warning: level info dibuang default logging, pesan kampus harus terlihat di pm2 logs.
                logger.warning(
                    "Elearning login butuh CAPTCHA untuk %s (pesan kampus: %s)",
                    nim,
                    "; ".join(self._login_errors) or "-",
                )
            else:
                logger.warning(
                    "Elearning login rejected for %s: ended at %s (status %s, reason %s, pesan kampus: %s)",
                    nim, r2.url, r2.status_code, self._login_failure, "; ".join(self._login_errors) or "-",
                )
            return False
        except Exception as err:
            logger.error("Elearning login exception for %s: %s", nim, err)
            return False


    def _puzzle_login(self, nim: str, password: str) -> bool:
        """Login latar dengan menyelesaikan puzzle geser MyBest.

        `captcha_token` sekali pakai dan terikat cookie sesi yang membuatnya,
        jadi setiap percobaan memakai tantangan baru dan berhenti begitu alasan
        penolakan bukan lagi "captcha" (password salah / throttle).
        """
        from app.elearning_captcha import fetch_captcha_token_sync

        login_url = f"{self.BASE_URL}/login"
        attempts = MAX_CAPTCHA_ATTEMPTS
        for attempt in range(attempts):
            try:
                session, captcha_token = fetch_captcha_token_sync("elearning", nim)
            except Exception as err:
                logger.warning("Puzzle MyBest gagal dibuat untuk %s: %s", nim, err)
                self._login_failure = "captcha"
                self._login_errors = []
                return False
            client = self.get_client()
            apply_session_cookies(client, session.get("cookies") or {}, self.BASE_URL)
            response = client.post(
                login_url,
                data={
                    "_token": str(session.get("token") or ""),
                    "username": nim,
                    "password": password,
                    "captcha_token": captcha_token,
                },
            )
            final_url = str(response.url)
            if response.status_code == 200 and "/login" not in final_url:
                self._mark_logged_in(nim)
                return True
            if "dashboard" in final_url or "elearning.bsi.ac.id/user" in final_url:
                self._mark_logged_in(nim)
                return True
            reason, errors = classify_login_failure(
                response.text, _elearning_captcha_form(response.text)
            )
            self._login_failure, self._login_errors = reason, errors
            logger.info(
                "Puzzle MyBest percobaan %s/%s nim=%s alasan=%s pesan=%s",
                attempt + 1,
                attempts,
                nim,
                reason,
                (errors[0][:80] if errors else "-"),
            )
            if reason != "captcha":
                return False
        if not self._login_failure or self._login_failure == "unknown":
            self._login_failure = "captcha"
        return False

    def _check_relative_path(self, path: str) -> None:
        if "://" in path or path.startswith("//"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(
                    code="INVALID_PATH",
                    message="Path tidak valid (dilarang menggunakan URL absolut atau skema)",
                    module="elearning",
                ),
            )

    def fetch_page(self, path: str, nim: str, password: str) -> str:
        self._check_relative_path(path)
        # Sesi MyBest sliding 45 menit; login ulang hanya saat kampus balas halaman login.
        return self.authed_request("GET", path, nim, password).text

    def fetch_page_response(self, path: str, nim: str, password: str) -> httpx.Response:
        self._check_relative_path(path)
        return self.authed_request("GET", path, nim, password)

    def post_page(
        self,
        path: str,
        nim: str,
        password: str,
        data: Optional[dict] = None,
        json_body: Optional[dict] = None,
        headers: Optional[dict] = None,
    ) -> httpx.Response:
        self._check_relative_path(path)
        req_headers = dict(self.HEADERS)
        if headers:
            req_headers.update(headers)
        return self.authed_request("POST", path, nim, password, data=data, json=json_body, headers=req_headers)

    def post_multipart(
        self,
        path: str,
        nim: str,
        password: str,
        data: Optional[dict] = None,
        files: Optional[dict] = None,
        headers: Optional[dict] = None,
    ) -> httpx.Response:
        self._check_relative_path(path)
        if not self.ensure_session(nim, password):
            raise self._auth_error("AUTH_FAILED", "Gagal login ke elearning.bsi.ac.id (captcha/kredensial salah)")

        req_headers = dict(self.HEADERS)
        if headers:
            req_headers.update(headers)

        # Upload tidak diulang otomatis (stream file sudah terpakai); sesi sudah dijamin segar di atas.
        return self.get_client().post(self.resolve_url(path), data=data, files=files, headers=req_headers)

    def download_file(self, url: str, nim: str, password: str) -> httpx.Response:
        return self.authed_request("GET", url, nim, password, max_bytes=_MAX_DOWNLOAD_BYTES)

    def _csrf_from_sch(self, nim: str, password: str) -> str:
        sch_res = self.authed_request("GET", "/sch", nim, password)
        m = re.search(r'name=["\']_token["\']\s+value=["\']([^"\']+)["\']', sch_res.text)
        return m.group(1) if m else ""

    def _download_post(self, endpoint: str, token_id: str, filename: str, nim: str, password: str) -> httpx.Response:
        post_data = {
            "_token": self._csrf_from_sch(nim, password),
            "id": token_id,
            "file": filename,
        }
        url = f"{self.BASE_URL}{endpoint}"
        resp = self.capped_request("POST", url, _MAX_DOWNLOAD_BYTES, data=post_data)
        if is_logged_out_response(resp):
            # Sesi habis di antara ambil CSRF dan download: login ulang + CSRF baru.
            post_data["_token"] = self._csrf_from_sch(nim, password)
            resp = self.capped_request("POST", url, _MAX_DOWNLOAD_BYTES, data=post_data)
        return resp

    def download_assignment_post(self, token_id: str, filename: str, nim: str, password: str) -> httpx.Response:
        return self._download_post("/download-file-tugas", token_id, filename, nim, password)

    def download_material_post(self, token_id: str, filename: str, nim: str, password: str) -> httpx.Response:
        return self._download_post("/download-file-materi", token_id, filename, nim, password)

    def submit_assignment_link(self, token_send: str, link_tugas: str, nim: str, password: str) -> dict[str, Any]:
        send_path = token_send if token_send.startswith("/assignment/send/") else f"/assignment/send/{token_send}"
        res_page = self.authed_request("GET", send_path, nim, password)
        client = self.get_client()
        if res_page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="FETCH_ASSIGNMENT_PAGE_FAILED",
                    message=f"Gagal membuka lembar pengumpulan tugas MyBest (status {res_page.status_code})",
                    module="elearning",
                ),
            )

        tree = lxml_html.fromstring(res_page.text)
        forms = tree.xpath(".//form[contains(@action, '/assignment')]")
        if not forms:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(
                    code="FORM_NOT_FOUND",
                    message="Form pengumpulan tugas tidak ditemukan pada halaman ini. Kemungkinan batas waktu sudah berakhir.",
                    module="elearning",
                ),
            )

        f = forms[0]
        fields = {inp.attrib.get("name"): inp.attrib.get("value", "") for inp in f.xpath(".//input") if inp.attrib.get("name")}
        csrf_token = fields.get("_token")
        kd_mtk = fields.get("kd_mtk")
        id_tugas = fields.get("id_tugas")
        kd_lokal = fields.get("kd_lokal")

        if not csrf_token or not id_tugas:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(
                    code="INVALID_FORM_DATA",
                    message="Parameter form pengumpulan tugas tidak lengkap dari MyBest",
                    module="elearning",
                ),
            )

        payload = {
            "_token": csrf_token,
            "kd_mtk": kd_mtk,
            "id_tugas": id_tugas,
            "nim": nim,
            "kd_lokal": kd_lokal,
            "isi": link_tugas.strip(),
        }

        submit_res = client.post(f"{self.BASE_URL}/assignment", data=payload)
        loc = submit_res.headers.get("location", "")
        if submit_res.status_code not in (200, 302) or is_logged_out_response(submit_res) or "/login" in loc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="SUBMIT_FAILED",
                    message=f"Gagal mengirimkan tugas ke MyBest (status {submit_res.status_code})",
                    module="elearning",
                ),
            )

        return {
            "status": "success",
            "message": "Tugas berhasil dikumpulkan ke MyBest",
            "id_tugas": id_tugas,
            "kd_mtk": kd_mtk,
            "link_tugas": link_tugas.strip(),
        }

    def post_discussion_comment(self, token_komentar: str, id_chat: str, komentar: str, nim: str, password: str) -> dict[str, Any]:
        kom_path = f"/form-komentarmhs/{token_komentar}"
        res_page = self.authed_request("GET", kom_path, nim, password)
        client = self.get_client()
        if res_page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka thread komentar diskusi", module="elearning"),
            )

        tree = lxml_html.fromstring(res_page.text)
        forms = tree.xpath(".//form[contains(@action, 'send-komentarmhs')]")
        if not forms:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(code="FORM_NOT_FOUND", message="Form pengiriman komentar tidak ditemukan", module="elearning"),
            )

        f = forms[0]
        csrf_token = f.xpath(".//input[@name='_token']/@value")
        id_val = f.xpath(".//input[@name='id']/@value")

        payload = {
            "_token": csrf_token[0] if csrf_token else "",
            "komentar": komentar.strip(),
            "id_chat": id_chat,
            "id": id_val[0] if id_val else token_komentar,
        }

        submit_res = client.post(f"{self.BASE_URL}/send-komentarmhs", data=payload)
        loc = submit_res.headers.get("location", "")
        if submit_res.status_code not in (200, 302) or is_logged_out_response(submit_res) or "/login" in loc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="SEND_FAILED", message=f"Gagal mengirim komentar (status {submit_res.status_code})", module="elearning"),
            )

        return {"status": "success", "message": "Komentar berhasil dikirimkan ke forum MyBest"}

    def post_new_discussion(self, token_course: str, judul: str, chat: str, nim: str, password: str) -> dict[str, Any]:
        disc_path = f"/form-diskusimhs/{token_course}"
        res_page = self.authed_request("GET", disc_path, nim, password)
        client = self.get_client()
        if res_page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka form forum diskusi", module="elearning"),
            )

        tree = lxml_html.fromstring(res_page.text)
        forms = tree.xpath(".//form[contains(@action, 'tambah-diskusimhs')]")
        if not forms:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(code="FORM_NOT_FOUND", message="Form pembuatan diskusi tidak ditemukan", module="elearning"),
            )

        f = forms[0]
        csrf_token = f.xpath(".//input[@name='_token']/@value")
        kd_lokal = f.xpath(".//input[@name='kd_lokal']/@value")
        kd_mtk = f.xpath(".//input[@name='kd_mtk']/@value")

        payload = {
            "_token": csrf_token[0] if csrf_token else "",
            "judul": judul.strip(),
            "chat": chat.strip(),
            "kd_lokal": kd_lokal[0] if kd_lokal else "",
            "kd_mtk": kd_mtk[0] if kd_mtk else "",
        }

        submit_res = client.post(f"{self.BASE_URL}/tambah-diskusimhs", data=payload)
        loc = submit_res.headers.get("location", "")
        if submit_res.status_code not in (200, 302) or is_logged_out_response(submit_res) or "/login" in loc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="CREATE_FAILED", message=f"Gagal membuat topik diskusi (status {submit_res.status_code})", module="elearning"),
            )

        return {"status": "success", "message": "Topik diskusi berhasil dibuat di forum MyBest"}

    def _form_from_profile(self, action_marker: str, nim: str, password: str) -> Any:
        res_page = self.authed_request("GET", "/profil", nim, password)
        if res_page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka halaman profil MyBest", module="elearning"),
            )
        tree = lxml_html.fromstring(res_page.text)
        forms = tree.xpath(f".//form[contains(@action, '{action_marker}')]")
        if not forms:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(code="FORM_NOT_FOUND", message="Form profil MyBest tidak ditemukan", module="elearning"),
            )
        return forms[0]

    @staticmethod
    def _form_value(form: Any, name: str, default: str = "") -> str:
        values = form.xpath(f".//input[@name='{name}']/@value")
        return values[0] if values else default

    def _profile_form_payload(self, form: Any, **values: str) -> dict[str, str]:
        payload = {
            "_token": self._form_value(form, "_token"),
            "_method": self._form_value(form, "_method", "patch"),
        }
        payload.update(values)
        return payload

    def update_profile(self, name: str, email: str, nim: str, password: str) -> dict[str, Any]:
        form = self._form_from_profile("foto-profil/update", nim, password)
        payload = self._profile_form_payload(form, name=name.strip(), email=email.strip())
        submit_res = self.get_client().post(f"{self.BASE_URL}/foto-profil/update", data=payload)
        loc = submit_res.headers.get("location", "")
        if submit_res.status_code not in (200, 302) or is_logged_out_response(submit_res) or "/login" in loc:
            upstream_error = _extract_presence_error(submit_res.text)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="UPDATE_FAILED",
                    message=upstream_error or f"Gagal memperbarui profil MyBest (status {submit_res.status_code})",
                    module="elearning",
                ),
            )
        return {
            "status": "success",
            "message": "Profil MyBest berhasil diperbarui",
            "nama": name.strip(),
            "email": email.strip(),
        }

    def delete_discussion(self, token_course: str, id_chat: str, nim: str, password: str) -> dict[str, Any]:
        res_page = self.authed_request("GET", f"/form-diskusimhs/{token_course}", nim, password)
        if res_page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka forum diskusi MyBest", module="elearning"),
            )
        tree = lxml_html.fromstring(res_page.text)
        forms = tree.xpath(f".//form[contains(@action, '/hapus-diskusimhs/{id_chat}')]")
        if not forms:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=error_response(code="DISCUSSION_NOT_FOUND", message="Topik diskusi tidak ditemukan", module="elearning"),
            )
        form = forms[0]
        payload = {
            "_token": self._form_value(form, "_token"),
            "_method": self._form_value(form, "_method", "delete"),
            "id_chat": self._form_value(form, "id_chat", id_chat),
            "id": self._form_value(form, "id"),
        }
        submit_res = self.get_client().post(f"{self.BASE_URL}/hapus-diskusimhs/{id_chat}", data=payload)
        loc = submit_res.headers.get("location", "")
        if submit_res.status_code not in (200, 302) or is_logged_out_response(submit_res) or "/login" in loc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="DELETE_FAILED",
                    message=f"Gagal menghapus topik diskusi (status {submit_res.status_code})",
                    module="elearning",
                ),
            )
        return {"status": "success", "message": "Topik diskusi berhasil dihapus dari forum MyBest"}

    def download_discussion_file(
        self,
        token_course: str,
        id_chat: str,
        filename: Optional[str],
        nim: str,
        password: str,
    ) -> httpx.Response:
        res_page = self.authed_request("GET", f"/form-diskusimhs/{token_course}", nim, password)
        if res_page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka forum diskusi MyBest", module="elearning"),
            )
        tree = lxml_html.fromstring(res_page.text)
        forms = tree.xpath(".//form[contains(@action, 'download-file-diskusimhs')]")
        if not forms:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=error_response(code="ATTACHMENT_NOT_FOUND", message="Lampiran diskusi tidak ditemukan", module="elearning"),
            )
        form = forms[0]
        payload = {}
        for inp in form.xpath(".//input[@name]"):
            name = inp.attrib.get("name")
            if name:
                payload[name] = inp.attrib.get("value", "")
        if not payload.get("_token"):
            tokens = tree.xpath(".//input[@name='_token']/@value")
            if tokens:
                payload["_token"] = tokens[0]
        payload.setdefault("id_chat", id_chat)
        if filename:
            payload.setdefault("file", filename)
        return self.capped_request("POST", f"{self.BASE_URL}/download-file-diskusimhs", _MAX_DOWNLOAD_BYTES, data=payload)

    def fetch_toefl_question(self, id_soal: str, no_urut: int, nim: str, password: str) -> dict[str, Any]:
        res = self.authed_request(
            "GET",
            f"/toefl-get-soal?id_soal={id_soal}&no_urut={int(no_urut)}",
            nim,
            password,
            headers={
                "Accept": "application/json",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": f"{self.BASE_URL}/toefl",
            },
        )
        if res.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="TOEFL_QUESTION_FAILED",
                    message=f"Gagal mengambil soal TOEFL (status {res.status_code})",
                    module="elearning",
                ),
            )
        try:
            data = res.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="TOEFL_QUESTION_FAILED", message="Respons soal TOEFL tidak valid", module="elearning"),
            ) from exc
        return data if isinstance(data, dict) else {"data": data}

    def submit_toefl_answer(self, get_jawab: str, nim: str, password: str) -> dict[str, Any]:
        page = self.authed_request("GET", "/toefl", nim, password)
        if page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka halaman TOEFL MyBest", module="elearning"),
            )
        tree = lxml_html.fromstring(page.text)
        tokens = tree.xpath("//meta[@name='csrf-token']/@content")
        if not tokens:
            tokens = tree.xpath(".//input[@name='_token']/@value")
        headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{self.BASE_URL}/toefl",
        }
        if tokens:
            headers["X-CSRF-TOKEN"] = tokens[0]
        res = self.get_client().post(
            f"{self.BASE_URL}/toefl-jawaban",
            data={"get_jawab": get_jawab},
            headers=headers,
        )
        if res.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="TOEFL_ANSWER_FAILED",
                    message=f"Gagal menyimpan jawaban TOEFL (status {res.status_code})",
                    module="elearning",
                ),
            )
        try:
            data = res.json()
        except ValueError:
            data = {"result": res.text.strip()}
        return data if isinstance(data, dict) else {"result": data}

    @staticmethod
    def _json_or_error(res: httpx.Response, code: str, message: str) -> Any:
        if res.status_code == 401 or is_logged_out_response(res):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=error_response(code="AUTH_EXPIRED", message="Sesi MyBest kedaluwarsa", module="elearning"),
            )
        if res.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code=code, message=f"{message} (status {res.status_code})", module="elearning"),
            )
        try:
            data = res.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code=code, message=f"{message}: respons bukan JSON", module="elearning"),
            ) from exc
        return data if isinstance(data, dict) else {"data": data}

    def fetch_online_users(
        self,
        limit: int,
        offset: int,
        search: Optional[str],
        nim: str,
        password: str,
    ) -> dict[str, Any]:
        params = {"limit": limit, "offset": offset}
        if search:
            params = {"search": search.strip()}
        path = "/users-online?" + urlencode(params)
        res = self.authed_request(
            "GET",
            path,
            nim,
            password,
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
        return self._json_or_error(res, "CHAT_USERS_FAILED", "Gagal mengambil daftar user online")

    def fetch_private_messages(
        self,
        user_id: str,
        limit: int,
        offset: int,
        nim: str,
        password: str,
    ) -> Any:
        res = self.authed_request(
            "GET",
            f"/get-messages/{user_id}?offset={offset}&limit={limit}",
            nim,
            password,
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
        data = self._json_or_error(res, "CHAT_MESSAGES_FAILED", "Gagal mengambil pesan private")
        return data

    def send_private_message(self, receiver_id: int, message: str, nim: str, password: str) -> dict[str, Any]:
        page = self.authed_request("GET", "/profil", nim, password)
        if page.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="FETCH_FAILED", message="Gagal membuka halaman chat MyBest", module="elearning"),
            )
        tree = lxml_html.fromstring(page.text)
        tokens = tree.xpath("//meta[@name='csrf-token']/@content")
        headers = {
            "Accept": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{self.BASE_URL}/profil",
        }
        if tokens:
            headers["X-CSRF-TOKEN"] = tokens[0]
        res = self.get_client().post(
            f"{self.BASE_URL}/send-private-message",
            json={"receiver_id": receiver_id, "message": message},
            headers=headers,
        )
        return self._json_or_error(res, "CHAT_SEND_FAILED", "Gagal mengirim pesan private")

elearning_client = ElearningClient()


class PooledElearningClient:
    """Fasade client elearning dengan pool sesi per-NIM (pola sama studentv2)."""

    def __init__(self, ttl_seconds: int = 900):
        def _factory(nim=None):
            if hasattr(elearning_client, "fetch_page") and hasattr(elearning_client.fetch_page, "assert_called"):
                return elearning_client
            return ElearningClient(proxy=get_proxy(seed=nim))
        self._pool = SessionPool(_factory, ttl_seconds=ttl_seconds)

    async def fetch_page(self, path: str, nim: str, password: str) -> str:
        client = self._pool.get(nim)

        def _fetch_once() -> str:
            return client.fetch_page(path, nim, password)

        try:
            return await retry_async(_fetch_once, attempts=3, base_delay=1.0)
        except HTTPException as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict) and detail.get("code") == "AUTH_EXPIRED":
                self._pool.invalidate(nim)
            raise

    async def fetch_page_response(self, path: str, nim: str, password: str) -> httpx.Response:
        client = self._pool.get(nim)

        def _fetch_once() -> httpx.Response:
            return client.fetch_page_response(path, nim, password)

        try:
            return await retry_async(_fetch_once, attempts=3, base_delay=1.0)
        except HTTPException as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict) and detail.get("code") == "AUTH_EXPIRED":
                self._pool.invalidate(nim)
            raise

    async def fetch_cross_host(self, url: str, nim: str, password: str) -> str:
        """Ambil halaman di host turunan MyBest (mis. ujiankampusa.bsi.ac.id).

        Sesi dashboard /halaman-ujian dipastikan hidup dulu supaya redirect chain
        SSO (/authenticate?token=...) menyetel cookie host tujuan; request berikutnya
        memakai httpx Client yang sama sehingga cookie ikut.

        Allowlist host wajib: request ini membawa cookie sesi login, jadi satu
        caller salah dengan URL bebas = SSRF + exfiltrasi cookie.
        """
        parsed = httpx.URL(url)
        if parsed.host not in ("ujiankampusa.bsi.ac.id",) or parsed.scheme != "https":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(
                    code="INVALID_PATH",
                    message="URL host ujian tidak diizinkan",
                    module="elearning",
                ),
            )
        client = self._pool.get(nim)

        def _fetch_once() -> str:
            client.fetch_page("/halaman-ujian", nim, password)  # SSO handshake
            resp = client.get_client().get(url)
            text = resp.content.decode("utf-8", errors="replace")
            if resp.status_code != 200:
                # Tanpa URL di pesan: exception ini masuk response 502, jangan
                # bocorkan path + token jadwal ke klien.
                raise ValueError(f"upstream status {resp.status_code}")
            return text

        try:
            return await retry_async(_fetch_once, attempts=2, base_delay=1.0)
        except HTTPException as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict) and detail.get("code") == "AUTH_EXPIRED":
                self._pool.invalidate(nim)
            raise

    async def post_page(
        self,
        path: str,
        nim: str,
        password: str,
        data: Optional[dict] = None,
        json_body: Optional[dict] = None,
        headers: Optional[dict] = None,
    ) -> httpx.Response:
        client = self._pool.get(nim)

        def _post_once() -> httpx.Response:
            return client.post_page(path, nim, password, data=data, json_body=json_body, headers=headers)

        try:
            return await retry_async(_post_once, attempts=1, base_delay=1.0)
        except HTTPException as exc:
            detail = getattr(exc, "detail", None)
            if isinstance(detail, dict) and detail.get("code") == "AUTH_EXPIRED":
                self._pool.invalidate(nim)
            raise

    async def post_multipart(
        self,
        path: str,
        nim: str,
        password: str,
        data: Optional[dict] = None,
        files: Optional[dict] = None,
        headers: Optional[dict] = None,
    ) -> httpx.Response:
        client = self._pool.get(nim)

        def _post_once() -> httpx.Response:
            return client.post_multipart(path, nim, password, data=data, files=files, headers=headers)

        return await retry_async(_post_once, attempts=1, base_delay=1.0)

    async def download_file(self, url: str, nim: str, password: str) -> httpx.Response:
        client = self._pool.get(nim)

        def _get_once() -> httpx.Response:
            return client.download_file(url, nim, password)

        return await retry_async(_get_once, attempts=3, base_delay=1.0)

    async def download_assignment_post(self, token_id: str, filename: str, nim: str, password: str) -> httpx.Response:
        client = self._pool.get(nim)

        def _post_once() -> httpx.Response:
            return client.download_assignment_post(token_id, filename, nim, password)

        return await retry_async(_post_once, attempts=1, base_delay=1.0)

    async def download_material_post(self, token_id: str, filename: str, nim: str, password: str) -> httpx.Response:
        client = self._pool.get(nim)

        def _post_once() -> httpx.Response:
            return client.download_material_post(token_id, filename, nim, password)

        return await retry_async(_post_once, attempts=1, base_delay=1.0)

    async def submit_assignment_link(self, token_send: str, link_tugas: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)

        def _submit_once() -> dict[str, Any]:
            return client.submit_assignment_link(token_send, link_tugas, nim, password)

        return await retry_async(_submit_once, attempts=1, base_delay=1.0)

    async def post_discussion_comment(self, token_komentar: str, id_chat: str, komentar: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)

        def _post_once() -> dict[str, Any]:
            return client.post_discussion_comment(token_komentar, id_chat, komentar, nim, password)

        return await retry_async(_post_once, attempts=1, base_delay=1.0)

    async def post_new_discussion(self, token_course: str, judul: str, chat: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)

        def _post_once() -> dict[str, Any]:
            return client.post_new_discussion(token_course, judul, chat, nim, password)

        return await retry_async(_post_once, attempts=1, base_delay=1.0)

    async def update_profile(self, name: str, email: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(lambda: client.update_profile(name, email, nim, password), attempts=1, base_delay=1.0)

    async def delete_discussion(self, token_course: str, id_chat: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(lambda: client.delete_discussion(token_course, id_chat, nim, password), attempts=1, base_delay=1.0)

    async def download_discussion_file(
        self, token_course: str, id_chat: str, filename: Optional[str], nim: str, password: str
    ) -> httpx.Response:
        client = self._pool.get(nim)
        return await retry_async(
            lambda: client.download_discussion_file(token_course, id_chat, filename, nim, password),
            attempts=1,
            base_delay=1.0,
        )

    async def fetch_toefl_question(self, id_soal: str, no_urut: int, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(lambda: client.fetch_toefl_question(id_soal, no_urut, nim, password), attempts=1, base_delay=1.0)

    async def submit_toefl_answer(self, get_jawab: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(lambda: client.submit_toefl_answer(get_jawab, nim, password), attempts=1, base_delay=1.0)

    async def fetch_online_users(self, limit: int, offset: int, search: Optional[str], nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(lambda: client.fetch_online_users(limit, offset, search, nim, password), attempts=1, base_delay=1.0)

    async def fetch_private_messages(self, user_id: str, limit: int, offset: int, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(lambda: client.fetch_private_messages(user_id, limit, offset, nim, password), attempts=1, base_delay=1.0)

    async def send_private_message(self, receiver_id: int, message: str, nim: str, password: str) -> dict[str, Any]:
        client = self._pool.get(nim)
        return await retry_async(lambda: client.send_private_message(receiver_id, message, nim, password), attempts=1, base_delay=1.0)

    async def evict_idle(self) -> int:
        return await self._pool.evict_idle()

    async def close(self) -> None:
        await self._pool.close()


pooled_elearning_client = PooledElearningClient()

def extract_clean_token(raw_input: Optional[str]) -> Optional[str]:
    """Ekstraksi token terenkripsi Laravel (selalu diawali 'eyJ...') dari token murni, URL path, atau URL absolut."""
    if not raw_input or not isinstance(raw_input, str):
        return None
    s = raw_input.strip()
    m = re.search(r"(eyJ[A-Za-z0-9+/=_-]+)", s)
    if m:
        return m.group(1).rstrip("/")
    for prefix in ("https://elearning.bsi.ac.id", "http://elearning.bsi.ac.id"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    cleaned = s.strip("/").split("/")[-1]
    return cleaned if cleaned else None

# API Routes

_ELEARNING_STATS_SEEN_MAX = 2048
_elearning_stats_seen: OrderedDict[tuple[str, str, int, Optional[str], Optional[str]], None] = OrderedDict()
_elearning_program_known: OrderedDict[str, None] = OrderedDict()
_elearning_program_inflight: set[str] = set()
_elearning_bg_tasks: set[asyncio.Task] = set()


def _remember_program_known(nim: str) -> None:
    _elearning_program_known[nim] = None
    _elearning_program_known.move_to_end(nim)
    if len(_elearning_program_known) > _ELEARNING_STATS_SEEN_MAX:
        _elearning_program_known.popitem(last=False)


def _first_absen_token(courses: Any) -> Optional[str]:
    """Pilih token_absen pertama yang valid (utamakan kelas non-gabung)."""
    if not isinstance(courses, list):
        return None
    ordered = sorted(
        (c for c in courses if isinstance(c, dict)),
        key=lambda c: bool(c.get("kode_gabung")),
    )
    for course in ordered:
        token = extract_clean_token(course.get("token_absen"))
        if token:
            return token
    return None


async def _record_elearning_stats(
    nim: str,
    *,
    branch: Optional[str] = None,
    program: Optional[str] = None,
) -> None:
    """Catat cabang & prodi resmi dari halaman MyBest ke stats anonim sekali per kombinasi/hari."""
    if not nim or (not branch and not program):
        return
    try:
        from app.stats import record_profile

        day = datetime.now(timezone.utc).date().isoformat()
        key = (day, nim, id(record_profile), branch, program)
        if key in _elearning_stats_seen:
            _elearning_stats_seen.move_to_end(key)
            return
        _elearning_stats_seen[key] = None
        if len(_elearning_stats_seen) > _ELEARNING_STATS_SEEN_MAX:
            _elearning_stats_seen.popitem(last=False)
        await record_profile(nim, branch, program)
    except Exception:
        pass


async def _record_stats_from_courses(nim: str, courses: Any) -> None:
    if not isinstance(courses, list):
        return
    branch = extract_branch_from_courses(courses)
    await _record_elearning_stats(nim, branch=branch)


async def _record_stats_from_presence(nim: str, data: Any) -> None:
    if not isinstance(data, dict):
        return
    branch = extract_branch_from_kelas(data.get("kelas"))
    prodi = (data.get("prodi") or "").strip() or None
    await _record_elearning_stats(nim, branch=branch, program=prodi)
    if prodi:
        _remember_program_known(nim)


async def _probe_program_stats(nim: str, password: str, courses: list[dict[str, Any]]) -> None:
    """Ambil prodi sekali di latar belakang dari halaman /absen-mhs/{token} bila belum tercatat."""
    try:
        from app.stats import has_profile_attr

        already = await has_profile_attr(nim, "program")
        if already is True:
            _remember_program_known(nim)
            return
        if already is None:
            return

        token = _first_absen_token(courses)
        if not token:
            return

        html = await pooled_elearning_client.fetch_page(f"/absen-mhs/{token}", nim, password)
        kelas, prodi = _extract_absen_profile_fields(Adaptor(html))
        branch = extract_branch_from_courses(courses) or extract_branch_from_kelas(kelas)
        if branch or prodi:
            await _record_elearning_stats(nim, branch=branch, program=prodi)
        if prodi:
            _remember_program_known(nim)
    except Exception as exc:
        logger.debug("Probe prodi MyBest gagal: %s", exc)
    finally:
        _elearning_program_inflight.discard(nim)


def _schedule_program_stats_probe(nim: str, password: str, courses: Any) -> None:
    """Jadwalkan probe prodi non-blocking sekali per NIM agar /courses tidak melambat."""
    if not nim or not password or not isinstance(courses, list):
        return
    if nim in _elearning_program_known or nim in _elearning_program_inflight:
        return
    if not _first_absen_token(courses):
        return
    _elearning_program_inflight.add(nim)
    task = asyncio.create_task(_probe_program_stats(nim, password, courses))
    _elearning_bg_tasks.add(task)
    task.add_done_callback(_elearning_bg_tasks.discard)


async def _cached_courses_response(nim: str, password: str) -> dict[str, Any]:
    res = await cached_endpoint(
        module="elearning",
        # Versi kunci dinaikkan saat bentuk hasil parser berubah. Entri lama
        # (mis. tanpa field `kampus`) tidak boleh menghalangi atribusi cabang.
        name="courses-v3",
        fetch=lambda: pooled_elearning_client.fetch_page("/sch", nim, password),
        parse=_parse_and_record_courses,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"nim": nim},
    )
    courses = res.get("data")
    await _record_stats_from_courses(nim, courses)
    _schedule_program_stats_probe(nim, password, courses)
    return res


@router.get("/courses")
async def get_courses(creds: tuple[str, str] = Depends(require_elearning_creds)):
    nim, password = creds
    return await _cached_courses_response(nim, password)


@router.get("/schedule")
async def get_schedule(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Jadwal perkuliahan mingguan dari Elearning MyBest (alternatif /v1/studentv2/schedule)."""
    nim, password = creds
    return await _cached_courses_response(nim, password)

def _parse_and_record_courses(html: str) -> list[dict[str, Any]]:
    """Parse jadwal lalu catat jadwal mengajar dosennya (anonim) untuk profil dosen.

    Hanya dipanggil pada fetch baru dari MyBest (bukan saat dilayani dari cache).
    """
    courses = parse_courses(html)
    try:
        from app.teaching_db import record_courses

        record_courses(courses)
    except Exception as exc:  # peta mengajar hanya bonus; jadwal mahasiswa tetap dikirim
        logger.warning("record teaching sessions gagal: %s", exc)
    return courses

@router.get("/assignments")
async def get_assignments(
    token: Optional[str] = Query(default=None, description="Token terenkripsi mata kuliah dari /courses (diawali 'eyJ...')"),
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    nim, password = creds
    clean_token = extract_clean_token(token)

    if not clean_token:
        all_key = cache.make_key("elearning", "assignments", nim=nim, token="all")
        gate = asyncio.Semaphore(_ASSIGNMENT_FETCH_CONCURRENCY)

        async def _fetch_for(course: dict[str, Any]) -> Optional[dict[str, list[dict[str, Any]]]]:
            """Tugas satu mata kuliah. None bila gagal setelah retry (bukan "tidak ada tugas")."""
            t = course.get("token_assignment")
            if not t:
                return {"tasks": [], "submissions": []}
            clean_t = extract_clean_token(t) or t
            for attempt in range(_ASSIGNMENT_FETCH_ATTEMPTS):
                try:
                    async with gate:
                        html = await pooled_elearning_client.fetch_page(f"/assignment/{clean_t}", nim, password)
                    parsed = parse_assignments(html)
                except Exception as exc:
                    logger.warning(
                        "assignment fetch failed course=%s attempt=%d: %s", course.get("kode"), attempt + 1, exc
                    )
                    if attempt + 1 < _ASSIGNMENT_FETCH_ATTEMPTS:
                        await asyncio.sleep(0.4 * (attempt + 1))
                    continue
                for item in parsed.get("tasks", []) + parsed.get("submissions", []):
                    item.setdefault("kode", course.get("kode") or "")
                    item["mata_kuliah"] = course.get("nama") or ""
                return parsed
            return None

        async def _fetch_all_assignments():
            courses_res = await get_courses(creds)
            courses = courses_res["data"]
            jobs = [asyncio.create_task(_fetch_for(c)) for c in courses]
            done, pending = await asyncio.wait(jobs, timeout=_ASSIGNMENTS_BUDGET_SECONDS) if jobs else (set(), set())
            for job in pending:
                # ponytail: fetch sinkron di thread tetap jalan sampai selesai; hasilnya saja yang dibuang.
                job.cancel()
            if pending:
                logger.warning("assignments budget %.0fs habis: %d matkul belum selesai", _ASSIGNMENTS_BUDGET_SECONDS, len(pending))
            results = [job.result() if job in done else None for job in jobs]

            tasks_list: list[dict[str, Any]] = []
            submissions_list: list[dict[str, Any]] = []
            failed: list[dict[str, Any]] = []
            for course, result in zip(courses, results):
                if result is None:
                    failed.append(course)
                    continue
                tasks_list.extend(result.get("tasks", []))
                submissions_list.extend(result.get("submissions", []))

            if failed:
                # Mata kuliah yang gagal diambil: pakai data terakhir yang berhasil bila ada.
                previous = await cache.get_lgg(all_key)
                previous_data = previous[0] if previous and isinstance(previous[0], dict) else {}
                failed_codes = {c.get("kode") or "" for c in failed}
                failed_names = {c.get("nama") or "" for c in failed}

                def belongs(item: dict[str, Any]) -> bool:
                    return (item.get("kode") or "") in failed_codes or (item.get("mata_kuliah") or "") in failed_names

                tasks_list.extend(i for i in previous_data.get("tasks", []) if belongs(i))
                submissions_list.extend(i for i in previous_data.get("submissions", []) if belongs(i))

            return {
                # courses_count dipakai should_cache: daftar kosong karena get_courses
                # gagal sesaat TIDAK boleh ter-cache 10 menit (kelihatan seperti tugas hilang).
                "courses_count": len(courses),
                "tasks": tasks_list,
                "submissions": submissions_list,
                "failed_courses": [c.get("nama") or c.get("kode") or "" for c in failed],
            }

        return await cached_endpoint(
            module="elearning",
            name="assignments",
            fetch=_fetch_all_assignments,
            parse=lambda data: data,
            ttl=settings.TTL_ASSIGNMENTS,
            cache_params={"nim": nim, "token": "all"},
            # Daftar kosong karena /courses gagal sesaat tidak boleh di-cache. Hasil parsial (sebagian
            # mapel gagal) tetap di-cache singkat supaya halaman Tugas tidak men-scrape ulang semua
            # mapel di setiap kunjungan; mapel yang gagal sudah diisi dari data terakhir.
            should_cache=lambda data: data.get("courses_count", 1) > 0,
            ttl_for=lambda data: _ASSIGNMENTS_PARTIAL_TTL if data.get("failed_courses") else settings.TTL_ASSIGNMENTS,
        )

    return await cached_endpoint(
        module="elearning",
        name="assignments",
        fetch=lambda: pooled_elearning_client.fetch_page(f"/assignment/{clean_token}", nim, password),
        parse=parse_assignments,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"token": clean_token, "nim": nim},
    )

_ABSEN_PATH_PATTERN = r"^absen[a-z0-9-]{0,40}$"


@router.get("/presence")
async def get_presence(
    token: Optional[str] = Query(default=None, description="Token terenkripsi presensi mata kuliah dari /courses (diawali 'eyJ...')"),
    path: str = Query(default="absen-mhs", pattern=_ABSEN_PATH_PATTERN, description="Halaman absen MyBest: 'absen-mhs' (reguler) atau path absen kuliah pengganti dari /makeups."),
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    nim, password = creds
    clean_token = extract_clean_token(token)
    absen_path = path.lower()

    if not clean_token:
        courses_res = await get_courses(creds)
        courses = courses_res["data"]
        first_token = None
        for c in courses:
            t = extract_clean_token(c.get("token_absen"))
            if t:
                first_token = t
                break
        if not first_token:
            return success_response(data={}, cached=False)
        clean_token = first_token

    async def _fetch_presence():
        html = await pooled_elearning_client.fetch_page(f"/{absen_path}/{clean_token}", nim, password)
        presence = parse_presence(html)

        # Ambil riwayat presensi lengkap via DataTables AJAX (/rekap-side/{token}).
        # Rekap jarang berubah, jadi disimpan 30 detik: polling status sesi tiap beberapa detik
        # hanya memukul MyBest dengan satu request (halaman absen), bukan dua.
        m = re.findall(r"rekap-side/([^\"'\s]+)", html)
        rekap_tok = extract_clean_token(m[0]) if m else clean_token
        rekap_key = cache.make_key("elearning", "presence_rekap", nim=nim, token=clean_token)
        records = await cache.get_fresh(rekap_key)
        if records is None:
            try:
                rekap_raw = await pooled_elearning_client.fetch_page(f"/rekap-side/{rekap_tok}", nim, password)
                records = parse_presence_rekap(rekap_raw)
                if records:
                    await cache.set(rekap_key, records, ttl=_PRESENCE_REKAP_TTL)
            except Exception as err:
                logger.warning("Gagal fetch rekap-side presence: %s", err)
                records = None
        if records:
            presence["riwayat"] = records
            presence["total_kehadiran"] = len(records)
        return annotate_presence(presence)

    res = await cached_endpoint(
        module="elearning",
        name="presence",
        fetch=_fetch_presence,
        parse=lambda data: data,
        ttl=settings.TTL_PRESENCE,
        cache_params={"token": clean_token, "nim": nim} if absen_path == "absen-mhs" else {"token": clean_token, "nim": nim, "absen": absen_path},
        allow_stale=False,
    )
    await _record_stats_from_presence(nim, res.get("data"))
    return res

@router.get("/materials")
async def get_materials(
    token: Optional[str] = Query(default=None, description="Token terenkripsi bahan ajar mata kuliah dari /courses (diawali 'eyJ...')"),
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    nim, password = creds
    clean_token = extract_clean_token(token)

    if not clean_token:
        courses_res = await get_courses(creds)
        courses = courses_res["data"]
        first_token = None
        for c in courses:
            t = extract_clean_token(c.get("token_learning"))
            if t:
                first_token = t
                break
        if not first_token:
            return success_response(data=[], cached=False)
        clean_token = first_token

    return await cached_endpoint(
        module="elearning",
        name="materials",
        fetch=lambda: pooled_elearning_client.fetch_page(f"/learning/{clean_token}", nim, password),
        parse=parse_materials,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"token": clean_token, "nim": nim},
    )

def _quiz_cache_ttl(quizzes: list[dict[str, Any]]) -> int:
    """Status quiz berubah tepat saat jendela ujian dibuka; jangan cache 10 menit."""
    if any(q.get("status") in ("aktif", "menunggu") for q in quizzes or []):
        return 30
    return settings.TTL_ASSIGNMENTS


@router.get("/quiz")
async def get_quiz(creds: tuple[str, str] = Depends(require_elearning_creds)):
    nim, password = creds
    return await cached_endpoint(
        module="elearning",
        name="quiz",
        fetch=lambda: pooled_elearning_client.fetch_page("/exercise", nim, password),
        parse=parse_quiz,
        ttl=settings.TTL_ASSIGNMENTS,
        ttl_for=_quiz_cache_ttl,
        allow_stale=False,
        cache_params={"nim": nim},
    )


# Ujian Semester (ujiankampusa.bsi.ac.id via SSO /halaman-ujian)

async def fetch_exam_server_time(nim: str, password: str) -> dict[str, Any]:
    """Jam server resmi portal ujian untuk koreksi hitung mundur/status."""
    raw = await pooled_elearning_client.fetch_cross_host(
        "https://ujiankampusa.bsi.ac.id/get-server-time", nim, password
    )
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="EXAM_SERVER_TIME_FAILED",
                message="Respons jam server ujian tidak valid.",
                module="elearning",
            ),
        ) from exc
    if not isinstance(payload, dict) or payload.get("server_time") is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="EXAM_SERVER_TIME_FAILED",
                message="Jam server ujian tidak tersedia.",
                module="elearning",
            ),
        )
    server_time = payload.get("server_time")
    server_time_ms = payload.get("server_time_ms")
    if server_time_ms is None and isinstance(server_time, (int, float)):
        server_time_ms = int(server_time * 1000)
    return {"server_time": server_time, "server_time_ms": server_time_ms}


async def fetch_exam_schedule(nim: str, password: str, exam_type: str) -> str:
    """SSO ke ujiankampusa lalu ambil halaman /jadwal/{token} untuk satu jenis ujian."""
    dash = await pooled_elearning_client.fetch_page("/halaman-ujian", nim, password)
    types = parse_exam_types(dash)
    token = next((t["token"] for t in types["types"] if t["key"] == exam_type), None)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error_response(
                code="EXAM_TYPE_NOT_FOUND",
                message=f"Jenis ujian '{exam_type}' tidak tersedia.",
                module="elearning",
            ),
        )
    return await pooled_elearning_client.fetch_cross_host(
        f"https://ujiankampusa.bsi.ac.id/jadwal/{token}", nim, password
    )


@router.get("/exams")
async def get_exams(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Daftar jenis ujian semester yang tersedia (token SSO dipakai internal saja)."""
    nim, password = creds
    res = await cached_endpoint(
        module="elearning",
        name="exams",
        fetch=lambda: pooled_elearning_client.fetch_page("/halaman-ujian", nim, password),
        parse=parse_exam_types,
        ttl=120,  # token encrypted berumur pendek: jangan disajikan basi
        cache_params={"nim": nim},
    )
    # Token SSO internal: klien cukup tahu key, label, dan deskripsi untuk memilih jenis.
    res["data"]["types"] = [
        {"key": t["key"], "label": t["label"], "description": t.get("description")}
        for t in res["data"]["types"]
    ]
    return res


@router.get("/exams/dashboard")
async def get_exam_dashboard(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Ringkasan dashboard ujian: identitas, kelas, jenis ujian, dan agenda hari ini."""
    nim, password = creds
    res = await cached_endpoint(
        module="elearning",
        name="exam_dashboard",
        fetch=lambda: pooled_elearning_client.fetch_page("/halaman-ujian", nim, password),
        parse=parse_exam_dashboard,
        ttl=60,
        cache_params={"nim": nim},
    )
    res["data"]["types"] = [
        {"key": t["key"], "label": t["label"], "description": t.get("description")}
        for t in res["data"]["types"]
    ]
    return res


@router.get("/exams/server-time")
async def get_exam_server_time(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Jam server resmi ujiankampusa untuk sinkronisasi waktu ujian."""
    nim, password = creds

    async def _offset() -> dict[str, int]:
        data = await fetch_exam_server_time(nim, password)
        if data["server_time_ms"] is None:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="EXAM_SERVER_TIME_FAILED",
                    message="Jam server ujian tidak tersedia.",
                    module="elearning",
                ),
            )
        return {"offset_ms": int(data["server_time_ms"]) - int(time.time() * 1000)}

    # Cache selisih jam (bukan jam itu sendiri): hemat 2 request kampus per
    # panggilan, tapi jam yang dikembalikan tetap segar.
    res = await cached_endpoint(
        module="elearning",
        name="exam_server_time",
        fetch=_offset,
        parse=lambda d: d,
        ttl=30,
        cache_params={"nim": nim},
        allow_stale=False,
    )
    server_time_ms = int(time.time() * 1000) + int(res["data"]["offset_ms"])
    return success_response(data={"server_time": server_time_ms // 1000, "server_time_ms": server_time_ms})


@router.get("/exams/schedule")
async def get_exam_schedule_query(
    type: str = Query(
        "uts",
        pattern=r"^(latihan|uts|uas|uts-pengganti|uas-pengganti|her|her-pengganti|her-khusus)$",
        description="Jenis ujian: latihan, uts, uas, uts-pengganti, uas-pengganti, her, her-pengganti, her-khusus (default: uts)",
    ),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Jadwal ujian semester dari ujiankampusa via query param ?type=uts."""
    return await get_exam_schedule(exam_type=type, creds=creds)


@router.get("/exams/{exam_type}")
async def get_exam_schedule(
    exam_type: str = Path(pattern=r"^(latihan|uts|uas|uts-pengganti|uas-pengganti|her|her-pengganti|her-khusus)$"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Jadwal ujian satu jenis dari ujiankampusa (kartu muncul saat ada jadwal)."""
    nim, password = creds
    return await cached_endpoint(
        module="elearning",
        name="exam_schedule",
        fetch=lambda: fetch_exam_schedule(nim, password, exam_type),
        parse=parse_exam_schedule,
        ttl=60,
        cache_params={"nim": nim, "type": exam_type},
    )


@router.get("/exams/proof/download")
async def download_exam_proof(
    request: Request,
    token: str = Query(..., description="Token encrypted bukti ujian dari jadwal ujian"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Download PDF bukti ujian resmi dari ujiankampusa.bsi.ac.id/cetak-ujian-pdf/{token}."""
    clean_token = extract_clean_token(token) or token.strip("/")
    if not re.fullmatch(r"[A-Za-z0-9+/=_-]+", clean_token or ""):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(code="VALIDATION_ERROR", message="Token bukti ujian tidak valid", module="elearning"),
        )
    nim, password = creds
    target_url = f"https://ujiankampusa.bsi.ac.id/cetak-ujian-pdf/{clean_token}"

    async def _fetch():
        client = pooled_elearning_client._pool.get(nim)

        def _do_fetch():
            client.fetch_page("/halaman-ujian", nim, password)  # SSO session handshake
            resp = client.get_client().get(target_url)
            if resp.status_code != 200:
                # Coba fallback ke elearning.bsi.ac.id (kuis mingguan reguler)
                el_url = f"https://elearning.bsi.ac.id/cetak-ujian-pdf/{clean_token}"
                resp_el = client.get_client().get(el_url)
                if resp_el.status_code == 200:
                    return resp_el
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=error_response(
                        code="DOWNLOAD_FAILED",
                        message=f"Gagal mengunduh berkas bukti ujian (status {resp.status_code})",
                        module="elearning",
                    ),
                )
            return resp

        resp = await retry_async(_do_fetch, attempts=2, base_delay=1.0)
        content_type = resp.headers.get("content-type", "application/pdf")
        filename = f"Bukti_Ujian_{clean_token[:12]}.pdf"
        return Response(
            content=resp.content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(len(resp.content)),
            },
        )

    key = f"exam_proof:{nim}:{clean_token}"
    return await serve_cached(request, key, _fetch)


# Router Alias: /v1/ujian (ujiankampusa.bsi.ac.id/jadwal)

ujian_router = APIRouter(prefix="/v1/ujian", tags=["Ujian Online (ujiankampusa)"])


@ujian_router.get("/types")
async def get_ujian_types_alias(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Daftar jenis ujian online semester yang tersedia di portal ujiankampusa."""
    return await get_exams(creds=creds)


@ujian_router.get("/dashboard")
async def get_ujian_dashboard_alias(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Ringkasan dashboard Ujian Online Kampus A."""
    return await get_exam_dashboard(creds=creds)


@ujian_router.get("/server-time")
async def get_ujian_server_time_alias(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Jam server resmi Ujian Online Kampus A."""
    return await get_exam_server_time(creds=creds)


@ujian_router.get("/jadwal")
async def get_ujian_jadwal_alias(
    type: str = Query(
        "uts",
        pattern=r"^(latihan|uts|uas|uts-pengganti|uas-pengganti|her|her-pengganti|her-khusus)$",
        description="Jenis ujian (default: uts)",
    ),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Jadwal ujian online resmi dari ujiankampusa.bsi.ac.id/jadwal."""
    return await get_exam_schedule(exam_type=type, creds=creds)


@ujian_router.get("/cetak-pdf")
async def get_ujian_pdf_alias(
    request: Request,
    token: str = Query(..., description="Token encrypted bukti ujian dari jadwal ujian"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Unduh PDF bukti ujian resmi dari portal ujiankampusa."""
    return await download_exam_proof(request=request, token=token, creds=creds)

# Rekap Nilai Tugas & Kuis (Per Pertemuan)

async def _build_grades(
    nim: str,
    password: str,
    token: Optional[str],
) -> dict[str, Any]:
    """Kumpulkan submissions (opsional per-token) + daftar kuis, lalu rekap.

    Tanpa token: submissions digabung dari seluruh mata kuliah aktif
    (halaman /assignment/{token_assignment} per kursus dari /sch).
    """
    quiz_res = await get_quiz((nim, password))
    quizzes = quiz_res["data"]

    if token:
        assignment_res = await get_assignments(token=token, creds=(nim, password))
        submissions = assignment_res["data"]["submissions"]
    else:
        assignment_res = await get_assignments(token=None, creds=(nim, password))
        submissions = assignment_res["data"]["submissions"]

    return summarize_grades(submissions, quizzes)


@router.get("/grades")
async def get_grades(
    token: Optional[str] = Query(default=None, pattern=r"^[A-Za-z0-9+/=_-]+$", description="Encrypted course token from /courses (opsional, tanpa token = semua matkul)"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Rekap nilai tugas & kuis seluruh mata kuliah aktif, per pertemuan."""
    nim, password = creds
    clean_token = token if isinstance(token, str) else None

    return await cached_endpoint(
        module="elearning",
        name="grades",
        fetch=lambda: _build_grades(nim, password, clean_token),
        parse=lambda data: data,
        ttl=settings.TTL_GRADES,
        cache_params={"nim": nim, "token": clean_token or "all"},
    )


@router.get("/courses/{course_id}/grades")
async def get_course_grades(
    course_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]+$", max_length=64, description="ID / kode mata kuliah"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Rekap nilai tugas & kuis satu mata kuliah (id dari /v1/elearning/courses)."""
    nim, password = creds

    courses_res = await get_courses(creds)
    courses = courses_res["data"]
    course = next((c for c in courses if c.get("id") == course_id or c.get("kode") == course_id), None)
    if course is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=error_response(
                code="COURSE_NOT_FOUND",
                message=f"Mata kuliah dengan id '{course_id}' tidak ditemukan di daftar kursus aktif",
                module="elearning",
            ),
        )

    token = course.get("token_assignment")
    if not token:
        return success_response(data=summarize_grades([], []), cached=False)

    return await cached_endpoint(
        module="elearning",
        name="course_grades",
        fetch=lambda: _build_grades(nim, password, token),
        parse=lambda data: data,
        ttl=settings.TTL_GRADES,
        cache_params={"nim": nim, "course_id": course_id},
    )

# Write Operations & Interactive Quiz

async def invalidate_elearning_user_cache(nim: str, token: Optional[str] = None, absen_path: str = "absen-mhs") -> None:
    """Invalidasi cache elearning khusus untuk NIM ini tanpa mengganggu mahasiswa lain."""
    from app.cache import cache
    try:
        keys_to_del = [
            f"{cache.make_key('elearning', 'courses-v3', nim=nim)}:fresh",
            f"{cache.make_key('elearning', 'courses-v3', nim=nim)}:lgg",
            f"{cache.make_key('elearning', 'assignments', nim=nim, token='all')}:fresh",
            f"{cache.make_key('elearning', 'assignments', nim=nim, token='all')}:lgg",
            f"{cache.make_key('elearning', 'grades', nim=nim, token='all')}:fresh",
            f"{cache.make_key('elearning', 'grades', nim=nim, token='all')}:lgg",
            # Key dashboard memakai nim saja (tanpa token), beda dari endpoint GET.
            # Tanpa entri ini dashboard tetap basi sampai TTL 600 detik setelah submit.
            f"{cache.make_key('elearning', 'assignments', nim=nim)}:fresh",
            f"{cache.make_key('elearning', 'assignments', nim=nim)}:lgg",
            f"{cache.make_key('elearning', 'quiz', nim=nim)}:fresh",
            f"{cache.make_key('elearning', 'quiz', nim=nim)}:lgg",
            f"{cache.make_key('elearning', 'makeups', nim=nim)}:fresh",
            f"{cache.make_key('elearning', 'makeups', nim=nim)}:lgg",
            f"{cache.make_key('elearning', 'profile', nim=nim)}:fresh",
            f"{cache.make_key('elearning', 'profile', nim=nim)}:lgg",
        ]
        if token:
            for endpoint in ("presence", "presence_rekap", "assignments", "materials", "discussions", "discussion_comments", "grades"):
                keys_to_del.extend([
                    f"{cache.make_key('elearning', endpoint, nim=nim, token=token)}:fresh",
                    f"{cache.make_key('elearning', endpoint, nim=nim, token=token)}:lgg",
                ])
        if token and absen_path != "absen-mhs":
            keys_to_del.extend([
                f"{cache.make_key('elearning', 'presence', nim=nim, token=token, absen=absen_path)}:fresh",
                f"{cache.make_key('elearning', 'presence', nim=nim, token=token, absen=absen_path)}:lgg",
            ])
        client = await cache.get_client()
        await client.delete(*keys_to_del)
    except Exception as exc:
        logger.warning("Gagal membersihkan cache elearning untuk NIM %s: %s", nim, exc)


def _extract_presence_error(html: str) -> Optional[str]:
    """Ambil pesan error/validasi Laravel & SweetAlert flash dari respons presensi MyBest."""
    if not html or "<" not in html:
        return None
    page = Adaptor(html)
    for selector, attr in ((".flash-error", "data-flasherror"), (".flash-jam", "data-flashjam")):
        for node in page.css(selector):
            val = " ".join((node.attrib.get(attr) or "").split()).strip()
            if val:
                return val[:200]
    for selector in (".alert-danger", ".invalid-feedback", ".error-message"):
        nodes = page.css(selector)
        for node in nodes:
            text = " ".join(node.get_all_text().split()).strip()
            if text:
                return text[:200]
    return None


def _extract_presence_flash_success(html: str) -> Optional[str]:
    """Ambil pesan sukses SweetAlert flash (.flash-tambah[data-flashdata]) dari respons MyBest."""
    if not html or "<" not in html:
        return None
    page = Adaptor(html)
    for node in page.css(".flash-tambah"):
        val = " ".join((node.attrib.get("data-flashdata") or "").split()).strip()
        if val:
            return val[:200]
    return None


async def submit_presence(
    nim: str, password: str, token: Optional[str] = None, absen_path: str = "absen-mhs"
) -> dict[str, Any]:
    """Eksekusi presensi (pencet tombol absen) pada sesi kuliah yang aktif."""
    target_token = token
    info = None

    if not target_token:
        courses_res = await get_courses((nim, password))
        courses = courses_res.get("data") or []
        for c in courses:
            t = c.get("token_absen")
            if not t:
                continue
            try:
                h = await pooled_elearning_client.fetch_page(f"/absen-mhs/{t}", nim, password)
                st = inspect_session_status(h)
                if st["can_submit"]:
                    target_token = t
                    info = st
                    break
            except Exception:
                continue

        if not target_token or not info:
            logger.info("submit_presence skipped: no active session (path=%s)", absen_path)
            return {
                "success": False,
                "status": "Tidak Ada Sesi Aktif",
                "message": "Tidak ditemukan sesi mata kuliah yang sedang membuka presensi saat ini.",
            }
    else:
        html = await pooled_elearning_client.fetch_page(f"/{absen_path}/{target_token}", nim, password)
        info = inspect_session_status(html)

    await _record_stats_from_presence(nim, info)

    if not info["can_submit"]:
        logger.info(
            "submit_presence blocked: can_submit=False path=%s status=%s course=%s",
            absen_path,
            info.get("status_raw"),
            info.get("matakuliah"),
        )
        return {
            "success": False,
            "status": info["status_raw"],
            "matakuliah": info["matakuliah"],
            "dosen": info["dosen"],
            "message": f"Presensi tidak dapat dilakukan karena status sesi: {info['status_raw']}",
        }

    action_url = info.get("form_action") or f"/{absen_path}/{target_token}"
    submitted_dedicated_absen = "komentar-mhs" not in action_url
    inputs = dict(info.get("form_inputs") or {})
    if "komentar-mhs" in action_url:
        # Force nilai=1 (Pengajaran Sesuai) & isi komentar default non-kosong agar
        # validasi Laravel /komentar-mhs tidak menolak payload kosong secara diam-diam.
        inputs["nilai"] = "1"
        if not (inputs.get("komentar") or "").strip():
            inputs["komentar"] = "Pengajaran sesuai."
    try:
        resp = await pooled_elearning_client.post_page(action_url, nim, password, data=inputs)
        status_code = getattr(resp, "status_code", 200)
        headers = getattr(resp, "headers", {})
        loc = str(headers.get("location", "") if hasattr(headers, "get") else "")
        if status_code not in (200, 302) or is_logged_out_response(resp) or "/login" in loc:
            logger.warning(
                "submit_presence rejected: path=%s action=%s status=%s loc=%s course=%s",
                absen_path,
                action_url,
                status_code,
                loc,
                info.get("matakuliah"),
            )
            return {
                "success": False,
                "status": "ERROR",
                "message": "Gagal mencatat presensi: sesi MyBest kedaluwarsa atau upstream menolak.",
            }

        # Verifikasi pasca-submit: pada 302 (Laravel PRG) muat ulang halaman absen untuk
        # memastikan MyBest benar-benar menerima kehadiran dan bukan redirect validasi gagal.
        verify_html = getattr(resp, "text", "") or ""
        if status_code == 302:
            verify_html = await pooled_elearning_client.fetch_page(
                f"/{absen_path}/{target_token}", nim, password
            )

        upstream_err = _extract_presence_error(verify_html)
        if upstream_err:
            logger.warning(
                "submit_presence upstream error: path=%s action=%s status=%s err=%s course=%s",
                absen_path,
                action_url,
                status_code,
                upstream_err,
                info.get("matakuliah"),
            )
            return {
                "success": False,
                "status": "REJECTED",
                "matakuliah": info["matakuliah"],
                "dosen": info["dosen"],
                "message": f"Presensi ditolak MyBest: {upstream_err}",
            }

        if verify_html and "<" in verify_html:
            flash_ok = _extract_presence_flash_success(verify_html)
            after_status = inspect_session_status(verify_html)
            after_action = after_status.get("form_action") or ""
            transitioned_to_feedback = submitted_dedicated_absen and "komentar-mhs" in after_action
            if not flash_ok and not transitioned_to_feedback and after_status["can_submit"]:
                after_presence = annotate_presence(parse_presence(verify_html))
                if not after_presence["present_today"]:
                    # MyBest 2026 mengisi tabel #myTable lewat DataTables AJAX /rekap-side/{token};
                    # cek langsung sebelum menandai UNVERIFIED agar tidak false-negative.
                    m = re.findall(r"rekap-side/([^\"'\s]+)", verify_html)
                    rekap_tok = extract_clean_token(m[0]) if m else target_token
                    try:
                        rekap_raw = await pooled_elearning_client.fetch_page(
                            f"/rekap-side/{rekap_tok}", nim, password
                        )
                        rekap_records = parse_presence_rekap(rekap_raw)
                        if rekap_records:
                            after_presence["riwayat"] = rekap_records
                            after_presence["total_kehadiran"] = len(rekap_records)
                            after_presence = annotate_presence(after_presence)
                    except Exception as rekap_err:
                        logger.debug("Fallback verifikasi rekap-side gagal: %s", rekap_err)
                if not after_presence["present_today"]:
                    await invalidate_elearning_user_cache(nim, target_token, absen_path)
                    logger.warning(
                        "submit_presence unverified: form still open after POST path=%s action=%s after_action=%s status=%s loc=%s course=%s",
                        absen_path,
                        action_url,
                        after_action,
                        status_code,
                        loc,
                        info.get("matakuliah"),
                    )
                    return {
                        "success": False,
                        "status": "UNVERIFIED",
                        "matakuliah": info["matakuliah"],
                        "dosen": info["dosen"],
                        "message": "MyBest belum mencatat kehadiran (form presensi masih terbuka). Coba ulangi atau cek langsung di MyBest.",
                    }
        await invalidate_elearning_user_cache(nim, target_token, absen_path)
        logger.info(
            "submit_presence ok: path=%s action=%s status=%s course=%s",
            absen_path,
            action_url,
            status_code,
            info.get("matakuliah"),
        )

        return {
            "success": True,
            "status": "Hadir",
            "matakuliah": info["matakuliah"],
            "dosen": info["dosen"],
            "ruang": info["ruang"],
            "message": f"Presensi mata kuliah {info['matakuliah']} berhasil dicatat.",
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Error saat submit presence: %s", exc)
        return {
            "success": False,
            "status": "ERROR",
            "message": "Gagal mengirim presensi ke upstream. Silakan coba beberapa saat lagi.",
        }

async def submit_teaching_feedback(
    nim: str,
    password: str,
    token: str,
    nilai: bool,
    komentar: str,
    absen_path: str = "absen-mhs",
) -> dict[str, Any]:
    """Kirim komentar pengajaran dosen lewat form `/komentar-mhs` MyBest.

    Form yang sama dipakai saat absen, jadi field hidden aslinya tetap
    dikirim agar kehadiran tercatat bersama komentar.
    """
    clean_token = extract_clean_token(token) or token.strip("/")
    html = await pooled_elearning_client.fetch_page(f"/{absen_path}/{clean_token}", nim, password)
    form = parse_feedback_form(html)
    if not form["available"]:
        return {
            "success": False,
            "status": "FORM_NOT_FOUND",
            "message": "Form komentar pengajaran tidak tersedia untuk sesi ini.",
        }

    payload = dict(form["inputs"])
    payload["nilai"] = "1" if nilai else "0"
    payload["komentar"] = komentar.strip()
    try:
        resp = await pooled_elearning_client.post_page(form["action"], nim, password, data=payload)
        status_code = getattr(resp, "status_code", 200)
        headers = getattr(resp, "headers", {}) or {}
        loc = str(headers.get("location", "") if hasattr(headers, "get") else "")
        if status_code not in (200, 302) or is_logged_out_response(resp) or "/login" in loc:
            return {
                "success": False,
                "status": "ERROR",
                "message": "Gagal mengirim komentar: sesi MyBest kedaluwarsa atau upstream menolak.",
            }
        await invalidate_elearning_user_cache(nim, clean_token, absen_path)
        return {
            "success": True,
            "status": "Terkirim",
            "nilai": "Sesuai" if nilai else "Tidak Sesuai",
            "message": "Komentar pengajaran berhasil dikirim.",
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Error saat submit komentar pengajaran: %s", exc)
        return {
            "success": False,
            "status": "ERROR",
            "message": "Gagal mengirim komentar ke upstream. Silakan coba beberapa saat lagi.",
        }


async def submit_questionnaire(
    nim: str,
    password: str,
    token: str,
    answers: dict[str, Any],
    komentar: Optional[str] = None,
    absen_path: str = "absen-mhs",
) -> dict[str, Any]:
    """Kirim kuesioner persepsi mahasiswa (`/store/kuisoner-mpd`) di halaman absen.

    MyBest 2026 mewajibkan kuesioner ini sebelum presensi ("Anda harus mengisi
    kuesioner terlebih dahulu sebelum presensi"). Field profil readonly dan
    _token diambil ulang dari form server supaya payload persis seperti browser.
    """
    clean_token = extract_clean_token(token) or token.strip("/")
    html = await pooled_elearning_client.fetch_page(f"/{absen_path}/{clean_token}", nim, password)
    form = parse_questionnaire_form(html)
    if not form["available"]:
        logger.warning("submit_questionnaire form_not_found absen_path=%s", absen_path)
        return {
            "success": False,
            "status": "FORM_NOT_FOUND",
            "message": "Form kuesioner tidak tersedia untuk sesi ini.",
        }

    normalized: dict[str, Any] = {}
    for key, value in (answers or {}).items():
        code = _kuesioner_code(str(key))
        if code:
            normalized[code] = value

    missing: list[str] = []
    invalid: list[str] = []
    for group in form["groups"]:
        code = group["code"]
        if code not in normalized:
            if group["required"]:
                missing.append(code)
            continue
        allowed = {o["value"] for o in group["options"]}
        if str(normalized[code]).strip() not in allowed:
            invalid.append(code)
    if missing:
        logger.info("submit_questionnaire validation_error missing=%s", ",".join(missing))
        return {
            "success": False,
            "status": "VALIDATION_ERROR",
            "message": f"Jawaban kuesioner belum lengkap. Pernyataan yang belum dijawab: {', '.join(missing)}.",
            "missing": missing,
        }
    if invalid:
        logger.info("submit_questionnaire validation_error invalid=%s", ",".join(invalid))
        return {
            "success": False,
            "status": "VALIDATION_ERROR",
            "message": f"Jawaban tidak valid untuk pernyataan: {', '.join(invalid)}.",
            "invalid": invalid,
        }

    payload = dict(form["inputs"])
    for group in form["groups"]:
        code = group["code"]
        if code in normalized:
            payload[group["field_name"]] = str(normalized[code]).strip()
    if form["comment_field"]:
        payload[form["comment_field"]] = (komentar or "").strip()

    try:
        resp = await pooled_elearning_client.post_page(form["action"], nim, password, data=payload)
        status_code = getattr(resp, "status_code", 200)
        headers = getattr(resp, "headers", {}) or {}
        loc = str(headers.get("location", "") if hasattr(headers, "get") else "")
        if status_code not in (200, 302) or is_logged_out_response(resp) or "/login" in loc:
            logger.warning("submit_questionnaire upstream_error status=%s", status_code)
            return {
                "success": False,
                "status": "ERROR",
                "message": "Gagal mengirim kuesioner: sesi MyBest kedaluwarsa atau upstream menolak.",
            }
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Error saat submit kuesioner: %s", exc)
        return {
            "success": False,
            "status": "ERROR",
            "message": "Gagal mengirim kuesioner ke upstream. Silakan coba beberapa saat lagi.",
        }

    after_html = await pooled_elearning_client.fetch_page(f"/{absen_path}/{clean_token}", nim, password)
    upstream_err = _extract_presence_error(after_html)
    if upstream_err:
        logger.warning("submit_questionnaire rejected err=%s", upstream_err[:200])
        return {
            "success": False,
            "status": "REJECTED",
            "message": f"Kuesioner ditolak MyBest: {upstream_err}",
        }

    after_presence = annotate_presence(parse_presence(after_html))
    if after_presence.get("questionnaire_required"):
        logger.warning("submit_questionnaire unverified matakuliah=%s", after_presence.get("mata_kuliah"))
        return {
            "success": False,
            "status": "UNVERIFIED",
            "message": "Kuesioner terkirim, tetapi MyBest masih menampilkan gate kuesioner. Muat ulang halaman presensi beberapa saat lagi.",
            "questionnaire_required_after": True,
            "presence": after_presence,
        }

    await invalidate_elearning_user_cache(nim, clean_token, absen_path)
    logger.info("submit_questionnaire ok matakuliah=%s", after_presence.get("mata_kuliah"))
    return {
        "success": True,
        "status": "Terkirim",
        "message": "Kuesioner berhasil dikirim. Sekarang presensi bisa dilakukan.",
        "questionnaire_required_after": False,
        "presence": after_presence,
    }


async def fetch_quiz_questions(
    nim: str, password: str, token: Optional[str] = None, quiz_url: Optional[str] = None
) -> dict[str, Any]:
    """Ambil daftar soal, sisa waktu, dan opsi jawaban kuis/ujian."""
    if quiz_url:
        if (
            not re.fullmatch(r"/(?:exercise-show|halaman-ujian)/[A-Za-z0-9+/=_.%-]+", quiz_url)
            or ".." in quiz_url
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(
                    code="INVALID_PATH",
                    message="quiz_url tidak valid: hanya path /exercise-show/ atau /halaman-ujian/ MyBest yang diizinkan",
                    module="elearning",
                ),
            )
        candidates = [quiz_url]
    elif token:
        # MyBest 2026 memakai /exercise-show; format lama memakai /halaman-ujian.
        candidates = [f"/exercise-show/{token}", f"/halaman-ujian/{token}"]
    else:
        candidates = ["/exercise"]

    for target_path in candidates:
        resp = await pooled_elearning_client.fetch_page_response(target_path, nim, password)
        body = resp.text or ""
        status_code = getattr(resp, "status_code", 200)
        if status_code == 404 or (len(body) < 20000 and "not found" in body.lower()):
            continue
        if "invalid token" in body.lower() or "token tidak valid" in body.lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(
                    code="QUIZ_TOKEN_INVALID",
                    message="Token kuis tidak valid atau sudah kedaluwarsa. Buka ulang dari daftar kuis.",
                    module="elearning",
                ),
            )
        return parse_quiz_questions(body)

    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=error_response(
            code="QUIZ_PAGE_UNAVAILABLE",
            message="Halaman kuis tidak ditemukan di MyBest. Muat ulang daftar kuis lalu coba lagi.",
            module="elearning",
        ),
    )

async def fetch_quiz_question(
    nim: str, password: str, id_soal: str, no_urut: int
) -> dict[str, Any]:
    """Ambil satu butir soal dari AJAX /get-soal MyBest."""
    path = f"/get-soal?id_soal={id_soal}&no_urut={int(no_urut)}"
    resp = await pooled_elearning_client.fetch_page_response(path, nim, password)
    if getattr(resp, "status_code", 200) != 200:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="QUIZ_QUESTION_UNAVAILABLE",
                message="Butir soal tidak bisa dimuat dari MyBest. Coba lagi.",
                module="elearning",
            ),
        )
    try:
        fragment = json.loads(resp.text).get("html") or ""
    except (ValueError, AttributeError):
        fragment = resp.text or ""
    current = parse_quiz_questions(fragment).get("current_soal")
    if not current:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="QUIZ_QUESTION_EMPTY",
                message="MyBest tidak mengembalikan butir soal. Klik nomor soal lagi.",
                module="elearning",
            ),
        )
    return current


async def fetch_quiz_essay_question(
    nim: str, password: str, id_soal_esay: str, no_urut: int
) -> dict[str, Any]:
    """Ambil satu butir soal essay dari AJAX /get-soal_essay MyBest."""
    path = f"/get-soal_essay?id_soal_esay={id_soal_esay}&no_urut={int(no_urut)}"
    resp = await pooled_elearning_client.fetch_page_response(path, nim, password)
    if getattr(resp, "status_code", 200) != 200:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="QUIZ_QUESTION_UNAVAILABLE",
                message="Butir soal essay tidak bisa dimuat dari MyBest. Coba lagi.",
                module="elearning",
            ),
        )
    try:
        fragment = json.loads(resp.text).get("html") or ""
    except (ValueError, AttributeError):
        fragment = resp.text or ""
    current = parse_quiz_questions(fragment).get("current_soal")
    if not current or current.get("jenis") != "essay":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="QUIZ_QUESTION_EMPTY",
                message="MyBest tidak mengembalikan butir soal essay. Klik nomor soal lagi.",
                module="elearning",
            ),
        )
    return current


async def finish_quiz(nim: str, password: str, finish_url: str) -> dict[str, Any]:
    """Ikuti tautan Selesai Ujian MyBest setelah konfirmasi pengguna."""
    if not re.fullmatch(r"/selesai-ujian/[A-Za-z0-9+/=_-]+", finish_url or ""):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="INVALID_PATH",
                message="finish_url tidak valid: harus tautan /selesai-ujian/ dari halaman ujian.",
                module="elearning",
            ),
        )
    resp = await pooled_elearning_client.fetch_page_response(finish_url, nim, password)
    body = (resp.text or "").lower()
    if getattr(resp, "status_code", 200) == 404 or "invalid token" in body:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="QUIZ_FINISH_INVALID",
                message="Sesi ujian sudah tidak valid. Periksa status kuis di MyBest.",
                module="elearning",
            ),
        )
    if getattr(resp, "status_code", 200) >= 400 or is_logged_out_response(resp):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="QUIZ_FINISH_FAILED",
                message="MyBest belum mengonfirmasi ujian selesai. Coba lagi.",
                module="elearning",
            ),
        )
    await invalidate_elearning_user_cache(nim)
    return {"success": True, "message": "Ujian ditandai selesai di MyBest."}


class QuizFinishPayload(BaseModel):
    finish_url: str = Field(..., min_length=10, max_length=4096, description="Path /selesai-ujian/ dari halaman ujian")


class QuizAnswerPayload(BaseModel):
    id_soal: str = Field(..., pattern=r"^[0-9]+$", description="ID Soal Kuis (angka)")
    data_jawab: str = Field(..., pattern=r"^[A-Za-z0-9_./-]+$", description="Nilai data_jawab dari opsi MyBest (misal: A/104643/269441)")
    csrf_token: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9+/=_-]+$", description="CSRF Token dari halaman ujian")


class QuizEssayAnswerPayload(BaseModel):
    id_soal_esay: str = Field(..., pattern=r"^[0-9]+$", description="ID Soal Essay dari daftar_soal")
    id_soal: Optional[str] = Field(default=None, pattern=r"^[0-9]+$", description="ID Soal PG terkait (data-soal tombol simpan)")
    jawaban: str = Field(..., min_length=1, max_length=20000, description="Isi jawaban essay")
    csrf_token: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9+/=_-]+$", description="CSRF Token dari halaman ujian")

async def submit_quiz_answer(
    nim: str,
    password: str,
    id_soal: str,
    data_jawab: str,
    csrf_token: Optional[str] = None,
) -> dict[str, Any]:
    """Kirim pilihan jawaban kuis (A/B/C/D) ke MyBest."""
    async def fresh_csrf() -> Optional[str]:
        try:
            h = await pooled_elearning_client.fetch_page("/exercise", nim, password)
            return parse_quiz_questions(h).get("csrf_token")
        except Exception:
            return None

    async def post_answer(token: Optional[str]) -> Any:
        headers = {"X-CSRF-TOKEN": token} if token else {}
        return await pooled_elearning_client.post_page(
            "/jawaban", nim, password, data={"get_jawab": data_jawab}, headers=headers
        )

    try:
        token = csrf_token or await fresh_csrf()
        resp = await post_answer(token)
        if getattr(resp, "status_code", 200) == 419:
            # Sesi MyBest baru saja diperbarui, jadi CSRF dari halaman ujian lama sudah mati.
            token = await fresh_csrf()
            resp = await post_answer(token)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_ERROR",
                message=f"Gagal mengirim jawaban ke MyBest: {_upstream_message('elearning', exc)}",
                module="elearning",
            ),
        )

    raw_res = (resp.text or "").strip()
    try:
        # Aturan jquery-ujian.js MyBest: hanya balasan JSON yang berarti tersimpan; HTML berstatus 200 = gagal.
        json.loads(raw_res)
        saved = resp.status_code < 400
    except ValueError:
        saved = False
    if not saved:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="QUIZ_ANSWER_REJECTED",
                message="MyBest menolak jawaban ini. Coba simpan lagi.",
                module="elearning",
            ),
        )

    return {
        "success": True,
        "id_soal": id_soal,
        "data_jawab": data_jawab,
        "csrf_token": token,
        "raw_response": raw_res,
        "message": f"Jawaban untuk soal ID {id_soal} berhasil dikirim ke sistem MyBest.",
    }


async def submit_quiz_essay_answer(
    nim: str,
    password: str,
    id_soal_esay: str,
    jawaban: str,
    id_soal: Optional[str] = None,
    csrf_token: Optional[str] = None,
) -> dict[str, Any]:
    """Simpan jawaban essay lewat /simpan-jawaban-essay MyBest."""
    async def fresh_csrf() -> Optional[str]:
        try:
            h = await pooled_elearning_client.fetch_page("/exercise", nim, password)
            return parse_quiz_questions(h).get("csrf_token")
        except Exception:
            return None

    async def post_answer(token: Optional[str]) -> Any:
        headers = {"X-CSRF-TOKEN": token} if token else {}
        data: dict[str, str] = {
            "_token": token or "",
            "jawab_essay": jawaban,
            "id_soal_esay": id_soal_esay,
        }
        if id_soal:
            data["id_soal"] = id_soal
        return await pooled_elearning_client.post_page(
            "/simpan-jawaban-essay", nim, password, data=data, headers=headers
        )

    try:
        token = csrf_token or await fresh_csrf()
        resp = await post_answer(token)
        if getattr(resp, "status_code", 200) == 419:
            token = await fresh_csrf()
            resp = await post_answer(token)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="UPSTREAM_ERROR",
                message=f"Gagal mengirim jawaban essay ke MyBest: {_upstream_message('elearning', exc)}",
                module="elearning",
            ),
        )

    raw_res = (resp.text or "").strip()
    saved = False
    if getattr(resp, "status_code", 200) < 400:
        try:
            payload = json.loads(raw_res)
            saved = payload == 1 or payload == "1" or (
                isinstance(payload, dict) and bool(payload.get("success"))
            )
        except ValueError:
            saved = False
    if not saved:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="QUIZ_ANSWER_REJECTED",
                message="MyBest menolak jawaban essay ini. Coba simpan lagi.",
                module="elearning",
            ),
        )

    return {
        "success": True,
        "id_soal_esay": id_soal_esay,
        "csrf_token": token,
        "raw_response": raw_res,
        "message": "Jawaban essay berhasil disimpan di MyBest.",
    }

@router.post("/presence")
async def post_presence(
    token: Optional[str] = Query(default=None, description="Token terenkripsi presensi mata kuliah dari /courses (diawali 'eyJ...')"),
    path: str = Query(default="absen-mhs", pattern=_ABSEN_PATH_PATTERN, description="Halaman absen MyBest: 'absen-mhs' (reguler) atau path absen kuliah pengganti."),
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    """Pencet / submit presensi perkuliahan (reguler atau kuliah pengganti) pada kelas aktif."""
    nim, password = creds
    clean_token = extract_clean_token(token)
    result = await submit_presence(nim, password, clean_token, path.lower())
    return success_response(data=result)


class FeedbackSubmitRequest(BaseModel):
    token: str = Field(..., min_length=1, description="Token sesi absen MyBest (/absen-mhs/...)")
    nilai: bool = Field(True, description="True = Pengajaran Sesuai, False = Tidak Sesuai")
    komentar: str = Field(..., min_length=1, max_length=1000, description="Isi komentar untuk dosen pengampu")
    absen_path: str = Field(
        "absen-mhs",
        pattern=_ABSEN_PATH_PATTERN,
        description="Halaman absen MyBest: 'absen-mhs' atau path absen kuliah pengganti.",
    )


@router.post("/presence/feedback")
async def post_presence_feedback(
    body: FeedbackSubmitRequest,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Kirim komentar pengajaran dosen (Sesuai / Tidak Sesuai) dari halaman absen."""
    nim, password = creds
    result = await submit_teaching_feedback(
        nim, password, body.token, body.nilai, body.komentar, body.absen_path.lower()
    )
    if not result.get("success"):
        return error_response(
            code=result.get("status", "FEEDBACK_FAILED"),
            message=result.get("message", "Gagal mengirim komentar."),
            module="elearning",
        )
    return success_response(data=result)


class QuestionnaireSubmitRequest(BaseModel):
    token: str = Field(..., min_length=1, description="Token sesi absen MyBest (/absen-mhs/...)")
    answers: dict[str, Any] = Field(
        ...,
        description="Jawaban per kode pernyataan, mis. {'f31': 5, 'f32': 4}. Nilai mengikuti opsi form (umumnya 5=Sangat Setuju sampai 1=Sangat Tidak Setuju)",
    )
    komentar: Optional[str] = Field(
        None, max_length=1000, description="Masukan tambahan untuk program studi (F6, opsional)"
    )
    absen_path: str = Field(
        "absen-mhs",
        pattern=_ABSEN_PATH_PATTERN,
        description="Halaman absen MyBest: 'absen-mhs' atau path absen kuliah pengganti.",
    )


@router.get("/presence/questionnaire")
async def get_presence_questionnaire(
    token: Optional[str] = Query(default=None, description="Token terenkripsi presensi mata kuliah dari /courses (diawali 'eyJ...')"),
    path: str = Query(default="absen-mhs", pattern=_ABSEN_PATH_PATTERN, description="Halaman absen MyBest: 'absen-mhs' (reguler) atau path absen kuliah pengganti."),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Ambil kuesioner persepsi mahasiswa (gate presensi MyBest) tanpa _token/profil."""
    nim, password = creds
    clean_token = extract_clean_token(token)
    if not clean_token:
        courses_res = await get_courses(creds)
        for course in courses_res["data"]:
            candidate = extract_clean_token(course.get("token_absen"))
            if candidate:
                clean_token = candidate
                break
        if not clean_token:
            return success_response(
                data={"available": False, "required": False, "sections": [], "comment": None},
                cached=False,
            )
    html = await pooled_elearning_client.fetch_page(f"/{path.lower()}/{clean_token}", nim, password)
    return success_response(data=parse_questionnaire(html))


@router.post("/presence/questionnaire")
async def post_presence_questionnaire(
    body: QuestionnaireSubmitRequest,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Kirim jawaban kuesioner persepsi mahasiswa agar gate presensi terbuka."""
    nim, password = creds
    result = await submit_questionnaire(
        nim, password, body.token, body.answers, body.komentar, body.absen_path.lower()
    )
    if not result.get("success"):
        return error_response(
            code=result.get("status", "KUESIONER_FAILED"),
            message=result.get("message", "Gagal mengirim kuesioner."),
            module="elearning",
        )
    return success_response(data=result)


@router.get("/learning-media")
async def get_learning_media(
    token: Optional[str] = Query(default=None, description="Token terenkripsi bahan ajar dari /courses (diawali 'eyJ...')"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Video pembelajaran dan dokumen slide dari halaman /learning MyBest."""
    nim, password = creds
    clean_token = extract_clean_token(token)
    if not clean_token:
        courses_res = await get_courses(creds)
        for course in courses_res["data"]:
            candidate = extract_clean_token(course.get("token_learning"))
            if candidate:
                clean_token = candidate
                break
        if not clean_token:
            return success_response(data={"video": [], "slide": []}, cached=False)

    return await cached_endpoint(
        module="elearning",
        name="learning_media",
        fetch=lambda: pooled_elearning_client.fetch_page(f"/learning/{clean_token}", nim, password),
        parse=parse_learning_media,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"token": clean_token, "nim": nim},
    )

@router.get("/quiz/questions")
async def get_quiz_questions(
    token: Optional[str] = Query(default=None, description="Token ujian / kuis (diawali 'eyJ...')"),
    token_ujian: Optional[str] = Query(default=None, description="Alias token dari UI kuis"),
    quiz_url: Optional[str] = Query(default=None, description="Path relatif halaman ujian"),
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    """Ambil daftar pertanyaan dan opsi kuis/ujian."""
    nim, password = creds
    clean_token = extract_clean_token(token_ujian or token)
    clean_quiz_url = quiz_url if isinstance(quiz_url, str) else None
    result = await fetch_quiz_questions(nim, password, token=clean_token, quiz_url=clean_quiz_url)
    return success_response(data=result)

@router.get("/quiz/question")
async def get_quiz_question(
    id_soal: str = Query(..., pattern=r"^[0-9]+$", description="ID soal dari daftar_soal"),
    no_urut: int = Query(..., ge=1, le=500, description="Nomor urut soal"),
    jenis: str = Query(default="pg", pattern=r"^(pg|essay)$", description="Jenis soal: pg atau essay"),
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    """Ambil satu butir soal dari AJAX /get-soal atau /get-soal_essay MyBest."""
    nim, password = creds
    if jenis == "essay":
        result = await fetch_quiz_essay_question(nim, password, id_soal, no_urut)
    else:
        result = await fetch_quiz_question(nim, password, id_soal, no_urut)
    return success_response(data=result)


@router.post("/quiz/finish")
async def post_quiz_finish(
    body: QuizFinishPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    """Tandai ujian selesai di MyBest setelah konfirmasi pengguna."""
    nim, password = creds
    result = await finish_quiz(nim, password, body.finish_url)
    return success_response(data=result)

@router.post("/quiz/answer")
async def post_quiz_answer(
    body: QuizAnswerPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    """Pilih / kirim jawaban untuk satu soal kuis."""
    nim, password = creds
    result = await submit_quiz_answer(
        nim, password, id_soal=body.id_soal, data_jawab=body.data_jawab, csrf_token=body.csrf_token
    )
    return success_response(data=result)


@router.post("/quiz/answer-essay")
async def post_quiz_essay_answer(
    body: QuizEssayAnswerPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds)
):
    """Simpan jawaban essay untuk satu soal kuis."""
    nim, password = creds
    result = await submit_quiz_essay_answer(
        nim,
        password,
        id_soal_esay=body.id_soal_esay,
        jawaban=body.jawaban,
        id_soal=body.id_soal,
        csrf_token=body.csrf_token,
    )
    return success_response(data=result)


# Assignment File Upload & Download Operations

def is_safe_bsi_storage_url(url_str: str) -> bool:
    """Validasi URL file agar hanya mengunduh dari storage resmi kampus BSI via HTTPS (anti-SSRF)."""
    import urllib.parse
    try:
        p = urllib.parse.urlparse(url_str)
        if p.scheme != "https":
            return False
        hostname = (p.hostname or "").lower()
        if hostname not in ("elearning.bsi.ac.id", "students.bsi.ac.id", "news.bsi.ac.id", "repository.bsi.ac.id"):
            return False
        if ".." in p.path or not p.path.startswith(("/storage/soal/", "/storage/tugas/", "/storage/", "/mhs_download/")):
            return False
        return not p.query and not p.fragment
    except Exception:
        return False


def _safe_header_filename(raw: Optional[str], fallback: str) -> str:
    cleaned = re.sub(r'[\x00-\x1f\x7f"\\]+', "_", (raw or "").strip())
    return cleaned[:180] or fallback


async def submit_assignment_file(
    nim: str,
    password: str,
    token_tugas: str,
    filename: str,
    file_bytes: bytes,
    catatan: Optional[str] = None,
) -> dict[str, Any]:
    """Upload berkas tugas mahasiswa (PDF, DOCX, ZIP, dll) ke portal MyBest."""
    target_path = f"/upload-tugas/{token_tugas}"
    html = await pooled_elearning_client.fetch_page(target_path, nim, password)
    page = Adaptor(html)
    csrf = page.css("meta[name='csrf-token'], input[name='_token']")
    csrf_token = csrf[0].attrib.get("content") or csrf[0].attrib.get("value") if csrf else None

    form = page.css("form[action*='tugas'], form[enctype*='multipart']")
    action_url = form[0].attrib.get("action") if form else "/simpan-tugas"

    headers = {"X-CSRF-TOKEN": csrf_token} if csrf_token else {}
    data = {"keterangan": catatan or ""}
    if csrf_token:
        data["_token"] = csrf_token

    files = {"file": (filename, file_bytes)}
    resp = await pooled_elearning_client.post_multipart(
        action_url, nim, password, data=data, files=files, headers=headers
    )
    is_ok = resp.status_code in (200, 302)
    return {
        "success": is_ok,
        "filename": filename,
        "token_tugas": token_tugas,
        "status_code": resp.status_code,
        "message": f"Berkas {filename} berhasil diunggah ke MyBest." if is_ok else "Gagal mengunggah berkas ke MyBest.",
    }


_UPLOAD_SEMAPHORE = asyncio.Semaphore(2)
_MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024


def _ensure_download_within_limit(resp: Any) -> None:
    content = getattr(resp, "content", b"")
    if isinstance(content, (bytes, bytearray)) and len(content) > _MAX_DOWNLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=error_response(
                code="FILE_TOO_LARGE",
                message="Ukuran berkas melampaui batas maksimum 20 MB",
                module="elearning",
            ),
        )


class UploadAssignmentPayload(BaseModel):
    token_tugas: str = Field(..., pattern=r"^[A-Za-z0-9+/=_-]+$", description="Token tugas dari /assignments atau /courses")
    filename: str = Field(..., pattern=r"^[A-Za-z0-9_.-]+$", description="Nama file (contoh: tugas_p5_12345678.zip / .pdf)")
    file_base64: str = Field(..., min_length=1, max_length=14_000_000, description="Isi file yang di-encode base64, maksimum 10 MB decoded")
    catatan: Optional[str] = Field(default=None, max_length=1000, description="Keterangan atau catatan tambahan untuk dosen")


@router.post("/assignments/upload")
async def post_upload_assignment(
    body: UploadAssignmentPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Upload berkas submission tugas mahasiswa ke portal MyBest."""
    import base64
    nim, password = creds
    clean_token = extract_clean_token(body.token_tugas) or body.token_tugas.strip("/")
    async with _UPLOAD_SEMAPHORE:
        try:
            file_bytes = base64.b64decode(body.file_base64, validate=True)
            body.file_base64 = ""
            if len(file_bytes) > 10 * 1024 * 1024:
                raise ValueError("file too large")
        except Exception:
            body.file_base64 = ""
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_response(
                    code="INVALID_BASE64",
                    message="Format file_base64 tidak valid",
                    module="elearning",
                ),
            )

        result = await submit_assignment_file(
            nim=nim,
            password=password,
            token_tugas=clean_token,
            filename=body.filename,
            file_bytes=file_bytes,
            catatan=body.catatan,
        )
        del file_bytes

    # Invalidate cache assignments di Redis agar data tugas langsung up-to-date
    await invalidate_elearning_user_cache(nim, clean_token)

    return success_response(data=result)


class SubmitAssignmentLinkPayload(BaseModel):
    token_send: str = Field(..., description="Token pengerjaan dari /assignment/send/{token} atau token_tugas (diawali 'eyJ...')")
    link_tugas: str = Field(..., description="Link URL pengumpulan tugas (Google Drive, GitHub, dll.)")


@router.post("/assignments/submit")
async def post_submit_assignment_link(
    body: SubmitAssignmentLinkPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Kirim / kumpulkan tugas kuliah MyBest dengan memasukkan URL link tugas (Google Drive / GitHub)."""
    nim, password = creds
    clean_token = extract_clean_token(body.token_send) or body.token_send.strip("/")
    link = body.link_tugas.strip()
    # Validasi ketat: scheme http(s), host ada, tanpa userinfo, bukan target privat/localhost
    import ipaddress
    import urllib.parse

    parsed_link = urllib.parse.urlparse(link)
    link_error: Optional[str] = None
    if parsed_link.scheme not in ("http", "https") or not parsed_link.netloc:
        link_error = "link_tugas harus URL valid dengan awalan http:// atau https://"
    elif parsed_link.username or parsed_link.password:
        link_error = "link_tugas tidak boleh mengandung userinfo (user:pass@host)"
    else:
        hostname = (parsed_link.hostname or "").lower()
        try:
            is_private_ip = bool(ipaddress.ip_address(hostname).is_private)
        except ValueError:
            is_private_ip = False
        if not hostname or hostname == "localhost" or hostname.endswith(".local") or is_private_ip:
            link_error = "link_tugas tidak boleh mengarah ke localhost atau alamat jaringan privat"
    if link_error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="INVALID_URL",
                message=link_error,
                module="elearning",
            ),
        )

    result = await pooled_elearning_client.submit_assignment_link(
        token_send=clean_token,
        link_tugas=link,
        nim=nim,
        password=password,
    )

    # Invalidate cache assignments di Redis agar data tugas langsung up-to-date
    await invalidate_elearning_user_cache(nim, clean_token)

    return success_response(data=result)


@router.get("/assignments/download")
async def download_assignment_file(
    request: Request,
    file_url: Optional[str] = Query(default=None, description="URL file tugas dari MyBest (storage/soal/... atau storage/tugas/...)"),
    id: Optional[str] = Query(default=None, description="ID token dari form download-file-tugas MyBest"),
    file: Optional[str] = Query(default=None, description="Nama file dari form download-file-tugas MyBest"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Download berkas soal atau submission tugas dari storage MyBest secara aman (cache singkat + ETag)."""
    key = f"assignment:{creds[0]}:{id}:{file}:{file_url}"
    return await serve_cached(request, key, lambda: _fetch_assignment_file(file_url, id, file, creds))


async def _fetch_assignment_file(
    file_url: Optional[str], id: Optional[str], file: Optional[str], creds: tuple[str, str]
) -> Response:
    nim, password = creds

    # Mode 1: Download via MyBest POST /download-file-tugas
    if id and file:
        clean_id = extract_clean_token(id) or id.strip("/")
        resp = await pooled_elearning_client.download_assignment_post(
            token_id=clean_id,
            filename=file,
            nim=nim,
            password=password,
        )
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="DOWNLOAD_FAILED",
                    message=f"Gagal mengunduh berkas soal dari MyBest (status {resp.status_code})",
                    module="elearning",
                ),
            )
        _ensure_download_within_limit(resp)
        filename = _safe_header_filename(file, "soal_tugas.pdf")
        content_type = resp.headers.get("content-type", "application/pdf")
        return Response(
            content=resp.content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Access-Control-Expose-Headers": "Content-Disposition",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # Mode 2: Download via direct file_url
    if not file_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="MISSING_PARAMS",
                message="Wajib menyertakan parameter 'id' & 'file' atau 'file_url'",
                module="elearning",
            ),
        )

    # Check if file_url encodes ?id=...&file=...
    if "id=" in file_url and "file=" in file_url:
        import urllib.parse
        parsed = urllib.parse.urlparse(file_url)
        q_params = urllib.parse.parse_qs(parsed.query)
        p_id = q_params.get("id", [None])[0]
        p_file = q_params.get("file", [None])[0]
        if p_id and p_file:
            clean_pid = extract_clean_token(p_id) or p_id.strip("/")
            resp = await pooled_elearning_client.download_assignment_post(
                token_id=clean_pid,
                filename=p_file,
                nim=nim,
                password=password,
            )
            if resp.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=error_response(
                        code="DOWNLOAD_FAILED",
                        message=f"Gagal mengunduh berkas soal dari MyBest (status {resp.status_code})",
                        module="elearning",
                    ),
                )
            filename = _safe_header_filename(p_file, "soal_tugas.pdf")
            content_type = resp.headers.get("content-type", "application/pdf")
            return Response(
                content=resp.content,
                media_type=content_type,
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "Access-Control-Expose-Headers": "Content-Disposition",
                    "X-Content-Type-Options": "nosniff",
                },
            )

    if not is_safe_bsi_storage_url(file_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="INVALID_URL",
                message="file_url tidak valid atau bukan berasal dari domain storage resmi BSI (anti-SSRF)",
                module="elearning",
            ),
        )

    try:
        resp = await pooled_elearning_client.download_file(file_url, nim, password)
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="DOWNLOAD_FAILED",
                    message=f"Gagal mengunduh file dari storage kampus (status {resp.status_code})",
                    module="elearning",
                ),
            )
        _ensure_download_within_limit(resp)
        filename = _safe_header_filename(file_url.rstrip("/").split("/")[-1], "berkas_tugas.pdf")
        content_type = resp.headers.get("content-type", "application/octet-stream")
        return Response(
            content=resp.content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Access-Control-Expose-Headers": "Content-Disposition",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Download tugas gagal: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="DOWNLOAD_ERROR",
                message="Terjadi kesalahan saat mengunduh file. Silakan coba beberapa saat lagi.",
                module="elearning",
            ),
        )


@router.get("/materials/download")
async def download_material_file(
    request: Request,
    id: Optional[str] = Query(default=None, description="ID token dari form download-file-materi MyBest"),
    file: Optional[str] = Query(default=None, description="Nama file dari form download-file-materi MyBest"),
    file_url: Optional[str] = Query(default=None, description="Direct URL berkas bahan ajar"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Download berkas materi tatap muka dosen atau paket bahan ajar resmi MyBest secara aman (cache singkat + ETag)."""
    key = f"material:{creds[0]}:{id}:{file}:{file_url}"
    return await serve_cached(request, key, lambda: _fetch_material_file(file_url, id, file, creds))


async def _fetch_material_file(
    file_url: Optional[str], id: Optional[str], file: Optional[str], creds: tuple[str, str]
) -> Response:
    nim, password = creds

    # Mode 1: Download via form POST /download-file-materi
    if id and file:
        clean_id = extract_clean_token(id) or id.strip("/")
        resp = await pooled_elearning_client.download_material_post(
            token_id=clean_id,
            filename=file,
            nim=nim,
            password=password,
        )
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="DOWNLOAD_FAILED",
                    message=f"Gagal mengunduh berkas materi dari MyBest (status {resp.status_code})",
                    module="elearning",
                ),
            )
        _ensure_download_within_limit(resp)
        filename = _safe_header_filename(file, "materi_kuliah.pdf")
        content_type = resp.headers.get("content-type", "application/pdf")
        return Response(
            content=resp.content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Access-Control-Expose-Headers": "Content-Disposition",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # Mode 2: Download via direct file_url
    if not file_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="MISSING_PARAMS",
                message="Wajib menyertakan parameter 'id' & 'file' atau 'file_url'",
                module="elearning",
            ),
        )

    # Check if file_url encodes ?id=...&file=...
    if "id=" in file_url and "file=" in file_url:
        import urllib.parse
        parsed = urllib.parse.urlparse(file_url)
        q_params = urllib.parse.parse_qs(parsed.query)
        p_id = q_params.get("id", [None])[0]
        p_file = q_params.get("file", [None])[0]
        if p_id and p_file:
            clean_pid = extract_clean_token(p_id) or p_id.strip("/")
            resp = await pooled_elearning_client.download_material_post(
                token_id=clean_pid,
                filename=p_file,
                nim=nim,
                password=password,
            )
            if resp.status_code == 200:
                filename = _safe_header_filename(p_file, "materi_kuliah.pdf")
                content_type = resp.headers.get("content-type", "application/pdf")
                return Response(
                    content=resp.content,
                    media_type=content_type,
                    headers={
                        "Content-Disposition": f'attachment; filename="{filename}"',
                        "Access-Control-Expose-Headers": "Content-Disposition",
                        "X-Content-Type-Options": "nosniff",
                    },
                )

    if not is_safe_bsi_storage_url(file_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(
                code="INVALID_URL",
                message="file_url tidak valid atau bukan berasal dari domain storage resmi BSI (anti-SSRF)",
                module="elearning",
            ),
        )

    try:
        resp = await pooled_elearning_client.download_file(file_url, nim, password)
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="DOWNLOAD_FAILED",
                    message=f"Gagal mengunduh file materi dari storage kampus (status {resp.status_code})",
                    module="elearning",
                ),
            )
        _ensure_download_within_limit(resp)
        filename = _safe_header_filename(file_url.rstrip("/").split("/")[-1], "materi_kuliah.zip")
        content_type = resp.headers.get("content-type", "application/octet-stream")
        return Response(
            content=resp.content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Access-Control-Expose-Headers": "Content-Disposition",
                "X-Content-Type-Options": "nosniff",
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Download materi gagal: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(
                code="DOWNLOAD_ERROR",
                message="Terjadi kesalahan saat mengunduh materi. Silakan coba beberapa saat lagi.",
                module="elearning",
            ),
        )


# Forum Diskusi Perkuliahan

class PostDiscussionCommentPayload(BaseModel):
    token_komentar: str = Field(..., description="Token komentar dari thread diskusi (/form-komentarmhs/...)")
    id_chat: str = Field(..., description="ID chat topik diskusi")
    komentar: str = Field(..., min_length=1, max_length=5000, description="Isi pesan balasan komentar forum")


class CreateDiscussionPayload(BaseModel):
    token_course: str = Field(..., description="Token diskusi mata kuliah dari /courses (/form-diskusimhs/...)")
    judul: str = Field(..., min_length=1, max_length=255, description="Judul topik diskusi baru")
    chat: str = Field(..., min_length=1, max_length=5000, description="Isi penjelasan atau pertanyaan forum diskusi")


class UpdateProfilePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=120, description="Nama lengkap MyBest")
    email: str = Field(..., min_length=3, max_length=254, description="Email akun MyBest")


class DeleteDiscussionPayload(BaseModel):
    token_course: str = Field(..., description="Token diskusi mata kuliah dari /courses")
    id_chat: str = Field(..., pattern=r"^[A-Za-z0-9_-]+$", description="ID topik diskusi")


class ToeflAnswerPayload(BaseModel):
    get_jawab: str = Field(..., min_length=1, max_length=200, description="Payload jawaban TOEFL dari halaman ujian")


class SendPrivateMessagePayload(BaseModel):
    receiver_id: int = Field(..., gt=0, description="ID penerima pesan private MyBest")
    message: str = Field(..., min_length=1, max_length=2000, description="Isi pesan private")


@router.get("/discussions")
async def get_discussions(
    token: str = Query(..., description="Token terenkripsi diskusi mata kuliah dari /courses (diawali 'eyJ...')"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Ambil daftar topik forum diskusi perkuliahan MyBest per mata kuliah."""
    nim, password = creds
    clean_token = extract_clean_token(token) or token.strip("/")
    path = f"/form-diskusimhs/{clean_token}"

    return await cached_endpoint(
        module="elearning",
        name="discussions",
        fetch=lambda: pooled_elearning_client.fetch_page(path, nim, password),
        parse=parse_discussions,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"token": clean_token, "nim": nim},
    )


@router.get("/discussions/comments")
async def get_discussion_comments(
    token: str = Query(..., description="Token terenkripsi komentar thread diskusi (diawali 'eyJ...')"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Ambil thread komentar dan tanggapan pada topik forum diskusi perkuliahan MyBest."""
    nim, password = creds
    clean_token = extract_clean_token(token) or token.strip("/")
    path = f"/form-komentarmhs/{clean_token}"

    return await cached_endpoint(
        module="elearning",
        name="discussion_comments",
        fetch=lambda: pooled_elearning_client.fetch_page(path, nim, password),
        parse=parse_discussion_comments,
        ttl=300,  # 5 menit
        cache_params={"token": clean_token, "nim": nim},
    )


@router.post("/discussions/comments")
async def post_discussion_comment(
    body: PostDiscussionCommentPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Kirim komentar atau tanggapan pada thread forum diskusi perkuliahan MyBest."""
    nim, password = creds
    clean_token = extract_clean_token(body.token_komentar) or body.token_komentar.strip("/")

    result = await pooled_elearning_client.post_discussion_comment(
        token_komentar=clean_token,
        id_chat=body.id_chat,
        komentar=body.komentar,
        nim=nim,
        password=password,
    )

    # Invalidate cache comments agar balasan langsung terlihat
    await invalidate_elearning_user_cache(nim, clean_token)

    return success_response(data=result)


@router.post("/discussions")
async def post_new_discussion(
    body: CreateDiscussionPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Buat topik forum diskusi baru pada mata kuliah MyBest."""
    nim, password = creds
    clean_token = extract_clean_token(body.token_course) or body.token_course.strip("/")

    result = await pooled_elearning_client.post_new_discussion(
        token_course=clean_token,
        judul=body.judul,
        chat=body.chat,
        nim=nim,
        password=password,
    )

    # Invalidate cache discussions
    await invalidate_elearning_user_cache(nim, clean_token)

    return success_response(data=result)


@router.post("/discussions/delete")
async def delete_discussion(
    body: DeleteDiscussionPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Hapus topik forum diskusi MyBest melalui form /hapus-diskusimhs/{id_chat}."""
    nim, password = creds
    clean_token = extract_clean_token(body.token_course) or body.token_course.strip("/")
    result = await pooled_elearning_client.delete_discussion(
        token_course=clean_token,
        id_chat=body.id_chat,
        nim=nim,
        password=password,
    )
    await invalidate_elearning_user_cache(nim, clean_token)
    return success_response(data=result)


@router.get("/discussions/download")
async def download_discussion_attachment(
    request: Request,
    token_course: str = Query(..., description="Token diskusi mata kuliah dari /courses"),
    id_chat: str = Query(..., pattern=r"^[A-Za-z0-9_-]+$", description="ID topik diskusi"),
    file: Optional[str] = Query(default=None, description="Nama file lampiran jika tersedia"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Unduh lampiran forum diskusi MyBest lewat form /download-file-diskusimhs."""
    nim, password = creds
    clean_token = extract_clean_token(token_course) or token_course.strip("/")
    key = f"discussion_file:{nim}:{clean_token}:{id_chat}:{file or ''}"

    async def _fetch():
        resp = await pooled_elearning_client.download_discussion_file(
            token_course=clean_token, id_chat=id_chat, filename=file, nim=nim, password=password
        )
        content_type = resp.headers.get("content-type", "application/octet-stream")
        if resp.status_code != 200 or "text/html" in content_type.lower():
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(
                    code="DOWNLOAD_FAILED",
                    message=f"Gagal mengunduh lampiran diskusi (status {resp.status_code})",
                    module="elearning",
                ),
            )
        _ensure_download_within_limit(resp)
        filename = _safe_header_filename(file or f"lampiran_{id_chat}", "lampiran_diskusi.bin")
        return Response(
            content=resp.content,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Content-Length": str(len(resp.content)),
                "X-Content-Type-Options": "nosniff",
            },
        )

    return await serve_cached(request, key, _fetch)


@router.get("/profile")
async def get_elearning_profile(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Ambil data profil dan kontak akun MyBest LMS mahasiswa."""
    nim, password = creds
    res = await cached_endpoint(
        module="elearning",
        name="profile",
        fetch=lambda: pooled_elearning_client.fetch_page("/profil", nim, password),
        parse=parse_elearning_profile,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"nim": nim},
    )
    # HMAC email profil untuk validasi NIM-email di fitur lupa password.
    try:
        from app.login_guard import login_guard
        from app.password_reset import remember_nim_email

        await remember_nim_email(await login_guard.get_client(), nim, (res.get("data") or {}).get("email"))
    except Exception:
        pass
    return res


@router.patch("/profile")
async def update_elearning_profile(
    body: UpdateProfilePayload,
    request: Request,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Perbarui nama dan email akun MyBest melalui form /foto-profil/update."""
    # Email MyBest dipakai kampus untuk link reset password: jangan bisa diganti lewat Personal API Key.
    if getattr(request.state, "auth_type", "") == "api_key":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=error_response(
                code="SESSION_REQUIRED",
                message="Ubah profil MyBest hanya bisa lewat sesi dashboard",
                module="elearning",
            ),
        )
    nim, password = creds
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", body.email.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_response(code="VALIDATION_ERROR", message="Format email tidak valid", module="elearning"),
        )
    result = await pooled_elearning_client.update_profile(
        name=body.name, email=body.email, nim=nim, password=password
    )
    await invalidate_elearning_user_cache(nim)
    return success_response(data=result)


@router.get("/makeups")
async def get_makeup_classes(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Cek jadwal kuliah pengganti (make-up classes) yang terdaftar di MyBest."""
    nim, password = creds
    return await cached_endpoint(
        module="elearning",
        name="makeups",
        fetch=lambda: pooled_elearning_client.fetch_page("/kuliah-pengganti", nim, password),
        parse=parse_makeup_classes,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"nim": nim},
    )


@router.get("/toefl")
async def get_toefl(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Daftar materi dan jadwal TOEFL MyBest (kosong bila belum ada paket)."""
    nim, password = creds
    return await cached_endpoint(
        module="elearning",
        name="toefl",
        fetch=lambda: pooled_elearning_client.fetch_page("/toefl", nim, password),
        parse=parse_toefl,
        ttl=settings.TTL_ASSIGNMENTS,
        cache_params={"nim": nim},
    )


@router.get("/toefl/question")
async def get_toefl_question(
    id_soal: str = Query(..., pattern=r"^[A-Za-z0-9_-]+$", description="ID soal TOEFL"),
    no_urut: int = Query(..., ge=1, description="Nomor urut soal"),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Ambil satu butir soal TOEFL dari AJAX /toefl-get-soal MyBest."""
    nim, password = creds
    result = await pooled_elearning_client.fetch_toefl_question(
        id_soal=id_soal, no_urut=no_urut, nim=nim, password=password
    )
    return success_response(data=result)


@router.post("/toefl/answer")
async def answer_toefl_question(
    body: ToeflAnswerPayload,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Simpan jawaban TOEFL lewat AJAX /toefl-jawaban MyBest."""
    nim, password = creds
    result = await pooled_elearning_client.submit_toefl_answer(
        get_jawab=body.get_jawab, nim=nim, password=password
    )
    return success_response(data=result)


@router.get("/chat/users")
async def get_chat_users(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    search: Optional[str] = Query(default=None, max_length=100),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Daftar user online chat MyBest (/users-online). Upstream dapat mengembalikan 502."""
    nim, password = creds
    result = await pooled_elearning_client.fetch_online_users(
        limit=limit, offset=offset, search=search, nim=nim, password=password
    )
    return success_response(data=result)


@router.get("/chat/messages/{user_id}")
async def get_chat_messages(
    user_id: str = Path(..., pattern=r"^\d+$"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Riwayat pesan private chat MyBest (/get-messages/{userId})."""
    nim, password = creds
    result = await pooled_elearning_client.fetch_private_messages(
        user_id=user_id, limit=limit, offset=offset, nim=nim, password=password
    )
    return success_response(data=result)


@router.post("/chat/messages")
async def send_chat_message(
    body: SendPrivateMessagePayload,
    creds: tuple[str, str] = Depends(require_elearning_creds),
):
    """Kirim pesan private chat MyBest (/send-private-message)."""
    nim, password = creds
    result = await pooled_elearning_client.send_private_message(
        receiver_id=body.receiver_id, message=body.message, nim=nim, password=password
    )
    return success_response(data=result)


@router.get("/guides")
async def get_guides(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Daftar tautan berkas buku panduan resmi perkuliahan & ujian MyBest."""
    return success_response(data=get_official_guides())


@router.get("/dashboard")
async def get_elearning_dashboard(creds: tuple[str, str] = Depends(require_elearning_creds)):
    """Ringkasan perkuliahan MyBest sekaligus: jadwal/courses + tugas + kuis + makeups + profile.

    Mendukung login MyBest-only agar mahasiswa tetap mendapatkan data akademik
    lengkap tanpa perlu akun SIAKAD. Data yang sudah ada di cache disajikan instan (0ms).
    """
    nim, password = creds

    async def _section(name: str, path: str, parser, ttl: int, record_fn=None):
        cache_key = cache.make_key("elearning", name, nim=nim)
        fresh = await cache.get_fresh(cache_key)
        if fresh is not None:
            return name, success_response(data=fresh, cached=True)
        try:
            html = await pooled_elearning_client.fetch_page(path, nim, password)
            data = parser(html)
            if record_fn:
                try:
                    record_fn(data)
                except Exception:
                    pass
            await cache.set(cache_key, data, ttl=ttl)
            return name, success_response(data=data, cached=False)
        except Exception as e:
            lgg_result = await cache.get_lgg(cache_key)
            if lgg_result:
                lgg_data, _ = lgg_result
                return name, success_response(data=lgg_data, cached=True, stale=True)
            if isinstance(e, HTTPException):
                raise e
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=error_response(code="UPSTREAM_ERROR", message=_upstream_message("elearning", e), module="elearning")
            )

    results = await asyncio.gather(
        _section("courses-v3", "/sch", _parse_and_record_courses, settings.TTL_ASSIGNMENTS),
        _section("assignments", "/assignment", parse_assignments, settings.TTL_ASSIGNMENTS),
        _section("makeups", "/kuliah-pengganti", parse_makeup_classes, settings.TTL_ASSIGNMENTS),
        _section("quiz", "/exercise", parse_quiz, settings.TTL_ASSIGNMENTS),
        _section("profile", "/profil", parse_elearning_profile, settings.TTL_ASSIGNMENTS),
        return_exceptions=True,
    )

    dashboard: dict[str, Any] = {}
    all_cached = True
    errors: list[str] = []
    for item in results:
        if isinstance(item, Exception):
            errors.append(
                item.detail["error"]["message"]
                if isinstance(item, HTTPException) and isinstance(item.detail, dict) and "error" in item.detail
                else _upstream_message("elearning", item)
            )
            continue
        name, response = item
        out_name = "courses" if name == "courses-v3" else name
        dashboard[out_name] = response["data"]
        if not response.get("cached"):
            all_cached = False

    if not dashboard and errors:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=error_response(code="UPSTREAM_ERROR", message="; ".join(errors), module="elearning")
        )

    if "courses" in dashboard:
        dashboard["schedule"] = dashboard["courses"]
        await _record_stats_from_courses(nim, dashboard["courses"])
        _schedule_program_stats_probe(nim, password, dashboard["courses"])

    return success_response(data=dashboard, cached=all_cached)
