"""Parser HTML BSI.ID E-KTM (ektm.my.id/ubsi). Fungsi murni, tanpa I/O.

Semua field mengikuti kontrak di docs/superpowers/specs/2026-12-22-bsiid-beta-design.md.
Nilai yang tidak ada di halaman dikembalikan None/list kosong, tidak pernah dikarang.
"""
from __future__ import annotations

import html as html_lib
import re
from typing import Any, Optional

from lxml import html as lxml_html

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "mei": 5, "may": 5, "jun": 6,
    "jul": 7, "agu": 8, "aug": 8, "sep": 9, "okt": 10, "oct": 10, "nov": 11,
    "des": 12, "dec": 12,
}
_MONEY_RE = re.compile(r"Rp\.?\s*([\d.]+)")
_DATE_DMY_RE = re.compile(r"(\d{1,2})-(\d{1,2})-(\d{4})(?:\s+(\d{1,2}):(\d{2}):(\d{2}))?")
_DATE_NAMED_RE = re.compile(r"(\d{1,2})\s+([A-Za-z]{3,9})\s+(\d{4})")


def _doc(html: str):
    return lxml_html.fromstring(html or "<html><body></body></html>")


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split())


def _text(el: Any) -> str:
    if el is None:
        return ""
    return _clean("".join(el.itertext()))


def _money(text: Any) -> Optional[int]:
    m = _MONEY_RE.search(_clean(text))
    if not m:
        return None
    digits = m.group(1).replace(".", "")
    return int(digits) if digits.isdigit() else None


def _iso_date(text: Any) -> Optional[str]:
    s = _clean(text)
    m = _DATE_DMY_RE.search(s)
    if m:
        day, mon, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{year:04d}-{mon:02d}-{day:02d}"
    m = _DATE_NAMED_RE.search(s)
    if m:
        day = int(m.group(1))
        mon = _MONTHS.get(m.group(2).lower()[:3])
        if mon:
            return f"{int(m.group(3)):04d}-{mon:02d}-{day:02d}"
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", s):
        y, mth, d = (int(x) for x in s.split("-"))
        return f"{y:04d}-{mth:02d}-{d:02d}"
    return None


def _iso_datetime(text: Any) -> Optional[str]:
    m = _DATE_DMY_RE.search(_clean(text))
    if not m:
        return None
    date_part = f"{int(m.group(3)):04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    if m.group(4) is None:
        return date_part
    return f"{date_part} {int(m.group(4)):02d}:{m.group(5)}:{m.group(6)}"


def parse_profile(html: str) -> dict[str, Any]:
    doc = _doc(html)
    data: dict[str, Any] = {
        "nim": None,
        "nama": None,
        "tahun_masuk": None,
        "kelas": None,
        "fakultas": None,
        "prodi": None,
        "kampus": None,
        "email": None,
        "telepon": None,
        "tagihan_belum_terbayar": False,
        "pengumuman": [],
    }
    label_map = {
        "nomor induk": "nim",
        "nama lengkap": "nama",
        "kode kelas": "kelas",
        "fakultas": "fakultas",
        "program studi": "prodi",
        "kampus": "kampus",
        "email": "email",
        "telepon": "telepon",
    }
    for container in doc.xpath('//div[@id="tabPribadi"]'):
        for row in container.xpath(".//a"):
            strong = row.xpath(".//strong")
            span = row.xpath(".//span")
            if not strong or not span:
                continue
            label = _text(strong[0]).rstrip("/").strip().lower()
            key = label_map.get(label)
            if key:
                data[key] = _text(span[0]) or None

    for p in doc.xpath("//p"):
        if _text(p).lower() == "tahun masuk":
            nxt = p.xpath("following::p[1]")
            if nxt:
                data["tahun_masuk"] = _text(nxt[0]) or None
            break

    page_text = _text(doc)
    data["tagihan_belum_terbayar"] = "Biaya Kuliah Belum terbayar" in page_text

    headings = doc.xpath("//h5 | //h4")
    for heading_text in ("Pesan Untuk Kamu", "Pengumuman Pembayaran"):
        heading = next((h for h in headings if _text(h).lower() == heading_text.lower()), None)
        if heading is None:
            continue
        cards = heading.xpath('ancestor::div[contains(concat(" ", normalize-space(@class), " "), " card ")][1]')
        card = cards[0] if cards else heading.getparent()
        if card is None:
            continue
        for item in card.xpath('.//div[contains(concat(" ", normalize-space(@class), " "), " d-flex ")]'):
            judul_el = item.xpath(".//h4")
            if not judul_el:
                continue
            badges = item.xpath('.//span[contains(concat(" ", normalize-space(@class), " "), " badge ")]')
            range_text = _text(badges[0]) if badges else ""
            dates = range_text.split(" - ") if range_text else []
            body_nodes = item.xpath('.//span[contains(concat(" ", normalize-space(@class), " "), " color-theme ")]') or item.xpath(".//span")
            data["pengumuman"].append({
                "tanggal_mulai": _iso_date(dates[0]) if len(dates) > 0 else None,
                "tanggal_selesai": _iso_date(dates[1]) if len(dates) > 1 else None,
                "judul": _text(judul_el[0]),
                "isi": _text(body_nodes[0]) if body_nodes else "",
            })
    return data


