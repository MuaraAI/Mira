import { config } from './config.js';
import {
  getEffectiveConfig,
  isCourseEnabled,
  logActivity,
  readRecentActivity,
  state,
} from './store.js';
import { buildAnswers, formatPreset } from './presets.js';
import * as mira from './mira.js';
import { isCourseActiveNow } from './schedule.js';
import { formatTime, mapLimit, todayKey } from './util.js';

let lastCourses = [];
let lastCoursesAt = 0;
let lastCycleAt = null;
let cycleRunning = false;
let pauseUntil = 0;
const gateCooldown = new Map();
const notifiedAt = new Map();
const doneToday = new Set();
const windowLogged = new Set();
let lockChain = Promise.resolve();

function runExclusive(fn) {
  const run = lockChain.then(fn, fn);
  lockChain = run.catch(() => {});
  return run;
}

function tokenOf(course) {
  return course?.tokens?.absen || course?.token_absen || null;
}

function shouldNotify(key, cooldownMs = 5 * 60 * 1000) {
  const now = Date.now();
  const last = notifiedAt.get(key) || 0;
  if (now - last < cooldownMs) return false;
  notifiedAt.set(key, now);
  return true;
}

export function runtimeInfo() {
  return { lastCycleAt, cycleRunning, pauseUntil };
}

export function getLastCourses() {
  return lastCourses;
}

export async function fetchCoursesCached() {
  const courses = await mira.get('/v1/elearning/courses');
  lastCourses = Array.isArray(courses) ? courses : [];
  lastCoursesAt = Date.now();
  return lastCourses;
}

function doneKeyFor(code, date = new Date()) {
  return `${todayKey(date)}|${String(code)}`;
}

function activeAutoCourses(courses, now = new Date()) {
  return courses.filter((course) => {
    const code = String(course.kode || '');
    if (!isCourseEnabled(code)) return false;
    if (doneToday.has(doneKeyFor(code, now))) return false;
    return isCourseActiveNow(course, now);
  });
}

export function selectCourses(courses, target) {
  if (!target) return courses;
  const needle = String(target).trim().toLowerCase();
  return courses.filter((course) => (
    String(course.kode).toLowerCase() === needle
    || String(course.id).toLowerCase() === needle
    || String(course.nama || '').toLowerCase().includes(needle)
  ));
}

async function fillQuestionnaire(course, token, cfg) {
  const questionnaire = await mira.get('/v1/elearning/presence/questionnaire', { token });
  if (!questionnaire?.available) {
    return { ok: false, message: 'Form kuesioner tidak tersedia.' };
  }
  const { answers, count, total } = buildAnswers(questionnaire, cfg.preset);
  if (count === 0) {
    return { ok: false, message: 'Kuesioner tidak memiliki pertanyaan.' };
  }
  const data = await mira.post('/v1/elearning/presence/questionnaire', null, {
    token,
    answers,
    komentar: cfg.comment || '',
  });
  if (data?.success === false) {
    return { ok: false, message: data.message || 'Kuesioner ditolak MyBest.' };
  }
  return {
    ok: true,
    count,
    total,
    preset: formatPreset(cfg.preset),
    comment: cfg.comment || '',
    message: data?.message || `Kuesioner terkirim (${count}/${total} jawaban).`,
    presence: data?.presence,
  };
}

async function submitPresence(token) {
  const data = await mira.post('/v1/elearning/presence', { token }, {});
  const ok = data?.success === true;
  return {
    ok,
    status: data?.status,
    message: data?.message || (ok ? 'Presensi tercatat.' : 'Presensi gagal.'),
    matakuliah: data?.matakuliah,
    dosen: data?.dosen,
    ruang: data?.ruang,
  };
}

