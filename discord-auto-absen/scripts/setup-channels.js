import { config, validateConfig } from '../src/config.js';

validateConfig();
if (!config.discordGuildId) {
  console.error('DISCORD_GUILD_ID belum diisi di .env');
  process.exit(1);
}

const API = 'https://discord.com/api/v10';
const CATEGORY_NAME = 'MIRA E-LEARNING';
const CHANNELS = [
  { name: 'ringkasan', topic: 'Ringkasan kelas, tugas, dan auto absen hari ini (otomatis dari Mira)' },
  { name: 'jadwal', topic: 'Jadwal kuliah mingguan (otomatis dari Mira)' },
  { name: 'tugas', topic: 'Daftar tugas dan deadline (otomatis dari Mira)' },
  { name: 'presensi', topic: 'Status presensi real-time dan tombol absen (otomatis dari Mira)' },
  { name: 'nilai', topic: 'Rekap nilai tugas dan kuis (otomatis dari Mira)' },
  { name: 'kuis', topic: 'Jadwal kuis MyBest (otomatis dari Mira)' },
  { name: 'ujian', topic: 'Jadwal ujian online (otomatis dari Mira)' },
  { name: 'bahan-ajar', topic: 'Bahan ajar per mata kuliah (otomatis dari Mira)' },
  { name: 'auto-absen', topic: 'Kontrol auto absen MyBest dan preset kuesioner' },
  { name: 'log', topic: 'Log aktivitas auto absen (WIB)' },
];

async function api(method, path, body) {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: {
      Authorization: `Bot ${config.discordToken}`,
      'Content-Type': 'application/json',
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  if (!response.ok) {
    const error = new Error(`${method} ${path}: ${json?.message || `HTTP ${response.status}`}`);
    error.status = response.status;
    error.code = json?.code;
    throw error;
  }
  return json;
}

const guild = config.discordGuildId;
let channels;
try {
  channels = await api('GET', `/guilds/${guild}/channels`);
} catch (error) {
  console.error(`Gagal membaca channel guild: ${error.message}`);
  process.exit(1);
}

let category = channels.find((channel) => channel.type === 4 && String(channel.name).toLowerCase() === CATEGORY_NAME.toLowerCase());
if (!category) {
  try {
    category = await api('POST', `/guilds/${guild}/channels`, {
      name: CATEGORY_NAME,
      type: 4,
      position: 0,
    });
    console.log(`Kategori dibuat: ${CATEGORY_NAME}`);
  } catch (error) {
    if (error.status === 403) {
      console.error('Bot butuh izin Manage Channels. Buka link invite ulang ini lalu Authorize:');
      console.error(`https://discord.com/oauth2/authorize?client_id=${config.discordApplicationId}&permissions=93200&scope=bot%20applications.commands`);
    } else {
      console.error(`Gagal membuat kategori: ${error.message}`);
    }
    process.exit(1);
  }
} else {
  console.log(`Kategori sudah ada: ${CATEGORY_NAME}`);
}

for (const [index, item] of CHANNELS.entries()) {
  let channel = channels.find((c) => c.type === 0 && String(c.name).toLowerCase() === item.name);
  try {
    if (!channel) {
      channel = await api('POST', `/guilds/${guild}/channels`, {
        name: item.name,
        type: 0,
        parent_id: category.id,
        topic: item.topic,
        position: index,
      });
      console.log(`Channel dibuat: #${item.name}`);
    } else if (channel.parent_id !== category.id) {
      await api('PATCH', `/channels/${channel.id}`, {
        parent_id: category.id,
        position: index,
      });
      console.log(`Channel dipindah ke kategori: #${item.name}`);
    } else {
      console.log(`Channel sudah ada: #${item.name}`);
    }
  } catch (error) {
    if (error.status === 403) {
      console.error('Bot butuh izin Manage Channels. Buka link invite ulang ini lalu Authorize:');
      console.error(`https://discord.com/oauth2/authorize?client_id=${config.discordApplicationId}&permissions=93200&scope=bot%20applications.commands`);
      process.exit(1);
    }
    console.error(`Gagal memproses #${item.name}: ${error.message}`);
  }
}

console.log('Selesai. Panel tiap channel akan diisi otomatis oleh bot saat refresh berikutnya.');
