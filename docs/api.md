# API Reference

Mira organizes all endpoints under the `/v1/` prefix. Every endpoint returns a standardized Clean Minimalist JSON envelope.

> **Quick Links & Agent Skills:**
> - Dokumentasi Web & Prompt Siap Pakai: [mira.muaraai.com/developers](https://mira.muaraai.com/developers)
> - Katalog Endpoint JSON: [`https://api.muaraai.com/v1/mira/v1/docs`](https://api.muaraai.com/v1/mira/v1/docs)
> - Pasang Agent Skill REST API untuk AI Coding Agent: `npx skills add MuaraAI/Mira --skill mira-api` ([skills.sh/muaraai/mira](https://skills.sh/muaraai/mira))

---

## Response Envelope Format

### Successful Response (`200 OK`)
```json
{
  "success": true,
  "data": [...],
  "cached": false
}
```
*Note: When served from the Last-Known-Good fallback cache during upstream outages, an additional field `"stale": true` is included.*

### Error Response (`4xx` / `5xx`)
```json
{
  "success": false,
  "error": {
    "code": "UPSTREAM_TIMEOUT",
    "message": "Deskripsi kesalahan teknis",
    "module": "elibrary"
  }
}
```

---

## Authentication & Dual-Mode Access

Mira supports two operating modes:

### 1. Standalone / Self-Host Mode (Default)
Run locally or on your own VPS with a single master key:
- Header: `X-API-Key: <your_master_key>`
- Developer overrides supported per-request via headers: `X-Studentv2-NIM`, `X-Studentv2-Pass`, `X-Elearning-NIM`, `X-Elearning-Pass`.
- Rate limiting: Unlimited for Master Key.

### 2. Cloud Hosted Mode (Muara AI Platform)
Deployed on `api.muaraai.com` or `mira.muaraai.com` with multi-tenancy:
- Login BSI di dashboard (`mira.muaraai.com/login`) dengan NIM + password kampus.
- Session token (Redis, TTL 7 hari sliding) dikirim via cookie `ubsi_session` atau header `Authorization: Bearer <token>`.
- Backend meng-inject kredensial kampus dari session ke setiap request (tidak ada kredensial di disk).
- Rate limiting: 60 requests/minute per session.

### API Gateway Prefix (`ROOT_PATH`)
When proxied behind an API Gateway (e.g., Caddy handling `api.muaraai.com/v1/mira/*`), set `ROOT_PATH=/v1/mira` in `.env`. Swagger UI (`/docs`) and OpenAPI schema automatically adjust to the sub-path prefix.

### `POST /v1/auth/verify`
Endpoint khusus Master Key untuk memvalidasi kredensial kampus secara langsung. Saat `SIAKAD_ENABLED=true`, endpoint memeriksa SIAKAD dan MyBest; pengguna tanpa akses Master Key login lewat `POST /v1/auth/login`, yang hanya memeriksa MyBest.
- **Access**: Master Key Only (`request.state.is_master == True`). Key tidak dikenal return `401 UNAUTHORIZED`.
- **Rate Limit**: Max 5 requests/minute per NIM (sliding-window anti-brute-force protection).
- **Request Body**:
  ```json
  {
    "nim": "12345678",
    "elearning_pass": "mybest_password",
    "studentv2_pass": "siakad_password"
  }
  ```
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "valid": true,
      "nim": "12345678",
      "elearning": { "valid": true, "message": null },
      "studentv2": { "valid": true, "message": null }
    }
  }
  ```

### `POST /v1/auth/login`
Login utama memvalidasi NIM dan password MyBest, membuat sesi Redis (sliding TTL 7 hari), lalu menerbitkan cookie `ubsi_session` dan bearer token.
- **Access**: Public
- **Rate Limit**: Maksimal 10 percobaan per menit per IP dan 5 per menit per kombinasi IP + NIM (orang dari IP lain tidak bisa mengunci login NIM kamu).
- **SIAKAD**: Login utama tidak menebak atau mewarisi password SIAKAD dari password MyBest. Hubungkan SIAKAD setelah login melalui `POST /v1/auth/credentials`.
- **IP blacklist**: Pelanggaran batas per-IP memblokir endpoint selama 15 menit, lalu meningkat menjadi 1 jam dan 24 jam untuk pelanggaran berulang dalam 24 jam. Respons: `429 IP_BLACKLISTED`, `error.retry_after`, dan header `Retry-After`.
- **CAPTCHA**: Puzzle geser MyBest diselesaikan server (template matching OpenCV + POST /verify-captcha, menghasilkan captcha_token) tanpa input pengguna. Setiap percobaan memakai tantangan baru, maksimal 3 kali; berhenti bila kampus menolak karena alasan selain CAPTCHA. Setelah seluruh percobaan gagal, endpoint membalas `401 CAPTCHA_INVALID`. (CAPTCHA gambar SIAKAD diselesaikan OCR ddddocr.)
- **Request Body**:
  ```json
  {
    "nim": "12345678",
    "elearning_pass": "password-dummy"
  }
  ```
  Tidak ada CAPTCHA Mira atau kode CAPTCHA yang perlu diketik pengguna.
- **Response**: `systems.mybest` menunjukkan hasil login MyBest; `systems.siakad` bernilai `false` sampai SIAKAD ditautkan terpisah.
**Response**:
  ```json
  {
    "success": true,
    "data": {
      "nim": "12345678",
      "token": "ubsi_sess_random_token_32B",
      "message": "Login berhasil. Session aktif 7 hari (sliding).",
      "systems": { "siakad": false, "mybest": true },
      "warnings": [],
      "default_password": { "siakad": false, "mybest": false }
    }
  }
  ```
  `systems.siakad` bernilai `false` sampai pengguna menautkan SIAKAD dengan password miliknya melalui `/v1/auth/credentials`.

### `POST /v1/auth/credentials`
Connects an optional campus system to the account. Verifies credentials against the upstream campus portal, lalu menulis store kanonis `account_links` (SQLite, terenkripsi Fernet) sebagai sumber kebenaran per NIM; salinan di sesi aktif ikut disegarkan. Personal API Key membaca store kanonis sehingga tidak perlu dimutasi. Bila password tersimpan ditolak kampus, status menjadi `409 SIAKAD_RELINK_REQUIRED` (atau `BSIID_RELINK_REQUIRED` untuk BSI.ID).
- **`system`**: `"siakad"` atau `"bsiid"`. Untuk `"bsiid"` diperlukan `BSIID_ENABLED=true`; verifikasi live lewat login BSI.ID dan kredensial disimpan terpisah dari password MyBest. Lepas tautan lewat `DELETE /v1/auth/credentials/siakad` atau `DELETE /v1/auth/credentials/bsiid`.
- **Access**: Dashboard Session Token only.
- **Rate Limit**: Max 5 attempts/minute per NIM.
- **CAPTCHA**: diselesaikan OCR di server dengan tantangan baru per percobaan (maksimal 3). Bila semuanya gagal, endpoint membalas `400 INVALID_CREDENTIALS`.
- **Request Body**:
  ```json
  {
    "system": "siakad",
    "password": "new_siakad_password"
  }
  ```
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "system": "siakad",
      "connected": true,
      "message": "Akun SIAKAD berhasil dihubungkan. Semua fitur akademik terbuka.",
      "systems": { "siakad": true, "mybest": true },
      "sessions_updated": 1,
      "api_keys_updated": 0
    }
  }
  ```

### `GET /v1/auth/security`
Account security summary for the dashboard navbar: successful and failed login attempts for this NIM today (Asia/Jakarta), last login time and masked IP, and whether either campus password is still a default one.
- **Access**: Dashboard Session Token only.
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "date": "2026-10-30",
      "logins_today": 2,
      "failed_today": 1,
      "last_login_at": "2026-10-30T08:12:44+07:00",
      "last_login_ip": "103.10.*.*",
      "default_password": { "siakad": true, "mybest": false }
    }
  }
  ```

### `POST /v1/auth/password`
Changes the SIAKAD or MyBest password directly on the campus server. Mira logs in with the current password, submits the official change-password form (SIAKAD `/mahasiswa/password`, MyBest `/profil`), then proves the change by logging in again with the new password. On success every active Mira session and Personal API Key for the NIM is re-encrypted with the new password.
- **Access**: Dashboard Session Token only.
- **Rate Limit**: Max 3 requests/minute per NIM.
- **Request Body**:
  ```json
  { "system": "siakad", "current_password": "PasswordLama123", "new_password": "KuatSekali2026" }
  ```
- **Password rules**: 8 to 64 characters, letters and digits, not a default password, different from the current one, must not contain the NIM.
- **Errors**: `CURRENT_PASSWORD_MISMATCH` (400), `WEAK_PASSWORD` (422), `PASSWORD_REJECTED` (400, campus refused), `PASSWORD_FORM_NOT_FOUND` (400), `UPSTREAM_LOGIN_FAILED` (400), `PASSWORD_STATUS_UNKNOWN` (502, verify by logging in with the new password).

### `POST /v1/auth/forgot-password`
Asks SIAKAD or MyBest to email a password reset link (valid 60 minutes, campus default). Mira first checks that the NIM and email belong together: a `<NIM>@bsi.ac.id` address must match the NIM exactly, and emails previously read from the student's SIAKAD/MyBest profile (stored only as HMAC) must match. The student opens the link from that email and sets the new password on the campus site itself; Mira never sees the new password.
- **Access**: Public. Shares the login IP limit and blacklist (10/minute per IP). Max 1 request/minute per email.
- **Request Body**: `{ "nim": "12345678", "email": "nama@gmail.com", "system": "mybest" }` (`system`: `mybest` default, or `siakad`)
- **Errors** carry `error.fields` so the UI can highlight inputs: `NIM_EMAIL_MISMATCH` (400, `["nim","email"]`), `INVALID_INPUT` (422), `EMAIL_NOT_REGISTERED` (404, `["email"]`), `RATE_LIMIT_EXCEEDED` / `IP_BLACKLISTED` (429).

### `POST /v1/auth/logout`
Terminates the current device session and clears the session cookie and Redis key.
- **Access**: Session Token Required (`Authorization: Bearer <token>` or cookie `ubsi_session`).

### `POST /v1/auth/logout_all`
Terminates all active sessions across all devices for the authenticated student.
- **Access**: Session Token Required.

### `GET /v1/auth/me`
Retrieves authentication state for the calling client: NIM, remaining session lifetime, and per-system link status. Master Key gets `identity: "master"` instead.
- **Access**: Session Token or Master Key.
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "nim": "12345678",
      "auth_type": "session",
      "session": { "expires_in": 604800, "expires_at": "2026-11-26T09:55:09+00:00", "days_left": 7.0 },
      "systems": { "siakad": true, "mybest": true },
      "links": {
        "mybest": { "linked": true, "required": true, "linked_password": "mybest" },
        "siakad": { "linked": true, "required": false, "linked_password": "separate", "status": "linked" },
        "bsiid": { "linked": false, "required": false, "status": "unlinked" }
      }
    }
  }
  ```
