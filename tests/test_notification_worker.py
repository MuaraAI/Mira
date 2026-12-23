from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import asyncio

import pytest

from app.modules.news import _h1_slot as REAL_H1_SLOT  # sebelum di-patch fixture


def _tomorrow_name() -> str:
    """Nama hari besok (WIB) agar test tidak depend pada hari eksekusi."""
    days = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
    return days[(datetime.now(ZoneInfo("Asia/Jakarta")) + timedelta(days=1)).weekday()]


def _future_exam_date(days_ahead: int = 10) -> str:
    """Tanggal ujian > besok (WIB) agar test selalu menguji cabang rilis jadwal."""
    months = [
        "Januari", "Februari", "Maret", "April", "Mei", "Juni",
        "Juli", "Agustus", "September", "Oktober", "November", "Desember",
    ]
    target = (datetime.now(ZoneInfo("Asia/Jakarta")) + timedelta(days=days_ahead)).date()
    return f"{target.day} {months[target.month - 1]} {target.year}"


@pytest.fixture(autouse=True)
def temp_channel_db(monkeypatch, tmp_path):
    monkeypatch.setattr("app.config.settings.SQLITE_DB_PATH", str(tmp_path / "notifications.db"))
    from app.channels_db import init_db
    from app.pwa_push_db import init_pwa_db
    init_db()
    init_pwa_db()


@pytest.fixture(autouse=True)
def evening_window(monkeypatch):
    """Pengingat H-1 pakai slot 19:00/21:00 WIB; test tidak boleh bergantung jam eksekusi."""
    monkeypatch.setattr("app.modules.news._h1_window_open", lambda now=None: True)
    monkeypatch.setattr("app.modules.news._h1_slot", lambda now=None: 19)



@pytest.mark.asyncio
async def test_schedule_notification_payload_uses_tomorrow_courses():
    from app.modules.news import build_schedule_notification

    now = datetime(2026, 10, 20, 8, 0, tzinfo=timezone.utc)
    payload = build_schedule_notification(
        [
            {"nama": "Dasar Pemrograman", "hari": "Rabu", "jam": "08:00 - 10:30", "ruang": "A1"},
            {"nama": "Bahasa Inggris", "hari": "Kamis", "jam": "10:30 - 12:00", "ruang": "B2"},
        ],
        now=now,
    )

    assert payload is not None
    assert payload["category"] == "matkul-besok"
    assert "Dasar Pemrograman" in payload["description"]
    assert "A1" in payload["description"]
    assert "Bahasa Inggris" not in payload["description"]


@pytest.mark.asyncio
async def test_poll_user_notifications_dispatches_schedule_for_active_user():
    from app.modules.news import poll_user_notifications

    active_channel = {
        "id": 7,
        "nim": "12345678",
        "type": "custom",
        "categories": ["matkul-besok"],
        "config": {"url": "https://example.com/webhook"},
    }
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[active_channel])),
        patch(
            "app.modules.news.session_store.get_credentials_for_nim",
            new=AsyncMock(return_value=("12345678", "student-pass", "elearning-pass")),
        ),
        patch(
            "app.modules.news.studentv2_client.fetch_page",
            new=AsyncMock(return_value="<html>schedule</html>"),
        ),
        patch("app.modules.news.parse_schedule", return_value=[{"nama": "Dasar Pemrograman", "hari": _tomorrow_name(), "jam": "08:00", "ruang": "A1"}]),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client") as get_client,
    ):
        redis = AsyncMock()
        redis.get.return_value = None
        get_client.return_value = redis
        count = await poll_user_notifications()

    assert count == 1
    dispatch.assert_awaited_once()


def test_channel_response_masks_delivery_secrets():
    from app.channels_db import mask_channel_config

    masked = mask_channel_config(
        "discord",
        {"url": "https://discord.com/api/webhooks/1234567890123/abcdefghijklmnopqrstuvwxyz123456"},
    )

    assert masked["url"].startswith("https://discord.com/api/webhooks/")
    assert "abcdefghijklmnopqrstuvwxyz123456" not in masked["url"]

    telegram = mask_channel_config(
        "telegram", {"bot_token": "123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJ", "chat_id": "-100123"}
    )
    assert telegram["bot_token"] != "123456:abcdefghijklmnopqrstuvwxyzABCDEFGHIJ"
    assert telegram["chat_id"] == "-100123"


