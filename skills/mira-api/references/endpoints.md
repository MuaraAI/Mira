# Katalog Endpoint REST API Mira

Base URL: `https://api.muaraai.com/v1/mira` (semua endpoint memakai prefix `/v1/` kecuali probe `/health` dan `/metrics`).

## Sistem & Publik (Tanpa Auth / Kredensial Kampus)

| Method & Path | Fungsi |
|---|---|
| `GET /health` | Status kesehatan server & koneksi Redis |
| `GET /metrics` | Metrik pool sesi aktif & scraper |
| `GET /v1/capabilities` | Flag fitur server aktif (mis. status `SIAKAD_ENABLED`) |
| `GET /v1/github` | Rilis dan kontributor repo MuaraAI/Mira (publik, cache 10 menit + data terakhir bila GitHub gagal) |
| `GET /v1/maintenance` | Status maintenance mode |
| `GET /v1/stats` | Statistik penggunaan publik anonim (cabang kampus & prodi) |
| `GET /v1/academic/events` | Kalender kegiatan akademik publik |
| `GET /v1/news` · `GET /v1/news/categories` · `GET /v1/news/tags` · `GET /v1/news/{post_id}` | Berita resmi, kategori, tag, dan detail artikel dengan pagination |
| `POST /v1/news/webhook/test` | Uji kirim webhook berita |
| `GET /v1/elibrary/search` · `GET /v1/elibrary/book/{book_id}` · `GET /v1/elibrary/item/{kind}/{item_id}` | Pencarian semua koleksi OPAC, detail buku, TA, skripsi, jurnal, prosiding, ebook |
| `GET /v1/elibrary/downloads` | Daftar file panduan/dokumen publik perpustakaan |
| `GET /v1/elibrary/filter/{kind}` | Filter OPAC: `library`, `year`, atau `publisher` |
| `GET /v1/elibrary/me` · `GET /v1/elibrary/me/profile` | Ringkasan dan profil member allowlist (butuh sesi StudentV2) |
| `GET /v1/elibrary/me/loans` · `GET /v1/elibrary/me/bookings` · `GET /v1/elibrary/me/fines` · `GET /v1/elibrary/me/proposals` | Riwayat pinjam, booking, denda, usulan buku member |
| `GET /v1/elibrary/me/reference-services` · `GET /v1/elibrary/me/questionnaire/status` · `GET /v1/elibrary/me/ebook/{id}` | Layanan referensi, status kuesioner, dan akses ebook member |
| `GET /v1/elibrary/me/loans/{id}` · `GET /v1/elibrary/me/bookings/{id}` · `GET /v1/elibrary/me/proposals/{id}` | Detail record pinjam, booking, dan usulan |
| `POST /v1/elibrary/me/bookings` · `DELETE /v1/elibrary/me/bookings/{id}` | Buat atau batalkan booking buku |
| `POST /v1/elibrary/me/proposals` · `DELETE /v1/elibrary/me/proposals/{id}` | Kirim atau hapus usulan buku |
| `GET /v1/repository/recent` · `GET /v1/repository/search?q={query}` | Riset & skripsi terbaru di `repository.bsi.ac.id` |
| `GET /v1/ejournal/journals` · `GET /v1/ejournal/journals/{slug}/articles` · `GET /v1/ejournal/articles/{id}` | Direktori 23 jurnal, artikel via OAI-PMH dengan pagination/filter, dan detail artikel |
| `GET /v1/lecturers/{kode}/schedule` | Jadwal mengajar dosen berdasarkan kode inisial |

## Autentikasi, Kredensial & Personal API Keys

| Method & Path | Fungsi |
|---|---|
| `POST /v1/auth/login` | Login utama **MyBest-only** (menerbitkan cookie `ubsi_session` + bearer token) |
| `POST /v1/auth/verify` | Validasi kredensial kampus langsung (**Master Key only**) |
| `POST /v1/auth/credentials` | Tautkan password SIAKAD ke `account_links` kanonis |
| `GET /v1/auth/me` | Profil sesi aktif, flag `systems` (`siakad`, `mybest`), dan `links` |
| `GET /v1/auth/security` | Status keamanan & password default |
| `POST /v1/auth/password` · `POST /v1/auth/forgot-password` | Ganti password kampus · minta link reset ke email terdaftar |
| `POST /v1/auth/logout` · `POST /v1/auth/logout_all` | Hapus sesi aktif ini · cabut seluruh sesi NIM |
| `GET /v1/auth/keys` · `POST /v1/auth/keys` · `DELETE /v1/auth/keys/{key_id}` | Kelola Personal API Keys (`muara_mira_*`, maks 5 key aktif) |

