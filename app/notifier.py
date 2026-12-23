"""Notifikasi waktu-nyata untuk mahasiswa: kelas segera mulai, kelas dimulai, dan pengingat absen berulang.

Berjalan tiap menit (REALTIME_NOTIFY_INTERVAL). Hanya mahasiswa yang memilih kategori
`kelas-mulai` atau `absen-kuliah` (lewat webhook channel atau push PWA) yang diproses.

- Jadwal kuliah diambil dari SIAKAD sekali lalu di-cache di Redis, jadi pengecekan per menit murah.
- MyBest baru dibuka saat ada kelas yang sedang berlangsung dan hanya sesekali (lihat ABSEN_*),
  supaya tidak membebani server kampus.
- Setiap notifikasi punya kunci dedupe di Redis, jadi tidak terkirim dobel walau worker restart.
"""
import asyncio
import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from app.config import settings

logger = logging.getLogger("app.notifier")

WIB = ZoneInfo("Asia/Jakarta")
DAY_NAMES = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")

CATEGORY_CLASS = "kelas-mulai"
CATEGORY_ABSEN = "absen-kuliah"

CLASS_SOON_MINUTES = 15  # "segera mulai" dikirim saat kelas tinggal <= 15 menit
CLASS_NOW_WINDOW = 15  # "dimulai sekarang" dikirim dalam 15 menit pertama kelas

ABSEN_FIRST_CHECK_DELAY = 0  # cek presensi sejak kelas mulai
ABSEN_RECHECK_SECONDS = 180  # sesi absen belum dibuka dosen: cek lagi tiap 3 menit
ABSEN_REPEAT_SECONDS = 600  # sudah dikirim tapi belum absen: ingatkan lagi tiap 10 menit
ABSEN_MAX_REMINDERS = 4

SCHEDULE_CACHE_SECONDS = 6 * 3600
_TIME_RE = re.compile(r"(\d{1,2})[:.](\d{2})")


def parse_time_range(jam: Any) -> Optional[tuple[int, int]]:
    """'07:30 - 10:00' atau '07.30-10.00' -> (450, 600) menit sejak tengah malam."""
    times = [int(h) * 60 + int(m) for h, m in _TIME_RE.findall(str(jam or ""))]
    if len(times) < 2:
        return None
    start, end = times[0], times[1]
    if end <= start:  # data aneh, mis. lintas tengah malam: anggap durasi 2 jam
        end = start + 120
    return start, end


def _now_wib(now: Optional[datetime] = None) -> datetime:
    current = now or datetime.now(WIB)
    if current.tzinfo is None:
        return current.replace(tzinfo=WIB)
    return current.astimezone(WIB)