@pytest.mark.asyncio
async def test_user_notification_falls_back_to_personal_api_key_credentials():
    from app.modules.news import _produce_user_category

    active_channel = {
        "id": 8,
        "nim": "12345678",
        "type": "custom",
        "categories": ["matkul-besok"],
        "config": {"url": "https://example.com/webhook"},
    }
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[active_channel])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=None)),
        patch("app.api_keys_db.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "student-pass", "elearning-pass"))),
        patch("app.modules.news.studentv2_client.fetch_page", new=AsyncMock(return_value="<html>schedule</html>")),
        patch("app.modules.news.parse_schedule", return_value=[{"nama": "Dasar Pemrograman", "hari": _tomorrow_name(), "jam": "08:00", "ruang": "A1"}]),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)),
        patch("app.modules.news.cache.get_client") as get_client,
    ):
        redis = AsyncMock()
        redis.get.return_value = None
        get_client.return_value = redis
        assert await _produce_user_category("matkul-besok") == 1


def test_validation_accepts_extended_notification_categories():
    from app.channel_validation import validate_channel_payload

    for cat in ("absen-kuliah", "nilai-keluar", "jadwal-ujian"):
        valid, err = validate_channel_payload(
            "discord",
            [cat],
            {"url": "https://discord.com/api/webhooks/1234567890/abcdefghijklmnopqrstuvwxyz123456"},
        )
        assert valid is True
        assert err == ""


@pytest.mark.asyncio
async def test_user_notification_dispatches_nilai_keluar():
    from app.modules.news import _produce_user_category

    active_channel = {
        "id": 10,
        "nim": "12345678",
        "type": "custom",
        "categories": ["nilai-keluar"],
        "config": {"url": "https://example.com/webhook"},
    }
    mock_grades = [
        {"kode": "104", "nama": "Bahasa Inggris I", "grade": "A", "total": 88.5}
    ]
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[active_channel])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.studentv2.studentv2_client.fetch_page", new=AsyncMock(return_value="<html>grades</html>")),
        patch("app.modules.studentv2.parse_grades", return_value=mock_grades),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client") as get_client,
    ):
        redis = AsyncMock()
        redis.get.return_value = None
        get_client.return_value = redis
        assert await _produce_user_category("nilai-keluar") == 1
        dispatch.assert_awaited_once()
        payload = dispatch.call_args[0][0]
        assert payload["category"] == "nilai-keluar"
        assert "Grade A" in payload["description"]


class _FakeClaims:
    """Pengganti app.notifier._claim: SET NX di memori."""

    def __init__(self, seen=()):
        self.keys = set(seen)

    async def __call__(self, key, ttl):
        if key in self.keys:
            return False
        self.keys.add(key)
        return True


@pytest.mark.asyncio
async def test_jadwal_ujian_skips_when_all_exams_past():
    """Regresi notif basi: jadwal UTS yang sudah lewat dikirim ulang tiap hari."""
    from app.modules.news import _produce_user_category

    channel = {"id": 12, "nim": "12345678", "type": "custom", "categories": ["jadwal-ujian"], "config": {"url": "https://example.com/w"}}
    siakad_fetch = AsyncMock(return_value="<table>x</table>")
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[channel])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", new=AsyncMock(return_value="<html/>")),
        patch("app.modules.elearning.pooled_elearning_client.fetch_cross_host", new=AsyncMock(return_value="<html/>")),
        patch("app.modules.elearning.parse_exam_types", return_value={"types": [{"key": "uts", "token": "t"}]}),
        patch(
            "app.modules.elearning.parse_exam_schedule",
            return_value={"exams": [{"mata_kuliah": "Basis Data", "tanggal_ujian": "10 November 2020 - 10 November 2020"}]},
        ),
        patch("app.modules.studentv2.studentv2_client.fetch_page", new=siakad_fetch),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client", return_value=AsyncMock()),
        patch("app.notifier._claim", new=_FakeClaims()),
    ):
        assert await _produce_user_category("jadwal-ujian") == 0
    dispatch.assert_not_awaited()
    siakad_fetch.assert_not_awaited()