## SIAKAD (`students.bsi.ac.id`)

Memerlukan akun SIAKAD tertaut (`POST /v1/auth/credentials`).

| Method & Path | Fungsi |
|---|---|
| `GET /v1/studentv2/dashboard` | Agregasi jadwal + nilai + berita + pengumuman SIAKAD |
| `GET /v1/studentv2/profile` | Profil akademik mahasiswa (allowlist ketat, tanpa PII sensitif) |
| `GET /v1/studentv2/schedule` | Jadwal kuliah berjalan |
| `GET /v1/studentv2/grades` | Transkrip nilai murni |
| `GET /v1/studentv2/khs` · `GET /v1/studentv2/khs-semester` | KHS kumulatif · rincian KHS/IPS per semester |
| `GET /v1/studentv2/krs` · `GET /v1/studentv2/krs/print` | Daftar matkul KRS · cetak kartu KRS |
| `GET /v1/studentv2/uts` · `GET /v1/studentv2/uas` | Ruang & berkas jadwal ujian UTS · UAS |
| `GET /v1/studentv2/calendar` | PDF Kalender Akademik resmi |
| `GET /v1/studentv2/prodi-contacts` | Direktori kontak resmi Dekan & Kaprodi |
| `GET /v1/studentv2/certificates` | Daftar sertifikat pelatihan & TOEFL |
| `GET /v1/studentv2/lecturers` | Direktori pencarian dosen |
| `GET /v1/studentv2/nilai-uts` · `/nilai-uas` · `/nilai-her` | Nilai murni UTS/UAS/HER dan gate rilis |
| `GET /v1/studentv2/kritik-saran` · `POST /v1/studentv2/kritik-saran` | Riwayat kritik/saran · **[WRITE]** kirim kritik/saran |
| `GET /v1/studentv2/download-perubahan-ujian` · `/sk-akreditasi` | Dokumen perubahan ujian · SK/sertifikat akreditasi |
| `GET /v1/studentv2/info-pkl` · `/lecturer-schedule/{kode}` | Info PKL · jadwal dosen |
| `GET /v1/studentv2/surat-keterangan-bsi` · `/surat-keterangan` | Riwayat surat keterangan UBSI dan BAAK |
| `GET /v1/studentv2/news` · `GET /v1/studentv2/announcements` | Berita & pengumuman internal SIAKAD |

## MyBest LMS & Ujian Online (`elearning.bsi.ac.id`, `ujiankampusa.bsi.ac.id`)

