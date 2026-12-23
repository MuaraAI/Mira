# Model Context Protocol (MCP) Server Reference: Mira

Universal Model Context Protocol (MCP) Server untuk ekosistem akademik Universitas Bina Sarana Informatika (UBSI). Memungkinkan AI Coding Agent (**Claude Code**, **Cursor**, **Codex CLI**, **Hermes Agent**, **OpenCode**, dan **Claude Desktop**) berinteraksi secara aman dan terenkripsi dengan 7 layanan kampus UBSI.

---

## 1. Arsitektur & Spesifikasi Server

- **Protokol**: Model Context Protocol (MCP) Specification.
- **Transport**: **Streamable HTTP** (rekomendasi produksi), SSE (*Server-Sent Events*), dan Stdio (local debugging).
- **Endpoint URL Resmi**:
  ```text
  https://api.muaraai.com/v1/mira/mcp
  ```
- **Port Produksi Lokal (VPS)**: `127.0.0.1:8350/mcp`
- **Total Tools Aktif**: **52 Tools** (semua akademik, satu namespace `mira_*`).
- **Keamanan & Isolasi**:
  - Multi-tenant berbasis **Personal API Key** (`muara_mira_<hex>` atau legacy `muara_ubsi_<hex>`) atau **Session Token** (Redis AES-256-GCM).
  - Setiap agent hanya memiliki akses ke akun mahasiswa yang sesuai dengan key-nya.
  - Zero hardcoded passwords; kredensial kampus tidak pernah diekspos ke model AI.

---

## 2. Autentikasi Agent

Setiap permintaan ke endpoint MCP wajib menyertakan token autentikasi melalui header HTTP:

```http
Authorization: Bearer muara_..._KEY
```