def parse_billing(html: str) -> dict[str, Any]:
    doc = _doc(html)
    text = _text(doc)
    saldo_match = re.search(r"SALDO UBSI\s+Rp\.?\s*([\d.]+)", text, re.I)
    if not saldo_match:
        saldo_match = re.search(r"Rp\.?\s*([\d.]+)\s+SALDO UBSI", text, re.I)
    saldo = int(saldo_match.group(1).replace(".", "")) if saldo_match else None

    semester = None
    for h3 in doc.xpath("//h3"):
        if "Ringkasan Pembayaran" in _text(h3):
            h5 = h3.xpath("following::h5[1]")
            if h5:
                semester = _text(h5[0]) or None
            break

    bayar_lunas = None
    labels = doc.xpath('//label[contains(., "Bayar Lunas")]')
    if labels:
        bayar_lunas = _money(_text(labels[0]))

    angsuran: list[dict[str, Any]] = []
    for heading in doc.xpath("//h2"):
        if "Riwayat Bayar Angsuran" not in _text(heading):
            continue
        cards = heading.xpath('ancestor::div[contains(concat(" ", normalize-space(@class), " "), " card ")][1]')
        if not cards:
            break
        rows = cards[0].xpath(
            './/div[contains(concat(" ", normalize-space(@class), " "), " d-flex ") '
            'and contains(concat(" ", normalize-space(@class), " "), " mb-3 ")]'
        )
        for row in rows:
            h5s = row.xpath(".//h5")
            if not h5s:
                continue
            left = h5s[0]
            full = _text(left)
            m_ke = re.search(r"Angsuran\s+Ke-(\d+)", full, re.I)
            if not m_ke:
                continue
            badges = left.xpath('.//span[contains(concat(" ", normalize-space(@class), " "), " badge ")]')
            badge_text = _text(badges[0]).upper() if badges else ""
            status = "LUNAS" if "LUNAS" in badge_text else "BELUM_LUNAS"
            due_nodes = left.xpath('.//span[contains(concat(" ", normalize-space(@class), " "), " font-12 ")]')
            due_raw = _text(due_nodes[0]) if due_nodes else ""
            m_due = re.search(r"s/d\s+(.+)", due_raw, re.I)
            jatuh_tempo = _iso_date(m_due.group(1)) if m_due else None
            nominal_nodes = row.xpath('.//div[contains(concat(" ", normalize-space(@class), " "), " ms-auto ")]//h5')
            if not nominal_nodes:
                nominal_nodes = h5s[-1:] if len(h5s) > 1 else []
            nominal = _money(_text(nominal_nodes[0])) if nominal_nodes else None
            angsuran.append({
                "ke": int(m_ke.group(1)),
                "status": status,
                "nominal": nominal,
                "jatuh_tempo": jatuh_tempo,
            })
        break

    return {
        "saldo_ubsi": saldo,
        "semester": semester,
        "bayar_lunas": bayar_lunas,
        "angsuran": angsuran,
    }


def parse_kip(html: str) -> Optional[dict[str, Any]]:
    doc = _doc(html)
    text = _text(doc)
    if "Khusus Mahasiswa Penerima KIP" not in text or "Jaket Almamater" not in text:
        return None
    rows = doc.xpath('.//div[contains(concat(" ", normalize-space(@class), " "), " d-flex ")]')
    items: list[dict[str, Any]] = []
    total = None
    for row in rows:
        row_text = _text(row)
        if "Total Bayar" in row_text:
            h3 = row.xpath(".//h3")
            total = _money(_text(h3[0])) if h3 else None
            continue
        h5s = row.xpath(".//h5")
        if len(h5s) < 2:
            continue
        nama = _text(h5s[0])
        nominal = _money(_text(h5s[-1]))
        if nama and nominal is not None:
            items.append({"nama": nama, "nominal": nominal})
    if not items and total is None:
        return None
    return {"tersedia": True, "items": items, "total": total}