- `systems` tetap boolean (`siakad`, `mybest`) untuk gerbang UI.
- `links.bsiid` (`linked`, `required: false`, `status`: `"linked"` | `"needs_relink"` | `"unlinked"`) untuk layanan BSI.ID beta; `systems` sengaja tidak diubah.
- `session` dihitung dari TTL Redis. Sesi Mira **7 hari sliding**: setiap request sukses memperpanjang, jadi angkanya berarti "kalau kamu berhenti membuka Mira", bukan "sejak login".
- `links.<system>.linked_password`: `"mybest"` bila SIAKAD memakai password MyBest yang sama, `"separate"` bila password berbeda, `null` bila belum tertaut. `links.siakad.status`: `"linked"` | `"needs_relink"` | `"unlinked"`. Master Key mengembalikan `"request"` dan `session: null`.

### `GET /v1/auth/keys`
Lists all Personal API Keys (`muara_mira_***` or `muara_ubsi_***`) generated by the authenticated student (maximum 5 keys).
- **Access**: Session Token Required.
- **Response**:
  ```json
  {
    "success": true,
    "data": [
      {
        "id": "key_1",
        "name": "Hermes Agent Key",
        "key_prefix": "muara_mira_b854...",
        "created_at": "2026-10-18T10:00:00"
      }
    ]
  }
  ```