@pytest.mark.asyncio
async def test_pengumuman_siakad_sent_once_per_announcement():
    """Regresi notif basi: pengumuman teratas yang sama dikirim tiap hari."""
    from app.modules.news import _produce_user_category

    channel = {"id": 13, "nim": "12345678", "type": "custom", "categories": ["pengumuman-siakad"], "config": {"url": "https://example.com/w"}}
    claims = _FakeClaims()
    announcements = [{"id": "a1", "title": "Lama", "pdf_url": None}]

    async def run():
        with (
            patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[channel])),
            patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
            patch("app.modules.news.studentv2_client.fetch_page", new=AsyncMock(return_value="<html/>")),
            patch("app.modules.news.parse_announcements", return_value=list(announcements)),
            patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)),
            patch("app.modules.news.cache.get_client", return_value=AsyncMock()),
            patch("app.notifier._claim", new=claims),
        ):
            return await _produce_user_category("pengumuman-siakad")

    assert await run() == 0  # siklus pertama: baseline, pengumuman lama tidak dikirim
    assert await run() == 0  # tidak ada pengumuman baru
    announcements.insert(0, {"id": "a2", "title": "Baru", "pdf_url": None})
    assert await run() == 1  # pengumuman baru dikirim sekali
    assert await run() == 0


@pytest.mark.asyncio
async def test_user_notification_dispatches_jadwal_ujian():
    from app.modules.news import _produce_user_category

    active_channel = {
        "id": 11,
        "nim": "12345678",
        "type": "custom",
        "categories": ["jadwal-ujian"],
        "config": {"url": "https://example.com/webhook"},
    }
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[active_channel])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.studentv2.studentv2_client.fetch_page", new=AsyncMock(side_effect=["<html>uts</html>", "<html>uas</html>", "<table>jadwal</table>"])),
        patch("app.modules.studentv2.parse_uts", return_value={"jadwal_online_url": "https://uts.bsi.ac.id/jadwal", "soal_offline_url": None}),
        patch("app.modules.studentv2.parse_uas", return_value={"jadwal_online_url": None, "soal_offline_url": None}),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client") as get_client,
        patch("app.notifier._claim", new=_FakeClaims(seen={"ubsi:notify:baseline:12345678:jadwal-ujian"})),
    ):
        redis = AsyncMock()
        redis.get.return_value = None
        get_client.return_value = redis
        assert await _produce_user_category("jadwal-ujian") == 1
        dispatch.assert_awaited_once()
        payload = dispatch.call_args[0][0]
        assert payload["category"] == "jadwal-ujian"
        assert "UTS" in payload["title"]


@pytest.mark.asyncio
async def test_worker_pushes_to_pwa_subscribers_without_any_webhook_channel():
    """Regresi: notifikasi otomatis dulu hanya ke webhook, pelanggan push PWA tidak pernah dapat."""
    from app.modules.news import _produce_user_category
    from app.pwa_push_db import add_subscription

    await add_subscription("12345679", "https://fcm.googleapis.com/fcm/send/abc", "k", "a", "HP")
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345679", "sp", "ep"))),
        patch("app.modules.news.studentv2_client.fetch_page", new=AsyncMock(return_value="<html/>")),
        patch("app.modules.news.parse_schedule", return_value=[{"nama": "Basis Data", "hari": _tomorrow_name(), "jam": "08:00", "ruang": "A1"}]),
        patch("app.pwa_webpush.dispatch_pwa_to_nim", new=AsyncMock(return_value=1)) as push,
        patch("app.modules.news.cache.get_client") as get_client,
    ):
        redis = AsyncMock()
        redis.get.return_value = None
        get_client.return_value = redis
        assert await _produce_user_category("matkul-besok") == 1

    push.assert_awaited_once()
    assert push.await_args.args[0] == "12345679"
    assert "Basis Data" in push.await_args.args[1]["body"]


@pytest.mark.asyncio
async def test_h1_reminder_is_skipped_outside_evening_window(monkeypatch):
    from app.modules.news import _produce_user_category
    from app.pwa_push_db import add_subscription

    monkeypatch.setattr("app.modules.news._h1_slot", lambda now=None: None)
    await add_subscription("12345679", "https://fcm.googleapis.com/fcm/send/abc", "k", "a", "HP")
    fetch = AsyncMock(return_value="<html/>")
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345679", "sp", "ep"))),
        patch("app.modules.news.studentv2_client.fetch_page", new=fetch),
        patch("app.modules.news.cache.get_client") as get_client,
    ):
        get_client.return_value = AsyncMock()
        assert await _produce_user_category("matkul-besok") == 0
    fetch.assert_not_awaited()