async function processCourse(course, { respectCooldown = false } = {}) {
  const code = String(course.kode || '');
  const name = course.nama || code;
  const token = tokenOf(course);
  const cfg = getEffectiveConfig(code);
  const result = {
    course, code, name, already: false, outcome: 'none', steps: [], presence: null,
  };

  if (!token) {
    result.outcome = 'no_token';
    return result;
  }

  const doneKey = doneKeyFor(code);
  if (doneToday.has(doneKey)) {
    result.already = true;
    result.outcome = 'already';
    return result;
  }

  let presence = await mira.get('/v1/elearning/presence', { token });
  result.presence = presence;
  if (presence?.present_today) {
    doneToday.add(doneKey);
    logActivity(`ABSEN SKIP | ${code} ${name} | sudah absen hari ini (present_today)`);
    result.already = true;
    result.outcome = 'already';
    return result;
  }

  const cooldownKey = `${todayKey()}|${code}`;
  if (respectCooldown && (gateCooldown.get(cooldownKey) || 0) > Date.now()) {
    result.outcome = 'cooldown';
    return result;
  }

  if (presence?.questionnaire_required) {
    try {
      const qr = await fillQuestionnaire(course, token, cfg);
      result.steps.push({ type: 'questionnaire', ...qr });
      const detail = qr.ok
        ? ` | ${qr.count}/${qr.total} jawaban | preset ${qr.preset}${qr.comment ? ` | komentar "${qr.comment}"` : ''}`
        : '';
      logActivity(`KUESIONER ${qr.ok ? 'OK' : 'GAGAL'} | ${code} ${name} | ${qr.message}${detail}`);
      if (qr.ok) {
        gateCooldown.delete(cooldownKey);
      } else {
        gateCooldown.set(cooldownKey, Date.now() + 60_000);
      }
      presence = await mira.get('/v1/elearning/presence', { token });
      result.presence = presence;
      if (presence?.present_today) {
        result.already = true;
        result.outcome = 'already';
        return result;
      }
    } catch (error) {
      result.steps.push({ type: 'questionnaire', ok: false, message: error.message });
      gateCooldown.set(cooldownKey, Date.now() + 60_000);
      logActivity(`KUESIONER GAGAL | ${code} ${name} | ${error.message}`);
      result.outcome = 'error';
      return result;
    }
  }

  if (presence?.can_submit) {
    try {
      const pr = await submitPresence(token);
      result.steps.push({ type: 'presence', ...pr });
      result.outcome = pr.ok ? 'present' : 'error';
      if (pr.ok) {
        gateCooldown.delete(cooldownKey);
        doneToday.add(doneKey);
      } else {
        gateCooldown.set(cooldownKey, Date.now() + 60_000);
      }
      const prDetail = [
        pr.status || '-',
        pr.dosen ? `dosen ${pr.dosen}` : null,
        pr.ruang ? `ruang ${pr.ruang}` : null,
      ].filter(Boolean).join(' | ');
      logActivity(`ABSEN ${pr.ok ? 'OK' : 'GAGAL'} | ${code} ${name} | ${prDetail} | ${pr.message}`);
    } catch (error) {
      result.steps.push({ type: 'presence', ok: false, message: error.message });
      gateCooldown.set(cooldownKey, Date.now() + 60_000);
      logActivity(`ABSEN GAGAL | ${code} ${name} | ${error.message}`);
      result.outcome = 'error';
    }
  }

  return result;
}

function describeStep(result, step) {
  const label = `${result.name} (${result.code})`;
  if (step.type === 'questionnaire') {
    return step.ok
      ? `✅ Kuesioner ${label}: terisi`
      : `❌ Kuesioner ${label} gagal: ${step.message}`;
  }
  if (step.type === 'presence') {
    return step.ok
      ? `✅ Absen ${label}: ${step.status || 'Hadir'}${step.dosen ? ` • dosen ${step.dosen}` : ''}`
      : `❌ Absen ${label} gagal: ${step.message}`;
  }
  return '';
}

async function runAutoCycleInner({ notify } = {}) {
  if (!state.auto) return;
  if (Date.now() < pauseUntil) return;
  const now = new Date();
  lastCycleAt = now;

  let courses = lastCourses;
  if (!courses.length) {
    try {
      courses = await fetchCoursesCached();
    } catch (error) {
      if (error.code === 'RATE_LIMITED') {
        pauseUntil = Date.now() + (error.retryAfter || 60) * 1000;
        logActivity(`RATE_LIMIT: pause ${error.retryAfter || 60}s`);
      } else {
        logActivity(`cycle GAGAL ambil matkul: ${error.message}`);
        if (notify && shouldNotify(`courses:${error.message}`)) {
          await notify(`⚠️ Auto absen gagal ambil daftar matkul: ${error.message}`);
        }
      }
      return;
    }
  }

  let targetCourses = activeAutoCourses(courses, now);
  if (!targetCourses.length) {
    // Di luar jam kuliah tidak ada fetch presensi. Refresh daftar matkul maks tiap 6 jam.
    if (Date.now() - lastCoursesAt > 6 * 60 * 60 * 1000) {
      try {
        courses = await fetchCoursesCached();
        targetCourses = activeAutoCourses(courses, now);
      } catch (error) {
        logActivity(`refresh matkul idle GAGAL: ${error.message}`);
      }
    }
    if (!targetCourses.length) return;
  } else if (Date.now() - lastCoursesAt > 5 * 60 * 1000) {
    // Masuk jendela kuliah: segarkan token absen maks tiap 5 menit.
    try {
      courses = await fetchCoursesCached();
      targetCourses = activeAutoCourses(courses, now);
    } catch (error) {
      if (error.code === 'RATE_LIMITED') {
        pauseUntil = Date.now() + (error.retryAfter || 60) * 1000;
        logActivity(`RATE_LIMIT: pause ${error.retryAfter || 60}s`);
        return;
      }
      logActivity(`cycle GAGAL refresh matkul: ${error.message}`);
    }
  }
  if (!targetCourses.length) return;

  for (const course of targetCourses) {
    const code = String(course.kode || '');
    const key = `${todayKey(now)}|${code}`;
    if (!windowLogged.has(key)) {
      windowLogged.add(key);
      logActivity(`JADWAL AKTIF | ${code} ${course.nama || code} | ${course.hari || '-'} ${course.jam || ''} | mulai cek tiap ${config.pollIntervalSec} detik`);
    }
  }

  const results = await mapLimit(targetCourses, 3, async (course) => {
    try {
      return await processCourse(course, { respectCooldown: true });
    } catch (error) {
      return { course, code: course.kode, name: course.nama, error };
    }
  });

  const messages = [];
  for (const result of results) {
    if (result.error) {
      const error = result.error;
      if (error.code === 'RATE_LIMITED') {
        pauseUntil = Date.now() + (error.retryAfter || 60) * 1000;
        logActivity(`RATE_LIMIT: pause ${error.retryAfter || 60}s`);
        continue;
      }
      logActivity(`cycle GAGAL ${result.code} ${result.name}: ${error.message}`);
      if (notify && shouldNotify(`err:${result.code}:${error.message}`)) {
        messages.push(`⚠️ ${result.name} (${result.code}): ${error.message}`);
      }
      continue;
    }
    for (const step of result.steps || []) {
      if (!step.ok) {
        const key = `${step.type}:${result.code}:${step.message}`;
        if (!shouldNotify(key)) continue;
      }
      const line = describeStep(result, step);
      if (line) messages.push(line);
    }
  }

  if (messages.length && notify) {
    await notify(messages.join('\n'));
  }
}