def parse_payments(html: str) -> list[dict[str, Any]]:
    doc = _doc(html)
    details: dict[str, dict[str, Any]] = {}
    for menu in doc.xpath('//div[starts-with(@id, "menu-transaction-")]'):
        suffix = str(menu.get("id", "")).split("-")[-1]
        detail: dict[str, Any] = {}
        for row in menu.xpath(
            './/div[contains(concat(" ", normalize-space(@class), " "), " d-flex ")]'
        ):
            label_el = row.xpath('.//p[contains(concat(" ", normalize-space(@class), " "), " font-700 ")]')
            value_el = row.xpath('.//div[contains(concat(" ", normalize-space(@class), " "), " ms-auto ")]//p')
            if label_el and value_el:
                label = _text(label_el[0]).lower()
                value = _text(value_el[0])
                if label == "atas nama":
                    detail["atas_nama"] = value
                elif label == "nomor induk":
                    detail["nim"] = value
                elif label == "order id":
                    detail["order_id"] = value
                elif label == "periode bayar":
                    detail["periode"] = value
        cols: list[tuple[str, bool]] = []
        for col in menu.xpath(
            './/div[contains(concat(" ", normalize-space(@class), " "), " col-6 ")]'
        ):
            h4 = col.xpath("./h4")
            if h4:
                classes = (h4[0].get("class") or "").split()
                cols.append((_text(h4[0]), "text-end" in classes))
        pending_label = None
        for txt, is_value in cols:
            if not is_value:
                pending_label = txt.lower()
                continue
            if pending_label is None:
                continue
            if pending_label == "pembayaran":
                detail["pembayaran"] = txt
            elif pending_label == "tanggal":
                detail["tanggal"] = _iso_date(txt)
            elif pending_label == "nominal":
                detail["nominal"] = _money(txt)
            elif pending_label == "bank/merchant":
                detail["bank_merchant"] = txt
            elif pending_label == "virtual account":
                detail["virtual_account"] = txt
            elif pending_label == "tipe pembayaran":
                detail["tipe"] = txt
            elif pending_label == "status":
                detail["status"] = txt
            pending_label = None
        details[suffix] = detail

    items: list[dict[str, Any]] = []
    for link in doc.xpath('//a[starts-with(@data-menu, "menu-transaction-")]'):
        suffix = str(link.get("data-menu", "")).split("-")[-1]
        title = link.xpath(".//h1")
        if not title:
            continue
        title_text = _text(title[0])
        m = re.match(r"^(\d+)\s*-\s*(.+)$", title_text)
        periode = m.group(1) if m else None
        jenis = m.group(2).strip() if m else title_text
        order_p = link.xpath('.//p[contains(concat(" ", normalize-space(@class), " "), " font-11 ")]')
        nominal_el = link.xpath(".//h2")
        date_el = link.xpath('.//p[contains(concat(" ", normalize-space(@class), " "), " font-12 ")]')
        detail = details.get(suffix, {})
        items.append({
            "order_id": detail.get("order_id") or (_text(order_p[0]) if order_p else None),
            "jenis": jenis,
            "periode": detail.get("periode") or periode,
            "nominal": detail.get("nominal") if detail.get("nominal") is not None else (_money(_text(nominal_el[0])) if nominal_el else None),
            "tanggal": detail.get("tanggal") or (_iso_date(_text(date_el[0])) if date_el else None),
            "atas_nama": detail.get("atas_nama"),
            "nim": detail.get("nim"),
            "pembayaran": detail.get("pembayaran"),
            "bank_merchant": detail.get("bank_merchant"),
            "virtual_account": detail.get("virtual_account"),
            "tipe": detail.get("tipe"),
            "status": detail.get("status"),
        })
    return items


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def parse_fees(html: str) -> dict[str, Any]:
    doc = _doc(html)
    text = _text(doc)
    saldo = None
    m = re.search(r"Rp\.?\s*([\d.]+)\s+Saldo di UBSI", text, re.I)
    if m:
        saldo = int(m.group(1).replace(".", ""))

    kategori: list[dict[str, Any]] = []
    for block in doc.xpath('//div[starts-with(@id, "menu-bayar-")]'):
        block_id = str(block.get("id", ""))
        if not re.fullmatch(r"menu-bayar-\d+", block_id):
            continue
        h1s = block.xpath(".//h1")
        if not h1s:
            continue
        nama = _text(h1s[0])
        if not nama:
            continue
        block_text = _text(block)
        badges = block.xpath('.//span[contains(concat(" ", normalize-space(@class), " "), " badge ")]')
        badge_text = _text(badges[0]).upper() if badges else ""
        if badge_text:
            status = "BUKA" if badge_text in ("BUKA", "TERBUKA", "DIBUKA") else "DITUTUP"
        elif re.search(r"sedang ditutup|Pembayaran Ditutup", block_text, re.I):
            status = "DITUTUP"
        elif "Bayar Sekarang" in block_text:
            status = "BUKA"
        else:
            status = "DITUTUP"

        tgl_buka = None
        tgl_tutup = None
        for strong in block.xpath(".//strong"):
            label = _text(strong).lower()
            nxt = strong.xpath("following::p[1]")
            if not nxt:
                continue
            if label.startswith("tgl buka"):
                tgl_buka = _iso_datetime(_text(nxt[0]))
            elif label.startswith("tgl tutup"):
                tgl_tutup = _iso_datetime(_text(nxt[0]))

        nominal = _money(block_text)
        perhatian = ""
        h5s = block.xpath('.//h5[contains(., "Untuk Menjadi Perhatian")]')
        if h5s:
            p = h5s[0].xpath("following::p[1]")
            if p:
                perhatian = _text(p[0])
        deskripsi_parts: list[str] = []
        for p in block.xpath(".//p"):
            txt = _text(p)
            if not txt or txt == perhatian:
                continue
            if "Klik pada Bayar Sekarang" in txt and "Lakukan pembayaran H+1" in txt:
                continue
            if txt.startswith("Tgl "):
                continue
            if p.xpath('ancestor::div[contains(concat(" ", normalize-space(@class), " "), " col-4 ")]'):
                continue
            if re.fullmatch(r"\d{1,2}-\d{1,2}-\d{4}( \d{2}:\d{2}:\d{2})?", txt):
                continue
            if txt.upper() in ("BUKA", "TERBUKA", "DITUTUP"):
                continue
            deskripsi_parts.append(txt)
        kategori.append({
            "slug": _slug(nama),
            "nama": nama,
            "status": status,
            "tgl_buka": tgl_buka,
            "tgl_tutup": tgl_tutup,
            "nominal": nominal,
            "deskripsi": " ".join(dict.fromkeys(deskripsi_parts)),
            "perhatian": perhatian,
        })
    return {"saldo_ubsi": saldo, "kategori": kategori}