def test_h1_window_hours():
    _h1_window_open = REAL_H1_SLOT
    wib = ZoneInfo("Asia/Jakarta")
    assert not _h1_window_open(datetime(2026, 10, 20, 18, 0, tzinfo=wib))  # sebelum 19:00
    assert _h1_window_open(datetime(2026, 10, 20, 19, 0, tzinfo=wib))   # slot 1
    assert _h1_window_open(datetime(2026, 10, 20, 21, 30, tzinfo=wib))  # slot 2
    assert _h1_window_open(datetime(2026, 10, 20, 23, 59, tzinfo=wib))  # masih malam yang sama
    assert not _h1_window_open(datetime(2026, 10, 20, 0, 5, tzinfo=wib))
    assert not _h1_window_open(datetime(2026, 10, 20, 12, 0, tzinfo=wib))


@pytest.mark.asyncio
async def test_h1_reminder_sends_once_per_slot(monkeypatch):
    """Slot 19:00 dan 21:00 masing-masing kirim sekali: dedupe key per slot, bukan per hari."""
    from app.modules.news import _produce_user_category

    class FakeRedis:
        def __init__(self):
            self.kv: dict = {}

        async def get(self, key):
            return self.kv.get(key)

        async def set(self, key, value, ex=None, nx=False):
            if nx and key in self.kv:
                return False
            self.kv[key] = value
            return True

    redis = FakeRedis()
    fetch = AsyncMock(return_value="<html/>")
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[])),
        patch("app.pwa_push_db.list_nims_with_category", new=AsyncMock(return_value=["12345678"])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sp", "ep"))),
        patch("app.modules.news.studentv2_client.fetch_page", new=fetch),
        patch("app.modules.news.parse_schedule", return_value=[{"nama": "Dasar Pemrograman", "hari": _tomorrow_name(), "jam": "08:00", "ruang": "A1"}]),
        patch("app.modules.news.build_schedule_notification", return_value={"title": "Jadwal Besok", "description": "Ada kelas", "link": "x"}),
        patch("app.notifier.deliver", new=AsyncMock(return_value=2)),
        patch("app.modules.news.cache.get_client", new=AsyncMock(return_value=redis)),
        patch("app.modules.news._h1_slot", return_value=19),
    ):
        assert await _produce_user_category("matkul-besok") == 1
        assert await _produce_user_category("matkul-besok") == 0  # slot sama: dedupe

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[])),
        patch("app.pwa_push_db.list_nims_with_category", new=AsyncMock(return_value=["12345678"])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sp", "ep"))),
        patch("app.modules.news.studentv2_client.fetch_page", new=fetch),
        patch("app.modules.news.parse_schedule", return_value=[{"nama": "Dasar Pemrograman", "hari": _tomorrow_name(), "jam": "08:00", "ruang": "A1"}]),
        patch("app.modules.news.build_schedule_notification", return_value={"title": "Jadwal Besok", "description": "Ada kelas", "link": "x"}),
        patch("app.notifier.deliver", new=AsyncMock(return_value=2)),
        patch("app.modules.news.cache.get_client", new=AsyncMock(return_value=redis)),
        patch("app.modules.news._h1_slot", return_value=21),
    ):
        assert await _produce_user_category("matkul-besok") == 1  # slot baru: kirim lagi