export async function runAutoCycle({ notify } = {}) {
  if (cycleRunning) return;
  cycleRunning = true;
  try {
    await runExclusive(() => runAutoCycleInner({ notify }));
  } finally {
    cycleRunning = false;
  }
}

function formatManualResult(result) {
  const label = `${result.code || '-'} ${result.name || '-'}`;
  if (result.error) return `Gagal - ${label}: ${result.error.message || result.error}`;
  if (result.outcome === 'no_token') return `Gagal - ${label}: token absen tidak tersedia`;
  if (result.already) return `Sudah absen - ${label}`;
  const presenceStep = (result.steps || []).find((step) => step.type === 'presence');
  if (presenceStep?.ok) return `Baru diabsen - ${label} (${presenceStep.status || 'Hadir'})`;
  if (presenceStep && !presenceStep.ok) return `Gagal - ${label}: ${presenceStep.message}`;
  return `Belum ada sesi - ${label}${result.presence?.status_sesi ? ` (${result.presence.status_sesi})` : ''}`;
}

export async function manualAbsenDetailed({ target } = {}) {
  return runExclusive(async () => {
    let courses;
    try {
      courses = await fetchCoursesCached();
    } catch (error) {
      return { error: `Gagal ambil daftar matkul: ${error.message}`, results: [] };
    }
    const selected = selectCourses(courses, target);
    if (!selected.length) return { error: `Matkul tidak ditemukan: ${target || '(kosong)'}`, results: [] };
    const results = await mapLimit(selected, 3, async (course) => {
      try {
        return await processCourse(course);
      } catch (error) {
        return { course, code: course.kode, name: course.nama, error };
      }
    });
    logActivity(`MANUAL ABSEN | target ${target || 'semua'} | ${selected.length} matkul dicek`);
    return { results };
  });
}

export async function manualAbsen({ target } = {}) {
  const payload = await manualAbsenDetailed({ target });
  if (payload.error) return payload.error;
  return payload.results.map(formatManualResult).join('\n');
}

function formatKuesionerResult(result) {
  const label = `${result.code || '-'} ${result.name || '-'}`;
  if (result.error) return `Gagal - ${label}: ${result.error}`;
  if (result.skipped) return `Tidak wajib - ${label} (${result.status})`;
  return result.qr?.ok
    ? `Terkirim - ${label} (${result.qr.count}/${result.qr.total})`
    : `Gagal - ${label}: ${result.qr?.message || 'kuesioner ditolak'}`;
}

