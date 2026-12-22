from pathlib import Path

from app import bsiid_parser as parser

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_profile_from_fixture():
    data = parser.parse_profile(load("bsiid_profile.html"))

    assert data["nim"] == "12345678"
    assert data["nama"] == "Nama Mahasiswa"
    assert data["tahun_masuk"] == "2026-1"
    assert data["kelas"] == "00.0A.00"
    assert data["fakultas"] == "FTI - Teknik & Informatika"
    assert data["prodi"] == "s1 - Informatika"
    assert data["kampus"] == "UBSI Contoh"
    assert data["email"] == "dummy@example.com"
    assert data["telepon"] == "080000000000"
    assert data["tagihan_belum_terbayar"] is True
    assert len(data["pengumuman"]) == 1
    item = data["pengumuman"][0]
    assert item["judul"].startswith("Pendaftaran Bimbingan Skripsi")
    assert item["tanggal_mulai"] == "2020-01-01"
    assert item["tanggal_selesai"] == "2020-01-01"
    assert "MyUBSI Student" in item["isi"]


def test_parse_billing_from_fixture():
    data = parser.parse_billing(load("bsiid_billing.html"))

    assert data["saldo_ubsi"] == 1
    assert data["semester"] == "Biaya Kuliah Smt-01"
    assert data["bayar_lunas"] == 111111
    assert data["angsuran"] == [
        {"ke": 1, "status": "LUNAS", "nominal": 111111, "jatuh_tempo": None},
        {"ke": 2, "status": "LUNAS", "nominal": 111111, "jatuh_tempo": "2026-12-10"},
        {"ke": 3, "status": "BELUM_LUNAS", "nominal": 111111, "jatuh_tempo": "2027-01-10"},
    ]


def test_parse_kip_from_fixture():
    data = parser.parse_kip(load("bsiid_kip.html"))

    assert data is not None
    assert data["tersedia"] is True
    assert data["total"] == 1
    assert {"nama": "Jaket Almamater", "nominal": 1} in data["items"]
    assert {"nama": "Pendukung Diluar Pembelajaran", "nominal": 1} in data["items"]
    assert parser.parse_kip(load("bsiid_billing.html")) is None


def test_parse_payments_from_fixture():
    items = parser.parse_payments(load("bsiid_payments.html"))

    assert len(items) == 2
    first = items[0]
    assert first["order_id"] == "111111111234567850001"
    assert first["jenis"] == "Biaya Kuliah"
    assert first["periode"] == "261"
    assert first["nominal"] == 111111
    assert first["tanggal"] == "2020-01-01"
    assert first["atas_nama"] == "Nama Mahasiswa"
    assert first["nim"] == "12345678"
    assert first["bank_merchant"] == "bca"
    assert first["virtual_account"] == "11111111111111111111111"
    assert first["tipe"] == "bank_transfer"
    assert first["status"] == "SUKSES"

    second = items[1]
    assert second["jenis"] == "Seminar SWE"
    assert second["order_id"] == "111111111112345678001"


def test_parse_fees_from_fixture():
    data = parser.parse_fees(load("bsiid_fees.html"))

    assert data["saldo_ubsi"] == 1
    assert len(data["kategori"]) == 10
    by_slug = {k["slug"]: k for k in data["kategori"]}

    assert set(by_slug) == {
        "biaya-kuliah",
        "cuti-akademik",
        "mutasi",
        "kegiatan",
        "seminar-swe",
        "ujian-her",
        "skripsi-ta",
        "skripsi-ta-perbaikan",
        "wisuda",
        "admin-jaket-kip",
    }
    assert by_slug["biaya-kuliah"]["status"] == "DITUTUP"
    assert by_slug["wisuda"]["status"] == "BUKA"
    assert by_slug["wisuda"]["tgl_buka"] == "2020-01-01 00:00:00"
    assert by_slug["wisuda"]["tgl_tutup"] == "2020-01-01 23:59:59"
    assert by_slug["seminar-swe"]["nominal"] == 100253
    assert "Entrepreneur" in by_slug["seminar-swe"]["deskripsi"]
    assert by_slug["kegiatan"]["status"] == "DITUTUP"
    assert by_slug["kegiatan"]["tgl_buka"] == "2020-01-01 00:00:01"
    assert "01-01-2020" not in by_slug["kegiatan"]["deskripsi"]


def test_parse_wallet_unregistered_from_fixture():
    data = parser.parse_wallet(load("bsiid_wallet.html"))

    assert data["motionpay"]["registered"] is False
    assert data["motionpay"]["saldo"] is None


def test_parse_inbox_from_fixture():
    items = parser.parse_inbox(load("bsiid_inbox.html"))

    assert len(items) == 1
    assert items[0]["judul"] == "Kamu telah menerima Top Up sebesar Rp 111.111 dari Bank PERMATA"
    assert items[0]["tanggal"] == "2022-09-27"


def test_empty_and_unrelated_markup_does_not_crash():
    assert parser.parse_profile("") == {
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
    assert parser.parse_billing("") == {
        "saldo_ubsi": None,
        "semester": None,
        "bayar_lunas": None,
        "angsuran": [],
    }
    assert parser.parse_kip("<html><body>kosong</body></html>") is None
    assert parser.parse_payments("") == []
    assert parser.parse_fees("") == {"saldo_ubsi": None, "kategori": []}
    assert parser.parse_wallet("")["motionpay"] == {"registered": False, "saldo": None}
    assert parser.parse_inbox("") == []