@pytest.mark.asyncio
async def test_existing_pwa_subscribers_get_new_kelas_mulai_category_once(tmp_path, monkeypatch):
    import sqlite3

    from app.pwa_push_db import init_pwa_db, list_categories

    db = str(tmp_path / "legacy.db")
    monkeypatch.setattr("app.config.settings.SQLITE_DB_PATH", db)
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE pwa_push_subscriptions (id INTEGER PRIMARY KEY AUTOINCREMENT, nim TEXT NOT NULL,
          endpoint TEXT NOT NULL UNIQUE, p256dh TEXT NOT NULL, auth TEXT NOT NULL, device_name TEXT NOT NULL,
          is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT (datetime('now')), last_used_at TEXT);
        CREATE TABLE pwa_push_categories (nim TEXT NOT NULL, category TEXT NOT NULL, PRIMARY KEY (nim, category));
        INSERT INTO pwa_push_subscriptions (nim, endpoint, p256dh, auth, device_name) VALUES ('1', 'https://x/1', 'k', 'a', 'HP');
        INSERT INTO pwa_push_categories VALUES ('1', 'berita-kampus');
        """
    )
    conn.commit()
    conn.close()

    init_pwa_db()
    assert set(await list_categories("1")) == {
        "berita-kampus", "kelas-mulai", "bsiid-tagihan", "bsiid-pembayaran", "bsiid-biaya"
    }

    # Pengguna mematikan kategori itu: migrasi tidak boleh menyalakannya lagi saat server restart.
    from app.pwa_push_db import set_categories

    await set_categories("1", ["berita-kampus"])
    init_pwa_db()
    assert set(await list_categories("1")) == {"berita-kampus"}


class _NxRedis:
    """Redis mini dengan SET NX asli: klaim kedua harus gagal."""

    def __init__(self):
        self.kv: dict = {}

    async def get(self, key):
        return self.kv.get(key)

    async def set(self, key, value=None, nx=False, ex=None):
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    async def delete(self, *keys):
        for k in keys:
            self.kv.pop(k, None)

    async def incr(self, key):
        self.kv[key] = self.kv.get(key, 0) + 1
        return self.kv[key]


QUIZ_CATEGORY = {"id": 21, "nim": "12345678", "type": "custom", "categories": ["quiz-tugas"], "config": {"url": "https://example.com/webhook"}}


def _quiz_fetch_factory(exercise_html):
    async def fake_fetch(path, nim, password):
        if path == "/exercise":
            return exercise_html
        if path == "/sch":
            return (Path(__file__).parent / "fixtures" / "el_sch.html").read_text()
        return "<html></html>"  # halaman tugas lain: 0 tugas

    return fake_fetch


@pytest.mark.asyncio
async def test_user_notification_dispatches_new_quiz(monkeypatch):
    from unittest.mock import patch

    from app.modules.news import _produce_user_category

    exercise = (Path(__file__).parent / "fixtures" / "el_exercise.html").read_text()

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[QUIZ_CATEGORY])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_fetch_factory(exercise)),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client", return_value=_NxRedis()),
    ):
        sent = await _produce_user_category("quiz-tugas")

    assert sent == 1
    payload = dispatch.call_args[0][0]
    assert payload["category"] == "quiz-tugas"
    assert payload["title"].startswith("Kuis Baru")
    assert payload["link"].endswith("/dashboard/kuis")


@pytest.mark.asyncio
async def test_known_quiz_is_not_renotified(monkeypatch):
    from unittest.mock import patch

    from app.modules.news import _produce_user_category

    exercise = (Path(__file__).parent / "fixtures" / "el_exercise.html").read_text()
    redis = _NxRedis()

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[QUIZ_CATEGORY])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_fetch_factory(exercise)),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client", return_value=redis),
    ):
        assert await _produce_user_category("quiz-tugas") == 1
        assert await _produce_user_category("quiz-tugas") == 0  # kuis yang sama: tidak dikirim ulang

    assert dispatch.await_count == 1


def _assert_no_pending_claims(redis):
    leftover = [k for k in redis.kv if "quizseen" in k or "taskseen" in k or "notify:content:" in k or ":sent:" in k]
    assert leftover == [], f"klaim harus dilepas saat pengiriman gagal: {leftover}"


@pytest.mark.asyncio
async def test_quiz_claims_released_when_delivery_raises():
    """Kirim gagal exception tidak boleh menahan kuis/tugas 7-14 hari."""
    from app.modules.news import _produce_user_category

    redis = _NxRedis()

    async def boom(*args, **kwargs):
        raise RuntimeError("discord down")

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[QUIZ_CATEGORY])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_and_task_fetch_factory()),
        patch("app.notifier.deliver", new=boom),
        patch("app.modules.news.cache.get_client", return_value=redis),
    ):
        assert await _produce_user_category("quiz-tugas") == 0

    _assert_no_pending_claims(redis)


@pytest.mark.asyncio
async def test_quiz_claims_released_when_producer_times_out():
    """Timeout kategori (wait_for) membatalkan produksi, bukan mengunci klaim selamanya."""
    from app.modules.news import _produce_user_category

    redis = _NxRedis()

    async def slow_deliver(*args, **kwargs):
        await asyncio.sleep(30)
        return 1

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[QUIZ_CATEGORY])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_and_task_fetch_factory()),
        patch("app.notifier.deliver", new=slow_deliver),
        patch("app.modules.news.cache.get_client", return_value=redis),
    ):
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(_produce_user_category("quiz-tugas"), timeout=1.0)

    _assert_no_pending_claims(redis)


@pytest.mark.asyncio
async def test_jadwal_ujian_gate_suppresses_fake_notification():
    """Jika halaman jadwal UTS memuat gate 'belum dapat dilihat', jangan kirim notif."""
    from app.modules.news import _produce_user_category

    active_channel = {
        "id": 12,
        "nim": "12345678",
        "type": "custom",
        "categories": ["jadwal-ujian"],
        "config": {"url": "https://example.com/webhook"},
    }
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[active_channel])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.studentv2.studentv2_client.fetch_page", new=AsyncMock(side_effect=[
            "<html>uts</html>", "<html>uas</html>",
            "<script>Swal.fire({text: 'Mohon Maaf Jadwal UTS Belum Dapat Dilihat'});</script>"
        ])),
        patch("app.modules.studentv2.parse_uts", return_value={"jadwal_online_url": "https://uts.bsi.ac.id/jadwal", "soal_offline_url": None}),
        patch("app.modules.studentv2.parse_uas", return_value={"jadwal_online_url": None, "soal_offline_url": None}),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client") as get_client,
    ):
        redis = AsyncMock()
        redis.get.return_value = None
        get_client.return_value = redis
        # Gate aktif: harus 0 notifikasi (tidak ada false alarm)
        assert await _produce_user_category("jadwal-ujian") == 0
        dispatch.assert_not_called()


@pytest.mark.asyncio
async def test_get_schedule_fallback_to_elearning_when_siakad_fails():
    """Saat password SIAKAD kosong/gagal, get_schedule otomatis fallback ke Elearning MyBest."""
    from app.notifier import get_schedule

    fake_redis = AsyncMock()
    fake_redis.get.return_value = None
    fake_redis.set.return_value = True

    mock_courses = [
        {"nama": "Pemrograman Web", "hari": "Senin", "jam": "08:00 - 10:00", "ruang": "EL2-P1", "kode": "101"}
    ]

    with (
        patch("app.notifier._redis", return_value=fake_redis),
        patch("app.modules.studentv2.studentv2_client.fetch_page", side_effect=RuntimeError("SIAKAD down")),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", return_value="<html>sch</html>"),
        patch("app.modules.elearning.parse_courses", return_value=mock_courses),
    ):
        sch = await get_schedule("12345678", student_password=None, elearning_password="secret_el")
        assert len(sch) == 1
        assert sch[0]["nama"] == "Pemrograman Web"
        assert sch[0]["kode"] == "101"


@pytest.mark.asyncio
async def test_produce_user_category_skips_siakad_safely_when_unconnected():
    """Kategori khusus SIAKAD dilewati dengan aman saat password SIAKAD kosong tanpa crash."""
    from app.modules.news import _produce_user_category

    active_channel = {
        "id": 15,
        "nim": "12345678",
        "type": "custom",
        "categories": ["pengumuman-siakad", "nilai-keluar", "jadwal-ujian"],
        "config": {"url": "https://example.com/webhook"},
    }
    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[active_channel])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", None, "el_only"))),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
    ):
        # Tanpa password SIAKAD, ketiga kategori ini harus return 0 tanpa melempar exception crash
        assert await _produce_user_category("pengumuman-siakad") == 0
        assert await _produce_user_category("nilai-keluar") == 0
        assert await _produce_user_category("jadwal-ujian") == 0
        dispatch.assert_not_called()


def test_channel_request_allows_all_categories():
    """ChannelRequest harus mengizinkan seluruh kategori resmi (sampai 16) tanpa 422 error."""
    from app.modules.channels import ChannelRequest, ChannelCategoriesRequest
    from app.channel_validation import ALLOWED_CATEGORIES

    req = ChannelRequest(
        type="discord",
        categories=list(ALLOWED_CATEGORIES),
        config={"url": "https://discord.com/api/webhooks/12345678/abcdefghijklmnopqrstuvwxyz0123456789"}
    )
    assert len(req.categories) == len(ALLOWED_CATEGORIES)

    cat_req = ChannelCategoriesRequest(categories=list(ALLOWED_CATEGORIES))
    assert len(cat_req.categories) == len(ALLOWED_CATEGORIES)


def test_parse_indonesian_date_helper():
    """Helper _parse_indonesian_date mampu mem-parse berbagai variasi tanggal Indo."""
    from datetime import date
    from app.modules.news import _parse_indonesian_date

    assert _parse_indonesian_date("10 November 2026 - 10 November 2026") == date(2026, 11, 10)
    assert _parse_indonesian_date("21 Oktober 2026") == date(2026, 10, 21)
    assert _parse_indonesian_date("01 Januari 2027") == date(2027, 1, 1)
    assert _parse_indonesian_date("") is None
    assert _parse_indonesian_date("invalid date") is None


@pytest.mark.asyncio
async def test_produce_user_category_dispatches_ujiankampusa_release():
    """Kategori jadwal-ujian berhasil dispatch rilis jadwal baru dari ujiankampusa."""
    from app.modules.news import _produce_user_category

    active_channel = {
        "id": 99,
        "nim": "15260001",
        "type": "custom",
        "categories": ["jadwal-ujian"],
        "config": {"url": "https://example.com/webhook"},
    }
    exam_date = _future_exam_date()
    dashboard_html = (
        '<html><body>'
        '<a href="https://ujiankampusa.bsi.ac.id/jadwal/tok_uts">Jadwal UTS</a>'
        '</body></html>'
    )
    schedule_html = (
        '<html><body>'
        '<ul class="app-actions"><li><a>15260001</a></li><li><a>MAHASISWA UJI</a></li></ul>'
        '<div class="pricing-plan">'
        '<div class="pricing-title">BAHASA INGGRIS I</div>'
        '<div class="pricing-save">Selasa - 09:10-10:10</div>'
        f'<h5>Tanggal Ujian: {exam_date} - {exam_date}</h5>'
        '<h5>No Ruang: EN2-P1</h5>'
        '<h5>SKS: 2</h5>'
        '<h5>Kode MTK: 039</h5>'
        '</div>'
        '</body></html>'
    )

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[active_channel])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("15260001", None, "el_pw"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", new=AsyncMock(return_value=dashboard_html)),
        patch("app.modules.elearning.pooled_elearning_client.fetch_cross_host", new=AsyncMock(return_value=schedule_html)),
        patch("app.notifier.deliver", new=AsyncMock(return_value=1)) as mock_deliver,
        patch("app.modules.news.cache.get_client") as get_client,
    ):
        redis = AsyncMock()
        redis.set.return_value = True
        get_client.return_value = redis

        sent = await _produce_user_category("jadwal-ujian")
        assert sent == 1
        mock_deliver.assert_awaited_once()
        call_args = mock_deliver.await_args[0]
        assert call_args[0] == "15260001"
        assert call_args[1] == "jadwal-ujian"
        assert "UTS" in call_args[2]  # title memuat UTS
        assert "ujiankampusa" in call_args[3]  # description


TASK_CATEGORY = {
    "id": 22,
    "nim": "12345678",
    "type": "custom",
    "categories": ["tugas-baru"],
    "config": {"url": "https://example.com/webhook"},
}


def _quiz_and_task_fetch_factory():
    exercise = (Path(__file__).parent / "fixtures" / "el_exercise.html").read_text()
    assignment = (Path(__file__).parent / "fixtures" / "el_assignment_active.html").read_text()

    async def fake_fetch(path, nim, password):
        if path == "/exercise":
            return exercise
        if path == "/sch":
            return (Path(__file__).parent / "fixtures" / "el_sch.html").read_text()
        if path.startswith("/assignment/"):
            return assignment
        return "<html></html>"

    return fake_fetch


@pytest.mark.asyncio
async def test_new_task_is_sent_when_new_quiz_exists_too():
    """Regresi P0: kuis baru tidak boleh menelan klaim tugas baru."""
    from app.modules.news import _produce_user_category

    redis = _NxRedis()

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[TASK_CATEGORY])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_and_task_fetch_factory()),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client", return_value=redis),
    ):
        sent = await _produce_user_category("tugas-baru")

    assert sent == 1
    payload = dispatch.call_args[0][0]
    assert payload["category"] == "tugas-baru"
    assert payload["title"].startswith("Tugas Baru")
    assert payload["link"].endswith("/dashboard/tugas")
    assert any("taskseen" in key for key in redis.kv), "tugas baru harus diklaim"
    assert not any("quizseen" in key for key in redis.kv), "kategori tugas tidak boleh mengklaim kuis"


@pytest.mark.asyncio
async def test_quiz_category_sends_and_claims_tasks_too():
    """Kategori "Tugas dan Kuis" harus mengabari tugas juga, tanpa menelan klaim."""
    from app.modules.news import _produce_user_category

    redis = _NxRedis()

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[QUIZ_CATEGORY])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_and_task_fetch_factory()),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client", return_value=redis),
    ):
        assert await _produce_user_category("quiz-tugas") == 1
        # Kategori tugas setelahnya tidak boleh mengirim ulang item yang sama.
        assert await _produce_user_category("tugas-baru") == 0

    payload = dispatch.call_args[0][0]
    assert "Kuis Baru" in payload["title"]
    assert "Tugas Baru" in payload["title"]
    assert any("quizseen" in key for key in redis.kv)
    assert any("taskseen" in key for key in redis.kv), "kategori tugas dan kuis harus mengklaim tugas"


@pytest.mark.asyncio
async def test_task_category_first_does_not_lose_new_quiz():
    """Urutan terbalik: tugas dikirim dulu, kuis baru tetap harus terkirim."""
    from app.modules.news import _produce_user_category

    redis = _NxRedis()

    with (
        patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[TASK_CATEGORY])),
        patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
        patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_and_task_fetch_factory()),
        patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)) as dispatch,
        patch("app.modules.news.cache.get_client", return_value=redis),
    ):
        assert await _produce_user_category("tugas-baru") == 1
        with patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[QUIZ_CATEGORY])):
            assert await _produce_user_category("quiz-tugas") == 1

    payload = dispatch.call_args[0][0]
    assert payload["category"] == "quiz-tugas"
    assert "Kuis Baru" in payload["title"], "kuis baru tidak boleh hilang karena tugas sudah diklaim"



@pytest.mark.asyncio
async def test_second_task_batch_same_day_is_not_blocked():
    """Regresi audit: kunci harian per kategori menahan batch tugas kedua di hari yang sama."""
    from app.modules.news import _produce_user_category

    redis = _NxRedis()

    from app.modules import elearning

    real_parse = elearning.parse_assignments
    suffix = {"v": ""}

    def parse_with_new_ids(html):
        data = real_parse(html)
        for t in data.get("tasks", []):
            t["id"] = f"{t.get('id') or t.get('judul')}{suffix['v']}"
        return data

    async def run():
        with (
            patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[TASK_CATEGORY])),
            patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
            patch("app.modules.elearning.pooled_elearning_client.fetch_page", side_effect=_quiz_and_task_fetch_factory()),
            patch("app.modules.elearning.parse_assignments", side_effect=parse_with_new_ids),
            patch("app.modules.news.dispatch_webhook_notification", new=AsyncMock(return_value=True)),
            patch("app.modules.news.cache.get_client", return_value=redis),
        ):
            return await _produce_user_category("tugas-baru")

    assert await run() == 1
    assert await run() == 0  # tugas yang sama tidak dikirim ulang
    suffix["v"] = "-batch2"  # batch tugas baru (ID belum pernah dilihat) di tanggal WIB yang sama
    assert await run() == 1


@pytest.mark.asyncio
async def test_simultaneous_announcements_are_all_delivered_over_cycles():
    """Regresi audit: dua pengumuman serentak, yang kedua dulu diklaim tanpa pernah dikirim."""
    from app.modules.news import _produce_user_category

    channel = {"id": 14, "nim": "12345678", "type": "custom", "categories": ["pengumuman-siakad"], "config": {"url": "https://example.com/w"}}
    claims = _FakeClaims(seen={"ubsi:notify:baseline:12345678:pengumuman-siakad", "ubsi:notify:annseen:12345678:a1"})
    announcements = [{"id": "c3", "title": "C", "pdf_url": None}, {"id": "b2", "title": "B", "pdf_url": None}, {"id": "a1", "title": "A", "pdf_url": None}]
    sent_titles: list[str] = []

    async def fake_dispatch(payload, *args, **kwargs):
        sent_titles.append(payload["title"])
        return True

    async def run():
        with (
            patch("app.modules.news.list_active_by_category", new=AsyncMock(return_value=[channel])),
            patch("app.modules.news.session_store.get_credentials_for_nim", new=AsyncMock(return_value=("12345678", "sv", "el"))),
            patch("app.modules.news.studentv2_client.fetch_page", new=AsyncMock(return_value="<html/>")),
            patch("app.modules.news.parse_announcements", return_value=list(announcements)),
            patch("app.modules.news.dispatch_webhook_notification", new=fake_dispatch),
            patch("app.modules.news.cache.get_client", return_value=AsyncMock()),
            patch("app.notifier._claim", new=claims),
        ):
            return await _produce_user_category("pengumuman-siakad")

    assert [await run(), await run(), await run()] == [1, 1, 0]
    assert sent_titles == ["Pengumuman SIAKAD: C", "Pengumuman SIAKAD: B"]