export async function manualKuesionerDetailed({ target } = {}) {
  return runExclusive(async () => {
    let courses;
    try {
      courses = await fetchCoursesCached();
    } catch (error) {
      return { error: `Gagal ambil daftar matkul: ${error.message}`, results: [] };
    }
    const selected = selectCourses(courses, target);
    if (!selected.length) return { error: `Matkul tidak ditemukan: ${target || '(kosong)'}`, results: [] };
    const results = await mapLimit(selected, 2, async (course) => {
      const code = String(course.kode || '');
      const name = course.nama || code;
      const token = tokenOf(course);
      if (!token) return { course, code, name, error: 'token absen tidak tersedia' };
      try {
        const presence = await mira.get('/v1/elearning/presence', { token });
        if (!presence?.questionnaire_required) {
          return {
            course, code, name, skipped: true,
            status: presence?.present_today ? 'sudah absen hari ini' : (presence?.status_sesi || '-'),
          };
        }
        const qr = await fillQuestionnaire(course, token, getEffectiveConfig(code));
        logActivity(`MANUAL KUESIONER ${qr.ok ? 'OK' : 'GAGAL'} | ${code} ${name} | ${qr.message}`);
        return { course, code, name, qr };
      } catch (error) {
        return { course, code, name, error: error.message };
      }
    });
    logActivity(`MANUAL KUESIONER | target ${target || 'semua'} | ${selected.length} matkul dicek`);
    return { results };
  });
}

export async function manualKuesioner({ target } = {}) {
  const payload = await manualKuesionerDetailed({ target });
  if (payload.error) return payload.error;
  return payload.results.map(formatKuesionerResult).join('\n');
}

export async function statusReport() {
  const lines = [];
  const info = runtimeInfo();
  lines.push(`🤖 Auto Absen: ${state.auto ? 'AKTIF' : 'NONAKTIF'}`);
  lines.push(`Polling: tiap ${config.pollIntervalSec}s`);
  lines.push(`Preset global: ${formatPreset(state.global.preset)}`);
  lines.push(`Komentar global: ${state.global.comment ? `"${state.global.comment}"` : '(kosong)'}`);
  if (info.lastCycleAt) lines.push(`Siklus terakhir: ${formatTime(info.lastCycleAt)}`);
  if (info.pauseUntil > Date.now()) {
    lines.push(`⏸️ Jeda rate-limit s/d ${formatTime(new Date(info.pauseUntil))}`);
  }

  let courses;
  try {
    courses = await fetchCoursesCached();
  } catch (error) {
    lines.push(`❌ Gagal ambil matkul: ${error.message}`);
    return lines.join('\n');
  }

  const presences = await mapLimit(courses, 3, async (course) => {
    const token = tokenOf(course);
    if (!token) return { error: 'token tidak ada' };
    try {
      return await mira.get('/v1/elearning/presence', { token });
    } catch (error) {
      return { error: error.message };
    }
  });

  lines.push('');
  courses.forEach((course, index) => {
    const code = String(course.kode);
    const presence = presences[index];
    const override = state.courses[code] || {};
    lines.push(`${code} • ${course.nama} (${course.hari || '-'} ${course.jam || ''} ${course.ruang || ''})`);
    if (presence?.error) {
      lines.push(`   Status: error ${presence.error}`);
    } else {
      if (presence?.present_today) doneToday.add(doneKeyFor(code));
      const present = presence?.present_today ? ' • sudah absen hari ini' : '';
      const gate = presence?.questionnaire_required ? 'wajib' : '-';
      lines.push(`   Status: ${presence?.status_sesi || '-'}${present} • Hadir ${presence?.total_kehadiran ?? 0} • Kuesioner ${gate}`);
    }
    lines.push(`   Auto matkul: ${isCourseEnabled(code) ? 'AKTIF' : 'NONAKTIF'}`);
    if (override.preset || override.comment !== undefined) {
      const presetText = override.preset ? formatPreset(override.preset) : 'global';
      const commentText = override.comment !== undefined
        ? (override.comment ? `"${override.comment}"` : '(kosong)')
        : 'global';
      lines.push(`   Override: preset ${presetText} • komentar ${commentText}`);
    }
  });
  return lines.join('\n');
}

export async function listCoursesReport() {
  let courses;
  try {
    courses = await fetchCoursesCached();
  } catch (error) {
    return `❌ Gagal ambil daftar matkul: ${error.message}`;
  }
  const lines = [`Daftar matkul (${courses.length}):`];
  for (const course of courses) {
    const code = String(course.kode);
    const cfg = getEffectiveConfig(code);
    lines.push(`${code} • ${course.nama} — ${course.hari || '-'} ${course.jam || ''} ${course.ruang || ''}`);
    lines.push(`   Auto: ${isCourseEnabled(code) ? 'AKTIF' : 'NONAKTIF'} • Preset: ${formatPreset(cfg.preset)} • Komentar: ${cfg.comment ? `"${cfg.comment}"` : '(kosong)'}`);
  }
  return lines.join('\n');
}

export function recentLog(limit = 10) {
  const lines = readRecentActivity(limit);
  if (!lines.length) return '(belum ada aktivitas)';
  return lines.map((line) => line.replace(/^\[([^\]]+)\]\s*/, (match, iso) => {
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? match : `[${formatTime(date)}] `;
  })).join('\n');
}
