"""UBSI API — Model Context Protocol (MCP) Server.

Menghubungkan layanan akademik UBSI (SIAKAD, Elearning MyBest, Perpustakaan,
Repository, Berita) sebagai first-class tools untuk AI Agent (Hermes, Claude, Cursor).

Mendukung isolasi kredensial per akun / per session via:
- Environment variables: MIRA_API_URL, MIRA_API_KEY, MIRA_SESSION_TOKEN
- Parameter per-call: token / session_token / api_key pada setiap pemanggilan tool.
"""
from __future__ import annotations

import functools
import json
import os
import re
import urllib.parse
from typing import Any, Optional
from contextvars import ContextVar
import httpx
from mcp.server.mcpserver import Context, MCPServer

_current_mcp_context: ContextVar[Optional[Context]] = ContextVar("_current_mcp_context", default=None)
_active_transport: str = "stdio"
_http_client: Optional[httpx.AsyncClient] = None
_COURSE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=30.0,
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
                keepalive_expiry=30.0,
            ),
        )
    return _http_client


def _json_dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))



def _context_credentials(ctx: Context | None) -> tuple[str | None, str | None]:
    """Read credentials from MCP HTTP headers without accepting URL secrets."""
    if ctx is None:
        return None, None
    headers = ctx.headers or {}
    authorization = headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return None, authorization[7:].strip()
    api_key = headers.get("x-api-key", "").strip()
    return api_key or None, None



def _resolve_credentials(
    ctx: Context | None,
    api_key: Optional[str],
    session_token: Optional[str],
) -> tuple[str | None, str | None]:
    context_key, context_session = _context_credentials(ctx)
    return api_key or context_key, session_token or context_session


server = MCPServer(
    name="mira-mcp",
    version="4.0.0",
    description="Universal API aggregator dan otomasi akademik untuk 7 layanan digital Universitas Bina Sarana Informatika.",
)

_orig_call_tool = server._tool_manager.call_tool


async def _hooked_call_tool(
    name: str,
    arguments: dict[str, Any],
    context: Context,
    convert_result: bool = False,
) -> Any:
    tok = _current_mcp_context.set(context)
    try:
        return await _orig_call_tool(name, arguments, context, convert_result=convert_result)
    finally:
        _current_mcp_context.reset(tok)


server._tool_manager.call_tool = _hooked_call_tool


def _get_base_url() -> str:
    url = os.getenv("MIRA_API_URL", "https://api.muaraai.com/v1/mira")
    return url.rstrip("/")


def _build_headers(
    api_key: Optional[str] = None,
    session_token: Optional[str] = None,
) -> dict[str, str]:
    ctx = _current_mcp_context.get()
    if ctx is not None:
        ck, cs = _context_credentials(ctx)
        api_key = api_key or ck
        session_token = session_token or cs

    headers: dict[str, str] = {"Content-Type": "application/json"}
    allow_env_fallback = (_active_transport == "stdio" and ctx is None)
    if allow_env_fallback:
        k = api_key or os.getenv("MIRA_API_KEY", "")
        s = session_token or os.getenv("MIRA_SESSION_TOKEN", "")
    else:
        k = api_key or ""
        s = session_token or ""

    # Abaikan literal template yang belum diekspansi (misal: ${MIRA_API_KEY} atau ${MIRA_API_KEY})
    if k.startswith("${") and k.endswith("}"):
        k = ""
    if s.startswith("${") and s.endswith("}"):
        s = ""

    if s:
        headers["Authorization"] = f"Bearer {s}"
        headers["Cookie"] = f"ubsi_session={s}"
    elif k:
        headers["Authorization"] = f"Bearer {k}"
        headers["X-API-Key"] = k

    return headers


