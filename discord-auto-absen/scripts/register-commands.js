import { config } from '../src/config.js';
import { SLASH_COMMANDS } from '../src/commands.js';

const token = (config.discordToken || '').trim();
if (!token) {
  console.error('DISCORD_BOT_TOKEN belum diisi di .env');
  process.exit(1);
}

let appId = (config.discordApplicationId || '').trim();
if (!appId) {
  const me = await fetch('https://discord.com/api/v10/users/@me', {
    headers: { Authorization: `Bot ${token}` },
  });
  const json = await me.json().catch(() => null);
  if (!me.ok) {
    console.error(`Gagal ambil application ID: ${json?.message || `HTTP ${me.status}`}`);
    process.exit(1);
  }
  appId = json.id;
}

const path = config.discordGuildId
  ? `/applications/${appId}/guilds/${config.discordGuildId}/commands`
  : `/applications/${appId}/commands`;
const response = await fetch(`https://discord.com/api/v10${path}`, {
  method: 'PUT',
  headers: {
    Authorization: `Bot ${token}`,
    'Content-Type': 'application/json',
  },
  body: JSON.stringify(SLASH_COMMANDS),
});
const json = await response.json().catch(() => null);
if (!response.ok) {
  console.error(`Register command gagal: ${json?.message || `HTTP ${response.status}`}`);
  process.exit(1);
}
console.log(`OK: ${SLASH_COMMANDS.length} slash command terdaftar (${config.discordGuildId ? `guild ${config.discordGuildId}` : 'global'}).`);