def today_classes(schedule: list[dict[str, Any]], now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Kelas hari ini (WIB) lengkap dengan start/end dalam menit, urut jam mulai."""
    current = _now_wib(now)
    today = DAY_NAMES[current.weekday()].lower()
    items: list[dict[str, Any]] = []
    for course in schedule:
        if str(course.get("hari", "")).strip().lower() != today:
            continue
        window = parse_time_range(course.get("jam"))
        if not window:
            continue
        items.append({**course, "start": window[0], "end": window[1]})
    return sorted(items, key=lambda c: c["start"])


def class_alerts_due(
    schedule: list[dict[str, Any]], now: Optional[datetime] = None
) -> list[tuple[dict[str, Any], str, int]]:
    """Daftar (kelas, tahap, menit) yang perlu diberi tahu sekarang.

    tahap 'soon': mulai dalam 1..CLASS_SOON_MINUTES menit. 'now': sudah mulai <= CLASS_NOW_WINDOW menit lalu
    dan belum selesai. Menit = sisa menit sampai mulai (soon) atau menit sejak mulai (now).
    """
    current = _now_wib(now)
    minute = current.hour * 60 + current.minute
    due: list[tuple[dict[str, Any], str, int]] = []
    for course in today_classes(schedule, current):
        until = course["start"] - minute
        since = minute - course["start"]
        if 0 < until <= CLASS_SOON_MINUTES:
            due.append((course, "soon", until))
        elif 0 <= since <= CLASS_NOW_WINDOW and minute < course["end"]:
            due.append((course, "now", since))
    return due


def active_classes(schedule: list[dict[str, Any]], now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """Kelas yang sedang berlangsung (mulai <= sekarang < selesai)."""
    current = _now_wib(now)
    minute = current.hour * 60 + current.minute
    return [c for c in today_classes(schedule, current) if c["start"] <= minute < c["end"]]


def class_alert_text(course: dict[str, Any], stage: str, minutes: int) -> tuple[str, str]:
    nama = str(course.get("nama") or "Mata kuliah").strip()
    jam = str(course.get("jam") or "").strip()
    ruang = str(course.get("ruang") or "").strip()
    detail = " | ".join(part for part in (jam, f"Ruang {ruang}" if ruang and ruang != "-" else "") if part)
    if stage == "soon":
        return f"Kuliah {minutes} menit lagi: {nama}", detail or "Segera bersiap menuju kelas."
    return f"Kuliah dimulai sekarang: {nama}", detail or "Kelas sudah dimulai."


def absen_decision(state: Optional[dict[str, Any]], session_open: bool, now_ts: float) -> tuple[str, dict[str, Any]]:
    """Keputusan pengingat absen untuk satu kelas.

    Return (aksi, state_baru) dengan aksi: 'remind' | 'wait' | 'done'.
    - sesi terbuka & belum absen: ingatkan sekarang lalu tiap ABSEN_REPEAT_SECONDS, maksimal ABSEN_MAX_REMINDERS.
    - sesi tidak terbuka setelah pernah diingatkan: mahasiswa sudah absen (atau sesi ditutup) -> selesai.
    - sesi belum pernah terbuka: cek lagi tiap ABSEN_RECHECK_SECONDS sampai kelas usai.
    """
    state = dict(state or {})
    if state.get("done"):
        return "done", state
    sent = int(state.get("sent", 0))
    if session_open:
        if sent >= ABSEN_MAX_REMINDERS:
            state["done"] = True
            return "done", state
        state["sent"] = sent + 1
        state["next"] = now_ts + ABSEN_REPEAT_SECONDS
        return "remind", state
    if sent > 0:
        state["done"] = True
        return "done", state
    state["next"] = now_ts + ABSEN_RECHECK_SECONDS
    return "wait", state


async def deliver(
    nim: str,
    category: str,
    title: str,
    body: str,
    link: str,
    *,
    tag: Optional[str] = None,
    ttl: int = 3600,
    channels: Optional[list[dict[str, Any]]] = None,
) -> int:
    """Kirim satu notifikasi ke semua tujuan NIM: webhook channel (kategori cocok) + push PWA."""
    from app.channels_db import list_active_by_category
    from app.modules.news import _dispatch_user_channel
    from app.pwa_push_db import list_categories
    from app.pwa_webpush import dispatch_pwa_to_nim

    if channels is None:
        channels = [c for c in await list_active_by_category(category) if str(c["nim"]) == nim]
    payload = {"category": category, "title": title, "description": body, "link": link}

    sent = 0
    if channels:
        results = await asyncio.gather(*(_dispatch_user_channel(c, payload) for c in channels), return_exceptions=True)
        sent += sum(1 for r in results if r is True)

    try:
        if category in await list_categories(nim):
            sent += await dispatch_pwa_to_nim(
                nim, {"title": title, "body": body[:200], "url": link, "tag": tag or category}, ttl=ttl
            )
    except Exception:
        logger.exception("PWA push gagal untuk NIM %s kategori %s", nim, category)
    return sent


async def _redis():
    from app.cache import cache

    return await cache.get_client()


async def _claim(key: str, ttl: int) -> bool:
    """Klaim atomik: True hanya untuk pemanggil pertama (dedupe lintas worker/restart)."""
    redis = await _redis()
    return bool(await redis.set(key, "1", nx=True, ex=ttl))


async def _release(key: str) -> None:
    redis = await _redis()
    await redis.delete(key)


async def get_schedule(
    nim: str, student_password: Optional[str], elearning_password: Optional[str] = None
) -> list[dict[str, Any]]:
    """Jadwal kuliah mahasiswa, di-cache beberapa jam per NIM.

    Mencoba dari SIAKAD terlebih dahulu. Jika password SIAKAD kosong atau SIAKAD gagal,
    otomatis fallback ke Elearning MyBest (/sch) agar mahasiswa login MyBest-only
    tetap mendapatkan notifikasi pengingat kelas dan presensi.
    """
    redis = await _redis()
    key = f"ubsi:notify:schedule:{nim}"
    cached = await redis.get(key)
    if cached:
        try:
            return json.loads(cached)
        except (TypeError, ValueError):
            pass

    schedule: list[dict[str, Any]] = []
    if student_password:
        try:
            from app.modules.studentv2 import parse_schedule, studentv2_client

            raw = await studentv2_client.fetch_page("/mahasiswa/jadwal-kuliah", nim, student_password)
            schedule = parse_schedule(raw)
        except Exception as exc:
            logger.debug("Fetch jadwal SIAKAD untuk notifikasi gagal (nim=%s): %s", nim, exc)

    if not schedule and elearning_password:
        try:
            from app.modules.elearning import parse_courses, pooled_elearning_client

            raw = await pooled_elearning_client.fetch_page("/sch", nim, elearning_password)
            schedule = parse_courses(raw)
        except Exception as exc:
            logger.debug("Fetch jadwal Elearning fallback untuk notifikasi gagal (nim=%s): %s", nim, exc)

    if schedule:
        await redis.set(key, json.dumps(schedule), ex=SCHEDULE_CACHE_SECONDS)
    return schedule

async def _credentials(nim: str) -> Optional[tuple[str, str, str]]:
    from app.session_store import session_store

    credentials = await session_store.get_credentials_for_nim(nim)
    if not credentials:
        from app.api_keys_db import get_credentials_for_nim

        credentials = await get_credentials_for_nim(nim)
    return credentials


async def _send_class_alerts(nim: str, schedule: list[dict[str, Any]], current: datetime) -> int:
    sent = 0
    date_key = current.date().isoformat()
    for course, stage, minutes in class_alerts_due(schedule, current):
        key = f"ubsi:notify:class:{nim}:{date_key}:{course.get('kode')}:{course.get('jam')}:{stage}"
        if not await _claim(key, 129600):
            continue
        title, body = class_alert_text(course, stage, minutes)
        try:
            delivered = await deliver(
                nim, CATEGORY_CLASS, title, body, f"{settings.WEB_BASE_URL}/dashboard/jadwal",
                tag=f"kelas-{course.get('kode')}", ttl=600,
            )
        except BaseException:
            # BaseException: timeout wait_for membatalkan coroutine (CancelledError), dan
            # klaim 36 jam tidak boleh nyangkut. ponytail: tujuan yang sempat menerima
            # bisa dapat ulang di retry; pelacakan per tujuan kalau itu jadi keluhan.
            await _release(key)
            raise
        if delivered:
            sent += 1
        else:
            await _release(key)  # belum ada yang terkirim: coba lagi di menit berikutnya
    return sent


async def _send_absen_reminders(
    nim: str, schedule: list[dict[str, Any]], elearning_password: str, current: datetime
) -> int:
    from app.modules.elearning import parse_courses, pooled_elearning_client

    live = active_classes(schedule, current)
    if not live:
        return 0

    redis = await _redis()
    date_key = current.date().isoformat()
    now_ts = time.time()
    pending: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
    for course in live:
        key = f"ubsi:notify:absen:{nim}:{date_key}:{course.get('kode')}:{course.get('jam')}"
        raw = await redis.get(key)
        try:
            state = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            state = {}  # state korup jangan menghentikan seluruh siklus realtime
        if state.get("done") or float(state.get("next", 0)) > now_ts:
            continue
        pending.append((course, key, state))
    if not pending:
        return 0

    raw_courses = await pooled_elearning_client.fetch_page("/sch", nim, elearning_password)
    mybest = parse_courses(raw_courses)
    by_kode = {str(c.get("kode", "")).strip(): c for c in mybest if c.get("kode")}
    by_name = {str(c.get("nama", "")).strip().lower(): c for c in mybest}

    sent = 0
    for course, key, state in pending:
        # Klaim atomik per kelas: cegah dua worker mengirim pengingat absen dobel
        # saat siklus overlap atau trigger manual berjalan bersamaan. TTL klaim
        # disamakan dengan jeda recheck; kalau lebih panjang (300s), recheck 180s
        # selalu tertahan dan pengingat berikutnya baru jalan di menit ke-5.
        if not await _claim(f"{key}:claim", ABSEN_RECHECK_SECONDS):
            continue
        try:
            sent_flag = await _absen_process_course(
                nim, course, key, state, elearning_password, now_ts, by_kode, by_name
            )
            sent += sent_flag
            if sent_flag == 0:
                # Tidak ada yang terkirim (mis. semua tujuan gagal): lepas klaim
                # agar percobaan berikutnya mengikuti ABSEN_RECHECK_SECONDS,
                # bukan tertahan sampai TTL klaim habis.
                await _release(f"{key}:claim")
        except BaseException:  # termasuk CancelledError dari timeout
            await _release(f"{key}:claim")  # jangan biarkan kelas ini terkunci karena error
            raise
    return sent


async def _absen_process_course(
    nim: str, course: dict[str, Any], key: str, state: dict[str, Any],
    elearning_password: str, now_ts: float,
    by_kode: dict[str, dict[str, Any]], by_name: dict[str, dict[str, Any]],
) -> int:
    from app.modules.elearning import (
        _record_date,
        extract_clean_token,
        inspect_session_status,
        parse_presence_rekap,
        pooled_elearning_client,
    )

    redis = await _redis()
    sent_flag = 0
    match = by_kode.get(str(course.get("kode", "")).strip()) or by_name.get(str(course.get("nama", "")).strip().lower())
    token = match.get("token_absen") if match else None
    if not token:
        # Tidak ada token absen: tetap tulis state agar tidak fetch MyBest tiap menit
        await redis.set(key, json.dumps({**state, "next": now_ts + ABSEN_RECHECK_SECONDS}), ex=86400)
        return 0
    html = await pooled_elearning_client.fetch_page(f"/absen-mhs/{token}", nim, elearning_password)
    # 1. Selalu periksa rekap presensi terlebih dahulu TANPA syarat can_submit:
    # Mahasiswa yang sudah absen manual di web kampus atau dosen yang sudah tutup sesi
    # tidak boleh lagi dikirimi notifikasi tuduhan belum absen.
    m_rekap = re.findall(r"rekap-side/([^\"'\s]+)", html)
    attendance_verified = False
    if m_rekap:
        rekap_tok = extract_clean_token(m_rekap[0])
        try:
            raw_rekap = await pooled_elearning_client.fetch_page(
                f"/rekap-side/{rekap_tok}", nim, elearning_password
            )
            records = parse_presence_rekap(raw_rekap)
            # Fetch sukses = data rekap terpercaya (walau kosong: berarti memang
            # belum ada presensi hari ini), jadi pengingat boleh dikirim.
            attendance_verified = True
            today = datetime.fromtimestamp(now_ts, WIB).date()
            for record in records:
                status_absen = (record.get("status_absen") or "").lower()
                if (
                    _record_date(record.get("tanggal", "")) == (today.year, today.month, today.day)
                    and "hadir" in status_absen
                    and "tidak" not in status_absen
                ):
                    # Terbukti sudah hadir hari ini: tandai selesai, stop pengingat.
                    await redis.set(key, json.dumps({**state, "done": True}), ex=86400)
                    return 0

        except Exception:
            logger.debug("Gagal fetch rekap presensi untuk verifikasi NIM %s", nim)

    # Tanpa link rekap / fetch gagal: attendance_verified tetap False. Jangan
    # pernah men-set True di sini; guard di bawah yang memutuskan berhenti.

    # Rekap tidak terbaca = tidak ada bukti mahasiswa belum absen. Jangan kirim
    # tuduhan "kamu belum presensi"; cek ulang nanti. Ini yang dulu membuat
    # notifikasi tetap datang walau mahasiswa sudah absen di web kampus.
    if not attendance_verified:
        await redis.set(key, json.dumps({**state, "next": now_ts + ABSEN_RECHECK_SECONDS}), ex=86400)
        return 0

    session_open = bool(inspect_session_status(html).get("can_submit"))
    action, new_state = absen_decision(state, session_open, now_ts)
    if action == "remind":
        nama = str(course.get("nama") or "Kuliah").strip()
        count = int(new_state.get("sent", 1))
        title = f"Belum absen: {nama}" if count > 1 else f"Absen sudah dibuka: {nama}"
        body = "Kamu belum presensi. Segera absen sebelum sesi ditutup." if count > 1 else "Sesi presensi dibuka di MyBest. Tekan untuk absen sekarang."
        link = f"{settings.WEB_BASE_URL}/dashboard/presensi?" + _query({"kode": course.get("kode", ""), "mk": nama})
        delivered = await deliver(nim, CATEGORY_ABSEN, title, body, link, tag=f"absen-{course.get('kode')}", ttl=900)
        if not delivered:
            # Tak ada tujuan yang menerima: jangan hitung sebagai pengingat terkirim,
            # dan jangan majukan jadwal 10 menit. Coba lagi secepat recheck biasa.
            new_state["sent"] = int(state.get("sent", 0))
            new_state["next"] = now_ts + ABSEN_RECHECK_SECONDS
        else:
            sent_flag = 1
    await redis.set(key, json.dumps(new_state), ex=86400)
    return sent_flag


def _query(params: dict[str, Any]) -> str:
    from urllib.parse import urlencode

    return urlencode({k: str(v) for k, v in params.items()})


async def _alert_admin_once(reason: str) -> None:
    """Alarm parser pecah: maksimal 1x per hari ke Discord/Telegram pemilik.
    Dedupe pakai _claim (SET NX) supaya 15 NIM gagal serentak tidak spam."""
    key = f"ubsi:notify:admin:parsealert:{_now_wib().date().isoformat()}:{reason[:40]}"
    if not await _claim(key, 86400):
        return
    from app.modules.news import dispatch_discord_webhook, dispatch_telegram_message

    post = {
        "title": "Parser MyBest perlu diperbarui",
        "description": (
            f"{reason[:300]}. Mahasiswa baru berpotensi gagal absen & tidak menerima pengingat. "
            "Perbarui parse_courses di app/modules/elearning.py (snapshot live tersedia di log)."
        ),
        "link": f"{settings.WEB_BASE_URL}/dashboard/presensi",
        "author": "Mira Guard",
    }
    try:
        if settings.DISCORD_WEBHOOK_URL:
            await dispatch_discord_webhook(post, settings.DISCORD_WEBHOOK_URL)
        if settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_CHAT_ID:
            await dispatch_telegram_message(post, settings.TELEGRAM_BOT_TOKEN, settings.TELEGRAM_CHAT_ID)
    except Exception:
        logger.exception("Gagal mengirim alarm admin parse")


async def process_nim(nim: str, want_class: bool, want_absen: bool, current: Optional[datetime] = None) -> int:
    credentials = await _credentials(nim)
    if not credentials:
        return 0
    _, student_password, elearning_password = credentials
    now = _now_wib(current)
    schedule = await get_schedule(nim, student_password, elearning_password)
    if not schedule:
        return 0
    sent = 0
    if want_class:
        sent += await _send_class_alerts(nim, schedule, now)
    if want_absen:
        sent += await _send_absen_reminders(nim, schedule, elearning_password, now)
    return sent

async def collect_targets() -> dict[str, tuple[bool, bool]]:
    """NIM -> (ingin kelas-mulai, ingin absen-kuliah), dari webhook channel dan push PWA."""
    from app.channels_db import list_active_by_category
    from app.pwa_push_db import list_nims_with_category

    targets: dict[str, list[bool]] = {}
    for index, category in enumerate((CATEGORY_CLASS, CATEGORY_ABSEN)):
        nims = {str(c["nim"]) for c in await list_active_by_category(category)}
        try:
            nims |= {str(n) for n in await list_nims_with_category(category)}
        except Exception:
            logger.exception("Gagal membaca pelanggan push PWA untuk kategori %s", category)
        for nim in nims:
            targets.setdefault(nim, [False, False])[index] = True
    return {nim: (flags[0], flags[1]) for nim, flags in targets.items()}


async def run_realtime_cycle(current: Optional[datetime] = None) -> int:
    # Leader lock: produksi jalan --workers 2, cukup satu worker per siklus (anti dobel push/scrape)
    interval = max(30, int(getattr(settings, "REALTIME_NOTIFY_INTERVAL", 60)))
    cycle = int(time.time()) // interval
    if not await _claim(f"ubsi:worker:realtime:{cycle}", interval * 2):
        return 0
    try:
        from app.auto_attendance import run_auto_attendance_cycle

        await run_auto_attendance_cycle(current)
    except Exception:
        logger.exception("Auto absen cycle failed")
    targets = await collect_targets()
    if not targets:
        return 0
    semaphore = asyncio.Semaphore(5)

    async def one(nim: str, flags: tuple[bool, bool]) -> int:
        async with semaphore:
            try:
                return await asyncio.wait_for(process_nim(nim, flags[0], flags[1], current), timeout=60)
            except asyncio.TimeoutError:
                logger.warning("Notifikasi realtime timeout untuk NIM %s", nim)
                return 0
            except Exception as exc:
                logger.exception("Notifikasi realtime gagal untuk NIM %s", nim)
                if "HTML_STRUCTURE_CHANGED" in str(exc) or "HTML_STRUCTURE_CHANGED" in repr(getattr(exc, "detail", "")):
                    await _alert_admin_once(f"MyBest /sch berubah layout: {exc}")
                return 0

    results = await asyncio.gather(*(one(nim, flags) for nim, flags in targets.items()))
    return sum(results)


async def realtime_notification_worker() -> None:
    interval = max(30, int(getattr(settings, "REALTIME_NOTIFY_INTERVAL", 60)))
    while True:
        try:
            await run_realtime_cycle()
        except Exception:
            logger.exception("Realtime notification cycle failed")
        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# BSI.ID (E-KTM): pengingat jatuh tempo, pembayaran masuk, kategori biaya buka
# ---------------------------------------------------------------------------

CATEGORY_BSIID_TAGIHAN = "bsiid-tagihan"
CATEGORY_BSIID_PEMBAYARAN = "bsiid-pembayaran"
CATEGORY_BSIID_BIAYA = "bsiid-biaya"
_BSIID_CATEGORIES = (CATEGORY_BSIID_TAGIHAN, CATEGORY_BSIID_PEMBAYARAN, CATEGORY_BSIID_BIAYA)
BSIID_DUE_OFFSETS = (0, 1, 3, 7)
BSIID_STATE_TTL = 30 * 24 * 3600


def _rupiah(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return "Rp " + f"{int(value):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "-"


def _parse_iso_date(value: Any):
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _bsiid_snapshot(
    billing: dict[str, Any], payments: list[dict[str, Any]], fees: dict[str, Any]
) -> dict[str, Any]:
    return {
        "orders": sorted({str(p["order_id"]) for p in payments if p.get("order_id")}),
        "installments": {
            str(a.get("ke")): str(a.get("status") or "BELUM_LUNAS")
            for a in (billing.get("angsuran") or [])
            if a.get("ke") is not None
        },
        "fee_status": {
            str(k.get("slug")): str(k.get("status") or "DITUTUP")
            for k in (fees.get("kategori") or [])
            if k.get("slug")
        },
    }


def plan_bsiid_events(
    previous: Optional[dict[str, Any]],
    billing: dict[str, Any],
    payments: list[dict[str, Any]],
    fees: dict[str, Any],
    now: Optional[datetime] = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Bandingkan data BSI.ID sekarang dengan snapshot sebelumnya.

    Pemeriksaan pertama (previous None) hanya baseline + pengingat jatuh tempo;
    transaksi lama dan kategori yang sudah buka tidak dinotifikasikan mundur.
    """
    current = _bsiid_snapshot(billing, payments, fees)
    events: list[dict[str, Any]] = []
    today = _now_wib(now).date()
    semester = billing.get("semester") or "Biaya kuliah"

    for item in billing.get("angsuran") or []:
        if str(item.get("status") or "").upper() == "LUNAS":
            continue
        ke = item.get("ke")
        due = _parse_iso_date(item.get("jatuh_tempo"))
        if ke is None or due is None:
            continue
        delta = (due - today).days
        if delta not in BSIID_DUE_OFFSETS:
            continue
        when = "hari ini" if delta == 0 else f"dalam {delta} hari"
        events.append({
            "category": CATEGORY_BSIID_TAGIHAN,
            "title": f"Angsuran {ke} BSI.ID jatuh tempo",
            "body": (
                f"{semester} angsuran ke-{ke} sebesar {_rupiah(item.get('nominal'))} belum lunas, "
                f"jatuh tempo {when} ({due.strftime('%d-%m-%Y')})."
            ),
            "dedupe": f"due:{ke}:{due.isoformat()}:{delta}",
            "tag": f"bsiid-angsuran-{ke}",
        })

    if previous is not None:
        prev_orders = (
            set(previous.get("orders") or [])
            if "orders" in previous
            else set(current["orders"])
        )
        for payment in payments:
            oid = str(payment.get("order_id") or "")
            if not oid or oid in prev_orders:
                continue
            events.append({
                "category": CATEGORY_BSIID_PEMBAYARAN,
                "title": "Pembayaran BSI.ID masuk",
                "body": (
                    f"{payment.get('jenis') or 'Pembayaran'} sebesar "
                    f"{_rupiah(payment.get('nominal'))} tercatat {payment.get('status') or '-'} "
                    f"pada {payment.get('tanggal') or '-'}."
                ),
                "dedupe": f"order:{oid}",
                "tag": "bsiid-bayar",
            })

        prev_inst = previous.get("installments") or {}
        for ke, status in current["installments"].items():
            if status == "LUNAS" and ke in prev_inst and prev_inst.get(ke) != "LUNAS":
                events.append({
                    "category": CATEGORY_BSIID_PEMBAYARAN,
                    "title": f"Angsuran ke-{ke} lunas",
                    "body": f"{semester} angsuran ke-{ke} sudah berstatus LUNAS di BSI.ID.",
                    "dedupe": f"angsuran-lunas:{ke}",
                    "tag": f"bsiid-lunas-{ke}",
                })

        prev_fees = previous.get("fee_status") or {}
        for entry in fees.get("kategori") or []:
            slug = str(entry.get("slug") or "")
            if not slug or slug not in prev_fees:
                continue
            if prev_fees[slug] == "BUKA" or entry.get("status") != "BUKA":
                continue
            nominal = entry.get("nominal")
            tail = ""
            if nominal is not None:
                tail += f" Nominal {_rupiah(nominal)}."
            if entry.get("tgl_tutup"):
                tail += f" Tutup {entry.get('tgl_tutup')}."
            events.append({
                "category": CATEGORY_BSIID_BIAYA,
                "title": f"Biaya {entry.get('nama') or slug} dibuka",
                "body": f"Kategori biaya {entry.get('nama') or slug} sekarang BUKA di BSI.ID.{tail}",
                "dedupe": f"fee-open:{slug}",
                "tag": f"bsiid-biaya-{slug}",
            })

    return events, current


async def collect_bsiid_targets() -> set[str]:
    from app.channels_db import list_active_by_category
    from app.pwa_push_db import list_nims_with_category

    targets: set[str] = set()
    for category in _BSIID_CATEGORIES:
        try:
            targets |= {str(c["nim"]) for c in await list_active_by_category(category)}
        except Exception:
            logger.exception("Gagal membaca channel webhook untuk kategori %s", category)
        try:
            targets |= {str(n) for n in await list_nims_with_category(category)}
        except Exception:
            logger.exception("Gagal membaca pelanggan push PWA untuk kategori %s", category)
    return targets


async def process_bsiid_nim(
    nim: str, password: str, current: Optional[datetime] = None
) -> int:
    from app.bsiid_client import bsiid_client
    from app.bsiid_parser import parse_billing, parse_fees, parse_payments

    try:
        billing_html = await bsiid_client.fetch_page(
            nim, password, "mahasiswa/bsipay_main/baku_kuliah_v2"
        )
        billing = parse_billing(billing_html)
        payments = parse_payments(
            await bsiid_client.fetch_page(nim, password, "mahasiswa/riwayat_bayar")
        )
        fees = parse_fees(
            await bsiid_client.fetch_page(nim, password, "mahasiswa/bsipay/info_bayar")
        )
    except Exception as exc:
        logger.warning("Notif BSI.ID gagal ambil data untuk NIM %s: %s", nim, exc)
        return 0

    redis = await _redis()
    state_key = f"ubsi:bsiid:state:{nim}"
    raw = await redis.get(state_key)
    previous = None
    if raw:
        try:
            previous = json.loads(raw)
        except (TypeError, ValueError):
            previous = None

    events, snapshot = plan_bsiid_events(previous, billing, payments, fees, current)
    sent = 0
    failed = False
    for event in events:
        claim_key = f"ubsi:notify:bsiid:{nim}:{event['dedupe']}"
        if not await _claim(claim_key, BSIID_STATE_TTL):
            continue
        try:
            delivered = await deliver(
                nim,
                event["category"],
                event["title"],
                event["body"],
                f"{settings.WEB_BASE_URL}/dashboard/biaya",
                tag=event["tag"],
                ttl=86400,
            )
        except BaseException:
            await _release(claim_key)
            raise
        if delivered:
            sent += 1
        else:
            await _release(claim_key)
            failed = True

    if not failed:
        await redis.set(state_key, json.dumps(snapshot), ex=BSIID_STATE_TTL)
    return sent


async def run_bsiid_notify_cycle(current: Optional[datetime] = None) -> int:
    interval = max(300, int(getattr(settings, "BSIID_NOTIFY_INTERVAL", 21600)))
    cycle = int(time.time()) // interval
    if not await _claim(f"ubsi:worker:bsiid:{cycle}", interval * 2):
        return 0
    targets = await collect_bsiid_targets()
    if not targets:
        return 0

    from app.account_links import get_link_secret, get_link_status

    semaphore = asyncio.Semaphore(3)

    async def one(nim: str) -> int:
        async with semaphore:
            if await get_link_status(nim, "bsiid") != "linked":
                return 0
            password = await get_link_secret(nim, "bsiid")
            if not password:
                return 0
            try:
                return await asyncio.wait_for(process_bsiid_nim(nim, password, current), timeout=90)
            except Exception:
                logger.exception("Notif BSI.ID gagal untuk NIM %s", nim)
                return 0

    results = await asyncio.gather(*(one(nim) for nim in targets))
    return sum(results)


async def bsiid_notification_worker() -> None:
    interval = max(300, int(getattr(settings, "BSIID_NOTIFY_INTERVAL", 21600)))
    while True:
        try:
            await run_bsiid_notify_cycle()
        except Exception:
            logger.exception("BSI.ID notification cycle failed")
        await asyncio.sleep(interval)