### `POST /v1/auth/keys`
Generates a new Personal API Key for connecting AI Agents (Claude Code, Cursor, Codex, Hermes) or custom scripts without exposing campus passwords.
- **Access**: Session Token Required.
- **Request Body**:
  ```json
  {
    "name": "Cursor IDE Academic Key"
  }
  ```
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "id": "key_2",
      "name": "Cursor IDE Academic Key",
      "key": "muara_mira_abcdef1234567890abcdef1234567890",
      "message": "Simpan kunci ini sekarang. Kunci ini tidak dapat ditampilkan kembali."
    }
  }
  ```
  *(Format key baru menggunakan prefix `muara_mira_`. Key lama `muara_ubsi_` tetap didukung penuh).*

### `DELETE /v1/auth/keys/{key_id}`
Revokes a Personal API Key.
- **Access**: Session Token Required.

---

## 1. System

### `GET /health`
Returns runtime status and Redis connectivity.
- **Access**: Public
- **Response**:
  ```json
  {
    "status": "ok",
    "redis": "up"
  }
  ```

### `GET /ready`
Readiness: `200 {"status":"ready","redis":"up"}`, atau `503 {"status":"unavailable","redis":"down"}` saat Redis mati. `/health` tetap liveness (selalu 200 selama proses hidup).
- **Access**: Public

### `GET /v1/github`

Publik (tanpa sesi/API key). Rilis (`releases`: `tag`, `name`, `url`, `published_at`, `body`) dan kontributor (`contributors`: `login`, `avatar_url`, `profile_url`, `contributions`, urut commit terbanyak) repo MuaraAI/Mira untuk halaman Tentang. Server mengambil GitHub API publik lalu menyimpannya di Redis 10 menit; bila GitHub gagal atau kena rate limit, data bagus terakhir dikirim dengan `stale: true`.

### `GET /v1/capabilities`
Status fitur kampus yang aktif, dibaca frontend sebelum login.
- **Access**: Public
- **Response**:
  ```json
  { "success": true, "data": {
    "siakad": { "enabled": false, "cta_url": "https://students.bsi.ac.id" },
    "bsiid": { "enabled": false, "beta": true }
  } }
  ```
- `bsiid.enabled` mengikuti env `BSIID_ENABLED` (default `false`). Saat mati, seluruh `/v1/bsiid/*` dan `POST /v1/auth/credentials` dengan `system=bsiid` membalas `503 FEATURE_DISABLED`.
- Produksi kini menjalankan `SIAKAD_ENABLED=true`.
- Saat `SIAKAD_ENABLED=false`, endpoint `/v1/studentv2/*`, `POST /v1/auth/forgot-password` dengan `system=siakad`, `POST /v1/auth/verify` dengan `studentv2_pass` terisi, `POST /v1/auth/credentials`, dan ganti password SIAKAD membalas `503`:
  ```json
  { "success": false, "error": { "code": "SIAKAD_DISABLED", "message": "...", "module": "siakad", "cta_url": "https://students.bsi.ac.id" } }
  ```
- Saat saklar mati, `studentv2_pass` diabaikan, `systems.siakad` selalu `false`, dan `data.warnings` memuat catatan "SIAKAD dinonaktifkan".
- **Login hanya memakai MyBest.** `studentv2_pass` kosong berarti SIAKAD tidak disentuh sama sekali (`systems.siakad: false`, tanpa warning). Password SIAKAD **tidak diwarisi** dari password MyBest: dua sistem kampus punya password sendiri, dan menebak hanya menambah login gagal sampai akun SIAKAD terkunci.
- Menautkan SIAKAD dilakukan setelah login lewat `POST /v1/auth/credentials` dengan password SIAKAD milik user (halaman Sesi & Keamanan), dan bisa dilepas lewat `DELETE /v1/auth/credentials/siakad`.
- Frontend memakai `systems.siakad` untuk menyembunyikan kartu "ada di SIAKAD" saat fitur aktif.

### `GET /metrics`
Returns operational metrics regarding active login session pools and cache status.
- **Access**: Public
- **Response**:
  ```json
  {
    "status": "ok",
    "redis": "up",
    "active_sessions": 2,
    "studentv2_sessions": 1,
    "elearning_sessions": 1,
    "uptime_note": "sessions are per-NIM with 15 min idle TTL"
  }
  ```

---

## 2. StudentV2 (SIAKAD)

All StudentV2 endpoints require active student authentication (active dashboard session, personal API key `muara_mira_***` / `muara_ubsi_***`, or developer headers `X-Studentv2-NIM` & `X-Studentv2-Pass`).

> Produksi menjalankan `SIAKAD_ENABLED=true`, tetapi login utama tetap **MyBest-only**. Pengguna menautkan SIAKAD secara manual di Sesi & Keamanan (`POST /v1/auth/credentials`). Kredensial tersimpan yang ditolak kampus menerima `409 SIAKAD_RELINK_REQUIRED`; dan saat `SIAKAD_ENABLED=false`, semua endpoint membalas `503 SIAKAD_DISABLED` dengan `error.cta_url` ke `students.bsi.ac.id`. Frontend tetap memprioritaskan MyBest untuk jadwal (`/v1/elearning/schedule`), profil dasar (`/v1/elearning/profile`), dan rekap tugas (`/v1/elearning/grades`).

### `GET /v1/studentv2/dashboard`
Retrieves course schedule, raw grades, news, and circular announcements in parallel within a single request.
- **Cache**: Re-uses existing fresh cache per section; section failure does not break the entire response.
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": {
      "schedule": [...],
      "grades": [...],
      "news": [...],
      "announcements": [...]
    },
    "cached": false
  }
  ```

### `GET /v1/studentv2/schedule`
Retrieves the official course schedule for the active semester.
- **Cache TTL**: 2 hours (7200 seconds)
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": [
      {
        "id": "e0a17f300c3b",
        "kode": "104",
        "nama": "BAHASA INGGRIS I",
        "hari": "Selasa",
        "jam": "09:10-10:50",
        "sks": 2,
        "kelompok_praktek": null,
        "ruang": "EN2-P1",
        "kode_dosen": "TDL"
      }
    ],
    "cached": false
  }
  ```

### `GET /v1/studentv2/grades`
Retrieves raw semester grades including UTS, UAS, assignments, attendance, total score, and final letter grade.
- **Cache TTL**: 30 minutes (1800 seconds)
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": [
      {
        "id": "c104",
        "kode": "104",
        "nama": "BAHASA INGGRIS I",
        "sks": 2,
        "uts": 85.0,
        "uas": 90.0,
        "tugas": 88.0,
        "absen": 100.0,
        "total": 89.5,
        "grade": "A"
      }
    ],
    "cached": false
  }
  ```

### `GET /v1/studentv2/nilai-uts`
Retrieves the raw OCR-based UTS grade table from SIAKAD (`/mahasiswa/nilai-uts`).
- **Response**: `{ "items": [{ "no", "kode", "mata_kuliah", "keterangan", "nilai", "id" }], "gate": null }`.
- **Cache TTL**: 30 minutes (1800 seconds)

### `GET /v1/studentv2/nilai-uas`
Retrieves the UAS raw grade page. When SIAKAD gates the page, `items` is empty and `gate` contains the release notice.

### `GET /v1/studentv2/nilai-her`
Retrieves the HER raw grade page. When SIAKAD gates the page, `items` is empty and `gate` contains the release notice.

### `GET /v1/studentv2/kritik-saran`
Retrieves the student's kritik/saran history from `/mahasiswa/kritik-saran`.
- **Response**: list of `{ id, no, tanggal, isi, jawaban }`.

### `POST /v1/studentv2/kritik-saran` **[WRITE]**
Submits a kritik/saran through the official SIAKAD form. Hidden profile fields and `_token` are fetched from the live form.
- **Payload**: `{ "jenisnya": "nilai", "bentuk": "saran", "saran": "..." }`.

### `GET /v1/studentv2/download-perubahan-ujian`
Without filters, returns the filter options (`jenis_ujian`, `periode`, `kampus`) and any document links from `/mahasiswa/download-perubahan-ujian`. With filters, fetches `/download-perubahan-ujian/hasil`.
- **Query Parameters**: `jenis_ujian`, `periode`, `kampus` (optional; send all three to request results).
- **Response**: `{ "filters": {...}, "items": [{ "title", "url" }] }`.

### `GET /v1/studentv2/sk-akreditasi`
Retrieves SK/sertifikat akreditasi filters and document links.
- **Query Parameter**: `universitas` (optional program-study filter)
- **Response**: `{ "options": [...], "items": [{ "title", "url" }] }`.

### `GET /v1/studentv2/surat-keterangan-bsi`
Retrieves the UBSI letter-request history table (`/mahasiswa/surat-keterangan-bsi`), including nomor surat, keterangan, proses, and download link when present.

### `GET /v1/studentv2/surat-keterangan`
Retrieves the general letter-request history table (`/mahasiswa/surat-keterangan`) with BAAK response and process status.

### `GET /v1/studentv2/info-pkl`
Retrieves the PKL information card payload (`/mahasiswa/beranda/info-pkl`). Returns `data: null` when SIAKAD responds 204/no PKL info.

### `GET /v1/studentv2/lecturer-schedule/{kode}`
Retrieves a lecturer teaching schedule from the SIAKAD AJAX endpoint `/get-jadwal-dosen/{kode}`. This is separate from the Mira teaching-map endpoint `/v1/lecturers/{kode}/schedule`.

### `GET /v1/studentv2/news`
Archives of official student circulars and news announcements.
- **Parameters**: `limit` (default: 50, max: 200)
- **Cache TTL**: 15 minutes (900 seconds)

### `GET /v1/studentv2/announcements`
Latest internal announcements and PDF notices displayed on the student portal dashboard.
- **Cache TTL**: 15 minutes (900 seconds)

### `GET /v1/studentv2/profile`
Retrieves **academic** identity from SIAKAD: NIM, name, registered email, study program, entry year, class, local, active semester, campus branch, and academic status.
- **Cache TTL**: 1 hour (3600 seconds)
- **Data pribadi tidak diambil.** Halaman SIAKAD memuat tempat/tanggal lahir, alamat, RT/RW, kelurahan, kecamatan, kode pos, telepon, agama, jenis kelamin, dan kondisi biaya kuliah. Parser memakai allowlist, jadi field itu tidak masuk API dan tidak tersimpan di cache.
- **Fields**: `nim`, `nama`, `email`, `program_studi`, `tahun_masuk`, `pilihan_waktu`, `lokasi_cabang`, `kelas`, `lokal`, `semester_aktif`, `status_aktif`.

### `GET /v1/studentv2/khs`
Retrieves semester study results (KHS) including course letter grades, total credit points (mutu), total SKS, and cumulative GPA (IPK).
- **Cache TTL**: 30 minutes (1800 seconds)

### `GET /v1/studentv2/khs-semester`
Retrieves per-semester study results (KHS) with semester GPA (IPS) instead of cumulative IPK. Page offers a semester selector; pass `semester` to pick one.
- **Query Parameter**: `semester` (integer, optional; default = page default)
- **Cache TTL**: 30 minutes (1800 seconds)
- **Note**: same table shape as `/khs`, empty (`"Tidak ada data"`) until the campus publishes grades for that semester.

### `GET /v1/studentv2/krs`
Retrieves active study plan card (KRS), list of enrolled courses, exam group, and total semester SKS.
- **Cache TTL**: 2 hours (7200 seconds)

### `GET /v1/studentv2/krs/print`
Fetches and serves the official print-ready study plan card (KRS) and physical exam participant card with university header, barcode security print key, and UTS/UAS supervisor signature columns directly from SIAKAD (`/mahasiswa/krs/true`).
- **Query Parameters**:
  - `format`: `html` (default, direct print-ready HTML page with auto-print dialog) or `json` (clean JSON envelope containing raw HTML and metadata).
  - `download`: `false` (default) or `true` (forces browser download as `KRS_{nim}.html` attachment).
- **Cache TTL**: 2 hours (7200 seconds)
### `GET /v1/studentv2/uts`
Retrieves midterm exam room info, online exam schedule link, and offline question download URLs. SIAKAD renders an empty page when the campus has not published the schedule yet.
- **Cache TTL**: 2 hours (7200 seconds)

### `GET /v1/studentv2/uas`
Retrieves final semester exam (UAS) room info, online exam schedule link, and offline question download URLs.
- **Cache TTL**: 2 hours (7200 seconds)

### `GET /v1/studentv2/calendar`
Retrieves the official academic calendar PDF download URL for the current academic year.
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/studentv2/prodi-contacts`
Retrieves official directory of 51 email contacts of Faculty Deans and Heads of Study Programs (Kaprodi) across all UBSI campuses.
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/studentv2/certificates`
Retrieves student certificate records (Course, TOEFL, LSP, seminar) from SIAKAD.
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/studentv2/lecturers`
Searchable directory of 1,350+ lecturers with initials code and full name.
- **Query Parameter**: `search` (optional)
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/lecturers/{kode}/schedule`
Retrieves a specific lecturer's teaching schedule by their 3-letter initials code (`kode`, e.g. `TDL`, `YVN`). Returns day, time, course name, room, and class groups.
- **Path Parameter**: `kode` (required, 3-letter lecturer code)
- **Cache TTL**: 1 hour (3600 seconds)

---

## 3. Elearning (MyBest LMS)

All Elearning endpoints require active student authentication (session login, personal API key `muara_mira_***` / `muara_ubsi_***`, or developer headers `X-Elearning-NIM` & `X-Elearning-Pass`).

### `GET /v1/elearning/courses`
Lists enrolled LMS courses with schedule metadata and encrypted action tokens.
- **Cache TTL**: 10 minutes (600 seconds)
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": [
      {
        "id": "c101",
        "kode": "101",
        "nama": "PENDIDIKAN PANCASILA",
        "sks": 2,
        "kode_dosen": "BDM",
        "kelompok_praktek": null,
        "kode_gabung": "KG.101.30.C",
        "jadwal": {
          "hari": "Jumat",
          "jam": "07:30-09:10",
          "ruang": "EL2-P1"
        },
        "tokens": {
          "absen": "eyJpdi...",
          "diskusi": "eyJpdi...",
          "learning": "eyJpdi...",
          "assignment": "eyJpdi..."
        },
        "token_absen": "eyJpdi...",
        "token_assignment": "eyJpdi...",
        "token_learning": "eyJpdi...",
        "token_diskusi": "eyJpdi..."
      }
    ],
    "cached": false
  }
  ```

### `GET /v1/elearning/schedule`
Weekly class schedule retrieved directly from MyBest LMS (`/sch`). Serves as a drop-in alternative for `GET /v1/studentv2/schedule` when students log in with Elearning-only credentials.
- **Cache TTL**: 10 minutes (600 seconds, shared with `/courses`)
- **Fields**: `id`, `kode`, `nama`, `sks`, `hari`, `jam`, `ruang`, `kode_dosen`, `kelas`, `tokens`.

### `GET /v1/elearning/dashboard`
Aggregates key MyBest LMS endpoints concurrently in parallel: `courses` (with `schedule` alias), `assignments`, `makeups`, `quiz`, and `profile`.
- **Cache TTL**: 10 minutes (600 seconds)
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": {
      "courses": [ ... ],
      "schedule": [ ... ],
      "assignments": { "tasks": [ ... ], "submissions": [ ... ] },
      "makeups": [ ... ],
      "quiz": [ ... ],
      "profile": { "nama": "...", "email": "..." }
    },
    "cached": false
  }
  ```

### `GET /v1/elearning/assignments`
Retrieves active assignment requirements, deadlines, and graded submission history.
- **Query Parameter**: `token` (optional; when omitted, aggregates all active assignments across all courses)
- **Cache TTL**: 10 minutes (600 seconds)

### `POST /v1/elearning/assignments/upload`
Submits/uploads student assignment submission file (PDF, DOCX, ZIP, etc.) to MyBest LMS.
- **Payload**:
  ```json
  {
    "token_tugas": "tok_upload_123",
    "filename": "tugas_p5_12345678.zip",
    "file_base64": "base64_encoded_file_bytes",
    "catatan": "Keterangan tugas opsional"
  }
  ```

### `POST /v1/elearning/assignments/submit`
Submits or updates student assignment URL link (Google Drive / GitHub) directly to MyBest.
- **Payload**:
  ```json
  {
    "token_send": "eyJpdi...",
    "link_tugas": "https://drive.google.com/file/d/14wUrOkCVbx..."
  }
  ```
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "status": "success",
      "message": "Tugas berhasil dikumpulkan ke MyBest",
      "link_tugas": "https://drive.google.com/file/d/14wUrOkCVbx..."
    }
  }
  ```

### `GET /v1/elearning/assignments/download`
Securely downloads assignment question sheet or student submission file from MyBest storage.
- **Query Parameters**:
  - `id` & `file` (recommended): Parameters extracted from MyBest `/download-file-tugas` form.
  - `file_url` (optional): Direct storage URL validated against authorized BSI storage domains.

### `GET /v1/elearning/presence`
Retrieves lecture attendance status, classroom/session header information, and meeting history.
- **Query Parameter**: `token` (optional)
- **Cache TTL**: 10 minutes (600 seconds)

### `POST /v1/elearning/presence`
Submits student lecture attendance check-in ("pencet absen") for the active classroom session.
- **Query Parameter**: `token` (optional; when omitted, automatically checks in to currently active course)
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": {
      "success": true,
      "status": "Hadir",
      "matakuliah": "PENDIDIKAN PANCASILA",
      "dosen": "BDM",
      "ruang": "EL2-P1",
      "message": "Presensi mata kuliah PENDIDIKAN PANCASILA berhasil dicatat."
    }
  }
  ```

### `POST /v1/elearning/presence/feedback`
Sends lecturer teaching feedback (Sesuai / Tidak Sesuai plus a comment) through MyBest `/komentar-mhs`. The upstream form is the same one used for attendance, so the hidden fields are preserved and the check-in is recorded together with the comment.
- **JSON Body**:
  - `token` (required): encrypted attendance session token from `/courses` or `/makeups`
  - `nilai` (boolean, default `true`): `true` = Sesuai, `false` = Tidak Sesuai
  - `komentar` (required, 1-1000 chars): comment for the lecturer
  - `absen_path` (default `absen-mhs`): attendance page path; use the path from `/makeups` for a replacement class
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": {
      "success": true,
      "status": "Terkirim",
      "nilai": "Sesuai",
      "message": "Komentar pengajaran berhasil dikirim."
    }
  }
  ```

### `GET /v1/elearning/presence/questionnaire`
Retrieves the student perception questionnaire (presensi gate) from the attendance page. `GET /v1/elearning/presence` exposes the same gate via `questionnaire_required`; while the gate is active, MyBest blocks attendance submission until the questionnaire is filled.
- **Query Parameter**: `token` (optional; falls back to the first course attendance token), `path` (default `absen-mhs`)
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": {
      "available": true,
      "required": true,
      "sections": [
        {
          "title": "F3: Kemampuan Mengajar Dosen",
          "questions": [
            {
              "code": "f31",
              "statement": "Menguasai materi yang diajarkan",
              "required": true,
              "options": [{"value": "5", "label": "Sangat Setuju"}, {"value": "4", "label": "Setuju"}, {"value": "3", "label": "Cukup Setuju"}, {"value": "2", "label": "Tidak Setuju"}, {"value": "1", "label": "Sangat Tidak Setuju"}]
            }
          ]
        }
      ],
      "comment": {"code": "f6", "label": "Berikan masukan untuk program studi mengenai mata kuliah dan dosen"}
    }
  }
  ```
  CSRF token and profile fields are never returned; they are re-fetched server-side on submit.

### `POST /v1/elearning/presence/questionnaire` **[WRITE]**
Submits questionnaire answers through MyBest `/store/kuisoner-mpd` so attendance can be submitted afterwards. Profile fields and `_token` are re-fetched from the live form server-side, exactly like the browser flow.
- **JSON Body**:
  - `token` (required): encrypted attendance session token from `/courses` or `/makeups`
  - `answers` (required): answer per statement code, e.g. `{"f31": 5, "f32": 4}`; `5` = Sangat Setuju, `4` = Setuju, `3` = Cukup Setuju, `2` = Tidak Setuju, `1` = Sangat Tidak Setuju. Every required statement (`f31`..`f54`) must be answered.
  - `komentar` (optional, max 1000 chars): extra input for the study program (F6)
  - `absen_path` (default `absen-mhs`): attendance page path; use the path from `/makeups` for a replacement class
- **Response Sample**:
  ```json
  {
    "success": true,
    "data": {
      "success": true,
      "status": "Terkirim",
      "message": "Kuesioner berhasil dikirim. Sekarang presensi bisa dilakukan.",
      "questionnaire_required_after": false
    }
  }
  ```

### `GET /v1/studentv2/kuesioner`
Lists SIAKAD questionnaire surveys (slug, title, period, open/closed status). The `layanan` survey gates `/v1/studentv2/grades`: while it is still open, grades returns empty items plus a `gate` message.

### `GET /v1/studentv2/kuesioner/form?survey=layanan`
Retrieves questionnaire questions grouped by aspect (Likert radios, multi-choice checkboxes, free text) without `_token` or profile values. Answer codes look like `f21` (Likert 1-5), `f22` (multi-choice values list), or `f215` (free text in the first aspect).

### `POST /v1/studentv2/kuesioner/submit` **[WRITE]**
Submits questionnaire answers through the official SIAKAD form so the grades gate lifts. Hidden profile fields and `_token` are re-fetched server-side from the live form, required questions are validated against the form itself, and delivery is verified by reloading the survey page.
- **JSON Body**:
  - `survey` (required): survey slug, e.g. `layanan`
  - `answers` (required): per question code, e.g. `{"f21": 5, "f53": ["1", "4"], "f215": "Masukan dummy"}`
- **Response Sample**:
  ```json
  {
    "status": "success",
    "data": {
      "success": true,
      "status": "Terkirim",
      "message": "Kuesioner berhasil dikirim. Nilai yang sebelumnya tergerbang kini dapat dibuka."
    }
  }
  ```

### `GET /v1/elearning/materials`
Retrieves direct download links for lecture syllabus and weekly module packages (ZIP/PDF), plus lecturer uploaded materials.
- **Query Parameter**: `token` (optional, the `token_learning` from `/courses`)
- **Cache TTL**: 10 minutes (600 seconds)

### `GET /v1/elearning/learning-media`
Retrieves the Video Pembelajaran pane (`#profile`) and Slide Pembelajaran document cards (`#contact`) from the MyBest `/learning` page.
- **Query Parameter**: `token` (optional, the `token_learning` from `/courses`)
- **Cache TTL**: 10 minutes (600 seconds)
- **Response Shape**: `{"video": [{id, judul, url, thumb, kategori}], "slide": [{id, judul, deskripsi, url, icon, kategori}]}`

### `GET /v1/elearning/materials/download`
Securely downloads lecturer uploaded lecture module or slides from MyBest storage.
- **Query Parameters**:
  - `id` & `file` (recommended): Parameters extracted from MyBest `/download-file-materi` form.
  - `file_url` (optional): Direct storage URL validated against authorized BSI storage domains.

### `GET /v1/elearning/quiz`
Retrieves active online quizzes and practice exam schedules.
- **Cache TTL**: 30 seconds while any quiz is `aktif`/`menunggu`; 10 minutes otherwise. Cache diinvalidasi setelah `POST /quiz/finish`.

### `GET /v1/elearning/exams`
Lists the exam types available on the BSI Online Exam portal (ujiankampusa): `latihan`, `uts`, `uas`, `uts-pengganti`, `uas-pengganti`, `her`, `her-pengganti`, `her-khusus`. Each item includes `key`, `label`, and `description` from the Quick Timetable. Internal SSO tokens are resolved server-side and never exposed.
- **Cache TTL**: 2 minutes (120 seconds)

### `GET /v1/elearning/exams/dashboard`
Returns the exam portal dashboard summary: `identity` (`nim`, `nama`, `kelas`), `types` (with descriptions), `today_exams`, `today_empty`, and `server_time_ms`.
- **Cache TTL**: 1 minute (60 seconds)
- **Alias**: `GET /v1/ujian/dashboard`

### `GET /v1/elearning/exams/server-time`
Returns the portal server clock `{server_time, server_time_ms}` from `GET /get-server-time` via SSO handshake. Use it to synchronize countdowns and exam status display.
- **Alias**: `GET /v1/ujian/server-time`
- **Cache**: the clock offset to the portal is cached per NIM for 30 seconds; `server_time_ms` is recomputed on every request, so it stays current without hitting the campus each call.
- **Error**: `502 EXAM_SERVER_TIME_FAILED` when upstream returns a non-JSON or incomplete clock payload.

### `GET /v1/elearning/exams/{exam_type}`
Exam schedule for one exam type from the BSI Online Exam portal. Each card includes `id`, `data_state`, course name, `jenis_ujian`, day and time window (`hari`, `jam_mulai`, `jam_selesai`), lecturer code, course code, `jenis_mtk` (`PBL` or `PG ONLINE`), room, exam date (`tanggal_ujian`, `tanggal_mulai`, `tanggal_selesai`), duration, question counts, `status` (including `PBL` pill), `catatan` (proctor attendance note), `can_enter`, and proof token. Identity includes `kelas`; top-level includes `is_empty` and `server_time_ms`.
- **Path Parameter**: `exam_type` = `latihan | uts | uas | uts-pengganti | uas-pengganti | her | her-pengganti | her-khusus`
- **Cache TTL**: 1 minute (60 seconds)
- **Note**: the exam entry URL is intentionally never exposed; entering an exam requires the official browser flow (browser/IP verification). Legacy `/old` geolocation is not used by the current v2 portal.

### `GET /v1/elearning/exams/proof/download`
Downloads the official exam attendance proof PDF (`bukti ujian`) from `ujiankampusa` via internal SSO handshake and streams it as `application/pdf` attachment.
- **Query Parameter**: `token` (required, encrypted token from `GET /v1/elearning/exams/{exam_type}` `token_bukti`)


### `GET /v1/elearning/exams/schedule`
Alias endpoint to fetch exam schedule via query parameter.
- **Query Parameter**: `type` (optional, default: `uts`, enum: `latihan`, `uts`, `uas`, `uts-pengganti`, `uas-pengganti`, `her`, `her-pengganti`, `her-khusus`)
- **Cache TTL**: 1 minute (60 seconds)

### `GET /v1/ujian/jadwal`
Public portal alias to fetch exam schedules from `ujiankampusa.bsi.ac.id/jadwal`.
- **Query Parameter**: `type` (optional, default: `uts`, enum: `latihan`, `uts`, `uas`, `uts-pengganti`, `uas-pengganti`, `her`, `her-pengganti`, `her-khusus`)
- **Cache TTL**: 1 minute (60 seconds)

### `GET /v1/ujian/types`
Lists the available online exam types from `ujiankampusa.bsi.ac.id`.
- **Cache TTL**: 2 minutes (120 seconds)

### `GET /v1/ujian/cetak-pdf`
Alias to download the official exam proof PDF from `ujiankampusa.bsi.ac.id/cetak-ujian-pdf/{token}`.
- **Query Parameter**: `token` (required)
### `GET /v1/elearning/quiz/questions`
Retrieves exam questions, countdown timer, CSRF token, and multiple-choice options (A..E) directly for the CBT exam room.
- **Query Parameters**: `token` atau `token_ujian` (opsional), `quiz_url` (opsional, hanya `/exercise-show/{token}` atau `/halaman-ujian/{token}` dari `GET /v1/elearning/quiz`)
- **Route Resolution**: dengan token saja, backend mencoba `/exercise-show/{token}` dulu (MyBest 2026), lalu fallback `/halaman-ujian/{token}` (format lama). Respons memuat `finish_url`, `daftar_soal` (`{no, id_soal, jenis: "pg"|"essay"}`), `current_soal.jenis`, dan `current_soal.opsi[].data_jawab` untuk payload jawaban persis MyBest. Untuk essay, `current_soal` memuat `id_soal_esay`, `id_soal_pg`, dan `jawaban`.

### `GET /v1/elearning/quiz/question`
Fetches a single question via MyBest AJAX `/get-soal` (PG) atau `/get-soal_essay` (essay) untuk navigasi antar nomor soal di CBT room.
- **Query Parameters**: `id_soal` (required), `no_urut` (required), `jenis` (opsional: `pg` default atau `essay`)

### `POST /v1/elearning/quiz/finish`
Marks the exam as finished di MyBest setelah konfirmasi pengguna.
- **Payload**: `{ "finish_url": "/selesai-ujian/{token}" }` (dari `finish_url` pada `GET /quiz/questions`)
- **Error**: `400 QUIZ_FINISH_INVALID` (sesi ujian tidak valid), `502 QUIZ_FINISH_FAILED` (MyBest belum mengonfirmasi)

### `POST /v1/elearning/quiz/answer`
Submits option answer for a specific quiz question in real-time (auto-save).
- **Payload**:
  ```json
  {
    "id_soal": "104643",
    "data_jawab": "A/104643/269441",
    "csrf_token": "optional_token"
  }
  ```
  `data_jawab` wajib memakai nilai `data_jawab` dari opsi yang dipilih (format MyBest 2026), bukan `{id}_{key}`.
- **Penolakan MyBest**: CSRF kedaluwarsa (419) dikirim ulang sekali dengan token baru; respons memuat `csrf_token` yang harus dipakai untuk jawaban berikutnya. Bila tetap ditolak, atau MyBest membalas selain JSON, respons `502 QUIZ_ANSWER_REJECTED` (jawaban belum tersimpan).

### `POST /v1/elearning/quiz/answer-essay`
Menyimpan jawaban essay ke MyBest `POST /simpan-jawaban-essay`.
- **Payload**:
  ```json
  {
    "id_soal_esay": "501",
    "id_soal": "104643",
    "jawaban": "Isi jawaban essay",
    "csrf_token": "optional_token"
  }
  ```
- **Aturan MyBest**: hanya balasan JSON `1` atau `{ "success": true }` yang dianggap tersimpan; selain itu `502 QUIZ_ANSWER_REJECTED`.
### `GET /v1/elearning/grades`
Recap of assignment grades (and quiz schedules) per meeting across all active courses, or a single course when the optional `token` query parameter (from `/v1/elearning/courses`) is provided. Returns totals, graded/ungraded counts, average/max/min scores, per-course breakdown, and per-meeting rows.
- **Query Parameter**: `token` (optional)
- **Cache TTL**: 30 minutes (1800 seconds)

### `GET /v1/elearning/courses/{course_id}/grades`
Same recap scoped to one course. `course_id` accepts either the 12-char hex `id` or the course code (`kode`, e.g. `104` or `101`) from `GET /v1/elearning/courses`. Returns `404 COURSE_NOT_FOUND` when the course is unknown.
- **Cache TTL**: 30 minutes (1800 seconds)

### `GET /v1/elearning/discussions`
Lists discussion topics and lecturer tasks for a course in MyBest.
- **Query Parameter**: `token` (required, the `token_diskusi` from `/courses`)
- **Cache TTL**: 10 minutes (600 seconds)

### `GET /v1/elearning/discussions/comments`
Retrieves all comments, answers, and replies in a discussion thread.
- **Query Parameter**: `token` (required, the `token_komentar` from `/discussions`)
- **Cache TTL**: 5 minutes (300 seconds)

### `POST /v1/elearning/discussions/comments`
Posts a comment or response to a discussion thread as student.
- **Payload**:
  ```json
  {
    "token_komentar": "eyJpdi...",
    "id_chat": "24776",
    "komentar": "Tanggapan jawaban tugas saya..."
  }
  ```

### `POST /v1/elearning/discussions`
Creates a new discussion topic on a course.
- **Payload**:
  ```json
  {
    "token_course": "eyJpdi...",
    "judul": "Pertanyaan Tugas Pertemuan 4",
    "chat": "Detail pertanyaan..."
  }
  ```

### `POST /v1/elearning/discussions/delete` **[WRITE]**
Deletes a discussion topic through the MyBest `/hapus-diskusimhs/{id_chat}` form. CSRF and hidden delete token are fetched from the live discussion page.
- **Payload**:
  ```json
  {
    "token_course": "eyJpdi...",
    "id_chat": "19585"
  }
  ```

### `GET /v1/elearning/discussions/download`
Downloads a discussion attachment through `/download-file-diskusimhs` with short file cache.
- **Query Parameters**: `token_course`, `id_chat`, `file` (optional filename).

### `GET /v1/elearning/profile`
Retrieves student profile from MyBest (`/profil`).
- **Fields**: `nama`, `email`, `nim`, `profile_update_available`.
- **Cache TTL**: 10 minutes (600 seconds)

### `PATCH /v1/elearning/profile` **[WRITE]**
Updates MyBest profile name and email through `/foto-profil/update`.
- **Access**: Session Token only. Personal API Key ditolak `403 SESSION_REQUIRED`, karena email MyBest dipakai kampus untuk link reset password.
- **Payload**:
  ```json
  {
    "name": "Nama Baru",
    "email": "nama@example.test"
  }
  ```
- Invalidates profile cache on success.

Ganti password MyBest memakai `POST /v1/auth/password` (sesi dashboard), yang ikut menyinkronkan sesi dan API Key Mira.

### `GET /v1/elearning/makeups`
Retrieves registered make-up classes / schedule replacements from MyBest (`/kuliah-pengganti`).
- **Cache TTL**: 10 minutes (600 seconds)
- **Fields**: `kode`, `mata_kuliah`, `jadwal` (raw text), `tanggal` (ISO `YYYY-MM-DD` or `null`), `hari`, `jam` (`HH:MM-HH:MM`), `ruang`, `dosen`, `kelas`, `keterangan`, `token_absen`, `absen_path`.
- **Absen pengganti**: when a make-up class carries an absen link, call `GET/POST /v1/elearning/presence?token={token_absen}&path={absen_path}`. `path` defaults to `absen-mhs` and must match `^absen[a-z0-9-]{0,40}$`.

### `GET /v1/elearning/toefl`
Lists TOEFL materials and exam schedule from MyBest (`/toefl`).
- **Cache TTL**: 10 minutes (600 seconds)
- **Fields**: `no`, `kode_mtk`, `kategori`, `materi`, `judul_materi`, `dosen`, `waktu`, `ujian_mulai`, `ujian_selesai`, `aksi`, `aksi_url` (absolute proof link or `null`), `id`.
- **Empty state**: returns `data: []` when the student has no TOEFL package; the campus table renders headers only.

### `GET /v1/elearning/toefl/question`
Fetches one TOEFL question through MyBest AJAX `/toefl-get-soal`.
- **Query Parameters**: `id_soal` (required), `no_urut` (required, 1-based).
- **Response**: upstream JSON object, usually `{ "html": "..." }`.

### `POST /v1/elearning/toefl/answer` **[WRITE]**
Saves a TOEFL answer through MyBest AJAX `/toefl-jawaban`.
- **Payload**: `{ "get_jawab": "A/..." }`.

### Chat MyBest
Chat endpoints map to MyBest `/users-online`, `/get-messages/{userId}`, and `/send-private-message`. Upstream `/users-online` can return HTTP 500 for some accounts; Mira forwards the upstream failure as `502` and does not hide it.

- `GET /v1/elearning/chat/users?limit=20&offset=0&search=`
- `GET /v1/elearning/chat/messages/{user_id}?limit=20&offset=0`
- `POST /v1/elearning/chat/messages` **[WRITE]** with `{ "receiver_id": 123, "message": "Halo" }`

### `GET /v1/elearning/guides`
Lists direct links to official PDF guide manuals for MyBest, Online Exam, and Quiz.

---

## 4. Elibrary (Library Catalog)

Dua mode: katalog publik dan area member dengan kredensial StudentV2.

### `GET /v1/elibrary/search`
Mencari seluruh koleksi OPAC: `semua`, `buku`, `ta`, `skripsi`, `jurnal`, `prosiding`, atau `ebook`.
- **Query Parameters**: `q` (required), `opsi` (default `buku`), `page` (default 1, max 5000).
- **Response**: `total_count`, `page`, `page_size`, `has_more`, dan `items`.
- **Item fields**: `kind`, `id`, `title`, `url`, `authors`, `publisher`, `year`, `edition`, `isbn`, `description`, `code`, `classification`, `copies`, `libraries_count`, `views`, `borrowed_count`, `keywords`, `abstract`, `cover_url`.
- **Pagination**: ukuran halaman mengikuti koleksi: buku/semua 10, TA 5, skripsi 10, jurnal 5, prosiding 5, ebook 50.
- **Cache TTL**: 1 jam.

### `GET /v1/elibrary/book/{book_id}`
Detail buku: metadata, sinopsis, petugas, kata kunci, ketersediaan kampus, opsi stok perpustakaan.
- **Cache TTL**: 1 jam.

### `GET /v1/elibrary/item/{kind}/{item_id}`
Detail generik untuk `kind` `buku`, `ta`, `skripsi`, `jurnal`, `prosiding`, atau `ebook`.
- Buku: field detail buku di atas.
- TA/skripsi: `judul`, `nim`, `nama`, `prodi`, `kampus`, `tahun`, `pembimbing`, `kode`, `status_akses`, `diinput_oleh`, `terakhir_update`, `dilihat`, `abstrak`, `full_text_tersedia`.
- Jurnal/prosiding: `nama`, `issn_isbn`, `kategori`, `publisher`, `website`, `kode`, `disimpan_di`, `diinput_oleh`, `terakhir_update`, `dilihat`.
- Ebook: metadata ebook; `login_required` true untuk publik. Detail member menyertakan `baca_url` dan `pdf_url`.

### `GET /v1/elibrary/downloads`
Daftar file panduan/dokumen publik. Parameter `page`, `per_page` (1-100), `search`.
- **Response**: `total_count`, `page`, `page_size`, `has_more`, `items` (`no`, `nama`, `kategori`, `tanggal_update`, `url`).

 ### `GET /v1/elibrary/filter/{kind}`
Filter katalog buku publik. `kind` adalah `library`, `year`, atau `publisher`.
- `library`: query `library` wajib, mis. `Kramat 98`.
- `year`: query `year_from` dan `year_to` wajib, format `YYYY`, `year_from <= year_to`.
- `publisher`: query `publisher` wajib.
- Parameter umum: `page` (default 1).
- **Response**: sama dengan search, ditambah objek `filter`.

### Mode member

Semua endpoint `/v1/elibrary/me/*` memakai kredensial StudentV2 kanonis dan sesi `ci_session` per NIM.

- `GET /v1/elibrary/me`: ringkasan dashboard dan aktivitas login.
- `GET /v1/elibrary/me/profile`: allowlist `nim`, `nama`, `kode_kampus`, `kode_prodi`, `kelas`.
- `GET /v1/elibrary/me/loans?page=&per_page=&search=`: riwayat pinjam.
- `GET /v1/elibrary/me/bookings?page=&per_page=&search=`: daftar booking.
- `GET /v1/elibrary/me/fines?page=&per_page=&search=`: keterlambatan/denda.
- `GET /v1/elibrary/me/proposals?page=&per_page=&search=`: usulan buku.
- `GET /v1/elibrary/me/reference-services`: riwayat layanan referensi.
- `GET /v1/elibrary/me/questionnaire/status`: status kuesioner perpustakaan.
- `GET /v1/elibrary/me/ebook/{ebook_id}`: detail ebook dengan tautan baca untuk member.

### Detail record member

- `GET /v1/elibrary/me/loans/{record_id}`: detail modal pinjam.
- `GET /v1/elibrary/me/bookings/{record_id}`: detail modal booking.
- `GET /v1/elibrary/me/proposals/{record_id}`: detail modal usulan buku.
- Respons berisi `fields` hasil parsing dan `text` ringkas.
- ID detail tersedia di field `id`/`detail_id` pada list masing-masing; booking juga menyediakan `delete_pid`.

### Mutasi member

Mutation hanya dipanggil eksplisit oleh user dan tidak pernah dijalankan otomatis oleh worker.

- `POST /v1/elibrary/me/bookings` body `{book_id, library_code, pickup_date, title?, author?}`.
  `pickup_date` format `YYYY-MM-DD`; title/author diambil dari upstream bila tidak dikirim.
- `DELETE /v1/elibrary/me/bookings/{booking_id}`: batalkan booking. Gunakan `delete_pid` dari list.
- `POST /v1/elibrary/me/proposals` body `{judul, penulis, penerbit, tahun, alasan}`.
- `DELETE /v1/elibrary/me/proposals/{proposal_id}`: hapus usulan buku.

Layanan referensi dan update profil tetap belum diekspos.

---

## 5. News & Publications

Public institutional news and scientific publications.

### `GET /v1/academic/events`
Fetches the live official academic calendar events schedule directly from `staffv2.bsi.ac.id/kegiatan-akademik`. Fully public and does not require authentication.
- **Cache TTL**: 1 hour (3600 seconds)
- **Response Fields**:
  - `id`: Event slug with sequence number (e.g. `uts-semester-gasal-2026-2027-1`).
  - `nama`: Event title (e.g. `UTS Semester Gasal 2026/2027`).
  - `tanggal_mulai` & `tanggal_selesai`: ISO 8601 date string (`YYYY-MM-DD`).
  - `tanggal_mulai_raw` & `tanggal_selesai_raw`: Indonesian date representation from campus.
  - `status`: Event status (`Akan Datang`, `Sedang Berlangsung`, `Selesai`).
  - `countdown`: Human-readable countdown string (e.g. `4 hari lagi`).
  - `days_left`: Integer days remaining until event start (`null` if already concluded).
  - `kategori`: Categorized event kind (`ujian`, `nilai`, `wisuda`, `libur`, `registrasi`, `akademik`).

### BSI.ID E-KTM (beta, read-only)
Sumber `https://ektm.my.id/ubsi/` dengan login otomatis dan cookie terenkripsi; hanya baca, tidak ada endpoint pembayaran/write. Semua endpoint butuh sesi dashboard atau Personal API Key milik NIM yang sudah menautkan BSI.ID (`409 BSIID_LINK_REQUIRED` / `BSIID_RELINK_REQUIRED`), dan hanya aktif bila `BSIID_ENABLED=true`. Cache 10 menit per NIM (`BSIID_TTL`).
- `GET /v1/bsiid/profile`: profil E-KTM (NIM, nama, tahun masuk, kelas, fakultas, prodi, kampus, email, telepon), `tagihan_belum_terbayar`, `pengumuman`.
- `GET /v1/bsiid/billing`: `saldo_ubsi`, `semester`, `bayar_lunas`, `angsuran[]` (`ke`, `status` `LUNAS`/`BELUM_LUNAS`, `nominal`, `jatuh_tempo`), `kip` (atau `null`).
- `GET /v1/bsiid/payments`: `items[]` riwayat pembayaran + detail (order id, periode, nominal, tanggal, bank/merchant, virtual account, tipe, status).
- `GET /v1/bsiid/fees`: `saldo_ubsi`, `kategori[]` (Biaya Kuliah, Cuti Akademik, Mutasi, Kegiatan, Seminar SWE, Ujian HER, Skripsi/TA, Skripsi/TA Perbaikan, Wisuda, Admin Jaket KIP) berisi `status` `BUKA`/`DITUTUP`, `tgl_buka`, `tgl_tutup`, `nominal`, `deskripsi`, `perhatian`.
- `GET /v1/bsiid/wallet`: `saldo_ubsi`, `motionpay` (`registered`, `saldo`), `inbox[]` (atau `null` bila gagal).
- MCP tools read-only: `mira_get_bsiid_profile`, `mira_get_bsiid_billing`, `mira_get_bsiid_payments`, `mira_get_bsiid_fees`, `mira_get_bsiid_wallet`.
- Notifikasi PWA/webhook kategori baru: `bsiid-tagihan` (jatuh tempo H-7/H-3/H-1/H-0), `bsiid-pembayaran` (transaksi baru / angsuran lunas), `bsiid-biaya` (kategori DITUTUP ke BUKA). Worker berkala `BSIID_NOTIFY_INTERVAL` (default 6 jam); cek pertama hanya baseline.

### `GET /v1/news`
Mengambil artikel dari WordPress REST API (`news.bsi.ac.id`).
- **Query Parameters**:
  - `search` (optional): Filter artikel berdasarkan kata kunci.
  - `category_id` (optional): ID kategori WordPress.
  - `tag_id` (optional): ID tag WordPress.
  - `page` (default 1): Nomor halaman.
  - `per_page` (default 10, max 100): Artikel per halaman.
- **Response**:
  ```json
  {
    "items": [],
    "pagination": {
      "page": 1,
      "per_page": 10,
      "total": 23648,
      "total_pages": 2365,
      "has_more": true
    }
  }
  ```
- Item memuat `id`, `title`, `slug`, `date`, `date_gmt`, `modified`, `link`, `status`, `type`, `sticky`, `author`, `author_id`, `author_source`, `categories`, `tags`, `featured_image`, `featured_media_id`, `excerpt`.
- **Cache TTL**: 15 menit.

### `GET /v1/news/categories`
Daftar kategori WordPress. Parameter `page`, `per_page` (max 100), `search`.
- Response: `items` (`id`, `name`, `slug`, `count`, `link`, `parent`, `taxonomy`) dan `pagination`.

### `GET /v1/news/tags`
Daftar tag WordPress. Parameter `page`, `per_page` (max 100), `search`.
- Response: `items` dan `pagination`.

### `GET /v1/news/{post_id}`
Detail artikel. Mengembalikan `content` HTML, author fallback dari halaman artikel bila embedded author WordPress invalid, `author_url`, kategori, tag, `date_gmt`, `modified`, dan `slug`.

### `POST /v1/news/webhook/test`
Sends a test news publication alert to configured channels (`all`, `discord`, `telegram`, or `custom`) or explicit target parameters.
- **Query Parameters**:
  - `channel` (optional, default: `all`): Target channel to test (`all`, `discord`, `telegram`, `custom`).
  - `target_url` (optional): Override webhook URL for testing ad-hoc endpoints (Discord / Custom).
  - `telegram_bot_token` (optional): Override Telegram bot token for testing.
  - `telegram_chat_id` (optional): Override Telegram target chat ID for testing.
- **Requires Auth**: Yes (`X-API-Key`)
- **Sample Response**:
  ```json
  {
    "success": true,
    "data": {
      "message": "Pengujian broadcast channel 'all' selesai",
      "results": {
        "discord": { "configured": true, "success": true, "target": "https://discord.com/api/webhooks/..." },
        "telegram": { "configured": true, "success": true, "chat_id": "@channel_kampus" },
        "custom": { "configured": true, "success": true, "target": "https://bot-ciel.internal/api/webhook" }
      }
    },
    "cached": false
  }
  ```

### `GET /v1/repository/recent?page={page}`
Retrieves recent undergraduate theses and faculty research publications from the UBSI institutional repository (`/repo/latest`).
- **Query Parameters**: `page` (default 1)
- **Response**: `data.items`, `data.page`, `data.total_pages`, `data.has_more`
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/repository/search?q={query}&type={type}&page={page}`
Performs a full-text search across institutional research publications through the repository AJAX endpoint.
- **Query Parameters**: `q` (required), `type` (`item` default, atau `file`), `page` (default 1)
- **Response**: `data.items`, `data.type`, `data.query`, `data.page`, `data.total_pages`, `data.has_more`
- **Catatan**: pencarian memakai cookie sesi dan `X-Search-Token` dari `/repo/cari`; token diambil ulang otomatis bila ditolak.
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/repository/item/{item_id}`
Retrieves one repository item with abstract, keywords, category, views, and downloadable files.
- **Response**: object item dengan `files[]` berisi `file_id`, `filename`, `url`, `size`, `downloads`, dan `last_downloaded_at`.
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/repository/browse/{kind}`
Lists repository browse facets for `kind`: `years`, `fields`, `categories`, `units`, atau `authors` (alias Indonesia: `tahun`, `bidangilmu`, `kategori`, `unitkerja`, `author`).
- **Query Parameters**: `page` (default 1)
- **Response**: `data.kind`, `data.page`, `data.total_pages`, `data.has_more`, `data.items`
- **Contoh item**: `id`, `name`, `url`, `description`, `meta`, `count`; khusus `years` memuat `start` dan `end`.

### `GET /v1/repository/browse/{kind}?id={value}&page={page}`
Lists repository publications filtered by facet value.
- **Value**: `years` memakai format `YYYY-YYYY`; `fields`, `categories`, `units` memakai ID angka; `authors` memakai nama penulis hasil decode dari `data.items[].id`.
- **Response**: `data.kind`, `data.value`, `data.page`, `data.total_pages`, `data.has_more`, `data.items`
- **Catatan upstream**: filter `units` dan beberapa author saat ini dapat membalas 500/404 dari repository kampus; error diteruskan sebagai `UPSTREAM_ERROR` atau `NOT_FOUND`.
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/ejournal/journals`
Lists the catalog of 23 official UBSI peer-reviewed scientific journals.
- **Cache TTL**: 1 hour (3600 seconds)

### `GET /v1/ejournal/journals/{slug}/articles`
Lists articles for one journal through the OJS OAI-PMH endpoint (`/index.php/index/oai`) with `oai_dc` metadata.
- **Query Parameters**:
  - `page` (default 1, max 10000): halaman hasil.
  - `per_page` (default 10, max 100): artikel per halaman.
  - `search` (optional, max 100): filter judul, penulis, abstrak, subjek, kata kunci, issue, dan DOI.
- **Response**:
  ```json
  {
    "journal": "ji",
    "journal_name": "Jurnal Informatika",
    "items": [],
    "pagination": {
      "page": 1,
      "per_page": 10,
      "total": 316,
      "total_pages": 32,
      "has_more": true
    }
  }
  ```
- Item memuat `id`, `identifier`, `datestamp`, `journal_slug`, `set_spec`, `title`, `authors`, `subjects`, `keywords`, `abstract`, `publisher`, `date`, `types`, `formats`, `language`, `url`, `doi`, `pdf_url`, `sources`, `journal_name`, `issue`, `pages`, `issns`, `rights`.
- Record `deleted` dari OAI dan metadata kosong dilewati; mojibake encoding diperbaiki; hasil diurutkan dari tanggal terbaru.
- Jurnal `paradigma`, `insantek`, dan `justian` otomatis memakai OAI `jurnal.bsi.ac.id`.
- **Error**: `404 JOURNAL_NOT_FOUND` bila slug tidak ada di katalog `GET /v1/ejournal/journals`, atau set jurnal tidak memiliki artikel.
- **Cache TTL**: 1 jam (3600 detik).

### `GET /v1/ejournal/articles/{article_id}`
Retrieves one article metadata record via OAI `GetRecord` (`oai_dc`).
- **Query**: `journal` (opsional, isi dengan `journal_slug` dari daftar artikel). ID artikel **tidak unik** antar host OJS (`ejournal.bsi.ac.id` vs `jurnal.bsi.ac.id`), jadi kirim `journal` agar tidak tertukar. Tanpa `journal`, host `ejournal` dicoba lebih dulu.
- **Response**: object artikel dengan field yang sama seperti item daftar artikel.
- **Error**: `404 ARTICLE_NOT_FOUND` bila artikel tidak ditemukan.
- **Cache TTL**: 1 jam (3600 detik).

---

## 6. Webhook Notification Channels

Manage personal student notification endpoints persisted in local SQLite WAL (`data/ubsi.db`). Seluruh konfigurasi channel (`url`, `bot_token`) dienkripsi **Fernet** at-rest dan di-mask pada respons dashboard (`GET /v1/channels`). Mendaftarkan, mengubah kategori, dan mengaktifkan channel (`POST`, `PATCH`, `POST /{id}/test`) wajib Session Token dashboard, bukan Personal API Key, agar key yang bocor tidak bisa memasang tujuan notifikasi permanen.

### `GET /v1/channels`
Lists all active and inactive notification channels registered by the authenticated student (maximum 5 channels per NIM).
- **Access**: Session Token Required.
- **Sample Response**:
  ```json
  {
    "success": true,
    "data": {
      "channels": [
        {
          "id": 1,
          "type": "discord",
          "categories": ["berita-kampus"],
          "config": {
            "url": "https://discord.com/api/webhooks/..."
          },
          "is_active": true,
          "created_at": "2026-10-14 12:00:00"
        }
      ],
      "total": 1
    }
  }
  ```

### `POST /v1/channels`
Registers a new notification channel for the authenticated student. New channels start as inactive (`is_active: false`) until verified via the test endpoint.
- **Access**: Session Token Required.
- **Payload (`type: discord`)**:
  ```json
  {
    "type": "discord",
    "categories": ["berita-kampus"],
    "config": {
      "url": "https://discord.com/api/webhooks/1234567890123/abcdef..."
    }
  }
  ```
- **Payload (`type: telegram`)**:
  ```json
  {
    "type": "telegram",
    "categories": ["berita-kampus"],
    "config": {
      "bot_token": "123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ",
      "chat_id": "@channel_or_id"
    }
  }
  ```

### `DELETE /v1/channels/{channel_id}`
Deletes a notification channel. Students can only delete channels registered under their own NIM.
- **Access**: Session Token Required.

### `POST /v1/channels/{channel_id}/test`
Dispatches a test notification to the designated channel. On delivery success, activates the channel (`is_active = true`).
- **Access**: Session Token Required.

### `POST /v1/channels/trigger-reminder`
Manually triggers instant event reminders (category: `matkul-besok` or `quiz-tugas`) across all active student channels.
- **Access**: Session Token Required.
- **Payload**:
  ```json
  {
    "category": "matkul-besok"
  }
  ```

---

## 7. Public Usage Analytics

Public privacy-preserving usage metrics.

### `GET /v1/stats`
Returns aggregated, anonymous usage stats of active students and total requests. Student NIMs are hashed with HMAC-SHA256 for privacy. Branch and program breakdowns are attributed directly from MyBest (`/v1/elearning/courses`, `/v1/elearning/dashboard` beserta probe satu kali otomatis ke `/absen-mhs/{token}` untuk prodi, `/v1/elearning/presence`) and SIAKAD (`/v1/studentv2/profile`), dengan normalisasi PSDKU, deduplikasi satu cabang/prodi per pengguna (`user_attr`), dan cakupan `active_users_30d` yang selaras dengan himpunan pengguna aktif 30 hari.
- **Access**: Public
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "service": "Mira API",
      "status": "operational",
      "period": "rolling_30_days",
      "users": {
        "active_24h": 42,
        "active_7d": 128,
        "active_30d": 350,
        "average_per_day": 18,
        "total_all_time": 420,
        "online_now": 5
      },
      "requests": {
        "total_24h": 5902,
        "total_7d": 34900,
        "total_30d": 130155,
        "average_per_day": 3996,
        "total_all_time": 143856
      },
      "branches": [
        { "name": "UBSI Pontianak", "active_users_30d": 39, "total_all_time": 43 }
      ],
      "programs": [
        { "name": "Informatika", "active_users_30d": 28, "total_all_time": 31 }
      ]
    }
  }
  ```

---

## 8. PWA Web Push Notifications
- `GET /v1/notifications/pwa/vapid-key` — Ambil public VAPID key runtime untuk subscription browser.
- `POST /v1/notifications/pwa/subscribe` — Daftarkan browser/device PWA (enkripsi RFC 8291, deduplikasi otomatis lintas origin; wajib Session Token dashboard aktif).
- `POST /v1/notifications/pwa/unsubscribe` — Cabut subscription perangkat tertentu.
- `GET /v1/notifications/pwa/devices` — Daftar perangkat PWA aktif milik mahasiswa.
- `GET /v1/notifications/pwa/categories` & `POST /v1/notifications/pwa/categories` — Manajemen preferensi kategori notifikasi (9 kategori: kuliah, absen, tugas, nilai, kuis, ujian, berita, surat, perpus).
- `POST /v1/notifications/pwa/broadcast-maintenance` — Broadcast pengumuman maintenance ke seluruh device aktif (khusus Master Key).

## 9. Mira Komunitas (Social Chat)

Chat ringan gabungan Discord (ruang + channel, role, @mention, reaksi) dan Telegram (DM, Pesan Tersimpan, reply, pin, tanda dibaca). Semua endpoint hanya menerima **Session Token dashboard** (bukan Master Key atau Personal API Key) agar tidak bisa dipakai bot massal. Identitas publik adalah `username`; NIM tidak pernah dikirim ke pengguna lain.

| Method | Path | Keterangan |
| --- | --- | --- |
| `GET` / `PATCH` | `/v1/social/me` | Profil Komunitas. `needs_onboarding: true` bila belum dibuat |
| `GET` | `/v1/social/users?q=` | Cari pengguna (username / nama) |
| `GET` | `/v1/social/inbox` | DM + ruang + channel beserta `unread` dan `mentions` |
| `POST` | `/v1/social/spaces` | Buat ruang (otomatis channel `#umum`) |
| `GET` | `/v1/social/spaces/discover?q=` | Jelajahi ruang publik |
| `POST` | `/v1/social/spaces/join` | Gabung via kode atau link undangan |
| `POST` | `/v1/social/spaces/{id}/join` · `/leave` · `/invite/reset` | Gabung publik, keluar, ganti link undangan (admin) |
| `GET` / `PATCH` / `DELETE` | `/v1/social/spaces/{id}` | Detail, ubah (admin; mengubah ruang privat jadi publik khusus owner), hapus (owner) |
| `GET` | `/v1/social/spaces/{id}/members` | Anggota + role + status online |
| `PATCH` / `DELETE` | `/v1/social/spaces/{id}/members/{username}` | Ubah role (owner, termasuk transfer kepemilikan) / keluarkan (admin) |
| `POST` | `/v1/social/spaces/{id}/channels` | Tambah channel (admin, maks 20) |
| `PATCH` / `DELETE` | `/v1/social/conversations/{id}` | Ubah / hapus channel (admin) |
| `POST` | `/v1/social/dms` | Buka DM dengan `username` (diri sendiri = Pesan Tersimpan) |
| `GET` | `/v1/social/conversations/{id}/messages?before=&after=&limit=` | Riwayat bercursor (maks 100 per halaman) |
| `POST` | `/v1/social/conversations/{id}/messages` | Kirim pesan `{body, reply_to_id?}` (maks 2000 karakter, 30/menit) |
| `GET` | `/v1/social/conversations/{id}/pins` · `/search?q=` | Pesan disematkan · cari pesan |
| `POST` | `/v1/social/conversations/{id}/read` · `/typing` | Tandai dibaca · indikator mengetik |
| `PATCH` / `DELETE` | `/v1/social/messages/{id}` | Edit (pengirim) / hapus (pengirim atau admin) |
| `POST` | `/v1/social/messages/{id}/reactions/{key}` | Toggle reaksi (22 key, mis. `heart`, `haha`, `fire`, `up`, `pray`, `party`; daftar lengkap di `app/social/service.py`) |
| `POST` / `DELETE` | `/v1/social/messages/{id}/pin` | Sematkan / lepas (admin di channel, kedua pihak di DM) |
| `GET` | `/v1/social/stream` | SSE realtime |
| `POST` | `/v1/social/media` | Unggah avatar/banner (multipart `file` + `kind=avatar|banner`, WebP/PNG/JPEG, maks 300/800 KB, 10/menit dan 30/hari per NIM; berkas yang tidak dipasang ke profil/ruang dihapus otomatis setelah 24 jam) |
| `GET` | `/v1/social/media/{id}` | Sajikan gambar (publik, nama = hash isi, cache immutable) |
| `PATCH` | `/v1/social/me/media` · `/v1/social/spaces/{id}/media` | Pasang/hapus `avatar` & `banner` profil atau grup (admin); kirim hanya field yang diubah, `null` = hapus |
| `GET` | `/v1/social/invites/{code}` | Preview link undangan (nama, foto, banner, jumlah anggota & online, sudah gabung atau belum) |

**Realtime.** `GET /v1/social/stream` adalah Server-Sent Events per pengguna lewat Redis pub/sub (aman untuk multi-worker). Server mengirim `event: ready`, heartbeat `: ping` tiap 20 detik, lalu menutup stream setiap 5 menit agar koneksi berputar. Bila Redis tidak tersedia atau slot stream per worker penuh (60), server membalas `503 STREAM_UNAVAILABLE` dan dashboard beralih ke polling ringan (`after=` cursor tiap 4 detik).

Tipe event: `message.created` (dengan flag `mentioned`), `message.updated` (field `change`: `edited`, `deleted`, `reaction`, `pinned`), `conversation.read`, `typing`, `presence` (online/offline), `profile.updated`, `space.updated`, `space.removed`.

**Presence.** Server menghitung koneksi stream per pengguna di Redis (`ubsi:social:conn:{nim}`, TTL 90 detik yang di-refresh tiap heartbeat), sehingga banyak tab dan banyak worker tetap akurat. Koneksi pertama mengirim `presence` online ke lawan DM dan sesama anggota ruang; offline dikirim 6 detik setelah koneksi terakhir putus (rotasi stream tidak membuat status berkedip).

**Pesan dihapus** tidak dikembalikan lagi oleh riwayat dan kutipan balasan; preview daftar chat mundur ke pesan terakhir yang masih ada. **Pesan diedit** orang lain sejak percakapan terakhir dibuka dikembalikan di `recent_edits` pada `GET .../messages` (halaman pertama).

## 10. Model Context Protocol (MCP) Server

Mira menyediakan Model Context Protocol (MCP) Server resmi dengan **52 tool AI Agent** dalam satu namespace `mira_*` melalui Streamable HTTP:
- Endpoint: `https://api.muaraai.com/v1/mira/mcp`
- Authentication: `Authorization: Bearer muara_mira_<key>` (prefix lama `muara_ubsi_<key>` masih diterima agar key yang sudah beredar tetap berlaku)
- Agent Skills (`skills.sh`): `npx skills add MuaraAI/Mira --skill mira-mcp --skill mira-api` ([skills.sh/muaraai/mira](https://skills.sh/muaraai/mira))
- Full reference, schema specifications, and agent prompt templates: See [docs/mcp.md](mcp.md) and [mira.muaraai.com/developers](https://mira.muaraai.com/developers).

---

## 11. Maintenance Mode

### `GET /v1/maintenance`
Status maintenance publik untuk frontend (tanpa data pribadi).
- **Access**: Public
- **Response**:
  ```json
  {
    "success": true,
    "data": {
      "enabled": true,
      "message": "Mohon maaf, Mira untuk saat ini sedang maintenance.",
      "reason": "Pihak BSI mengubah CAPTCHA MyBest/SIAKAD dan sedang kami perbaiki, jadi Mira belum bisa dipakai."
    }
  }
  ```
- Saat `MAINTENANCE_MODE=true`, semua endpoint non-publik membalas `503`:
  ```json
  { "success": false, "error": { "code": "MAINTENANCE", "message": "...", "module": "maintenance", "reason": "..." } }
  ```
  Pengecualian: NIM di `MAINTENANCE_WHITELIST_NIMS` (dipisah koma) tetap boleh login dan memakai dashboard. Aturan yang sama berlaku untuk Personal API Key (termasuk MCP): key milik NIM di luar whitelist ikut dibalas `503`. `/health`, `/v1/capabilities`, dan `/v1/maintenance` tetap terbuka.
