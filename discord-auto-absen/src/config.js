import fs from 'node:fs';
import path from 'node:path';
import dns from 'node:dns';
import { fileURLToPath } from 'node:url';

// VPS tertentu bisa timeout untuk koneksi keluar lewat IPv6; paksa IPv4 untuk Discord & Mira.
dns.setDefaultResultOrder('ipv4first');

export const ROOT_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function loadEnvFile(file) {
  if (!fs.existsSync(file)) return;
  for (const line of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const idx = trimmed.indexOf('=');
    if (idx === -1) continue;
    const key = trimmed.slice(0, idx).trim();
    let value = trimmed.slice(idx + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    if (process.env[key] === undefined) process.env[key] = value;
  }
}

loadEnvFile(path.join(ROOT_DIR, '.env'));

function list(value) {
  return String(value || '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

export const config = {
  miraKey: (process.env.MIRA_KEY || '').trim(),
  miraBaseUrl: (process.env.MIRA_BASE_URL || 'https://api.muaraai.com/v1/mira').replace(/\/+$/, ''),
  discordToken: (process.env.DISCORD_BOT_TOKEN || '').trim(),
  discordOwnerIds: list(process.env.DISCORD_OWNER_ID),
  discordGuildId: (process.env.DISCORD_GUILD_ID || '').trim(),
  discordNotifyChannelId: (process.env.DISCORD_NOTIFY_CHANNEL_ID || '').trim(),
  discordApplicationId: (process.env.DISCORD_APPLICATION_ID || '').trim(),
  panelRefreshSec: Math.max(30, Number(process.env.PANEL_REFRESH_SEC) || 60),
  pollIntervalSec: Math.max(5, Number(process.env.POLL_INTERVAL_SEC) || 15),
  classWindowBeforeMin: Math.max(0, Number(process.env.CLASS_WINDOW_BEFORE_MIN ?? 15)),
  classWindowAfterMin: Math.max(0, Number(process.env.CLASS_WINDOW_AFTER_MIN ?? 15)),
  timezone: process.env.TIMEZONE || 'Asia/Jakarta',
  dataDir: process.env.DATA_DIR
    ? path.resolve(ROOT_DIR, process.env.DATA_DIR)
    : path.join(ROOT_DIR, 'data'),
};

/** Gagal cepat saat start bila kredensial wajib belum diisi. */
export function validateConfig() {
  const missing = [];
  if (!config.miraKey) missing.push('MIRA_KEY');
  if (!config.discordToken) missing.push('DISCORD_BOT_TOKEN');
  if (!config.discordOwnerIds.length) missing.push('DISCORD_OWNER_ID');
  if (missing.length) {
    throw new Error(`Env wajib belum diisi: ${missing.join(', ')} (cek .env)`);
  }
}
