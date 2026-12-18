from pathlib import Path

import pytest

from app.modules.elibrary import (
    parse_book_detail,
    parse_datatable,
    parse_downloads,
    parse_item_detail,
    parse_member_dashboard,
    parse_member_profile,
    parse_member_questionnaire,
    parse_member_record_detail,
    parse_opac_search,
    parse_reference_services,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_opac_search():
    html = (FIXTURES / "el_search_ok.html").read_text(encoding="utf-8")
    data = parse_opac_search(html)
    assert data["total_count"] == 967
    assert len(data["items"]) >= 10
    first = data["items"][0]
    assert first["title"] != ""
    assert "readbook" in first["url"]
    assert first["id"] != ""
    assert first["kind"] == "buku"


def test_parse_opac_search_buku_metadata():
    html = (FIXTURES / "el_search_buku.html").read_text(encoding="utf-8")
    data = parse_opac_search(html)
    assert data["total_count"] == 2
    assert len(data["items"]) == 2
    item = data["items"][0]
    assert item["kind"] == "buku"
    assert item["id"] == "111"
    assert item["title"] == "Buku Contoh: Edisi Lengkap"
    assert item["authors"] == ["Penulis Dummy"]
    assert item["publisher"] == "Penerbit Dummy"
    assert item["year"] == 2024
    assert item["edition"] == "2"
    assert item["isbn"] == "978-000-000"
    assert item["description"] == "120 hal"
    assert item["code"] == "111"
    assert item["classification"] == "005.1"
    assert item["copies"] == 4
    assert item["libraries_count"] == 2
    assert item["views"] == 12
    assert item["borrowed_count"] == 3
    assert item["keywords"] == ["Data", "Basis Data"]
    assert item["cover_url"] == "https://elibrary.bsi.ac.id/assets/images/buku/111.jpg"


@pytest.mark.parametrize(
    ("fixture", "kind", "item_id", "total"),
    [
        ("el_search_skripsi.html", "skripsi", "B263260223", 2),
        ("el_search_jurnal.html", "jurnal", "20012", 2),
        ("el_search_prosiding.html", "prosiding", "25005", 1),
        ("el_search_ebook.html", "ebook", "210134", 2),
    ],
)
def test_parse_opac_search_non_book_collections(fixture, kind, item_id, total):
    html = (FIXTURES / fixture).read_text(encoding="utf-8")
    data = parse_opac_search(html)
    assert data["total_count"] == total
    assert data["items"]
    item = data["items"][0]
    assert item["kind"] == kind
    assert item["id"] == item_id
    assert item["title"]
    assert item["url"].startswith("https://elibrary.bsi.ac.id/")


def test_parse_opac_search_skripsi_details():
    html = (FIXTURES / "el_search_skripsi.html").read_text(encoding="utf-8")
    item = parse_opac_search(html)["items"][0]
    assert item["authors"] == ["Penulis Dummy Satu"]
    assert item["year"] == 2026
    assert item["views"] == 22
    assert item["keywords"] == ["Kunci Satu", "Kunci Dua"]
    assert "Lihat Selengkapnya" not in (item["abstract"] or "")


def test_parse_opac_search_jurnal_and_ebook_details():
    jurnal = parse_opac_search((FIXTURES / "el_search_jurnal.html").read_text(encoding="utf-8"))["items"][0]
    assert jurnal["publisher"] == "Universitas Dummy"
    assert jurnal["category"] == "Nasional"
    assert jurnal["isbn"] == "2460-3465"
    assert jurnal["copies"] == 29

    ebook = parse_opac_search((FIXTURES / "el_search_ebook.html").read_text(encoding="utf-8"))["items"][0]
    assert ebook["authors"] == ["Penulis Ebook"]
    assert ebook["publisher"] == "Penerbit Ebook"
    assert ebook["year"] == 2006
    assert ebook["edition"] == "1"
    assert ebook["isbn"] == "1-904811-30-2"
    assert ebook["code"] == "210134"
    assert ebook["views"] == 317
    assert ebook["keywords"] == ["Database"]


def test_parse_book_detail():
    html = (FIXTURES / "el_book_detail.html").read_text(encoding="utf-8")
    data = parse_book_detail(html)
    assert data["kode_buku"] == "206060"
    assert "Metode penelitian" in data["judul_buku"]
    assert data["penulis"] == "Sugiyono"
    assert data["penerbit"] == "ALFABETA"
    assert data["tahun"] == 2017
    assert data["stok"] == 3
    assert data["eksemplar"] == 3
    assert data["isbn"] == "979-8433-64-0"
    assert data["petugas"] == "Rahidzat"
    assert data["tersedia_di"] == ["Kramat 98", "Cengkareng"]
    assert data["kata_kunci"] == ["Metode Penelitian"]
    assert data["opsi_perpustakaan"] == [
        {"kode": "B2", "nama": "Kramat 98", "stok": 1},
        {"kode": "M1", "nama": "Cengkareng", "stok": 2},
    ]


def test_parse_book_detail_synopsis():
    html = (FIXTURES / "el_book_detail_synopsis.html").read_text(encoding="utf-8")
    data = parse_book_detail(html)
    assert data["sinopsis"] == "Sinopsis lengkap buku dummy untuk menguji parser tab sinopsis."
    assert data["petugas"] == "Petugas Dummy"
    assert data["stok"] == 3
    assert data["eksemplar"] == 4


def test_parse_item_detail_ta_and_skripsi():
    ta = parse_item_detail((FIXTURES / "el_item_ta.html").read_text(encoding="utf-8"), "ta")
    assert ta["kind"] == "ta"
    assert ta["judul"] == "Rancang Bangun Sistem Dummy"
    assert ta["nim"] == "11217016"
    assert ta["nama"] == "PENULIS DUMMY"
    assert ta["prodi"] == "Sistem Informasi Akuntansi"
    assert ta["kampus"] == "Fatmawati A"
    assert ta["tahun"] == 2024
    assert ta["pembimbing"] == "Pembimbing Dummy"
    assert ta["kode"] == "0043.D3.11.TA.I.2024"
    assert ta["status_akses"] == "Open Access"
    assert ta["diinput_oleh"] == "AXD"
    assert ta["terakhir_update"] == "30 Oktober 2024"
    assert ta["dilihat"] == 530
    assert "Abstrak tugas akhir dummy" in ta["abstrak"]
    assert ta["full_text_tersedia"] is True

    skripsi = parse_item_detail((FIXTURES / "el_item_skripsi.html").read_text(encoding="utf-8"), "skripsi")
    assert skripsi["kind"] == "skripsi"
    assert skripsi["judul"] == "Skripsi Dummy Dua"
    assert skripsi["status_akses"] == "Private"
    assert skripsi["nim"] == "63251392"
    assert skripsi["dilihat"] == 23
    assert skripsi["full_text_tersedia"] is False


def test_parse_item_detail_serial_and_ebook():
    jurnal = parse_item_detail((FIXTURES / "el_item_jurnal.html").read_text(encoding="utf-8"), "jurnal")
    assert jurnal["nama"] == "Jurnal Dummy"
    assert jurnal["issn_isbn"] == "2460-3465"
    assert jurnal["kategori"] == "Nasional"
    assert jurnal["publisher"] == "Universitas Dummy"
    assert jurnal["website"] == "https://ejournal.example.test/jurnal"
    assert jurnal["kode"] == "20012"
    assert jurnal["disimpan_di"] == ["Pemuda", "Kramat 98"]
    assert jurnal["dilihat"] == 1382

    prosiding = parse_item_detail((FIXTURES / "el_item_prosiding.html").read_text(encoding="utf-8"), "prosiding")
    assert prosiding["nama"] == "Prosiding Dummy"
    assert prosiding["kategori"] == "Internasional"
    assert prosiding["disimpan_di"] == ["Yogyakarta", "BSD"]

    ebook = parse_item_detail((FIXTURES / "el_item_ebook_auth.html").read_text(encoding="utf-8"), "ebook")
    assert ebook["kind"] == "ebook"
    assert ebook["kode_ebook"] == "210134"
    assert ebook["judul"] == "Ebook Dummy"
    assert ebook["penulis"] == "Penulis Ebook"
    assert ebook["bahasa"] == "Inggris"
    assert ebook["penerbit"] == "Penerbit Ebook"
    assert ebook["edisi"] == "1"
    assert ebook["tahun"] == 2006
    assert ebook["isbn"] == "1-904811-30-2"
    assert ebook["petugas_input"] == "Petugas Dummy"
    assert ebook["tanggal_input"] == "29 Januari 2021"
    assert ebook["dilihat"] == 319
    assert ebook["pdf_url"] == "https://elibrary.bsi.ac.id/assets/fileebook/210134.pdf"
    assert ebook["baca_url"].startswith("https://elibrary.bsi.ac.id/assets/pdfview/ViewerJS/")
    assert ebook["login_required"] is False


def test_parse_item_detail_ebook_requires_login():
    data = parse_item_detail((FIXTURES / "el_item_ebook_public.html").read_text(encoding="utf-8"), "ebook")
    assert data["login_required"] is True
    assert data["baca_url"] is None
    assert data["pdf_url"] is None


def test_parse_downloads():
    payload = (FIXTURES / "el_downloads.json").read_text(encoding="utf-8")
    data = parse_downloads(payload)
    assert data["total_count"] == 2
    assert len(data["items"]) == 2
    first = data["items"][0]
    assert first["no"] == 1
    assert first["nama"] == "PANDUAN E-JOURNAL DUMMY"
    assert first["kategori"] == "Panduan Lain"
    assert first["tanggal_update"] == "2025-12-11 15:57:27"
    assert first["url"] == "https://elibrary.bsi.ac.id/homepage/download/dokumen/20260706090331-panduan.pdf"
    assert data["items"][1]["url"] == "https://elibrary.bsi.ac.id/homepage/download/dokumen/20230619094655-profil.pdf"


def test_parse_member_parsers():
    dashboard = parse_member_dashboard((FIXTURES / "el_member_dashboard.html").read_text(encoding="utf-8"))
    assert dashboard["belum_pernah_pinjam"] is True
    assert dashboard["tahun_grafik"] == 2026
    assert len(dashboard["aktivitas"]) == 2
    assert dashboard["aktivitas"][0]["waktu"] == "18 Dec 20:40:49"
    assert "Melakukan login" in dashboard["aktivitas"][0]["teks"]

    profile = parse_member_profile((FIXTURES / "el_member_profile.html").read_text(encoding="utf-8"))
    assert profile == {
        "nim": "12345678",
        "nama": "Nama Dummy",
        "kode_kampus": "K1",
        "kode_prodi": "P1",
        "kelas": "15.1A.01",
    }
    assert "email" not in profile
    assert "alamat" not in profile

    questionnaire = parse_member_questionnaire((FIXTURES / "el_member_kuesioner.html").read_text(encoding="utf-8"))
    assert questionnaire["aktif"] is False

    reference = parse_reference_services((FIXTURES / "el_member_reference.html").read_text(encoding="utf-8"))
    assert reference["form_tersedia"] is True
    assert reference["columns"][0] == "Tgl Pengajuan"
    assert reference["items"] == []


def test_parse_datatable_maps_fields():
    payload = (FIXTURES / "el_member_loans.json").read_text(encoding="utf-8")
    fields = ["nib", "tgl_pinjam", "tgl_harus_kembali", "petugas_pinjam", "tgl_kembali", "telat", "denda", "petugas_kembali"]
    data = parse_datatable(payload, fields)
    assert data["total"] == 1
    assert data["filtered"] == 1
    assert data["items"][0]["nib"] == "NIB-1"
    assert data["items"][0]["denda"] == "0"
    assert data["items"][0]["petugas_kembali"] == "Petugas B"


def test_parse_opac_filter_total_and_publisher():
    html = (FIXTURES / "el_filter_buku.html").read_text(encoding="utf-8")
    data = parse_opac_search(html)
    assert data["total_count"] == 5671
    assert len(data["items"]) == 2
    first = data["items"][0]
    assert first["classification"] == "005.1"
    assert first["publisher"] == "Penerbit Filter"
    assert first["year"] == 2024
    assert first["edition"] == "1"
    assert first["isbn"] == "978-000-111"
    assert first["description"] == "120 hal"


def test_parse_member_record_detail():
    html = (FIXTURES / "el_member_detail.html").read_text(encoding="utf-8")
    data = parse_member_record_detail(html)
    assert data["fields"]["nib"] == "NIB-1"
    assert data["fields"]["judul_buku"] == "Buku Detail"
    assert data["fields"]["penulis"] == "Penulis Detail"
    assert data["fields"]["tgl_pinjam"] == "2026-01-01"
    assert data["fields"]["denda"] == "Rp0"
    assert "catatan" in data["fields"]


def test_parse_datatable_extracts_action_ids():
    bookings = parse_datatable(
        (FIXTURES / "el_member_action_ids.json").read_text(encoding="utf-8"),
        ["kode_booking", "nim", "kode_buku", "tgl_booking", "tgl_ambil", "perpustakaan", "aksi"],
    )["items"][0]
    assert bookings["id"] == "123"
    assert bookings["detail_id"] == "123"
    assert bookings["delete_id"].startswith("123-BK-1")
    assert bookings["delete_pid"] == "123"

    proposals = parse_datatable(
        (FIXTURES / "el_member_proposal_action_ids.json").read_text(encoding="utf-8"),
        ["no", "judul", "penulis", "penerbit", "tahun", "tgl_entry", "alasan", "aksi"],
    )["items"][0]
    assert proposals["id"] == "501"
    assert proposals["detail_id"] == "501"