> **Cara Mendapatkan Personal API Key**:
> 1. Masuk ke dashboard resmi di [mira.muaraai.com](https://mira.muaraai.com).
> 2. Buka menu **Personal API Keys** (`/dashboard/keys`).
> 3. Klik tombol **Buat API Key Baru** (format `muara_mira_***`). Kunci ini berlaku mandiri tanpa mengekspos kata sandi kampus. Kunci lama (`muara_ubsi_***`) tetap didukung sepenuhnya.

---

## 3. Konfigurasi Klien Agent

### 1. Claude Code CLI
Tambahkan server akademik langsung via terminal:
```bash
claude mcp add --transport http mira-academic \
  https://api.muaraai.com/v1/mira/mcp \
  --header "Authorization: Bearer muara_mira_YOUR_KEY"
```

### 2. Cursor IDE (`.cursor/mcp.json`)
Tambahkan ke konfigurasi proyek atau global Cursor:
```json
{
  "mcpServers": {
    "mira-academic": {
      "url": "https://api.muaraai.com/v1/mira/mcp",
      "headers": {
        "Authorization": "Bearer muara_mira_YOUR_KEY"
      }
    }
  }
}
```

### 3. Hermes Agent (`~/.hermes/config.yaml`)
Tambahkan blok server di konfigurasi Hermes:
```yaml
mcp_servers:
  mira-academic:
    url: https://api.muaraai.com/v1/mira/mcp
    headers:
      Authorization: "Bearer muara_mira_YOUR_KEY"
```

### 4. Codex CLI (`~/.codex/config.toml`)
```toml
[mcp_servers.mira-academic]
url = "https://api.muaraai.com/v1/mira/mcp"
http_headers = { "Authorization" = "Bearer muara_mira_YOUR_KEY" }
```

### 5. Claude Desktop (`claude_desktop_config.json`)
```json
{
  "mcpServers": {
    "mira-academic": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://api.muaraai.com/v1/mira/mcp",
        "--header",
        "Authorization: Bearer muara_mira_YOUR_KEY"
      ]
    }
  }
}
```

### 6. Agent Skills (`skills.sh`)

Pasang Agent Skills resmi Mira agar AI coding agent otomatis memahami alur 52 tools `mira_*`, chaining token `eyJ...`, dan gerbang keamanan `[WRITE]` (katalog: [skills.sh/muaraai/mira](https://skills.sh/muaraai/mira)):

```bash
# Pasang skill MCP & REST API (rekomendasi pengguna agent)
npx skills add MuaraAI/Mira --skill mira-mcp --skill mira-api

# Atau pasang seluruh 5 skill Mira
npx skills add MuaraAI/Mira
```

Detail referensi agent tersedia di [`skills/mira-mcp/SKILL.md`](../skills/mira-mcp/SKILL.md).

---

## 4. Katalog 52 Tool Akademik

Setiap tool akademik terdaftar sekali dengan nama `mira_*`. Alias lama sudah dihapus; klien yang masih memakai nama lama akan mendapat error tool tidak dikenal dan perlu mengganti namanya.

### Kategori A: SIAKAD (students.bsi.ac.id) — 14 Fungsi

> SIAKAD bersifat opsional: tool di kategori ini butuh akun SIAKAD yang sudah ditautkan lewat dashboard (Sesi & Keamanan) atau `session_token`/`api_key` milik user. Login Mira sendiri hanya memakai MyBest.

| Nama Tool | Parameter | Deskripsi & Kegunaan |
|---|---|---|
| `mira_get_profile` | `session_token?`, `api_key?` | Biodata lengkap mahasiswa: NIM, nama, prodi, kelas, semester aktif, kampus cabang, dosen PA. |
| `mira_get_schedule` | `session_token?`, `api_key?` | Jadwal kuliah semester berjalan: hari, jam, ruang, SKS, kode dosen, kelompok praktikum. |
| `mira_get_grades` | `session_token?`, `api_key?` | Transkrip Nilai Murni SIAKAD: Absen 20%, Tugas 25%, UTS 25%, UAS 30%, Total, dan Grade huruf. |
| `mira_get_khs` | `session_token?`, `api_key?` | Kartu Hasil Studi per semester: IPK kumulatif, total mutu poin, total SKS lulus. |
| `mira_get_krs` | `session_token?`, `api_key?` | Kartu Rencana Studi aktif: daftar mata kuliah terdaftar dan kelompok ujian. |
| `mira_get_uts` | `session_token?`, `api_key?` | Jadwal ruang UTS online dan tautan Google Drive soal ujian offline UTS. |
| `mira_get_uas` | `session_token?`, `api_key?` | Jadwal ruang UAS online dan tautan Google Drive soal ujian offline UAS. |
| `mira_get_academic_calendar` | `session_token?`, `api_key?` | Tautan berkas resmi PDF Kalender Akademik tahun ajaran berjalan. |
| `mira_get_prodi_contacts` | `session_token?`, `api_key?` | Direktori 51 kontak email resmi Dekan Fakultas dan Ketua Program Studi (Kaprodi) seluruh kampus UBSI. |
| `mira_get_certificates` | `session_token?`, `api_key?` | Data sertifikat resmi kegiatan, pelatihan, Course, dan TOEFL mahasiswa. |
| `mira_get_lecturers` | `search?`, `session_token?`, `api_key?` | Cari direktori 1.350+ dosen BSI berdasarkan inisial kode dosen atau nama pengampu. |
| `mira_get_dashboard` | `session_token?`, `api_key?` | Agregasi paralel 4 seksi SIAKAD (Jadwal + Nilai + Berita + Pengumuman) dalam satu panggilan cepat. |

---

### Kategori B: Elearning MyBest (elearning.bsi.ac.id) — 25 Fungsi

Seluruh modul mata kuliah di MyBest diidentifikasi menggunakan **token terenkripsi Laravel** yang selalu diawali dengan `eyJ...`. Token ini didapatkan secara otomatis dari tool `mira_get_courses`.

| Nama Tool | Parameter | Deskripsi & Kegunaan |
|---|---|---|
| `mira_get_courses` | `session_token?`, `api_key?` | Daftar kartu mata kuliah aktif beserta token aksi: `token_absen`, `token_learning`, `token_assignment`, dan `token_diskusi`. |
| `mira_get_assignments` | `token?`, `session_token?`, `api_key?` | Daftar tugas aktif dan riwayat submission. Parameter `token` (opsional) menggunakan `token_assignment` (`eyJ...`). |
| `mira_submit_assignment` | `token_send`, `link_tugas`, `session_token?`, `api_key?` | **[WRITE]** Kumpulkan / perbarui link tugas (Google Drive / GitHub) ke lembar pengerjaan MyBest. `token_send` diawali `eyJ...`. |
| `mira_upload_assignment` | `token_tugas`, `filename`, `file_base64`, `catatan?`, `session_token?`, `api_key?` | **[WRITE]** Unggah berkas tugas mandiri dalam format base64 (maks 10MB decoded). |
| `mira_get_presence` | `token?`, `session_token?`, `api_key?` | Rekap kehadiran real-time dan riwayat presensi DataTables AJAX (tanggal, BAP, dosen, rangkuman materi). |
| `mira_submit_presence` | `token?`, `session_token?`, `api_key?` | **[WRITE]** Kirim presensi kehadiran (*Absen Masuk*) pada sesi kelas yang sedang membuka presensi. |
| `mira_get_materials` | `token?`, `session_token?`, `api_key?` | Unduh berkas materi resmi: paket arsip ZIP Silabus, RPS, RTM, Slide, dan Modul Lab per mata kuliah. |
| `mira_get_learning_media` | `token?`, `session_token?`, `api_key?` | Ambil video pembelajaran dan dokumen slide dari halaman `/learning` MyBest. |
| `mira_submit_teaching_feedback` | `token`, `komentar`, `nilai?`, `absen_path?`, `session_token?`, `api_key?` | **[WRITE]** Kirim komentar pengajaran dosen (Sesuai / Tidak Sesuai) pada sesi absen. |
| `mira_get_presence_questionnaire` | `token?`, `absen_path?`, `session_token?`, `api_key?` | Ambil kuesioner persepsi wajib sebelum presensi (gate MyBest). |
| `mira_submit_presence_questionnaire` | `token`, `answers`, `komentar?`, `absen_path?`, `session_token?`, `api_key?` | **[WRITE]** Kirim jawaban kuesioner persepsi mahasiswa (kode f31..f54, nilai 5-1) agar gate presensi terbuka. |
| `mira_get_kuesioner` | `survey?`, `session_token?`, `api_key?` | Daftar survei kuesioner SIAKAD atau form pertanyaan satu survei |
| `mira_submit_kuesioner` | `survey`, `answers`, `session_token?`, `api_key?` | **[WRITE]** Kirim jawaban kuesioner SIAKAD agar gerbang nilai-murni terbuka |
| `mira_get_quiz` | `session_token?`, `api_key?` | Jadwal kuis latihan dan ujian online MyBest (paket, periode mulai/selesai, status aksi). |
| `mira_get_quiz_questions` | `token?`, `quiz_url?`, `session_token?`, `api_key?` | Pratinjau butir soal kuis pilihan ganda/essay, sisa waktu hitung mundur, dan opsi jawaban (A sampai E). |
| `mira_get_exams` | `session_token?`, `api_key?` | Daftar jenis ujian semester Ujian Online BSI (latihan, UTS, UAS, pengganti, HER) beserta deskripsi. |
| `mira_get_exam_schedule` | `exam_type`, `session_token?`, `api_key?` | Jadwal ujian satu jenis Ujian Online BSI: mata kuliah, ruang, tanggal, durasi, jumlah soal, status/mode PBL, catatan pengawas, kelas, dan jam server. |
| `mira_submit_quiz_answer` | `id_soal`, `data_jawab`, `csrf_token?`, `session_token?`, `api_key?` | **[WRITE]** Kirim pilihan jawaban satu butir soal kuis. `data_jawab` = nilai `opsi[].data_jawab` dari `mira_get_quiz_questions`. |
| `mira_get_grades_recap` | `token?`, `session_token?`, `api_key?` | Rekapitulasi nilai tugas & kuis per pertemuan dosen beserta catatan komentar feedback. |
| `mira_get_course_grades` | `course_id`, `session_token?`, `api_key?` | Rincian nilai tugas satu mata kuliah spesifik. |
| `mira_get_discussions` | `token`, `session_token?`, `api_key?` | Daftar topik forum diskusi per mata kuliah (judul, instruksi tugas dosen, tanggal, jumlah balasan). `token` adalah `token_diskusi` (`eyJ...`). |
| `mira_get_discussion_comments` | `token`, `session_token?`, `api_key?` | Baca thread seluruh komentar dan tanggapan mahasiswa/dosen. `token` adalah `token_komentar` (`eyJ...`). |
| `mira_submit_discussion_comment` | `token_komentar`, `id_chat`, `komentar`, `session_token?`, `api_key?` | **[WRITE]** Balas atau jawab diskusi forum dosen langsung dari AI Agent atas nama mahasiswa. |
| `mira_create_discussion` | `token_course`, `judul`, `chat`, `session_token?`, `api_key?` | **[WRITE]** Buat topik forum diskusi baru pada mata kuliah. |
| `mira_get_elearning_profile` | `session_token?`, `api_key?` | Data profil dan kontak email akun MyBest mahasiswa. |
| `mira_get_makeup_classes` | `session_token?`, `api_key?` | Jadwal kuliah pengganti (make-up classes) yang terdaftar di MyBest. |
| `mira_get_elearning_guides` | `session_token?`, `api_key?` | Tautan berkas PDF buku panduan resmi MyBest, Ujian Online, dan Kuis Mahasiswa. |

---

### Kategori C: BSI.ID E-KTM (ektm.my.id) — 5 Fungsi

Semua tool di kategori ini **read-only** dan butuh akun BSI.ID yang sudah ditautkan di dashboard (Sesi & Keamanan), plus `BSIID_ENABLED=true` di server. Tidak ada tool pembayaran atau write.

| Nama Tool | Parameter | Deskripsi & Kegunaan |
|---|---|---|
| `mira_get_bsiid_profile` | `session_token?`, `api_key?` | Profil E-KTM: NIM, kelas, fakultas, prodi, kampus, pengumuman, dan status tagihan belum terbayar. |
| `mira_get_bsiid_billing` | `session_token?`, `api_key?` | Tagihan biaya kuliah: saldo UBSI, semester, angsuran beserta status dan jatuh tempo, serta invoice KIP. |
| `mira_get_bsiid_payments` | `session_token?`, `api_key?` | Riwayat pembayaran biaya kuliah: order id, nominal, tanggal, bank/merchant, VA, dan status. |
| `mira_get_bsiid_fees` | `session_token?`, `api_key?` | Kategori biaya BSI.ID: status BUKA/DITUTUP, periode buka-tutup, nominal, dan deskripsi. |
| `mira_get_bsiid_wallet` | `session_token?`, `api_key?` | Dompet BSI.ID/MotionPay: saldo UBSI, status dan saldo MotionPay, serta inbox notifikasi. |

---

### Kategori D: Publikasi, Perpustakaan, & Berita — 4 Fungsi

| Nama Tool | Parameter | Deskripsi & Kegunaan |
|---|---|---|
| `mira_search_library` | `query?`, `category?`, `page?`, `item_id?`, `kind?`, `downloads?`, `filter_kind?`, `library?`, `year_from?`, `year_to?`, `publisher?` | Cari koleksi OPAC, filter katalog, detail item, atau daftar file panduan perpustakaan. |
| `mira_get_news` | `search?`, `page?`, `per_page?`, `category_id?`, `tag_id?`, `resource?` | Berita resmi kampus, daftar kategori/tag, pagination, dan filter WordPress REST API. |
| `mira_get_repository` | `query?`, `item_id?`, `type?`, `page?`, `browse?`, `value?` | Riset, skripsi, dan publikasi ilmiah repository UBSI; `type` `item` atau `file`, detail via `item_id`, atau browse facet (`years`, `fields`, `categories`, `units`, `authors`) dengan `value`. |
| `mira_get_ejournal` | `journal?`, `article_id?`, `search?`, `page?`, `per_page?` | E-Journal UBSI: tanpa argumen daftar 23 jurnal (slug); `journal` = artikel terbaru (filter `search`); `article_id` (+`journal`) = detail artikel, abstrak, DOI, PDF |

---

### Kategori E: Notifikasi & Sistem — 4 Fungsi

| Nama Tool | Parameter | Deskripsi & Kegunaan |
|---|---|---|
| `mira_list_channels` | `session_token?`, `api_key?` | Daftar channel notifikasi webhook aktif milik mahasiswa (Discord/Telegram). |
| `mira_trigger_reminder` | `category`, `session_token?`, `api_key?` | Memicu pengiriman pengingat manual (`matkul-besok` atau `quiz-tugas`). |
| `mira_whoami` | `session_token?`, `api_key?` | Cek status identitas kredensial API Key yang sedang aktif digunakan. |
| `mira_get_api_docs` | `category?`, `session_token?`, `api_key?` | Ambil kamus dokumentasi lengkap endpoint REST API dan MCP tools. |

---

## 5. Rekomendasi System Prompt untuk AI Agent

Salin prompt siap pakai berikut (atau dari [mira.muaraai.com/developers](https://mira.muaraai.com/developers)) agar agent langsung memahami skill resmi, koneksi MCP, token kursus, dan aturan keamanan write:

```text
Tolong hubungkan workspace ini ke Mira Academic MCP Server (UBSI) menggunakan detail resmi berikut.

1. Pasang Agent Skill Resmi Mira (disarankan):
Jalankan perintah berikut agar kamu memuat aturan 52 tools, token kursus, dan keamanan [WRITE]:
npx skills add MuaraAI/Mira --skill mira-mcp --skill mira-api
Katalog: https://skills.sh/muaraai/mira

2. Koneksi MCP Server:
- Nama server: mira-academic
- Transport: Streamable HTTP
- Endpoint URL: https://api.muaraai.com/v1/mira/mcp
- Header HTTP: Authorization: Bearer muara_mira_YOUR_KEY

3. Aturan Wajib 52 Tools `mira_*`:
- Gunakan namespace tunggal `mira_*` (alias lama `ubsi_*` sudah dihapus).
- Untuk fitur MyBest (tugas, presensi, materi, diskusi), panggil `mira_get_courses` terlebih dahulu untuk memperoleh token terenkripsi Laravel (`eyJ...`).
- 14 tool SIAKAD bersifat opsional. Jika muncul error `SIAKAD_RELINK_REQUIRED`, arahkan saya menautkan ulang SIAKAD di https://mira.muaraai.com/dashboard/sesi.
- Gerbang Keamanan `[WRITE]`: Jangan pernah memanggil `mira_submit_presence`, `mira_submit_assignment`, `mira_upload_assignment`, `mira_submit_quiz_answer`, `mira_submit_discussion_comment`, `mira_create_discussion`, `mira_submit_presence_questionnaire`, `mira_submit_kuesioner`, atau `mira_submit_teaching_feedback` tanpa persetujuan eksplisit saya di chat berjalan.
- Jangan menulis atau meng-commit API Key ke file repository git maupun log publik.

4. Verifikasi Koneksi:
Setelah terpasang, panggil `mira_whoami` untuk memastikan API Key aktif, lalu rangkum jadwal kuliah dan tugas aktif saya hari ini.
```

---

## 6. Penanganan Galat (Error Handling)

Setiap tool mengembalikan format JSON standar:

```json
{
  "success": false,
  "error": {
    "code": "AUTH_FAILED",
    "message": "Akses ditolak: API Key tidak valid atau telah dinonaktifkan.",
    "module": "auth"
  }
}
```

Kode galat umum yang perlu diperhatikan:
- `UNAUTHORIZED`: Header `Authorization: Bearer muara_mira_***` (atau legacy `muara_ubsi_***`) tidak disertakan atau salah.
- `SESSION_EXPIRED`: Sesi akun kampus di Redis telah berakhir; login kembali melalui web dashboard untuk memperbarui sesi.
- `SIAKAD_RELINK_REQUIRED`: Tautan SIAKAD perlu diperbarui di Sesi & Keamanan.
- `INVALID_PATH` / `INVALID_URL`: Format URL atau token mengandung skema terlarang (proteksi anti-SSRF).
- `UPSTREAM_TIMEOUT`: Portal kampus sedang dalam masa pemeliharaan (server akan otomatis melayani data dari *Last-Known-Good cache* dengan status `"stale": true`).