async def _api_get(
    path: str,
    params: Optional[dict[str, Any]] = None,
    api_key: Optional[str] = None,
    session_token: Optional[str] = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    url = f"{_get_base_url()}{path}"
    headers = _build_headers(api_key=api_key, session_token=session_token)
    try:
        client = _get_http_client()
        resp = await client.get(url, params=params, headers=headers, timeout=timeout)
        try:
            data = resp.json()
        except Exception:
            data = {
                "success": False,
                "error": {
                    "code": f"HTTP_{resp.status_code}",
                    "message": resp.text[:300],
                },
            }
        if resp.status_code >= 400 and isinstance(data, dict):
            data.setdefault("success", False)
            if "error" not in data:
                data["error"] = {
                    "code": f"HTTP_{resp.status_code}",
                    "message": resp.text[:300],
                }
        return data
    except Exception as exc:
        return {
            "success": False,
            "error": {"code": "NETWORK_ERROR", "message": str(exc)},
        }


async def _api_post(
    path: str,
    json_data: Optional[dict[str, Any]] = None,
    params: Optional[dict[str, Any]] = None,
    api_key: Optional[str] = None,
    session_token: Optional[str] = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    url = f"{_get_base_url()}{path}"
    headers = _build_headers(api_key=api_key, session_token=session_token)
    try:
        client = _get_http_client()
        resp = await client.post(url, json=json_data, params=params, headers=headers, timeout=timeout)
        try:
            data = resp.json()
        except Exception:
            data = {
                "success": False,
                "error": {
                    "code": f"HTTP_{resp.status_code}",
                    "message": resp.text[:300],
                },
            }
        if resp.status_code >= 400 and isinstance(data, dict):
            data.setdefault("success", False)
            if "error" not in data:
                data["error"] = {
                    "code": f"HTTP_{resp.status_code}",
                    "message": resp.text[:300],
                }
        return data
    except Exception as exc:
        return {
            "success": False,
            "error": {"code": "NETWORK_ERROR", "message": str(exc)},
        }


# Tools: Sistem & Autentikasi

@server.tool(
    name="mira_whoami",
    description="Periksa status sesi login dan identitas mahasiswa (NIM) yang aktif.",
)
async def mira_whoami(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/auth/me", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


# Tools: StudentV2 (SIAKAD)

@server.tool(
    name="mira_get_schedule",
    description="Ambil jadwal kuliah semester aktif dari SIAKAD (hari, jam, ruang, SKS, dosen).",
)
async def mira_get_schedule(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/schedule", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_grades",
    description="Ambil rekapitulasi nilai murni lengkap (UTS, UAS, Tugas, Absen, Total, Grade) dari SIAKAD.",
)
async def mira_get_grades(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/grades", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_kuesioner",
    description="Ambil daftar survei kuesioner SIAKAD (slug, periode, status), atau form pertanyaan satu survei bila survey diisi.",
)
async def mira_get_kuesioner(
    survey: Optional[str] = None, session_token: Optional[str] = None, api_key: Optional[str] = None
) -> str:
    if survey:
        res = await _api_get(
            "/v1/studentv2/kuesioner/form", params={"survey": survey}, session_token=session_token, api_key=api_key
        )
    else:
        res = await _api_get("/v1/studentv2/kuesioner", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_submit_kuesioner",
    description="**[WRITE]** Kirim jawaban kuesioner SIAKAD (mis. survei 'layanan' untuk membuka gerbang nilai-murni).",
)
async def mira_submit_kuesioner(
    survey: str, answers: dict[str, Any], session_token: Optional[str] = None, api_key: Optional[str] = None
) -> str:
    res = await _api_post(
        "/v1/studentv2/kuesioner/submit",
        json_data={"survey": survey, "answers": answers},
        session_token=session_token,
        api_key=api_key,
    )
    return _json_dumps(res)


@server.tool(
    name="mira_get_profile",
    description="Ambil biodata mahasiswa lengkap dari SIAKAD: NIM, nama, prodi, kelas, lokal, semester aktif, dll.",
)
async def mira_get_profile(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/profile", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_khs",
    description="Ambil Kartu Hasil Studi (KHS), kumulatif IPK, dan total mutu dari SIAKAD.",
)
async def mira_get_khs(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/khs", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_krs",
    description="Ambil Kartu Rencana Studi (KRS) aktif, daftar 6 mata kuliah, dan kelompok ujian dari SIAKAD.",
)
async def mira_get_krs(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/krs", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_uts",
    description="Ambil jadwal ujian online dan tautan soal ruang UTS/UAS dari SIAKAD.",
)
async def mira_get_uts(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/uts", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_uas",
    description="Ambil informasi jadwal ujian online dan tautan soal ruang UAS (Ujian Akhir Semester) dari SIAKAD.",
)
async def mira_get_uas(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/uas", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_academic_calendar",
    description="Ambil tautan berkas PDF Kalender Akademik resmi Universitas Bina Sarana Informatika.",
)
async def mira_get_academic_calendar(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/calendar", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_prodi_contacts",
    description="Daftar kontak email resmi Dekanat Fakultas dan Ketua Program Studi (Kaprodi) seluruh kampus UBSI.",
)
async def mira_get_prodi_contacts(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/prodi-contacts", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_certificates",
    description="Ambil daftar sertifikat kegiatan, course, dan TOEFL mahasiswa yang tercatat resmi di SIAKAD.",
)
async def mira_get_certificates(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/certificates", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_lecturers",
    description="Cari direktori dosen BSI berdasarkan inisial kode dosen atau nama dosen.",
)
async def mira_get_lecturers(
    search: Optional[str] = None,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    params = {"search": search} if search else None
    res = await _api_get("/v1/studentv2/lecturers", params=params, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_dashboard",
    description="Ambil seluruh ringkasan akademik paralel sekaligus: jadwal + nilai murni + berita + pengumuman.",
)
async def mira_get_dashboard(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/studentv2/dashboard", session_token=session_token, api_key=api_key, timeout=45.0)
    return _json_dumps(res)


# Tools: Elearning (MyBest LMS) - Read & Write

@server.tool(
    name="mira_get_courses",
    description="Ambil daftar mata kuliah aktif di LMS MyBest beserta token aksi presensi, tugas, dan materi.",
)
async def mira_get_courses(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/elearning/courses", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_assignments",
    description="Ambil daftar tugas aktif dan riwayat nilai submission. Parameter 'token' (opsional) adalah token_assignment (diawali 'eyJ...') dari mira_get_courses.",
)
async def mira_get_assignments(
    token: Optional[str] = None, session_token: Optional[str] = None, api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    params = {"token": token} if token else None
    res = await _api_get("/v1/elearning/assignments", params=params, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_upload_assignment",
    description="Upload berkas submission tugas mahasiswa (file_base64 + filename) ke portal MyBest LMS. 'token_tugas' diawali 'eyJ...'.",
)
async def mira_upload_assignment(
    token_tugas: str,
    filename: str,
    file_base64: str,
    catatan: Optional[str] = None,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    body = {
        "token_tugas": token_tugas,
        "filename": filename,
        "file_base64": file_base64,
        "catatan": catatan,
    }
    res = await _api_post("/v1/elearning/assignments/upload", json_data=body, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_submit_assignment",
    description="Kirim link tugas mahasiswa (Google Drive/GitHub) ke MyBest LMS. 'token_send' diawali 'eyJ...' (dari task.token_send atau /assignment/send/...).",
)
async def mira_submit_assignment(
    token_send: str,
    link_tugas: str,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    body = {
        "token_send": token_send,
        "link_tugas": link_tugas,
    }
    res = await _api_post("/v1/elearning/assignments/submit", json_data=body, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_course_grades",
    description="Ambil rekap nilai tugas & kuis spesifik satu mata kuliah beserta rincian komentar dosen per pertemuan.",
)
async def mira_get_course_grades(
    course_id: str,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    cid = course_id.strip()
    if not _COURSE_ID_RE.fullmatch(cid):
        return _json_dumps({
            "success": False,
            "error": {"code": "INVALID_ARGUMENT", "message": "course_id hanya boleh alfanumerik"},
        })
    clean_course_id = urllib.parse.quote(cid, safe="")
    res = await _api_get(f"/v1/elearning/courses/{clean_course_id}/grades", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_discussions",
    description="Ambil daftar topik forum diskusi perkuliahan MyBest per mata kuliah. Parameter 'token' adalah token_diskusi (diawali 'eyJ...') dari mira_get_courses.",
)
async def mira_get_discussions(
    token: str,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    res = await _api_get("/v1/elearning/discussions", params={"token": token}, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_discussion_comments",
    description="Ambil thread komentar dan tanggapan pada topik forum diskusi MyBest. Parameter 'token' adalah token_komentar (diawali 'eyJ...') dari thread diskusi.",
)
async def mira_get_discussion_comments(
    token: str,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    res = await _api_get("/v1/elearning/discussions/comments", params={"token": token}, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_submit_discussion_comment",
    description="Kirimkan komentar atau jawaban mahasiswa pada thread forum diskusi MyBest LMS. 'token_komentar' diawali 'eyJ...'.",
)
async def mira_submit_discussion_comment(
    token_komentar: str,
    id_chat: str,
    komentar: str,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    body = {
        "token_komentar": token_komentar,
        "id_chat": id_chat,
        "komentar": komentar,
    }
    res = await _api_post("/v1/elearning/discussions/comments", json_data=body, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_create_discussion",
    description="Buat topik forum diskusi baru pada mata kuliah MyBest LMS.",
)
async def mira_create_discussion(
    token_course: str,
    judul: str,
    chat: str,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    body = {
        "token_course": token_course,
        "judul": judul,
        "chat": chat,
    }
    res = await _api_post("/v1/elearning/discussions", json_data=body, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_presence",
    description="Cek riwayat kehadiran dan status sesi presensi kelas (Sudah Selesai / Absen Masuk / Belum Mulai).",
)
async def mira_get_presence(
    token: Optional[str] = None, session_token: Optional[str] = None, api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    params = {"token": token} if token else None
    res = await _api_get("/v1/elearning/presence", params=params, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_submit_presence",
    description="Pencet / kirim presensi kehadiran ('Absen Masuk') pada kelas perkuliahan yang sedang berlangsung.",
)
async def mira_submit_presence(
    token: Optional[str] = None, session_token: Optional[str] = None, api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    params = {"token": token} if token else None
    res = await _api_post("/v1/elearning/presence", params=params, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_materials",
    description="Ambil tautan unduh modul, slide PDF, dan silabus perkuliahan.",
)
async def mira_get_materials(
    token: Optional[str] = None, session_token: Optional[str] = None, api_key: Optional[str] = None
) -> str:
    params = {"token": token} if token else None
    res = await _api_get("/v1/elearning/materials", params=params, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_learning_media",
    description="Ambil daftar video pembelajaran dan dokumen slide dari halaman /learning MyBest.",
)
async def mira_get_learning_media(
    token: Optional[str] = None, session_token: Optional[str] = None, api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    params = {"token": token} if token else None
    res = await _api_get("/v1/elearning/learning-media", params=params, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_submit_teaching_feedback",
    description="**[WRITE]** Kirim komentar pengajaran dosen (Sesuai / Tidak Sesuai) pada sesi absen MyBest.",
)
async def mira_submit_teaching_feedback(
    token: str,
    komentar: str,
    nilai: bool = True,
    absen_path: str = "absen-mhs",
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    body = {"token": token, "komentar": komentar, "nilai": nilai, "absen_path": absen_path}
    res = await _api_post(
        "/v1/elearning/presence/feedback", json_data=body, session_token=session_token, api_key=api_key
    )
    return _json_dumps(res)


@server.tool(
    name="mira_get_presence_questionnaire",
    description="Ambil kuesioner persepsi mahasiswa yang wajib diisi sebelum presensi (gate MyBest): pernyataan Likert per aspek dosen.",
)
async def mira_get_presence_questionnaire(
    token: Optional[str] = None, absen_path: str = "absen-mhs", session_token: Optional[str] = None, api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    params: dict[str, str] = {}
    if token:
        params["token"] = token
    if absen_path != "absen-mhs":
        params["path"] = absen_path
    res = await _api_get("/v1/elearning/presence/questionnaire", params=params or None, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_submit_presence_questionnaire",
    description="**[WRITE]** Kirim jawaban kuesioner persepsi mahasiswa (kode f31..f54, nilai 5-1) agar gate presensi MyBest terbuka.",
)
async def mira_submit_presence_questionnaire(
    token: str,
    answers: dict[str, int],
    komentar: Optional[str] = None,
    absen_path: str = "absen-mhs",
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
    ctx: Context | None = None,
) -> str:
    api_key, session_token = _resolve_credentials(ctx, api_key, session_token)
    body: dict[str, Any] = {"token": token, "answers": answers, "absen_path": absen_path}
    if komentar:
        body["komentar"] = komentar
    res = await _api_post(
        "/v1/elearning/presence/questionnaire", json_data=body, session_token=session_token, api_key=api_key
    )
    return _json_dumps(res)


@server.tool(
    name="mira_get_grades_recap",
    description="Ambil rekapitulasi nilai tugas & kuis seluruh mata kuliah per pertemuan (rata-rata, max, min).",
)
async def mira_get_grades_recap(
    token: Optional[str] = None, session_token: Optional[str] = None, api_key: Optional[str] = None
) -> str:
    params = {"token": token} if token else None
    res = await _api_get("/v1/elearning/grades", params=params, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_quiz",
    description="Ambil jadwal dan daftar kuis/ujian online aktif di portal MyBest.",
)
async def mira_get_quiz(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/elearning/quiz", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_exams",
    description="Daftar jenis ujian semester yang tersedia di Ujian Online BSI: latihan, UTS, UAS, pengganti, dan HER, lengkap dengan deskripsi singkat.",
)
async def mira_get_exams(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/elearning/exams", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_exam_schedule",
    description="Jadwal ujian satu jenis dari Ujian Online BSI (pilih: latihan, uts, uas, uts-pengganti, uas-pengganti, her, her-pengganti, her-khusus). Memuat mata kuliah, ruang, tanggal, durasi, jumlah soal, status/mode termasuk PBL, catatan pengawas, kelas, dan jam server.",
)
async def mira_get_exam_schedule(
    exam_type: str,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    allowed = {"latihan", "uts", "uas", "uts-pengganti", "uas-pengganti", "her", "her-pengganti", "her-khusus"}
    if exam_type not in allowed:
        return json.dumps(
            {"success": False, "error": {"code": "EXAM_TYPE_NOT_FOUND", "message": f"Jenis ujian '{exam_type}' tidak dikenal. Pilih dari: {', '.join(sorted(allowed))}"}},
            ensure_ascii=False,
        )
    res = await _api_get(
        f"/v1/elearning/exams/{exam_type}", session_token=session_token, api_key=api_key
    )
    return _json_dumps(res)


@server.tool(
    name="mira_get_quiz_questions",
    description="Ambil daftar soal kuis (PG dan essay), hitung mundur waktu ujian, dan opsi pilihan ganda A sampai E.",
)
async def mira_get_quiz_questions(
    token: Optional[str] = None,
    quiz_url: Optional[str] = None,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    params = {}
    if token:
        params["token"] = token
    if quiz_url:
        params["quiz_url"] = quiz_url
    res = await _api_get("/v1/elearning/quiz/questions", params=params or None, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_submit_quiz_answer",
    description="Kirim / simpan pilihan jawaban untuk satu nomor soal kuis di portal MyBest. `data_jawab` wajib nilai `opsi[].data_jawab` dari mira_get_quiz_questions (misal A/104643/269441), bukan huruf opsi saja.",
)
async def mira_submit_quiz_answer(
    id_soal: str,
    data_jawab: str,
    csrf_token: Optional[str] = None,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    body = {"id_soal": id_soal, "data_jawab": data_jawab}
    if csrf_token:
        body["csrf_token"] = csrf_token
    res = await _api_post("/v1/elearning/quiz/answer", json_data=body, session_token=session_token, api_key=api_key)
    return _json_dumps(res)


# Tools: Perpustakaan, Berita, & Publikasi Ilmiah

@server.tool(
    name="mira_get_news",
    description="Ambil artikel berita kampus resmi dari portal berita UBSI (author, banner, excerpt, tanggal).",
)
async def mira_get_news(
    search: Optional[str] = None,
    page: int = 1,
    per_page: int = 10,
    category_id: Optional[int] = None,
    tag_id: Optional[int] = None,
    resource: str = "posts",
    api_key: Optional[str] = None,
) -> str:
    if resource not in ("posts", "categories", "tags"):
        return _json_dumps({
            "success": False,
            "error": {
                "code": "INVALID_NEWS_RESOURCE",
                "message": "resource harus posts, categories, atau tags.",
            },
        })
    if resource != "posts":
        res = await _api_get(
            f"/v1/news/{resource}",
            params={"page": page, "per_page": per_page},
            api_key=api_key,
        )
        return _json_dumps(res)
    params: dict[str, Any] = {"page": page, "per_page": per_page}
    if search:
        params["search"] = search
    if category_id:
        params["category_id"] = category_id
    if tag_id:
        params["tag_id"] = tag_id
    res = await _api_get("/v1/news", params=params, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_search_library",
    description=(
        "Cari koleksi OPAC perpustakaan UBSI (buku, TA, skripsi, jurnal, prosiding, ebook), "
        "filter katalog, ambil detail item, atau lihat daftar file panduan perpustakaan."
    ),
)
async def mira_search_library(
    query: Optional[str] = None,
    category: str = "buku",
    page: int = 1,
    item_id: Optional[str] = None,
    kind: str = "buku",
    downloads: bool = False,
    filter_kind: Optional[str] = None,
    library: Optional[str] = None,
    year_from: Optional[str] = None,
    year_to: Optional[str] = None,
    publisher: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    if downloads:
        res = await _api_get(
            "/v1/elibrary/downloads",
            params={"page": page},
            api_key=api_key,
            timeout=60.0,
        )
        return _json_dumps(res)
    if filter_kind:
        params: dict[str, Any] = {"page": page}
        if library:
            params["library"] = library
        if year_from:
            params["year_from"] = year_from
        if year_to:
            params["year_to"] = year_to
        if publisher:
            params["publisher"] = publisher
        res = await _api_get(
            f"/v1/elibrary/filter/{urllib.parse.quote(filter_kind, safe='')}",
            params=params,
            api_key=api_key,
            timeout=60.0,
        )
        return _json_dumps(res)
    if item_id:
        res = await _api_get(
            f"/v1/elibrary/item/{urllib.parse.quote(kind, safe='')}/{urllib.parse.quote(item_id, safe='')}",
            api_key=api_key,
            timeout=60.0,
        )
        return _json_dumps(res)
    if not query:
        return _json_dumps({
            "success": False,
            "error": {
                "code": "MISSING_QUERY",
                "message": "Sertakan query, item_id, filter_kind, atau downloads=true.",
            },
        })
    params = {"q": query, "opsi": category, "page": page}
    res = await _api_get("/v1/elibrary/search", params=params, api_key=api_key, timeout=60.0)
    return _json_dumps(res)


@server.tool(
    name="mira_get_repository",
    description="Ambil publikasi karya ilmiah, jurnal, dan skripsi mahasiswa terbaru dari repositori institusi UBSI.",
)
async def mira_get_repository(
    query: Optional[str] = None,
    item_id: Optional[str] = None,
    type: str = "item",
    page: int = 1,
    browse: Optional[str] = None,
    value: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    if item_id:
        res = await _api_get(f"/v1/repository/item/{urllib.parse.quote(item_id, safe='')}", api_key=api_key)
        return _json_dumps(res)
    if browse:
        path = f"/v1/repository/browse/{urllib.parse.quote(browse, safe='')}"
        params: dict[str, Any] = {"page": page}
        if value:
            params["id"] = value
        res = await _api_get(path, params=params, api_key=api_key)
        return _json_dumps(res)
    path = "/v1/repository/search" if query else "/v1/repository/recent"
    params = {"q": query, "type": type, "page": page} if query else {"page": page}
    res = await _api_get(path, params=params, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_ejournal",
    description=(
        "Jelajahi E-Journal UBSI (23 jurnal ilmiah). Tanpa argumen: daftar jurnal beserta slug. "
        "Dengan journal (slug): daftar artikel terbaru, bisa difilter search (judul/penulis/abstrak/kata kunci). "
        "Dengan article_id (+ journal agar host OJS tepat): detail artikel, abstrak, DOI, dan PDF."
    ),
)
async def mira_get_ejournal(
    journal: Optional[str] = None,
    article_id: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    per_page: int = 10,
    api_key: Optional[str] = None,
) -> str:
    if article_id:
        params = {"journal": journal} if journal else None
        res = await _api_get(
            f"/v1/ejournal/articles/{urllib.parse.quote(article_id, safe='')}", params=params, api_key=api_key
        )
    elif journal:
        params: dict[str, Any] = {"page": page, "per_page": per_page}
        if search:
            params["search"] = search
        res = await _api_get(
            f"/v1/ejournal/journals/{urllib.parse.quote(journal, safe='')}/articles", params=params, api_key=api_key
        )
    else:
        res = await _api_get("/v1/ejournal/journals", api_key=api_key)
    return _json_dumps(res)


# Tools: Webhook Notifikasi & Pengingat Kuliah

@server.tool(
    name="mira_list_channels",
    description="Daftar channel webhook notifikasi (Discord / Telegram) yang terpasang untuk akun mahasiswa ini.",
)
async def mira_list_channels(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/channels", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_trigger_reminder",
    description="Kirim pengingat event langsung (kategori: 'matkul-besok', 'quiz-tugas', 'tugas-baru', 'pengumuman-siakad', 'absen-kuliah', 'nilai-keluar', 'jadwal-ujian') ke seluruh channel aktif mahasiswa.",
)
async def mira_trigger_reminder(
    category: str = "matkul-besok",
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    res = await _api_post(
        "/v1/channels/trigger-reminder",
        json_data={"category": category},
        session_token=session_token,
        api_key=api_key,
    )
    return _json_dumps(res)


@server.tool(
    name="mira_get_elearning_profile",
    description="Ambil profil nama dan alamat email akun MyBest LMS mahasiswa.",
)
async def mira_get_elearning_profile(
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    res = await _api_get("/v1/elearning/profile", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_makeup_classes",
    description="Cek jadwal kuliah pengganti (make-up classes) yang terdaftar di MyBest.",
)
async def mira_get_makeup_classes(
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    res = await _api_get("/v1/elearning/makeups", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_elearning_guides",
    description="Daftar tautan berkas PDF buku panduan resmi perkuliahan, kuis, dan ujian online MyBest.",
)
async def mira_get_elearning_guides(
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    res = await _api_get("/v1/elearning/guides", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


# Tools: BSI.ID E-KTM (read-only beta)

@server.tool(
    name="mira_get_bsiid_profile",
    description="Ambil profil E-KTM BSI.ID (beta read-only): NIM, kelas, fakultas, prodi, kampus, pengumuman, dan status tagihan. Butuh tautan BSI.ID.",
)
async def mira_get_bsiid_profile(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/bsiid/profile", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_bsiid_billing",
    description="Ambil tagihan biaya kuliah BSI.ID (beta read-only): saldo UBSI, semester, angsuran beserta status dan jatuh tempo, serta invoice KIP.",
)
async def mira_get_bsiid_billing(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/bsiid/billing", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_bsiid_payments",
    description="Ambil riwayat pembayaran biaya kuliah BSI.ID (beta read-only): order id, nominal, tanggal, bank/merchant, VA, dan status.",
)
async def mira_get_bsiid_payments(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/bsiid/payments", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_bsiid_fees",
    description="Ambil kategori biaya BSI.ID (beta read-only): status BUKA/DITUTUP, periode buka-tutup, nominal, dan deskripsi per kategori.",
)
async def mira_get_bsiid_fees(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/bsiid/fees", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@server.tool(
    name="mira_get_bsiid_wallet",
    description="Ambil dompet BSI.ID/MotionPay (beta read-only): saldo UBSI, status dan saldo MotionPay, serta inbox notifikasi.",
)
async def mira_get_bsiid_wallet(session_token: Optional[str] = None, api_key: Optional[str] = None) -> str:
    res = await _api_get("/v1/bsiid/wallet", session_token=session_token, api_key=api_key)
    return _json_dumps(res)


@functools.lru_cache(maxsize=16)
def _cached_api_docs_json(category: Optional[str]) -> str:
    from app.docs import get_api_docs
    return _json_dumps({"success": True, "data": get_api_docs(category)})


@server.tool(
    name="mira_get_api_docs",
    description="Ambil kamus dokumentasi lengkap seluruh endpoint REST API dan tools MCP UBSI API beserta skema parameter dan contoh pemanggilannya.",
)
async def mira_get_api_docs(
    category: Optional[str] = None,
    session_token: Optional[str] = None,
    api_key: Optional[str] = None,
) -> str:
    return _cached_api_docs_json(category)


def main():
    """Jalankan server MCP melalui transport stdio, streamable-http, atau sse."""
    import argparse
    parser = argparse.ArgumentParser(description="Mira / UBSI API MCP Server")
    parser.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8350)
    parser.add_argument("--path", default="/mcp")
    args = parser.parse_args()
    global _active_transport
    _active_transport = args.transport

    if args.transport == "streamable-http":
        from mcp.server.transport_security import TransportSecuritySettings
        sec = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[
                "127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*",
                "api.muaraai.com", "api.muaraai.com:*",
            ],
            allowed_origins=[
                "https://mira.muaraai.com",
                "https://ubsi-api.muaraai.com",
                "http://localhost:3000",
                "http://127.0.0.1:3000",
            ],
        )
        server.run(
            transport="streamable-http",
            host=args.host,
            port=args.port,
            streamable_http_path=args.path,
            transport_security=sec,
            stateless_http=True,
            json_response=True,
        )
    elif args.transport == "sse":
        from mcp.server.transport_security import TransportSecuritySettings

        sec = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[
                "127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*",
                "api.muaraai.com", "api.muaraai.com:*",
            ],
            allowed_origins=[
                "https://mira.muaraai.com",
                "https://ubsi-api.muaraai.com",
            ],
        )
        server.run(
            transport="sse",
            host=args.host,
            port=args.port,
            transport_security=sec,
        )
    else:
        server.run(transport="stdio")


if __name__ == "__main__":
    main()
