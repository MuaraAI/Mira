import fs from 'node:fs';
import path from 'node:path';
import { config } from './config.js';
import { SLASH_COMMANDS } from './commands.js';
import {
  DEFAULT_PRESET,
  formatPreset,
  parsePreset,
} from './presets.js';
import {
  fetchCoursesCached,
  getLastCourses,
  manualAbsen,
  manualKuesioner,
  recentLog,
  runAutoCycle,
  runtimeInfo,
} from './service.js';
import {
  getEffectiveConfig,
  isCourseEnabled,
  logActivity,
  readRecentActivity,
  saveState,
  state,
} from './store.js';
import { formatTime } from './util.js';
import {
  buildCourseDetailView,
  buildCoursesView,
  buildHelpView,
  buildLogView,
  buildMainMenuView,
  buildMessageView,
  buildPresetView,
  buildResultView,
  textEmbeds,
  withNav,
} from './views.js';
import {
  viewJadwal,
  viewKuis,
  viewMateri,
  viewNilai,
  viewPresensi,
  viewRingkasan,
  viewStatus,
  viewTugas,
  viewUjian,
} from './pages.js';

const API_BASE = 'https://discord.com/api/v10';
const GATEWAY_INTENTS = 1 << 0; // GUILDS: cukup untuk INTERACTION_CREATE via Gateway.

const OWNER_IDS = new Set(config.discordOwnerIds);

let appId = config.discordApplicationId || '';
let dmChannels = new Map();
let commandsRegistered = false;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function api(method, path, body, { timeoutMs = 30000 } = {}) {
  const url = path.startsWith('http') ? path : `${API_BASE}${path}`;
  let lastError;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    try {
      const headers = {
        Authorization: `Bot ${config.discordToken}`,
        'User-Agent': 'DiscordBot (https://github.com/MuaraAI/Mira, 1.0.0)',
      };
      const init = { method, headers, signal: AbortSignal.timeout(timeoutMs) };
      if (body !== undefined) {
        headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(body);
      }
      const response = await fetch(url, init);
      const text = await response.text();
      let json = null;
      try {
        json = text ? JSON.parse(text) : null;
      } catch {
        json = null;
      }
      if (response.status === 429) {
        const retryAfter = Number(json?.retry_after) || 1;
        await sleep(Math.min(5000, Math.ceil(retryAfter * 1000) + 100));
        continue;
      }
      if (response.status >= 500 && attempt < 3) {
        await sleep(400 * (attempt + 1));
        continue;
      }
      if (!response.ok) {
        throw new Error(`Discord ${method} ${path}: ${json?.message || `HTTP ${response.status}`}`);
      }
      return json;
    } catch (error) {
      lastError = error;
      const retryable = error instanceof TypeError || error.name === 'TimeoutError' || error.name === 'AbortError';
      if (!retryable || attempt === 3) throw error;
      await sleep(400 * (attempt + 1));
    }
  }
  throw lastError;
}

async function syncCommands(applicationId) {
  if (!applicationId || commandsRegistered) return;
  const path = config.discordGuildId
    ? `/applications/${applicationId}/guilds/${config.discordGuildId}/commands`
    : `/applications/${applicationId}/commands`;
  await api('PUT', path, SLASH_COMMANDS);
  commandsRegistered = true;
  logActivity(`DISCORD | slash command terdaftar (${config.discordGuildId ? `guild ${config.discordGuildId}` : 'global'})`);
}

function ownerIdOf(interaction) {
  return String(interaction.member?.user?.id || interaction.user?.id || '');
}


const PANEL_CHANNELS = [
  ['ringkasan', 'ringkasan'],
  ['jadwal', 'jadwal'],
  ['tugas', 'tugas'],
  ['presensi', 'presensi'],
  ['nilai', 'nilai'],
  ['kuis', 'kuis'],
  ['ujian', 'ujian'],
  ['materi', 'bahan-ajar'],
  ['auto', 'auto-absen'],
  ['log', 'log'],
];

