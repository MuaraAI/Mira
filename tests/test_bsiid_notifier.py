import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app import notifier
from app.channel_validation import ALLOWED_CATEGORIES
from app.notifier import (
    CATEGORY_BSIID_BIAYA,
    CATEGORY_BSIID_PEMBAYARAN,
    CATEGORY_BSIID_TAGIHAN,
    WIB,
    plan_bsiid_events,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


NOW = datetime(2026, 12, 20, 9, 0, tzinfo=WIB)


def test_bsiid_categories_are_valid_channels():
    for category in (CATEGORY_BSIID_TAGIHAN, CATEGORY_BSIID_PEMBAYARAN, CATEGORY_BSIID_BIAYA):
        assert category in ALLOWED_CATEGORIES


def test_baseline_only_due_reminder_no_retroactive_events():
    billing = {
        "semester": "Biaya Kuliah Smt-01",
        "angsuran": [
            {"ke": 1, "status": "LUNAS", "nominal": 111111, "jatuh_tempo": "2026-12-10"},
            {"ke": 2, "status": "BELUM_LUNAS", "nominal": 111111, "jatuh_tempo": "2026-12-27"},
        ],
    }
    payments = [
        {"order_id": "A", "jenis": "Biaya Kuliah", "nominal": 111111, "tanggal": "2026-12-01", "status": "SUKSES"}
    ]
    fees = {
        "kategori": [
            {"slug": "wisuda", "nama": "Wisuda", "status": "BUKA", "nominal": None, "tgl_tutup": None}
        ]
    }
    events, snapshot = plan_bsiid_events(None, billing, payments, fees, NOW)

    assert len(events) == 1
    event = events[0]
    assert event["category"] == CATEGORY_BSIID_TAGIHAN
    assert event["dedupe"] == "due:2:2026-12-27:7"
    assert "Angsuran 2" in event["title"]
    assert snapshot == {
        "orders": ["A"],
        "installments": {"1": "LUNAS", "2": "BELUM_LUNAS"},
        "fee_status": {"wisuda": "BUKA"},
    }


def test_new_payment_and_installment_lunas_trigger_once():
    previous = {
        "orders": ["A"],
        "installments": {"1": "LUNAS", "2": "BELUM_LUNAS"},
        "fee_status": {},
    }
    billing = {
        "semester": "Biaya Kuliah Smt-01",
        "angsuran": [
            {"ke": 1, "status": "LUNAS", "nominal": 111111, "jatuh_tempo": None},
            {"ke": 2, "status": "LUNAS", "nominal": 111111, "jatuh_tempo": "2026-12-10"},
        ],
    }
    payments = [
        {"order_id": "B", "jenis": "Seminar SWE", "nominal": 100253, "tanggal": "2026-12-19", "status": "SUKSES"}
    ]
    events, snapshot = plan_bsiid_events(previous, billing, payments, {}, NOW)

    assert {e["dedupe"] for e in events} == {"order:B", "angsuran-lunas:2"}
    assert all(e["category"] == CATEGORY_BSIID_PEMBAYARAN for e in events)
    assert snapshot["orders"] == ["B"]

    # Data sama pada siklus berikutnya: tidak ada event baru.
    again, _ = plan_bsiid_events(snapshot, billing, payments, {}, NOW)
    assert again == []


def test_fee_category_opening_triggers_event():
    previous = {"orders": [], "installments": {}, "fee_status": {"seminar-swe": "DITUTUP", "wisuda": "BUKA"}}
    fees = {
        "kategori": [
            {
                "slug": "seminar-swe",
                "nama": "Seminar SWE",
                "status": "BUKA",
                "nominal": 100253,
                "tgl_tutup": "2026-12-31 23:59:59",
            },
            {"slug": "wisuda", "nama": "Wisuda", "status": "BUKA", "nominal": None, "tgl_tutup": None},
        ]
    }
    events, _ = plan_bsiid_events(previous, {"angsuran": []}, [], fees, NOW)

    assert len(events) == 1
    event = events[0]
    assert event["category"] == CATEGORY_BSIID_BIAYA
    assert event["dedupe"] == "fee-open:seminar-swe"
    assert "Seminar SWE" in event["title"]
    assert "100.253" in event["body"]


@pytest.mark.asyncio
async def test_process_bsiid_nim_sends_events_and_saves_snapshot(monkeypatch):
    pages = {
        "mahasiswa/bsipay_main/baku_kuliah_v2": load("bsiid_billing.html"),
        "mahasiswa/riwayat_bayar": load("bsiid_payments.html"),
        "mahasiswa/bsipay/info_bayar": load("bsiid_fees.html"),
    }

    async def fetch_page(nim, password, path):
        return pages[path]

    monkeypatch.setattr("app.bsiid_client.bsiid_client.fetch_page", fetch_page)
    monkeypatch.setattr(notifier, "_claim", AsyncMock(return_value=True))
    monkeypatch.setattr(notifier, "_release", AsyncMock())
    deliver_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(notifier, "deliver", deliver_mock)

    previous = {
        "orders": ["111111111234567850001"],
        "installments": {"1": "LUNAS", "2": "LUNAS", "3": "LUNAS"},
        "fee_status": {
            "biaya-kuliah": "DITUTUP",
            "cuti-akademik": "DITUTUP",
            "mutasi": "DITUTUP",
            "kegiatan": "DITUTUP",
            "seminar-swe": "DITUTUP",
            "ujian-her": "DITUTUP",
            "skripsi-ta": "DITUTUP",
            "skripsi-ta-perbaikan": "DITUTUP",
            "wisuda": "DITUTUP",
            "admin-jaket-kip": "DITUTUP",
        },
    }
    redis = AsyncMock()
    redis.get.return_value = json.dumps(previous)
    redis.set = AsyncMock()
    monkeypatch.setattr(notifier, "_redis", AsyncMock(return_value=redis))

    sent = await notifier.process_bsiid_nim("12345678", "rahasia", NOW)

    # 1 order baru (Seminar SWE) + 2 kategori biaya BUKA (wisuda, admin-jaket-kip).
    assert sent == 3
    categories = {call.args[1] for call in deliver_mock.await_args_list}
    assert categories == {CATEGORY_BSIID_PEMBAYARAN, CATEGORY_BSIID_BIAYA}
    redis.set.assert_awaited_once()
    assert redis.set.await_args.args[0] == "ubsi:bsiid:state:12345678"


@pytest.mark.asyncio
async def test_collect_targets_unions_webhook_and_pwa():
    with (
        pytest.MonkeyPatch.context() as mp,
    ):
        mp.setattr(
            "app.channels_db.list_active_by_category",
            AsyncMock(return_value=[{"nim": "11111111"}]),
        )
        mp.setattr(
            "app.pwa_push_db.list_nims_with_category",
            AsyncMock(return_value=["22222222"]),
        )
        targets = await notifier.collect_bsiid_targets()
    assert targets == {"11111111", "22222222"}


@pytest.mark.asyncio
async def test_run_cycle_skips_unlinked_nim(monkeypatch):
    monkeypatch.setattr(notifier, "_claim", AsyncMock(return_value=True))
    monkeypatch.setattr(notifier, "collect_bsiid_targets", AsyncMock(return_value={"99999999"}))
    monkeypatch.setattr("app.account_links.get_link_status", AsyncMock(return_value="unlinked"))
    process_mock = AsyncMock(return_value=1)
    monkeypatch.setattr(notifier, "process_bsiid_nim", process_mock)

    sent = await notifier.run_bsiid_notify_cycle(NOW)

    assert sent == 0
    process_mock.assert_not_awaited()