| Method & Path | Fungsi |
|---|---|
| `GET /v1/elearning/dashboard` · `/courses` · `/schedule` | Ringkasan MyBest, kartu matkul + token `eyJ...`, jadwal mingguan |
| `GET /v1/elearning/assignments` · `/download` | Daftar tugas aktif & unduh lampiran tugas |
| `POST /v1/elearning/assignments/submit` · `/upload` | **[WRITE]** Kumpulkan link tugas / unggah file tugas |
| `GET /v1/elearning/presence` · `POST /v1/elearning/presence` | Rekap presensi · **[WRITE]** kirim presensi masuk |
| `POST /v1/elearning/presence/feedback` | **[WRITE]** Kirim feedback pengajaran dosen |
| `GET /v1/elearning/presence/questionnaire` | Ambil kuesioner persepsi wajib sebelum presensi |
| `POST /v1/elearning/presence/questionnaire` | **[WRITE]** Kirim jawaban kuesioner persepsi |
| `GET /v1/studentv2/kuesioner` | Daftar survei kuesioner SIAKAD |
| `GET /v1/studentv2/kuesioner/form` | Form pertanyaan kuesioner SIAKAD per survei |
| `POST /v1/studentv2/kuesioner/submit` | **[WRITE]** Kirim jawaban kuesioner SIAKAD |
| `GET /v1/elearning/materials` · `/learning-media` · `/materials/download` | Bahan ajar, video/slide pembelajaran, unduh ZIP paket materi |
| `GET /v1/elearning/quiz` · `/quiz/questions` · `/quiz/question` | Daftar kuis & pratinjau soal kuis |
| `POST /v1/elearning/quiz/answer` · `/quiz/finish` | **[WRITE]** Kirim jawaban soal · selesaikan kuis |
| `GET /v1/elearning/exams` · `/exams/dashboard` · `/exams/server-time` · `/exams/{exam_type}` · `/exams/schedule` · `/exams/proof/download` | Tipe + deskripsi, dashboard/agenda, jam server, jadwal PBL/online, & bukti PDF ujian |
| `GET /v1/ujian/dashboard` · `GET /v1/ujian/server-time` · `GET /v1/ujian/jadwal` · `GET /v1/ujian/types` · `GET /v1/ujian/cetak-pdf` | Ringkasan dashboard, jam server, jadwal & cetak PDF bukti Ujian Online Kampus A |
| `GET /v1/elearning/grades` · `/courses/{course_id}/grades` | Rekap nilai tugas & kuis |
| `GET /v1/elearning/discussions` · `/discussions/comments` · `/discussions/download` | Topik diskusi, utas komentar, unduh lampiran |
| `POST /v1/elearning/discussions` · `/discussions/comments` · `/discussions/delete` | **[WRITE]** Buat topik baru · balas komentar · hapus topik |
| `GET /v1/elearning/profile` · `/makeups` · `/toefl` · `/guides` | Profil MyBest (NIM + flag form), kuliah pengganti, jadwal TOEFL, PDF panduan |
| `PATCH /v1/elearning/profile` | **[WRITE]** Update nama/email MyBest (sesi dashboard saja; ganti password lewat `POST /v1/auth/password`) |
| `GET /v1/elearning/toefl/question` · `POST /v1/elearning/toefl/answer` | Ambil soal TOEFL · **[WRITE]** simpan jawaban |
| `GET /v1/elearning/chat/users` · `/chat/messages/{user_id}` · `POST /chat/messages` | Chat MyBest: user online, riwayat pesan, **[WRITE]** kirim pesan |

## BSI.ID E-KTM (Beta, Read-Only)

Aktif hanya bila `BSIID_ENABLED=true`; butuh tautan BSI.ID per NIM di `/dashboard/sesi`. Tidak ada endpoint write.

| Method & Path | Fungsi |
|---|---|
| `GET /v1/bsiid/profile` | Profil E-KTM + pengumuman pembayaran |
| `GET /v1/bsiid/billing` | Tagihan, saldo UBSI, angsuran & jatuh tempo, KIP |
| `GET /v1/bsiid/payments` | Riwayat pembayaran + detail transaksi |
| `GET /v1/bsiid/fees` | 10 kategori biaya + status BUKA/DITUTUP |
| `GET /v1/bsiid/wallet` | Saldo BSI Pay/MotionPay + inbox |

## Webhook Notifikasi, PWA Push & Mira Komunitas

| Method & Path | Fungsi |
|---|---|
| `GET/POST /v1/channels` · `PATCH`/`DELETE /v1/channels/{channel_id}` | CRUD webhook notifikasi personal (Discord / Telegram / Custom, maks 5). `POST`, `PATCH`, dan `/test` wajib sesi dashboard; Personal API Key dibalas `403` |
| `POST /v1/channels/{channel_id}/test` · `POST /v1/channels/trigger-reminder` | Uji kirim webhook · picu pengingat kelas/tugas |
| `/v1/notifications/pwa/vapid-key` · `/subscribe` · `/categories` | Langganan Web Push RFC 8291 VAPID & preferensi kategori (`/subscribe` wajib sesi dashboard) |
| `/v1/social/me` · `/inbox` · `/spaces` · `/dms` · `/stream` | Ruang komunitas, DM, profil komunitas, & SSE realtime (khusus Session Token) |