const PANELS_PATH = path.join(config.dataDir, 'panels.json');
let panelState = loadPanelState();
let panelRefreshRunning = false;
let panelChannelsCache = null;
let panelChannelsCacheAt = 0;
let panelInterval = null;
let panelsStarted = false;

function loadPanelState() {
  try {
    if (!fs.existsSync(PANELS_PATH)) return {};
    const parsed = JSON.parse(fs.readFileSync(PANELS_PATH, 'utf8'));
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function savePanelState() {
  try {
    fs.mkdirSync(config.dataDir, { recursive: true });
    const tmp = `${PANELS_PATH}.tmp`;
    fs.writeFileSync(tmp, `${JSON.stringify(panelState, null, 2)}\n`);
    fs.renameSync(tmp, PANELS_PATH);
  } catch (error) {
    logActivity(`PANEL | gagal simpan state | ${error.message}`);
  }
}

async function panelChannels() {
  if (!config.discordGuildId) return new Map();
  if (panelChannelsCache && Date.now() - panelChannelsCacheAt < 60_000) return panelChannelsCache;
  const channels = await api('GET', `/guilds/${config.discordGuildId}/channels`);
  const map = new Map();
  for (const channel of channels || []) {
    if (channel.type === 0) map.set(String(channel.name || '').toLowerCase(), channel.id);
  }
  panelChannelsCache = map;
  panelChannelsCacheAt = Date.now();
  return map;
}

async function syncPanel(page, channelId) {
  const view = await handlePage(page);
  const payload = { embeds: view.embeds, components: view.components };
  let messageId = panelState[channelId];
  if (messageId) {
    try {
      await api('PATCH', `/channels/${channelId}/messages/${messageId}`, payload);
      return;
    } catch (error) {
      if (!/Unknown Message|10008|404/.test(error.message)) throw error;
      messageId = null;
    }
  }
  const message = await api('POST', `/channels/${channelId}/messages`, payload);
  panelState[channelId] = message.id;
  savePanelState();
  try {
    await api('PUT', `/channels/${channelId}/pins/${message.id}`);
  } catch {
    // Pin butuh Manage Messages; panel tetap jalan walau gagal di-pin.
  }
}

async function refreshPanels() {
  if (!config.discordGuildId || panelRefreshRunning) return;
  panelRefreshRunning = true;
  try {
    const channels = await panelChannels();
    for (const [page, channelName] of PANEL_CHANNELS) {
      const channelId = channels.get(channelName);
      if (!channelId) continue;
      try {
        await syncPanel(page, channelId);
      } catch (error) {
        logActivity(`PANEL | ${channelName} gagal | ${error.message}`);
      }
    }
  } catch (error) {
    logActivity(`PANEL | refresh gagal | ${error.message}`);
  } finally {
    panelRefreshRunning = false;
  }
}

function startPanels() {
  if (panelsStarted || !config.discordGuildId) return;
  panelsStarted = true;
  void refreshPanels();
  panelInterval = setInterval(() => {
    void refreshPanels();
  }, config.panelRefreshSec * 1000);
}

function isOwner(userId) {
  return OWNER_IDS.has(String(userId));
}

function optionValue(interaction, name) {
  const opt = (interaction.data?.options || []).find((item) => item.name === name);
  return opt?.value != null ? String(opt.value).trim() : '';
}

function helpText() {
  return [
    'Semua halaman punya tombol navigasi sendiri; /panel mengirim panel dashboard publik.',
    '/ringkasan, /jadwal, /tugas, /presensi, /nilai, /autoabsen - buka halaman langsung',
    '/status - status auto + kehadiran semua matkul',
    '/on, /off - nyalakan / matikan auto global',
    '/absen [kode/nama] - absen manual',
    '/kuesioner [kode/nama] - isi kuesioner gate manual',
    '/matkul - daftar matkul',
    '/preset <4-5 | all5 | all4 | f31=5,f32=4> - preset global',
    '/preset <kode> <preset|reset> - preset per matkul',
    '/komentar <teks> - komentar kuesioner global',
    '/komentar <kode> <teks|reset> - komentar per matkul',
    '/log - aktivitas terakhir',
    '',
    'Saat auto aktif, bot hanya cek presensi di sekitar jadwal kuliah (WIB),',
    'lewati matkul yang sudah absen hari ini, lalu lanjut ke jadwal berikutnya.',
    'Kalau sesi dibuka: kuesioner wajib diisi otomatis lalu presensi disubmit otomatis.',
  ].join('\n');
}

function courseFromToken(token) {
  const needle = String(token || '').toLowerCase();
  if (!needle) return null;
  return getLastCourses().find((course) => (
    String(course.kode).toLowerCase() === needle
    || String(course.id).toLowerCase() === needle
  )) || null;
}

async function ensureCourses() {
  if (getLastCourses().length) return true;
  try {
    await fetchCoursesCached();
    return true;
  } catch {
    return false;
  }
}

function setCourseEntry(code, patch) {
  const existing = state.courses[code] || {};
  const merged = { ...existing, ...patch };
  if (merged.preset === null) delete merged.preset;
  if (merged.comment === null) delete merged.comment;
  if (Object.keys(merged).length) state.courses[code] = merged;
  else delete state.courses[code];
}

async function buildMainMenu() {
  const loaded = await ensureCourses();
  const courses = getLastCourses();
  const enabled = courses.filter((course) => isCourseEnabled(course.kode)).length;
  const info = runtimeInfo();
  return withNav(buildMainMenuView({
    auto: state.auto,
    loaded,
    enabled,
    total: courses.length,
    globalPreset: state.global.preset,
    globalComment: state.global.comment,
    beforeMin: config.classWindowBeforeMin,
    afterMin: config.classWindowAfterMin,
    pollIntervalSec: config.pollIntervalSec,
    lastCycleAt: info.lastCycleAt,
    pauseUntilMs: info.pauseUntil,
    nowMs: Date.now(),
    formatPreset,
    formatTime,
  }), 'auto', 'refresh:auto');
}

async function buildCoursesMenu() {
  await ensureCourses();
  return withNav(buildCoursesView({
    courses: getLastCourses(),
    isCourseEnabled,
    getEffectiveConfig,
    formatPreset,
  }), 'auto', 'refresh:auto');
}

async function buildCourseDetail(code) {
  await ensureCourses();
  const course = getLastCourses().find((item) => String(item.kode) === String(code));
  const key = String(course?.kode || code);
  const enabled = isCourseEnabled(key);
  const cfg = getEffectiveConfig(key);
  const override = state.courses[key] || {};
  return withNav(buildCourseDetailView({
    course,
    enabled,
    cfg,
    presetSource: override.preset ? 'override' : 'global',
    commentSource: override.comment !== undefined ? 'override' : 'global',
    formatPreset,
    courseCode: key,
  }), 'auto', 'refresh:auto');
}

async function buildPresetMenu(scope, code = '') {
  await ensureCourses();
  if (scope === 'global') {
    return withNav(buildPresetView({ scope: 'global', currentPreset: state.global.preset, formatPreset }), 'auto', 'refresh:auto');
  }
  const course = getLastCourses().find((item) => String(item.kode) === String(code));
  return withNav(buildPresetView({
    scope: 'course',
    code,
    courseName: course?.nama || '',
    currentPreset: getEffectiveConfig(code).preset,
    formatPreset,
  }), 'auto', 'refresh:auto');
}

async function buildStatus() {
  return viewStatus();
}

function buildLog() {
  const lines = readRecentActivity(20);
  const text = lines.length
    ? lines.map((line) => line.replace(/^\[([^\]]+)\]\s*/, (match, iso) => {
      const date = new Date(iso);
      return Number.isNaN(date.getTime()) ? match : `[${formatTime(date)}] `;
    })).join('\n')
    : '(belum ada aktivitas)';
  return withNav(buildLogView(text), 'log', 'refresh:log');
}

async function handleAuto(args) {
  const value = args.toLowerCase();
  if (value === 'off') {
    state.auto = false;
    saveState();
    logActivity('AUTO | global NONAKTIF via Discord');
    return 'Auto absen global dimatikan.';
  }
  if (value === 'on' || value === '') {
    const changed = !state.auto;
    state.auto = true;
    saveState();
    logActivity('AUTO | global AKTIF via Discord');
    if (changed) {
      void runAutoCycle({ notify: notifyOwner }).catch((error) => logActivity(`ERROR | cycle | ${error.message}`));
    }
    return 'Auto absen global AKTIF.';
  }
  return 'Argumen tidak dikenal. Pakai: /on, /off, atau /menu.';
}

async function handlePreset(args) {
  await ensureCourses();
  if (!args) {
    const lines = [`Preset global: ${formatPreset(state.global.preset)}`, '', 'Override per matkul:'];
    const entries = Object.entries(state.courses).filter(([, value]) => value.preset);
    if (!entries.length) lines.push('(belum ada)');
    for (const [code, override] of entries) {
      const course = courseFromToken(code);
      lines.push(`${code}${course ? ` ${course.nama}` : ''}: ${formatPreset(override.preset)}`);
    }
    lines.push('', 'Contoh: /preset 4-5 | /preset 104 4-5 | /preset 104 reset');
    return lines.join('\n');
  }

  const tokens = args.split(/\s+/);
  const course = courseFromToken(tokens[0]);
  if (course) {
    const code = String(course.kode);
    const rest = tokens.slice(1).join(' ').trim();
    if (!rest) {
      const override = state.courses[code] || {};
      const effective = override.preset || state.global.preset;
      return `${code} ${course.nama}\nPreset efektif: ${formatPreset(effective)}${override.preset ? ' (override)' : ' (global)'}`;
    }
    if (rest.toLowerCase() === 'reset') {
      setCourseEntry(code, { preset: null });
      saveState();
      return `Override preset ${code} ${course.nama} dihapus (pakai preset global: ${formatPreset(state.global.preset)}).`;
    }
    try {
      const preset = parsePreset(rest);
      setCourseEntry(code, { preset });
      saveState();
      return `Preset ${code} ${course.nama} diset: ${formatPreset(preset)}`;
    } catch (error) {
      return `Error: ${error.message}`;
    }
  }

  if (args.toLowerCase() === 'reset') {
    state.global.preset = { ...DEFAULT_PRESET };
    saveState();
    return `Preset global direset ke ${formatPreset(state.global.preset)}.`;
  }
  try {
    const preset = parsePreset(args);
    state.global.preset = preset;
    saveState();
    return `Preset global diset: ${formatPreset(preset)}`;
  } catch (error) {
    return `Error: ${error.message}`;
  }
}

async function handleKomentar(args) {
  await ensureCourses();
  if (!args) {
    const lines = [
      `Komentar global: ${state.global.comment ? `"${state.global.comment}"` : '(kosong)'}`,
      '',
      'Override per matkul:',
    ];
    const entries = Object.entries(state.courses).filter(([, value]) => value.comment !== undefined);
    if (!entries.length) lines.push('(belum ada)');
    for (const [code, override] of entries) {
      const course = courseFromToken(code);
      lines.push(`${code}${course ? ` ${course.nama}` : ''}: ${override.comment ? `"${override.comment}"` : '(kosong)'}`);
    }
    lines.push('', 'Contoh: /komentar Mantap | /komentar 104 Sangat jelas | /komentar 104 reset');
    return lines.join('\n');
  }

  const firstSpace = args.search(/\s/);
  const firstToken = firstSpace === -1 ? args : args.slice(0, firstSpace);
  const course = courseFromToken(firstToken);
  if (course) {
    const code = String(course.kode);
    const rest = firstSpace === -1 ? '' : args.slice(firstSpace + 1).trim();
    if (!rest) {
      const override = state.courses[code] || {};
      const effective = override.comment !== undefined ? override.comment : state.global.comment;
      return `${code} ${course.nama}\nKomentar efektif: ${effective ? `"${effective}"` : '(kosong)'}${override.comment !== undefined ? ' (override)' : ' (global)'}`;
    }
    if (rest.toLowerCase() === 'reset') {
      setCourseEntry(code, { comment: null });
      saveState();
      return `Override komentar ${code} ${course.nama} dihapus.`;
    }
    const comment = rest.slice(0, 1000);
    setCourseEntry(code, { comment });
    saveState();
    return `Komentar ${code} ${course.nama} diset: "${comment}"`;
  }

  if (args.toLowerCase() === 'reset') {
    state.global.comment = '';
    saveState();
    return 'Komentar global dikosongkan.';
  }
  const comment = args.slice(0, 1000);
  state.global.comment = comment;
  saveState();
  return `Komentar global diset: "${comment}"`;
}

async function handlePage(page, arg = '') {
  switch (String(page || '').toLowerCase()) {
    case 'panel':
    case 'ringkasan':
      return viewRingkasan();
    case 'jadwal':
      return viewJadwal(arg);
    case 'tugas':
      return viewTugas(arg || 'all');
    case 'presensi':
      return viewPresensi();
    case 'nilai':
      return viewNilai();
    case 'kuis':
      return viewKuis();
    case 'ujian':
      return viewUjian();
    case 'materi':
    case 'bahan-ajar':
      return viewMateri();
    case 'auto':
    case 'autoabsen':
      return buildMainMenu();
    case 'log':
      return buildLog();
    case 'status':
      return viewStatus();
    default:
      return viewRingkasan();
  }
}

async function handleRefresh(customId) {
  const parts = customId.split(':');
  const page = parts[1] || 'ringkasan';
  const sub = parts.slice(2).join(':');
  return handlePage(page, sub);
}

async function handleCommand(interaction) {
  const name = String(interaction.data?.name || '').toLowerCase();
  switch (name) {
    case 'panel':
    case 'menu':
    case 'ringkasan':
      return viewRingkasan();
    case 'jadwal':
      return viewJadwal();
    case 'tugas':
      return viewTugas();
    case 'presensi':
      return viewPresensi();
    case 'nilai':
      return viewNilai();
    case 'kuis':
      return viewKuis();
    case 'ujian':
      return viewUjian();
    case 'materi':
      return viewMateri();
    case 'autoabsen':
      return buildMainMenu();
    case 'log':
      return buildLog();
    case 'status':
      return viewStatus();
    case 'help':
      return withNav(buildHelpView(helpText()), '');
    case 'on':
    case 'off':
      return withNav(buildMessageView('Auto Absen', await handleAuto(name === 'on' ? 'on' : 'off')), 'auto', 'refresh:auto');
    case 'auto':
      return withNav(buildMessageView('Auto Absen', await handleAuto(optionValue(interaction, 'args'))), 'auto', 'refresh:auto');
    case 'absen': {
      const target = optionValue(interaction, 'target');
      return withNav(buildResultView(await manualAbsen({ target }), { target }), 'auto', 'refresh:auto');
    }
    case 'kuesioner': {
      const target = optionValue(interaction, 'target');
      return withNav(buildResultView(await manualKuesioner({ target }), { target }), 'auto', 'refresh:auto');
    }
    case 'matkul':
    case 'courses':
      return buildCoursesMenu();
    case 'preset':
      return withNav(buildMessageView('Preset Kuesioner', await handlePreset(optionValue(interaction, 'args'))), 'auto', 'refresh:auto');
    case 'komentar':
      return withNav(buildMessageView('Komentar Kuesioner', await handleKomentar(optionValue(interaction, 'args'))), 'auto', 'refresh:auto');
    default:
      return withNav(buildMessageView('Tidak dikenal', `Perintah /${name} tidak dikenal. Buka /panel atau /help.`), '');
  }
}

async function handleComponent(interaction) {
  const customId = String(interaction.data?.custom_id || '');
  const values = interaction.data?.values || [];

  if (customId === 'page:nav') return handlePage(values[0] || 'ringkasan');
  if (customId.startsWith('page:')) {
    const parts = customId.split(':');
    if (customId === 'page:jadwal:day') return viewJadwal(values[0] || '');
    if (customId === 'page:tugas:filter') return viewTugas(values[0] || 'all');
    return handlePage(parts[1], parts.slice(2).join(':'));
  }
  if (customId.startsWith('refresh:')) {
    return handleRefresh(customId);
  }

  if (customId === 'auto:toggle') {
    state.auto = !state.auto;
    saveState();
    logActivity(`AUTO | global ${state.auto ? 'AKTIF' : 'NONAKTIF'} via tombol Discord`);
    const view = await buildMainMenu();
    if (state.auto) {
      void runAutoCycle({ notify: notifyOwner }).catch((error) => logActivity(`ERROR | cycle | ${error.message}`));
    }
    return view;
  }
  if (customId === 'menu:main') return viewRingkasan();
  if (customId === 'menu:status') return viewStatus();
  if (customId === 'menu:courses') return buildCoursesMenu();
  if (customId === 'menu:log') return buildLog();
  if (customId === 'menu:help') return withNav(buildHelpView(helpText()), '');
  if (customId === 'course:select') return buildCourseDetail(values[0] || '');
  if (customId.startsWith('course:')) return buildCourseDetail(customId.slice('course:'.length));

  if (customId.startsWith('togglecourse:')) {
    const code = customId.slice('togglecourse:'.length);
    const next = !isCourseEnabled(code);
    setCourseEntry(code, { auto: next });
    saveState();
    logActivity(`AUTO | matkul ${code} ${next ? 'AKTIF' : 'NONAKTIF'} via tombol Discord`);
    return buildCourseDetail(code);
  }

  if (customId === 'presetmenu:global') return buildPresetMenu('global');
  if (customId.startsWith('presetmenu:course:')) {
    return buildPresetMenu('course', customId.slice('presetmenu:course:'.length));
  }
  if (customId.startsWith('preset:')) {
    const parts = customId.split(':');
    const scope = parts[1];
    const rawValue = scope === 'global' ? parts[2] : parts.slice(3).join(':');
    const code = scope === 'global' ? '' : parts[2];
    let message;
    if (rawValue === 'reset') {
      if (scope === 'global') {
        state.global.preset = { ...DEFAULT_PRESET };
        message = `Preset global direset ke ${formatPreset(state.global.preset)}`;
      } else {
        setCourseEntry(code, { preset: null });
        message = `Override preset ${code} dihapus`;
      }
      saveState();
    } else {
      try {
        const preset = parsePreset(rawValue);
        if (scope === 'global') state.global.preset = preset;
        else setCourseEntry(code, { preset });
        saveState();
        message = `Preset ${scope === 'global' ? 'global' : `matkul ${code}`}: ${formatPreset(preset)}`;
      } catch (error) {
        message = `Error: ${error.message}`;
      }
    }
    logActivity(`PRESET | ${scope === 'global' ? 'global' : `matkul ${code}`} | ${rawValue} | ${message}`);
    const view = scope === 'global'
      ? await buildPresetMenu('global')
      : await buildPresetMenu('course', code);
    view.embeds = [{ ...view.embeds[0], footer: { text: message } }];
    return view;
  }

  if (customId === 'presensi:absen') {
    return withNav(buildResultView(await manualAbsen({}), {}), 'presensi', 'refresh:presensi');
  }
  if (customId === 'presensi:kuesioner') {
    return withNav(buildResultView(await manualKuesioner({}), {}), 'presensi', 'refresh:presensi');
  }
  if (customId === 'act:absen' || customId.startsWith('act:absen:')) {
    const target = customId.startsWith('act:absen:') ? customId.slice('act:absen:'.length) : '';
    const result = await manualAbsen({ target: target || undefined });
    return withNav(buildResultView(result, { target }), 'auto', 'refresh:auto');
  }
  if (customId === 'act:kuesioner' || customId.startsWith('act:kuesioner:')) {
    const target = customId.startsWith('act:kuesioner:') ? customId.slice('act:kuesioner:'.length) : '';
    const result = await manualKuesioner({ target: target || undefined });
    return withNav(buildResultView(result, { target }), 'auto', 'refresh:auto');
  }
  return withNav(buildMessageView('Tidak dikenal', `Aksi ${customId} tidak dikenal.`), '');
}

async function interactionCallback(interaction, payload) {
  await api('POST', `/interactions/${interaction.id}/${interaction.token}/callback`, payload);
}

async function editOriginal(interaction, view) {
  const applicationId = interaction.application_id || appId;
  const payload = {
    embeds: view.embeds || textEmbeds('Auto Absen', view.text || '(kosong)', 0x0369a1),
    components: view.components || [],
  };
  await api('PATCH', `/webhooks/${applicationId}/${interaction.token}/messages/@original`, payload);
}

async function handleInteraction(interaction) {
  try {
    const owner = isOwner(ownerIdOf(interaction));
    const isComponent = interaction.type === 3;

    if (!owner) {
      await interactionCallback(interaction, {
        type: 4,
        data: { content: 'Akses ditolak. Bot ini hanya untuk owner.', flags: 64 },
      });
      return;
    }

    if (isComponent) {
      await interactionCallback(interaction, { type: 6 });
      try {
        const view = await handleComponent(interaction);
        await editOriginal(interaction, view);
      } catch (error) {
        logActivity(`ERROR | komponen ${interaction.data?.custom_id || '?'} | ${error.stack || error.message}`);
        await editOriginal(interaction, withNav(buildMessageView('Error', `Terjadi kesalahan: ${error.message}`, 0xbe123c), ''));
      }
      return;
    }

    // Slash command: ack dalam 3 detik, kerja berat (Mira API) menyusul lalu edit original.
    const commandName = String(interaction.data?.name || '').toLowerCase();
    const publicPanel = commandName === 'panel' || commandName === 'menu';
    await interactionCallback(interaction, { type: 5, data: { flags: publicPanel ? 0 : 64 } });
    try {
      const view = await handleCommand(interaction);
      await editOriginal(interaction, view);
    } catch (error) {
      logActivity(`ERROR | command /${interaction.data?.name || '?'} | ${error.stack || error.message}`);
      await editOriginal(interaction, withNav(buildMessageView('Error', `Terjadi kesalahan: ${error.message}`, 0xbe123c), ''));
    }
  } catch (error) {
    logActivity(`DISCORD | interaction gagal | ${error.stack || error.message}`);
  }
}

export async function notifyOwner(text) {
  const embeds = textEmbeds('Auto Absen MyBest', text, 0x0f766e);
  try {
    if (config.discordNotifyChannelId) {
      await api('POST', `/channels/${config.discordNotifyChannelId}/messages`, { embeds });
      return;
    }
    const ownerId = config.discordOwnerIds[0];
    if (!ownerId) return;
    let channelId = dmChannels.get(ownerId);
    if (!channelId) {
      const channel = await api('POST', '/users/@me/channels', { recipient_id: ownerId });
      channelId = channel.id;
      dmChannels.set(ownerId, channelId);
    }
    await api('POST', `/channels/${channelId}/messages`, { embeds });
  } catch (error) {
    dmChannels.clear();
    logActivity(`DISCORD | notify GAGAL | ${error.message}`);
  }
}

export async function startDiscordBot() {
  const gateway = await api('GET', '/gateway/bot');
  const gatewayUrl = String(gateway.url || '').replace(/\/+$/, '');
  const baseUrl = `${gatewayUrl}/?v=10&encoding=json`;
  let ws;
  let seq = null;
  let sessionId = null;
  let resumeUrl = gatewayUrl;
  let heartbeatTimer = null;
  let heartbeatStartTimer = null;
  let heartbeatAcked = true;
  let reconnectAttempts = 0;
  let stopped = false;

  function clearHeartbeat() {
    if (heartbeatStartTimer) {
      clearTimeout(heartbeatStartTimer);
      heartbeatStartTimer = null;
    }
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
  }

  function send(payload) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return true;
    }
    return false;
  }

  function scheduleReconnect() {
    if (stopped) return;
    clearHeartbeat();
    const delay = Math.min(30000, 1000 * 2 ** Math.min(reconnectAttempts, 5)) + Math.floor(Math.random() * 500);
    reconnectAttempts += 1;
    setTimeout(connect, delay);
  }

  function connect() {
    if (stopped) return;
    const useResume = Boolean(sessionId);
    const cleanResumeUrl = String(resumeUrl || gatewayUrl).replace(/\/+$/, '');
    const url = useResume
      ? `${cleanResumeUrl}/?v=10&encoding=json`
      : baseUrl;
    ws = new WebSocket(url);

    ws.onopen = () => {
      logActivity(`DISCORD | gateway terhubung (${useResume ? 'resume' : 'identify'})`);
    };

    ws.onmessage = (event) => {
      let payload;
      try {
        payload = JSON.parse(String(event.data));
      } catch {
        return;
      }
      const { op, d, s } = payload;
      if (s !== null && s !== undefined) seq = s;

      if (op === 10) {
        const interval = d.heartbeat_interval;
        heartbeatAcked = true;
        const jitter = Math.floor(Math.random() * interval);
        heartbeatStartTimer = setTimeout(() => {
          heartbeatStartTimer = null;
          if (heartbeatTimer || stopped) return;
          heartbeatTimer = setInterval(() => {
            if (!heartbeatAcked) {
              logActivity('DISCORD | heartbeat tidak di-ACK, reconnect');
              try { ws.close(); } catch {}
              return;
            }
            heartbeatAcked = false;
            send({ op: 1, d: seq });
          }, interval);
        }, jitter);
        if (useResume) {
          send({ op: 6, d: { token: config.discordToken, session_id: sessionId, seq } });
        } else {
          send({
            op: 2,
            d: {
              token: config.discordToken,
              intents: GATEWAY_INTENTS,
              properties: { os: process.platform, browser: 'mira', device: 'mira-discord-auto-absen' },
            },
          });
        }
        return;
      }

      if (op === 11) {
        heartbeatAcked = true;
        return;
      }

      if (op === 1) {
        send({ op: 1, d: seq });
        return;
      }

      if (op === 7) {
        logActivity('DISCORD | gateway minta reconnect');
        try { ws.close(); } catch {}
        return;
      }

      if (op === 9) {
        logActivity('DISCORD | invalid session, reconnect');
        if (!d) {
          sessionId = null;
          seq = null;
        }
        try { ws.close(); } catch {}
        return;
      }

      if (op === 0 && d) {
        if (payload.t === 'READY') {
          sessionId = d.session_id;
          resumeUrl = d.resume_gateway_url || gatewayUrl;
          appId = d.application?.id || appId;
          reconnectAttempts = 0;
          logActivity(`DISCORD | READY sebagai ${d.user?.username || 'bot'} (app ${appId})`);
          void syncCommands(appId).catch((error) => logActivity(`DISCORD | register command GAGAL | ${error.message}`));
          startPanels();
        } else if (payload.t === 'RESUMED') {
          reconnectAttempts = 0;
          logActivity('DISCORD | session RESUMED');
        } else if (payload.t === 'INTERACTION_CREATE') {
          void handleInteraction(d);
        }
      }
    };

    ws.onclose = () => {
      clearHeartbeat();
      if (!stopped) {
        logActivity('DISCORD | gateway tertutup, reconnect');
        scheduleReconnect();
      }
    };

    ws.onerror = (event) => {
      logActivity(`DISCORD | gateway error | ${event?.message || 'unknown'}`);
    };
  }

  connect();
  return {
    stop() {
      stopped = true;
      clearHeartbeat();
      if (panelInterval) {
        clearInterval(panelInterval);
        panelInterval = null;
      }
      try { ws?.close(); } catch {}
    },
  };
}
