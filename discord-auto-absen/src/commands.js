export const SLASH_COMMANDS = [
  { name: 'menu', description: 'Buka menu Auto Absen MyBest', type: 1 },
  { name: 'status', description: 'Status auto + kehadiran semua matkul', type: 1 },
  { name: 'on', description: 'Nyalakan auto absen global', type: 1 },
  { name: 'off', description: 'Matikan auto absen global', type: 1 },
  {
    name: 'absen',
    description: 'Absen manual (opsional: kode/nama matkul)',
    type: 1,
    options: [{ type: 3, name: 'target', description: 'Kode atau nama matkul (kosong = semua)', required: false, max_length: 100 }],
  },
  {
    name: 'kuesioner',
    description: 'Isi kuesioner gate presensi secara manual',
    type: 1,
    options: [{ type: 3, name: 'target', description: 'Kode atau nama matkul (kosong = semua)', required: false, max_length: 100 }],
  },
  { name: 'matkul', description: 'Daftar matkul, jadwal, dan status auto', type: 1 },
  {
    name: 'preset',
    description: 'Lihat/atur preset jawaban kuesioner',
    type: 1,
    options: [{ type: 3, name: 'args', description: 'Contoh: 4-5, all5, 104 4-5, 104 reset', required: false, max_length: 200 }],
  },
  {
    name: 'komentar',
    description: 'Lihat/atur komentar kuesioner',
    type: 1,
    options: [{ type: 3, name: 'args', description: 'Contoh: Mantap, 104 Sangat jelas, 104 reset', required: false, max_length: 1000 }],
  },
  { name: 'log', description: 'Log aktivitas terakhir (WIB)', type: 1 },
  { name: 'help', description: 'Bantuan Auto Absen', type: 1 },
];
