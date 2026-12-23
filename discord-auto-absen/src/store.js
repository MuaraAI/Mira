import fs from 'node:fs';
import path from 'node:path';
import { config } from './config.js';
import { DEFAULT_PRESET, normalizePreset } from './presets.js';

fs.mkdirSync(config.dataDir, { recursive: true });

const STATE_PATH = path.join(config.dataDir, 'state.json');
const ACTIVITY_PATH = path.join(config.dataDir, 'activity.log');

function freshState() {
  return {
    auto: false,
    global: { preset: { ...DEFAULT_PRESET }, comment: '' },
    courses: {},
  };
}

function mergeState(loaded) {
  const state = freshState();
  if (!loaded || typeof loaded !== 'object') return state;
  state.auto = loaded.auto === true;
  const globalPreset = normalizePreset(loaded.global?.preset);
  if (globalPreset) state.global.preset = globalPreset;
  if (typeof loaded.global?.comment === 'string') state.global.comment = loaded.global.comment;
  if (loaded.courses && typeof loaded.courses === 'object') {
    for (const [code, override] of Object.entries(loaded.courses)) {
      if (!override || typeof override !== 'object') continue;
      const entry = {};
      const preset = normalizePreset(override.preset);
      if (preset) entry.preset = preset;
      if (typeof override.comment === 'string') entry.comment = override.comment;
      if (typeof override.auto === 'boolean') entry.auto = override.auto;
      if (Object.keys(entry).length) state.courses[String(code)] = entry;
    }
  }
  return state;
}

function loadState() {
  try {
    if (fs.existsSync(STATE_PATH)) {
      return mergeState(JSON.parse(fs.readFileSync(STATE_PATH, 'utf8')));
    }
  } catch (error) {
    console.error(`[store] Gagal baca state.json: ${error.message}`);
  }
  return freshState();
}

export const state = loadState();

export function saveState() {
  const tmp = `${STATE_PATH}.tmp`;
  try {
    fs.writeFileSync(tmp, `${JSON.stringify(state, null, 2)}\n`);
    fs.renameSync(tmp, STATE_PATH);
  } catch (error) {
    console.error(`[store] Gagal simpan state.json: ${error.message}`);
  }
}

export function isCourseEnabled(courseCode) {
  const override = state.courses[String(courseCode)] || {};
  return override.auto !== false;
}

export function getEffectiveConfig(courseCode) {
  const override = state.courses[String(courseCode)] || {};
  return {
    preset: override.preset || state.global.preset,
    comment: override.comment !== undefined ? override.comment : (state.global.comment || ''),
  };
}

export function logActivity(message) {
  const line = `[${new Date().toISOString()}] ${message}`;
  console.log(line);
  try {
    fs.appendFileSync(ACTIVITY_PATH, `${line}\n`);
  } catch {
    // logging tidak boleh mematikan proses
  }
}

export function readRecentActivity(limit = 10) {
  try {
    if (!fs.existsSync(ACTIVITY_PATH)) return [];
    const lines = fs.readFileSync(ACTIVITY_PATH, 'utf8').trim().split('\n');
    return lines.slice(-limit);
  } catch {
    return [];
  }
}
