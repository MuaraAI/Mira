# Mira Discord Auto Absen

Auto absen MyBest UBSI lewat Mira API, dikontrol penuh dari Discord bot. Port dari
[`Curzyori/auto-absen`](https://github.com/Curzyori/auto-absen) (versi Telegram) ke Discord:
slash command + tombol + select menu, zero dependency (Node.js >= 22, native `fetch` dan
`WebSocket`).

## Fitur

- Auto absen matkul saat dosen membuka sesi presensi.
- On/off auto global dan per matkul lewat tombol/select menu Discord.
- Otomatis isi kuesioner persepsi (gate presensi MyBest) lalu submit presensi.
- Preset jawaban global atau per matkul: rentang (`4-5`), fixed (`all5`, `all4`), atau map per kode (`f31=5,f32=4,default=3`).
- Komentar kuesioner global atau per matkul.
- Cek presensi hanya di sekitar jadwal kuliah (WIB), tiap 15 detik selama jendela aktif.
- Notifikasi hasil absen ke channel Discord (`DISCORD_NOTIFY_CHANNEL_ID`) atau DM owner.
- Fail-closed: hanya `DISCORD_OWNER_ID` yang bisa memakai command dan tombol.

## Environment

| Variable | Wajib | Default | Keterangan |
|---|---|---|---|
| `MIRA_KEY` | ya | - | Personal API Key Mira (`muara_mira_...`) |
| `DISCORD_BOT_TOKEN` | ya | - | Bot token dari Discord Developer Portal |
| `DISCORD_OWNER_ID` | ya | - | User ID Discord owner (bisa dipisah koma) |
| `DISCORD_GUILD_ID` | tidak | - | Daftarkan slash command langsung di server ini (instan; kosong = global) |
| `DISCORD_NOTIFY_CHANNEL_ID` | tidak | - | Channel notifikasi; kosong = DM owner |
| `DISCORD_APPLICATION_ID` | tidak | dari Gateway | Application ID bot |
| `MIRA_BASE_URL` | tidak | `https://api.muaraai.com/v1/mira` | Base URL Mira |
| `POLL_INTERVAL_SEC` | tidak | `15` | Interval cek presensi saat jendela jadwal aktif (detik) |
| `CLASS_WINDOW_BEFORE_MIN` | tidak | `15` | Mulai cek berapa menit sebelum jam masuk |
| `CLASS_WINDOW_AFTER_MIN` | tidak | `15` | Berhenti cek berapa menit setelah jam keluar |
| `TIMEZONE` | tidak | `Asia/Jakarta` | Zona waktu untuk jadwal dan log |
| `DATA_DIR` | tidak | `data` | Lokasi `state.json` dan `activity.log` |

Untuk pemakaian produksi, disarankan `CLASS_WINDOW_BEFORE_MIN=30` dan
`CLASS_WINDOW_AFTER_MIN=60`.

## Struktur folder (mengikuti gaya `/root/noxai-discord`)

```text
mira-auto-absen/
├── .env                 # kredensial (jangan di-commit)
├── .env.example
├── README.md
├── data/                # state.json + activity.log (dibuat otomatis)
├── package.json
├── package-lock.json
├── mira-auto-absen.service
├── setup.sh
├── scripts/
│   └── register-commands.js
├── src/
│   ├── commands.js
│   ├── config.js
│   ├── discord.js
│   ├── index.js
│   ├── mira.js
│   ├── presets.js
│   ├── schedule.js
│   ├── service.js
│   ├── store.js
│   ├── util.js
│   └── views.js
└── tests/
```

## Setup di VPS

```bash
rsync -az --delete --exclude node_modules --exclude data ./ root@vps-kiwora:/root/mira-auto-absen/
ssh vps-kiwora 'cd /root/mira-auto-absen && chmod +x setup.sh && ./setup.sh'
```

Lalu isi `/root/mira-auto-absen/.env` (`MIRA_KEY`, `DISCORD_BOT_TOKEN`, `DISCORD_OWNER_ID`;
opsional `DISCORD_GUILD_ID` / `DISCORD_NOTIFY_CHANNEL_ID`), jalankan:

```bash
npm run register                      # daftarkan slash command manual (opsional)
systemctl restart mira-auto-absen
journalctl -u mira-auto-absen -n 50 --no-pager
```

Undang bot ke server Discord:

```
https://discord.com/oauth2/authorize?client_id=1585319192062861404&permissions=18432&scope=bot%20applications.commands
```

`18432` = Send Messages + Embed Links.

Lokal:

```bash
node src/index.js
```

## Channel Discord (menu sidebar)

Bot bisa menyiapkan kategori **MIRA E-LEARNING** dengan channel teks lengkap, masing-masing
berisi panel halaman yang di-fetch otomatis dari Mira dan di-refresh berkala:

```text
MIRA E-LEARNING
├── #ringkasan
├── #jadwal
├── #tugas
├── #presensi
├── #nilai
├── #kuis
├── #ujian
├── #bahan-ajar
├── #auto-absen
└── #log
```

Butuh izin **Manage Channels** (invite ulang):
`https://discord.com/oauth2/authorize?client_id=1585319192062861404&permissions=93200&scope=bot%20applications.commands`

Lalu jalankan:

```bash
npm run setup-channels
```

Isi `DISCORD_GUILD_ID` dan opsional `PANEL_REFRESH_SEC` (default 60 detik) di `.env`.
Panel akan dibuat/di-pin otomatis dan diperbarui berkala; state message ID disimpan di
`data/panels.json`.

## Halaman & Interaksi

Setiap fitur punya halaman sendiri dan datanya diambil live dari Mira tiap halaman dibuka/di-refresh.
Navigasi ada di select menu "Pindah halaman..." + tombol Refresh di bagian bawah setiap halaman
(Ringkasan, Jadwal, Tugas, Presensi, Nilai, Kuis, Ujian, Bahan Ajar, Auto Absen, Log).

- `/panel` mengirim satu pesan panel publik yang bisa dipakai berulang kali (pin di channel).
- Halaman Ringkasan, Jadwal, Tugas, Presensi, Nilai, Kuis, Ujian, Bahan Ajar, Auto Absen, Log bisa dibuka langsung lewat slash command atau select menu navigasi.
- Jadwal punya select menu hari; Tugas punya select menu filter mata kuliah.
- Tombol aksi (absen, kuesioner, toggle auto, preset) langsung mengubah pesan di tempat.

## Perintah Discord

| Perintah | Fungsi |
|---|---|
| `/panel` | Kirim panel dashboard publik dengan navigasi halaman |
| `/ringkasan` | Halaman Ringkasan hari ini |
| `/jadwal` | Halaman Jadwal Kuliah (select menu hari) |
| `/tugas` | Halaman Tugas & Deadline (select menu filter matkul) |
| `/presensi` | Halaman Presensi Kehadiran live |
| `/nilai` | Halaman Nilai & Rekap Tugas |
| `/kuis` | Halaman Kuis Perkuliahan |
| `/ujian` | Halaman Ujian Online |
| `/materi` | Halaman Bahan Ajar |
| `/autoabsen` | Halaman Auto Absen & select menu matkul |
| `/status` | Status auto + kehadiran live semua matkul |
| `/on` / `/off` | Nyalakan / matikan auto absen global |
| `/absen [target]` | Absen manual semua atau satu matkul (kode/nama) |
| `/kuesioner [target]` | Isi kuesioner gate secara manual |
| `/matkul` | Daftar matkul, jadwal, dan select menu per matkul |
| `/preset` | Lihat preset |
| `/preset 4-5` | Preset global rentang 4-5 |
| `/preset all5` | Preset global semua 5 |
| `/preset 104 4-5` | Preset khusus matkul kode 104 |
| `/preset 104 f31=5,f32=4,default=3` | Preset map kode 104 |
| `/preset 104 reset` | Hapus override preset matkul 104 |
| `/komentar` | Lihat komentar |
| `/komentar <teks>` | Set komentar global |
| `/komentar 104 <teks>` | Set komentar khusus matkul 104 |
| `/komentar 104 reset` | Hapus override komentar matkul 104 |
| `/log` | Aktivitas terakhir (WIB) |
| `/help` | Bantuan |
| `/menu` | Alias `/panel` |

Halaman Auto Absen: Nyalakan/Matikan Auto, Absen Sekarang, Status Lengkap, Matkul & Auto
(select menu + tombol toggle/absen/kuesioner/preset per matkul), Preset Global.

## Cara kerja schedule-aware

1. Daftar matkul diambil dari Mira (`/v1/elearning/courses`): `hari`, `jam`, dan `token_absen`.
2. Waktu dihitung eksplisit di zona `Asia/Jakarta` (WIB), tidak tergantung timezone OS.
3. Sebuah matkul dicek presensinya hanya jika hari cocok, waktu ada di jendela
   `jam_masuk - CLASS_WINDOW_BEFORE_MIN` s/d `jam_keluar + CLASS_WINDOW_AFTER_MIN`,
   auto matkul ON, dan belum tercatat absen hari ini.
4. Di dalam jendela: cek `presence` tiap `POLL_INTERVAL_SEC`. Kalau `questionnaire_required`
   isi kuesioner dulu, lalu kalau `can_submit` submit presensi.
5. Begitu presensi sukses atau Mira mengembalikan `present_today: true`, matkul ditandai selesai
   untuk hari itu dan tidak di-fetch lagi sampai jadwal berikutnya.
6. Di luar jendela tidak ada fetch presensi. Daftar matkul di-refresh maks tiap 5 menit saat
   jam kuliah dan tiap 6 jam saat idle.

## Penyimpanan

- `data/state.json`: auto global, preset/komentar global, override per matkul (`auto`, `preset`, `comment`).
- `data/activity.log`: log aktivitas JSON lines ber-timestamp ISO UTC; UI menampilkan WIB.
- Format file sama dengan bot Telegram `auto-absen`, jadi `data/state.json` lama bisa dipindah langsung.

## Hosting: Vercel atau VPS?

Bot ini butuh **proses yang hidup terus** untuk dua hal: koneksi Gateway Discord (WebSocket)
dan scheduler polling tiap 15 detik di sekitar jadwal kuliah. Karena itu:

- **Vercel Hobby**: cron maksimal sekali sehari, function tidak persistent; tidak cocok untuk
  scheduler 15 detik. Bisa dipakai untuk slash command/button lewat Interactions webhook, tapi
  auto absen tetap butuh cron eksternal atau Pro.
- **Vercel Pro**: cron minimal tiap 1 menit; function bisa loop singkat di dalam invocation,
  tapi tetap kurang pas dibanding proses persistent untuk interval 15 detik.
- **VPS kecil (Kiwora) / pm2**: paling pas. Bot ini zero dependency dan ringan: saat di luar
  jam kuliah hampir tidak ada fetch, RAM proses Node biasanya puluhan MB. Cukup jalankan
  `node src/index.js` atau lewat pm2.

Kesimpulan: untuk bot Discord yang sekaligus auto absen, **hosting di VPS Kiwora lebih
sederhana dan hemat** selama VPS sudah nyala untuk Mira; Vercel bukan pilihan utama kecuali
hanya butuh slash command manual (tanpa auto scheduler).

## Test

```bash
node --test tests/*.test.js
```
