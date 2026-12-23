<div align="center">

<h1>
  <img src="landing-page/public/maskot/mura-empty.png" alt="Mura, maskot Mira" width="88" align="center" />
  Mira
</h1>

**Satu pintu untuk semua layanan kampus UBSI.**

Dashboard PWA, REST API, dan MCP Server untuk SIAKAD, MyBest, Ujian Online, Perpustakaan, Berita, Repository, dan E-Journal UBSI.

[![Website](https://img.shields.io/badge/website-mira.muaraai.com-0369A1?style=flat-square)](https://mira.muaraai.com)
[![skills.sh](https://img.shields.io/badge/skills.sh-5%20skills-072033?style=flat-square)](https://skills.sh/muaraai/mira)
[![Release](https://img.shields.io/github/v/release/MuaraAI/Mira?style=flat-square&color=0369A1)](https://github.com/MuaraAI/Mira/releases)
[![License](https://img.shields.io/github/license/MuaraAI/Mira?style=flat-square&color=374151)](LICENSE)
![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![Tests](https://img.shields.io/badge/tests-100%25%20offline-0F766E?style=flat-square)

**Situs Resmi:** [mira.muaraai.com](https://mira.muaraai.com) · [Demo Interaktif](https://mira.muaraai.com/demo) · [Panduan Mahasiswa](https://mira.muaraai.com/panduan) · [Dokumentasi API & MCP](https://mira.muaraai.com/developers) · [Agent Skills](https://skills.sh/muaraai/mira)

[Video](#lihat-mira-dalam-2-menit) · [Fitur](#fitur) · [Keamanan](#keamanan) · [Quickstart](#quickstart) · [MCP Server](#mcp-server) · [Agent Skills](#agent-skills) · [Dokumentasi](#dokumentasi) · [Kontribusi](#kontribusi)

</div>

---

## Lihat Mira dalam 2 menit

<div align="center">

https://github.com/user-attachments/assets/aceeea83-157c-42bf-835c-a6dfa31ef65a

<sub>Video tutorial 16:9 · 2:16 · narasi bahasa Indonesia + subtitle · data contoh fiktif (Dinda)</sub>

</div>

<details>
<summary><b>Daftar bab</b></summary>

| Waktu | Bab |
|---|---|
| 0:00 | Ribetnya portal kampus |
| 0:12 | Kenalan dengan Mira & masuk sekali |
| 0:33 | Ringkasan & jadwal |
| 0:48 | Kumpulkan tugas |
| 1:00 | Komunitas kelas |
| 1:14 | Rapi di semua layar |
| 1:24 | Notifikasi & presensi |
| 1:40 | Keamanan akun |
| 1:50 | Portal kampus vs Mira |
| 2:04 | Coba sekarang |

Video dibuat dengan [Remotion](https://www.remotion.dev); sumber, naskah, dan cara render ada di [promo-video/](promo-video/README.md).

</details>

## Kenapa Mira?

Layanan kuliah UBSI tersebar di tujuh portal berbeda. Mira menyatukannya dalam satu login aktif 7 hari dan memperbarui sesi kampus saat diperlukan, jadi bisa dipasang di HP seperti aplikasi biasa.

| Layanan | Portal | Yang tersedia di Mira |
|---|---|---|
| SIAKAD | `students.bsi.ac.id` | Profil akademik, KHS per semester, KRS, nilai UTS/UAS/HER, ruang ujian, dokumen akademik, kritik & saran, info PKL. **Opsional**: ditautkan manual di Sesi & Keamanan |
| MyBest | `elearning.bsi.ac.id` | Login utama. Jadwal kuliah, tugas, presensi + kuesioner, materi, kuis (termasuk essay), diskusi, chat, profil, TOEFL |
| Ujian Online | `ujiankampusa.bsi.ac.id` | Jadwal ujian (UTS, UAS, Her) dan unduh bukti ujian PDF |
| Perpustakaan | `elibrary.bsi.ac.id` | Katalog OPAC dengan filter, stok, lokasi rak, dan akun E-Library (read-only) |
| Berita | `news.bsi.ac.id` | Berita kampus resmi dengan pencarian, kategori, tag, dan pagination |
| Repository | `repository.bsi.ac.id` | Riset dan skripsi: pencarian, browse tahun, bidang ilmu, unit, dan penulis |
| E-Journal | `ejournal.bsi.ac.id` | 23 jurnal UBSI: artikel, pencarian, abstrak, dan PDF |

## Fitur

**Untuk mahasiswa**
- PWA yang bisa dipasang di Android, iOS, dan desktop.
- Login MyBest-only, tanpa mengetik CAPTCHA: puzzle geser MyBest diselesaikan otomatis di server.
- Auto-relogin: sesi kampus diperbarui sendiri saat diperlukan.
- Notifikasi push ringkasan: kelas segera mulai, presensi dibuka, deadline tugas, digest berita harian.
- Sesi & Keamanan: countdown sesi, tautkan/lepas SIAKAD, ganti password kampus.
- Kartu Flexing: unduh PNG 1080px dari nilai tugas MyBest.
- Pratinjau dan unduh materi kuliah langsung di dashboard.
- Komunitas: chat, spaces, dan profil antarmahasiswa.
- Agenda akademik resmi UBSI: UTS, UAS, libur, registrasi, dan wisuda dengan hitung mundur.
- Halaman Tentang: versi aplikasi, changelog otomatis dari GitHub Releases, dan Top 3 kontributor.

**Untuk developer**
- Personal API Key (`muara_mira_*`) untuk bot Discord, Telegram, atau skrip pribadi.
- REST API dengan envelope JSON standar dan dokumentasi Swagger.
- Cache Redis dua tingkat dengan fallback data terakhir saat kampus down.
- MCP Server dengan 52 tool `mira_*` (satu namespace, tanpa alias lama) untuk AI agent.

## Keamanan

| Lapisan | Perlindungan |
|---|---|
| Kredensial & Sesi | Sesi Redis dienkripsi **AES-256-GCM**; tautan SIAKAD (`account_links`), kredensial Personal API Key, dan konfigurasi webhook (`webhook_channels`) dienkripsi **Fernet** (keyed BLAKE2b KDF) di SQLite |
| Login | Maks 10 percobaan per menit per IP. Spam = IP diblokir otomatis 15 menit, naik ke 1 jam lalu 24 jam bila diulang |
| Brute force per akun | Maks 5 percobaan per menit per kombinasi IP + NIM |
| Password default | Akun yang masih memakai password bawaan kampus diingatkan di setiap halaman dan bisa langsung ganti password dari Mira |
| Aktivitas | Jumlah login sukses dan gagal hari ini tampil di navbar desktop dan mobile |
| Lupa password | Reset lewat NIM + email terdaftar. NIM dan email yang tidak cocok ditolak sebelum diteruskan ke kampus |
| Isolasi | Sesi dan cookie kampus terpisah per NIM (`SessionPool`, idle eviction + LRU) |
| Webhook | Enkripsi config at-rest (masked di dashboard) + proteksi SSRF (blokir IP privat & validasi DNS) |

Temukan celah keamanan? Laporkan sesuai [SECURITY.md](SECURITY.md).

## Quickstart

**Mahasiswa:** buka [mira.muaraai.com](https://mira.muaraai.com), login dengan NIM dan password MyBest, lalu pasang sebagai aplikasi. SIAKAD bisa ditautkan belakangan di Sesi & Keamanan.

**Developer:**

```bash
git clone https://github.com/MuaraAI/Mira.git && cd Mira

# Backend (FastAPI, port 8300)
uv venv .venv --python 3.12 && source .venv/bin/activate
uv pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --port 8300 --reload

# Frontend (Next.js, port 3000)
cd landing-page && npm install && npm run dev
```

Swagger UI: `http://127.0.0.1:8300/docs`

**Testing** (100% offline, tanpa request ke server kampus):

```bash
.venv/bin/pytest -q
cd landing-page && npm run build
```

## MCP Server

Endpoint Streamable HTTP untuk AI agent:

```bash
claude mcp add --transport http mira-academic https://api.muaraai.com/v1/mira/mcp \
  --header "Authorization: Bearer muara_mira_YOUR_KEY"
```

Konfigurasi Cursor, Codex, dan Hermes ada di [docs/mcp.md](docs/mcp.md).

## Agent Skills

Pasang skill resmi Mira ([skills.sh/muaraai/mira](https://skills.sh/muaraai/mira)) ke AI Coding Agent (**Claude Code**, **Codex**, **Cursor**, **Gemini CLI**, **Hermes**) agar agent langsung memahami arsitektur, aturan keamanan `[WRITE]`, 52 tools MCP, dan endpoint REST API:

```bash
# Pasang seluruh 5 skill Mira
npx skills add MuaraAI/Mira

# Atau pasang selektif untuk penggunaan MCP & REST API saja
npx skills add MuaraAI/Mira --skill mira-mcp --skill mira-api

# Atau pasang khusus kontributor kode (Backend & Frontend)
npx skills add MuaraAI/Mira --skill mira-backend --skill mira-web
```

| Skill | Cakupan |
|---|---|
| `mira` | Router utama & peta URL layanan Mira UBSI |
| `mira-mcp` | Alur 52 tools MCP `mira_*`, chaining token `eyJ...`, dan gerbang `[WRITE]` |
| `mira-api` | Integrasi REST API (`/v1/*`), Personal API Key, JSON envelope, & error handling |
| `mira-backend` | Playbook kontributor FastAPI, scraper BSI, dual-DB SQLite + Supabase, & offline pytest |
| `mira-web` | Playbook kontributor Next.js 15, Semi Pixel-Art Light, font `.woff2`, & SEO |

## Dokumentasi

| Dokumen | Isi |
|---|---|
| [docs/api.md](docs/api.md) | Referensi endpoint REST API |
| [docs/architecture.md](docs/architecture.md) | Alur request, cache, dan session pool |
| [docs/mcp.md](docs/mcp.md) | Daftar tools MCP dan integrasi agent |
| [docs/anti-ban.md](docs/anti-ban.md) | Batas laju aman ke server kampus |
| [docs/deploy.md](docs/deploy.md) | Deploy ke VPS dengan PM2 |
| [docs/remote-access.md](docs/remote-access.md) | Setup reverse proxy (Caddy/Nginx) & Cloudflare Tunnel |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Syarat kontributor, wajib branch baru, commit, dan pull request |
| [AGENT.md](AGENT.md) | Panduan operasional AI agent, peta database, dan arsitektur sesi |
| [promo-video/README.md](promo-video/README.md) | Video tutorial Mira 2:16 (Remotion), narasi & SFX ElevenLabs, paket posting YouTube dan Instagram |
| [SECURITY.md](SECURITY.md) · [PRIVACY.md](PRIVACY.md) · [DMCA.md](DMCA.md) · [Syarat Layanan](https://mira.muaraai.com/terms) | Keamanan & Legal |

## Kontribusi

Dikembangkan oleh **[Muara AI](https://github.com/MuaraAI)** untuk mahasiswa Universitas Bina Sarana Informatika. Didirikan oleh mahasiswa UBSI Pontianak.

Kontribusi ke repositori ini **hanya dibuka untuk Anggota Muara AI yang berstatus mahasiswa aktif UBSI**, dan **wajib menggunakan branch baru + Pull Request** ke `main` (dilarang direct push ke `main`). Baca aturan lengkap di [CONTRIBUTING.md](CONTRIBUTING.md) dan pasang skill kontributor dengan `npx skills add MuaraAI/Mira --skill mira-backend --skill mira-web`.

## Disclaimer

Mira adalah proyek **tidak resmi** dan tidak berafiliasi dengan Universitas Bina Sarana Informatika. Semua merek dan data akademik adalah milik UBSI dan pemiliknya masing-masing. Risiko penggunaan ditanggung pengguna.

Pihak UBSI yang keberatan dengan proyek ini dapat menghubungi **Muara AI** melalui `admin@muaraai.com`. Repositori akan diarsipkan atau dihapus secara kooperatif.

## Lisensi

Copyright (C) 2026 Muara AI.

Mira dirilis di bawah [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0). Kamu boleh memakai, mempelajari, mengubah, dan menyebarkan kode ini, dengan syarat versi turunan (termasuk yang dijalankan sebagai layanan web atau API) tetap memakai AGPL-3.0, membuka source code lengkapnya kepada pengguna, dan mempertahankan catatan hak cipta Muara AI. Kode yang dirilis sebelum pergantian lisensi tetap tersedia di bawah MIT License sesuai versinya.

### Nama dan Logo

Lisensi kode tidak mencakup nama **Mira**, **Muara AI**, logo, dan maskot. Fork dan layanan turunan dipersilakan, tetapi wajib memakai nama dan logo sendiri serta tidak boleh mengesankan sebagai layanan resmi Mira atau Muara AI.
