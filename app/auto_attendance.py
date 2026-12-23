"""Auto absen (presensi otomatis) khusus satu NIM.

Saklarnya disimpan di SQLite supaya bertahan lintas restart dan bisa diubah dari
menu dashboard. Worker realtime memeriksa kelas yang sedang berlangsung; bila ada
sesi presensi terbuka, presensi dikirim otomatis lewat alur `submit_presence`
yang sama dengan tombol manual.
"""
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.envelope import error_response, success_response

logger = logging.getLogger("app.auto_attendance")

router = APIRouter(prefix="/v1/elearning/auto-attendance", tags=["elearning"])

# Hard-lock: satu-satunya NIM yang boleh memakai fitur ini.
AUTO_ATTENDANCE_NIM = "15260225"
AUTO_ATTENDANCE_RETRY_SECONDS = 60
AUTO_ATTENDANCE_CLAIM_SECONDS = 55
AUTO_ATTENDANCE_QUESTIONNAIRE_RETRY_SECONDS = 300

_SCHEMA = """
CREATE TABLE IF NOT EXISTS auto_attendance_settings (
    nim TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def is_auto_attendance_nim(nim: Optional[str]) -> bool:
    return str(nim or "").strip() == AUTO_ATTENDANCE_NIM


def _connect() -> sqlite3.Connection:
    db_path = settings.SQLITE_DB_PATH
    db_dir = os.path.dirname(db_path)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
    except Exception:
        pass
    return conn


def _init_db_sync() -> None:
    conn = _connect()
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()


def init_auto_attendance_db() -> None:
    _init_db_sync()


def _get_enabled_sync(nim: str) -> bool:
    if not is_auto_attendance_nim(nim):
        return False
    conn = _connect()
    try:
        try:
            row = conn.execute(
                "SELECT enabled FROM auto_attendance_settings WHERE nim = ?",
                (AUTO_ATTENDANCE_NIM,),
            ).fetchone()
        except sqlite3.OperationalError:
            conn.executescript(_SCHEMA)
            row = None
        return bool(row["enabled"]) if row else False
    finally:
        conn.close()


def _set_enabled_sync(nim: str, enabled: bool) -> bool:
    if not is_auto_attendance_nim(nim):
        raise ValueError(f"Auto Absen hanya tersedia untuk NIM {AUTO_ATTENDANCE_NIM}")
    conn = _connect()
    try:
        conn.executescript(_SCHEMA)
        conn.execute(
            "INSERT INTO auto_attendance_settings (nim, enabled, updated_at) "
            "VALUES (?, ?, datetime('now')) "
            "ON CONFLICT(nim) DO UPDATE SET enabled = excluded.enabled, updated_at = datetime('now')",
            (AUTO_ATTENDANCE_NIM, 1 if enabled else 0),
        )
        conn.commit()
        return bool(enabled)
    finally:
        conn.close()


async def get_auto_attendance_enabled(nim: str) -> bool:
    return await run_in_threadpool(_get_enabled_sync, nim)


async def set_auto_attendance_enabled(nim: str, enabled: bool) -> bool:
    return await run_in_threadpool(_set_enabled_sync, nim, enabled)


class AutoAttendanceToggleRequest(BaseModel):
    enabled: bool


def _require_locked_session(request: Request) -> str:
    """Auto Absen hanya untuk sesi login dashboard milik NIM yang dikunci."""
    nim = getattr(request.state, "nim", None)
    auth_type = getattr(request.state, "auth_type", None)
    if not nim or auth_type != "session":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=error_response(
                code="FORBIDDEN",
                message="Auto Absen hanya dapat diatur lewat sesi login dashboard.",
                module="auto-attendance",
            ),
        )
    if not is_auto_attendance_nim(str(nim)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=error_response(
                code="AUTO_ATTENDANCE_LOCKED",
                message=f"Auto Absen hanya tersedia untuk NIM {AUTO_ATTENDANCE_NIM}.",
                module="auto-attendance",
            ),
        )
    return str(nim)


@router.get("")
async def get_auto_attendance(request: Request):
    _require_locked_session(request)
    enabled = await get_auto_attendance_enabled(AUTO_ATTENDANCE_NIM)
    return success_response(data={"nim": AUTO_ATTENDANCE_NIM, "enabled": enabled, "locked": True})


@router.post("")
async def toggle_auto_attendance(request: Request, body: AutoAttendanceToggleRequest):
    nim = _require_locked_session(request)
    enabled = await set_auto_attendance_enabled(nim, body.enabled)
    return success_response(
        data={
            "nim": AUTO_ATTENDANCE_NIM,
            "enabled": enabled,
            "locked": True,
            "message": "Auto Absen diaktifkan." if enabled else "Auto Absen dimatikan.",
        }
    )


async def _already_present_today(html: str, nim: str, elearning_password: str, today: tuple[int, int, int]) -> bool:
    from app.modules.elearning import (
        _record_date,
        extract_clean_token,
        parse_presence_rekap,
        pooled_elearning_client,
    )

    matches = re.findall(r"rekap-side/([^\"'\s]+)", html)
    if not matches:
        return False
    rekap_tok = extract_clean_token(matches[0])
    if not rekap_tok:
        return False
    try:
        raw_rekap = await pooled_elearning_client.fetch_page(
            f"/rekap-side/{rekap_tok}", nim, elearning_password
        )
        records = parse_presence_rekap(raw_rekap)
    except Exception:
        logger.debug("Gagal fetch rekap presensi auto absen NIM %s", nim)
        return False
    for record in records:
        status_absen = (record.get("status_absen") or "").lower()
        if (
            _record_date(record.get("tanggal", "")) == today
            and "hadir" in status_absen
            and "tidak" not in status_absen
        ):
            return True
    return False


async def _auto_absen_course(
    nim: str,
    elearning_password: str,
    course: dict[str, Any],
    token: str,
    current: datetime,
) -> dict[str, Any]:
    from app.modules.elearning import inspect_session_status, submit_presence, pooled_elearning_client

    html = await pooled_elearning_client.fetch_page(f"/absen-mhs/{token}", nim, elearning_password)
    today = (current.year, current.month, current.day)
    if await _already_present_today(html, nim, elearning_password, today):
        return {"success": True, "status": "Hadir", "matakuliah": course.get("nama"), "message": "Sudah hadir hari ini."}

    info = inspect_session_status(html)
    if info.get("questionnaire_required"):
        return {
            "success": False,
            "status": "KUESIONER_REQUIRED",
            "matakuliah": course.get("nama"),
            "message": "Sesi presensi menunggu kuesioner persepsi mahasiswa.",
        }
    if not info.get("can_submit"):
        return {
            "success": False,
            "status": "TIDAK_ADA_SESI",
            "matakuliah": course.get("nama"),
            "message": f"Presensi belum dibuka: {info.get('status_raw') or 'tidak diketahui'}",
        }
    return await submit_presence(nim, elearning_password, token)


async def run_auto_attendance_cycle(current: Optional[datetime] = None) -> int:
    """Coba absen otomatis untuk kelas yang sedang berlangsung. Return jumlah presensi sukses."""
    nim = AUTO_ATTENDANCE_NIM
    if not await get_auto_attendance_enabled(nim):
        return 0

    from app.notifier import _claim, _credentials, _now_wib, _redis, _release, active_classes, get_schedule

    credentials = await _credentials(nim)
    if not credentials:
        return 0
    _, student_password, elearning_password = credentials
    if not elearning_password:
        return 0

    now = _now_wib(current)
    schedule = await get_schedule(nim, student_password, elearning_password)
    live = active_classes(schedule, now)
    if not live:
        return 0

    from app.modules.elearning import parse_courses, pooled_elearning_client

    raw_courses = await pooled_elearning_client.fetch_page("/sch", nim, elearning_password)
    mybest = parse_courses(raw_courses)
    by_kode = {str(c.get("kode", "")).strip(): c for c in mybest if c.get("kode")}
    by_name = {str(c.get("nama", "")).strip().lower(): c for c in mybest}

    redis = await _redis()
    date_key = now.date().isoformat()
    now_ts = time.time()
    completed = 0

    for course in live:
        key = f"ubsi:auto-absen:{nim}:{date_key}:{course.get('kode')}:{course.get('jam')}"
        raw = await redis.get(key)
        try:
            state = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            state = {}
        if state.get("done") or float(state.get("next", 0)) > now_ts:
            continue

        match = by_kode.get(str(course.get("kode", "")).strip()) or by_name.get(
            str(course.get("nama", "")).strip().lower()
        )
        token = match.get("token_absen") if match else None
        if not token:
            await redis.set(
                key,
                json.dumps({**state, "next": now_ts + AUTO_ATTENDANCE_RETRY_SECONDS, "status": "TOKEN_KOSONG"}),
                ex=86400,
            )
            continue

        claim_key = f"{key}:claim"
        if not await _claim(claim_key, AUTO_ATTENDANCE_CLAIM_SECONDS):
            continue
        try:
            try:
                result = await _auto_absen_course(nim, elearning_password, course, token, now)
            except Exception as exc:
                logger.exception("Auto absen error nim=%s matakuliah=%s: %s", nim, course.get("nama"), exc)
                result = {"success": False, "status": "ERROR", "message": str(exc)}
            if result.get("success"):
                completed += 1
                logger.info(
                    "Auto absen berhasil nim=%s matakuliah=%s status=%s",
                    nim,
                    result.get("matakuliah") or course.get("nama"),
                    result.get("status"),
                )
                await redis.set(
                    key,
                    json.dumps({**state, "done": True, "status": "Hadir", "at": now_ts}),
                    ex=86400,
                )
            else:
                retry = (
                    AUTO_ATTENDANCE_QUESTIONNAIRE_RETRY_SECONDS
                    if result.get("status") == "KUESIONER_REQUIRED"
                    else AUTO_ATTENDANCE_RETRY_SECONDS
                )
                logger.warning(
                    "Auto absen gagal nim=%s matakuliah=%s status=%s pesan=%s",
                    nim,
                    course.get("nama"),
                    result.get("status"),
                    result.get("message"),
                )
                await redis.set(
                    key,
                    json.dumps({
                        **state,
                        "next": now_ts + retry,
                        "status": result.get("status"),
                        "message": result.get("message"),
                        "at": now_ts,
                    }),
                    ex=86400,
                )
        finally:
            await _release(claim_key)
    return completed