def parse_wallet(html: str) -> dict[str, Any]:
    doc = _doc(html)
    text = _text(doc)
    saldo_ubsi = None
    for pattern in (
        r"SALDO UBSI\s+Rp\.?\s*([\d.]+)",
        r"Rp\.?\s*([\d.]+)\s+SALDO UBSI",
        r"Rp\.?\s*([\d.]+)\s+Saldo di UBSI",
    ):
        m = re.search(pattern, text, re.I)
        if m:
            saldo_ubsi = int(m.group(1).replace(".", ""))
            break
    saldo_input = doc.xpath('//*[@id="tampilSaldo"]')
    if saldo_ubsi is None and saldo_input:
        saldo_ubsi = _money(saldo_input[0].get("value") or "")

    motion_saldo = None
    m_motion = re.search(r"Saldo\s+(?:MotionPay|PAY|BSI PAY)[^R]{0,80}Rp\.?\s*([\d.]+)", text, re.I)
    if m_motion:
        motion_saldo = int(m_motion.group(1).replace(".", ""))
    registered = motion_saldo is not None or bool(saldo_input)
    if "Aktivasi/Re-Aktivasi Pengguna EWallet" in text:
        registered = False

    return {
        "saldo_ubsi": saldo_ubsi,
        "motionpay": {"registered": registered, "saldo": motion_saldo},
    }


def parse_inbox(html: str) -> list[dict[str, Any]]:
    doc = _doc(html)
    tabs = doc.xpath('//*[@id="tab-1"]') or doc.xpath('//*[@id="tab-group-1"]') or [doc]
    tab = tabs[0]
    tab_text = _text(tab)
    if "<" in tab_text and "content" in tab_text:
        fragment = lxml_html.fragment_fromstring(html_lib.unescape(tab_text), create_parent="div")
        blocks = fragment.xpath('.//div[contains(concat(" ", normalize-space(@class), " "), " content ")]')
    else:
        blocks = tab.xpath('.//div[contains(concat(" ", normalize-space(@class), " "), " content ")]')
    items: list[dict[str, Any]] = []
    for block in blocks:
        h5 = block.xpath(".//h5")
        strong = block.xpath(".//strong")
        if not h5:
            continue
        judul = _text(h5[0])
        if not judul:
            continue
        items.append({
            "judul": judul,
            "tanggal": _iso_date(_text(strong[0])) if strong else None,
        })
    return items
