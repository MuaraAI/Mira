import { config } from './config.js';
import * as mira from './mira.js';
import { formatPreset } from './presets.js';
import { DAY_NAMES, wibParts, parseTimeMinutes } from './schedule.js';
import { isCourseEnabled, state } from './store.js';
import { mapLimit } from './util.js';
import {
  COLORS,
  actionRow,
  buildStatusView,
  button,
  textEmbeds,
  withNav,
} from './views.js';

const DAYS = ['senin', 'selasa', 'rabu', 'kamis', 'jumat', 'sabtu', 'minggu'];

function cap(text) {
  const value = String(text || '');
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : value;
}

function formatShortDate(date) {
  if (!date) return '-';
  try {
    return new Intl.DateTimeFormat('id-ID', {
      timeZone: config.timezone,
      weekday: 'short',
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    }).format(date);
  } catch {
    return date.toISOString();
  }
}

function parseDeadline(value) {
  if (!value) return null;
  const text = String(value).trim();
  let m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::\d{2})?)?/.exec(text);
  if (m) {
    return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +(m[4] ?? 23) - 7, +(m[5] ?? 59)));
  }
  m = /^(\d{1,2})[-/](\d{1,2})[-/](\d{4})(?:\s+(\d{1,2}):(\d{2}))?/.exec(text);
  if (m) {
    return new Date(Date.UTC(+m[3], +m[2] - 1, +m[1], +(m[4] ?? 23) - 7, +(m[5] ?? 59)));
  }
  const parsed = new Date(text);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function deadlineLabel(value) {
  const date = parseDeadline(value);
  if (!date) return value ? String(value) : '-';
  const diff = date.getTime() - Date.now();
  const base = formatShortDate(date);
  if (diff < 0) return `${base} (lewat batas)`;
  const hours = Math.floor(diff / 3_600_000);
  if (hours < 24) return `${base} (${hours < 1 ? 'kurang dari 1 jam' : `sisa ${hours} jam`})`;
  return `${base} (sisa ${Math.floor(hours / 24)} hari)`;
}

const norm = (value) => String(value ?? '').toLowerCase().replace(/\s+/g, ' ').trim();

function isSameTask(a, b) {
  if (norm(a.judul) !== norm(b.judul)) return false;
  const courseA = norm(a.mata_kuliah) || norm(a.kode);
  const courseB = norm(b.mata_kuliah) || norm(b.kode);
  if (!courseA || !courseB) return true;
  return courseA === courseB || (norm(a.kode) !== '' && norm(a.kode) === norm(b.kode));
}

function findSubmission(task, submissions) {
  return submissions.find((item) => isSameTask(task, item));
}

function tokenOf(course) {
  return course?.tokens?.absen || course?.token_absen || null;
}

function courseLine(course) {
  const parts = [`${course.kode || '-'} - ${course.nama || '-'}`];
  const schedule = `${course.hari || '-'} ${course.jam || ''}`.trim();
  const detail = [schedule, course.ruang || '', course.sks ? `${course.sks} SKS` : ''].filter(Boolean).join(' · ');
  return `• ${parts.join('')}${detail ? `\n  ${detail}` : ''}`;
}

function courseNameMap(courses) {
  return new Map((courses || []).filter((course) => course.kode).map((course) => [String(course.kode), course.nama || '']));
}

async function fetchCourses() {
  const courses = await mira.get('/v1/elearning/courses');
  return Array.isArray(courses) ? courses : [];
}

export async function viewRingkasan() {
  const today = wibParts();
  const todayName = DAY_NAMES[today.dayIndex];
  const [profileRes, coursesRes, assignmentsRes] = await Promise.allSettled([
    mira.get('/v1/elearning/profile'),
    fetchCourses(),
    mira.get('/v1/elearning/assignments'),
  ]);
  const profile = profileRes.status === 'fulfilled' ? profileRes.value : null;
  const courses = coursesRes.status === 'fulfilled' ? coursesRes.value : [];
  const assignments = assignmentsRes.status === 'fulfilled' ? assignmentsRes.value : {};
  const tasks = Array.isArray(assignments?.tasks) ? assignments.tasks : [];
  const submissions = Array.isArray(assignments?.submissions) ? assignments.submissions : [];
  const names = courseNameMap(courses);
  const enrichedTasks = tasks.map((task) => ({
    ...task,
    mata_kuliah: task.mata_kuliah || names.get(String(task.kode)) || task.kode || '-',
  }));
  const pending = enrichedTasks
    .filter((task) => !findSubmission(task, submissions))
    .sort((a, b) => (parseDeadline(a.selesai)?.getTime() ?? Infinity) - (parseDeadline(b.selesai)?.getTime() ?? Infinity));
  const todayCourses = courses
    .filter((course) => norm(course.hari) === todayName)
    .sort((a, b) => (parseTimeMinutes(a.jam?.split(/[-–—]/)[0]) ?? 9999) - (parseTimeMinutes(b.jam?.split(/[-–—]/)[0]) ?? 9999));

  const fields = [];
  fields.push({
    name: `Kelas hari ini (${cap(todayName)})`,
    value: todayCourses.length
      ? todayCourses.slice(0, 5).map(courseLine).join('\n').slice(0, 1024)
      : 'Tidak ada kelas hari ini.',
  });
  fields.push({
    name: `Tugas belum dikumpulkan (${pending.length})`,
    value: pending.length
      ? pending.slice(0, 4).map((task) => `• ${task.kode || '-'} ${task.mata_kuliah || '-'}\n  ${task.judul}\n  ${deadlineLabel(task.selesai)}`).join('\n').slice(0, 1024)
      : 'Semua tugas sudah dikumpulkan.',
  });
  const enabledCourses = courses.filter((course) => isCourseEnabled(course.kode)).length;
  fields.push({
    name: 'Auto Absen',
    value: [
      `Auto global: ${state.auto ? 'AKTIF' : 'NONAKTIF'}`,
      `Matkul aktif: ${courses.length ? `${enabledCourses}/${courses.length}` : '-'}`,
      `Preset global: ${formatPreset(state.global.preset)}`,
    ].join(' · '),
  });
  if (coursesRes.status === 'rejected') fields.push({ name: 'Catatan', value: `Gagal ambil jadwal: ${coursesRes.reason?.message || coursesRes.reason}` });
  if (assignmentsRes.status === 'rejected') fields.push({ name: 'Catatan', value: `Gagal ambil tugas: ${assignmentsRes.reason?.message || assignmentsRes.reason}` });

  const name = String(profile?.nama || 'Mahasiswa').trim();
  return withNav({
    embeds: [{
      title: 'Ringkasan Hari Ini',
      description: `Halo, ${name}. Data diambil langsung dari Mira pada ${formatShortDate(new Date())} WIB.`,
      color: COLORS.ink,
      fields,
      footer: { text: 'Pilih halaman lewat tombol di bawah. Data di-refresh otomatis tiap halaman dibuka.' },
    }],
  }, 'ringkasan', 'refresh:ringkasan');
}

export async function viewJadwal(selectedDay = '') {
  const todayName = DAY_NAMES[wibParts().dayIndex];
  const day = DAYS.includes(norm(selectedDay)) ? norm(selectedDay) : todayName;
  const courses = await fetchCourses();
  const list = courses
    .filter((course) => norm(course.hari) === day)
    .sort((a, b) => (parseTimeMinutes(a.jam?.split(/[-–—]/)[0]) ?? 9999) - (parseTimeMinutes(b.jam?.split(/[-–—]/)[0]) ?? 9999));
  const text = list.length
    ? list.map(courseLine).join('\n')
    : `Tidak ada jadwal kuliah hari ${cap(day)}.`;
  const options = DAYS.map((item) => ({
    label: cap(item) + (item === todayName ? ' (hari ini)' : ''),
    value: item,
    default: item === day,
  }));
  const rows = [
    {
      type: 1,
      components: [{
        type: 3,
        custom_id: 'page:jadwal:day',
        placeholder: 'Pilih hari jadwal',
        min_values: 1,
        max_values: 1,
        options,
      }],
    },
  ];
  return withNav({
    embeds: textEmbeds(`Jadwal Kuliah - ${cap(day)}`, text, COLORS.accent),
    components: rows,
  }, 'jadwal', `refresh:jadwal:${day}`);
}

export async function viewTugas(filter = 'all') {
  const [courses, assignments] = await Promise.all([
    fetchCourses().catch(() => []),
    mira.get('/v1/elearning/assignments'),
  ]);
  const tasks = Array.isArray(assignments?.tasks) ? assignments.tasks : [];
  const submissions = Array.isArray(assignments?.submissions) ? assignments.submissions : [];
  const names = courseNameMap(courses);
  const enriched = tasks.map((task) => ({
    ...task,
    mata_kuliah: task.mata_kuliah || names.get(String(task.kode)) || task.kode || '-',
  }));
  const courseOptions = [];
  const seen = new Set();
  for (const task of enriched) {
    const code = String(task.kode || '');
    if (!code || seen.has(code)) continue;
    seen.add(code);
    courseOptions.push({ code, name: task.mata_kuliah || code });
  }
  const activeFilter = filter !== 'all' && seen.has(String(filter)) ? String(filter) : 'all';
  const filtered = activeFilter === 'all' ? enriched : enriched.filter((task) => String(task.kode) === activeFilter);
  const pending = filtered
    .filter((task) => !findSubmission(task, submissions))
    .sort((a, b) => (parseDeadline(a.selesai)?.getTime() ?? Infinity) - (parseDeadline(b.selesai)?.getTime() ?? Infinity));
  const done = filtered.filter((task) => findSubmission(task, submissions));

  const lines = [
    `Belum dikumpulkan: ${pending.length} · Sudah dikumpulkan: ${done.length}`,
    '',
  ];
  if (pending.length) {
    lines.push('BELUM DIKUMPULKAN');
    for (const task of pending.slice(0, 12)) {
      lines.push(`• ${task.kode || '-'} · ${task.mata_kuliah || '-'}`);
      lines.push(`  ${task.judul}`);
      if (task.pertemuan) lines.push(`  Pertemuan ${task.pertemuan}`);
      lines.push(`  Deadline: ${deadlineLabel(task.selesai)}`);
    }
  }
  if (done.length) {
    if (pending.length) lines.push('');
    lines.push('SUDAH DIKUMPULKAN');
    for (const task of done.slice(0, 5)) {
      lines.push(`• ${task.kode || '-'} · ${task.mata_kuliah || '-'} - ${task.judul}`);
    }
  }
  if (!enriched.length) lines.push('Belum ada tugas dari MyBest.');

  const options = [
    { label: 'Semua mata kuliah', value: 'all', default: activeFilter === 'all' },
    ...courseOptions.slice(0, 24).map((course) => ({
      label: `${course.code} - ${course.name}`.slice(0, 100),
      value: course.code.slice(0, 100),
      default: activeFilter === course.code,
    })),
  ];
  const rows = courseOptions.length
    ? [{
      type: 1,
      components: [{
        type: 3,
        custom_id: 'page:tugas:filter',
        placeholder: 'Filter mata kuliah',
        min_values: 1,
        max_values: 1,
        options,
      }],
    }]
    : [];
  return withNav({
    embeds: textEmbeds('Tugas & Deadline', lines.join('\n'), pending.length ? COLORS.warning : COLORS.success),
    components: rows,
  }, 'tugas', `refresh:tugas:${activeFilter}`);
}

export async function viewPresensi() {
  const courses = await fetchCourses();
  const results = await mapLimit(courses, 3, async (course) => {
    const token = tokenOf(course);
    if (!token) return { course, error: 'token absen tidak tersedia' };
    try {
      const presence = await mira.get('/v1/elearning/presence', { token });
      return { course, presence };
    } catch (error) {
      return { course, error: error.message };
    }
  });

  const todayIdx = wibParts().dayIndex;
  const relativeDay = (course) => {
    const idx = DAY_NAMES.indexOf(norm(course.hari));
    return idx === -1 ? 7 : (idx - todayIdx + 7) % 7;
  };
  const sorted = [...results].sort((a, b) => (
    relativeDay(a.course) - relativeDay(b.course)
    || (parseTimeMinutes(a.course.jam?.split(/[-–—]/)[0]) ?? 9999) - (parseTimeMinutes(b.course.jam?.split(/[-–—]/)[0]) ?? 9999)
  ));

  const presentCount = results.filter((item) => item.presence?.present_today).length;
  const openCount = results.filter((item) => !item.presence?.present_today && item.presence?.can_submit).length;
  const gateCount = results.filter((item) => !item.presence?.present_today && item.presence?.questionnaire_required).length;
  const summary = results.length
    ? `**${presentCount}/${results.length}** sudah absen hari ini · **${openCount}** sesi dibuka · **${gateCount}** wajib kuesioner`
    : 'Daftar matkul kosong.';

  const fields = sorted.slice(0, 25).map(({ course, presence, error }) => {
    let status;
    if (error) status = `Error: ${error}`;
    else if (presence?.present_today) status = 'Sudah absen';
    else if (presence?.questionnaire_required) status = 'Wajib kuesioner';
    else if (presence?.can_submit) status = 'Sesi absen dibuka';
    else status = cap(presence?.status_sesi || 'Belum mulai');

    const schedule = `${cap(course.hari || '-')} ${course.jam || ''}`.trim();
    const meta = [schedule, course.ruang || ''].filter(Boolean).join(' · ');
    const lines = [meta || 'Jadwal belum tersedia', `${status}${presence?.total_kehadiran != null ? ` · Hadir ${presence.total_kehadiran}` : ''}`];
    return {
      name: `${course.kode || '-'} · ${course.nama || '-'}`.slice(0, 256),
      value: lines.join('\n').slice(0, 1024),
      inline: true,
    };
  });

  const embed = {
    title: 'Presensi Kehadiran',
    description: summary,
    color: COLORS.accent,
    fields,
    footer: { text: `Diperbarui ${formatShortDate(new Date())} WIB · klik Refresh untuk ambil status terbaru` },
  };
  const controls = actionRow([
    button('Absen Sekarang', 'presensi:absen', 1),
    button('Isi Kuesioner', 'presensi:kuesioner'),
  ]);
  return withNav({
    embeds: [embed],
    components: [controls],
  }, 'presensi', 'refresh:presensi');
}

function gradeValue(value) {
  if (value === null || value === undefined || value === '' || value === '-') return null;
  const num = typeof value === 'number' ? value : Number(String(value).replace(',', '.'));
  return Number.isFinite(num) && num > 0 ? num : null;
}

export async function viewNilai() {
  const data = await mira.get('/v1/elearning/grades');
  const perPertemuan = Array.isArray(data?.per_pertemuan) ? data.per_pertemuan : [];
  const items = perPertemuan.flatMap((pert) => (pert.items || []).map((item) => ({ ...item, pertemuan: item.pertemuan || pert.pertemuan })));
  const graded = items.map((item) => gradeValue(item.nilai)).filter((value) => value !== null);
  const total = items.length;
  const sudah = graded.length;
  const belum = total - sudah;
  const avg = sudah ? graded.reduce((sum, value) => sum + value, 0) / sudah : null;
  const max = sudah ? Math.max(...graded) : null;
  const min = sudah ? Math.min(...graded) : null;

  const perMatkul = new Map();
  for (const item of items) {
    const value = gradeValue(item.nilai);
    if (value === null) continue;
    const code = String(item.kode || '-');
    const current = perMatkul.get(code) || { total: 0, sum: 0 };
    current.total += 1;
    current.sum += value;
    perMatkul.set(code, current);
  }

  const lines = [
    `Total tugas: ${total} · Sudah dinilai: ${sudah} · Belum dinilai: ${belum}`,
    `Rata-rata: ${avg != null ? avg.toFixed(1) : '-'} · Tertinggi: ${max != null ? max.toFixed(1) : '-'} · Terendah: ${min != null ? min.toFixed(1) : '-'}`,
  ];
  if (perMatkul.size) {
    lines.push('', 'Rata-rata per mata kuliah:');
    for (const [code, value] of [...perMatkul.entries()].sort((a, b) => b[1].sum / b[1].total - a[1].sum / a[1].total)) {
      lines.push(`• ${code}: ${(value.sum / value.total).toFixed(1)} (${value.total} tugas dinilai)`);
    }
  }
  if (items.length) {
    lines.push('', 'Nilai terbaru:');
    for (const item of items.slice(-8).reverse()) {
      const value = gradeValue(item.nilai);
      lines.push(`• ${item.kode || '-'} - ${item.judul || 'Tugas'}: ${value != null ? value : 'menunggu penilaian'}`);
    }
  } else {
    lines.push('', 'Belum ada data nilai tugas.');
  }
  return withNav({
    embeds: textEmbeds('Nilai & Rekap Tugas', lines.join('\n'), COLORS.accent),
  }, 'nilai', 'refresh:nilai');
}

export async function viewKuis() {
  const data = await mira.get('/v1/elearning/quiz');
  const items = Array.isArray(data) ? data : [];
  const lines = [];
  if (!items.length) {
    lines.push('Tidak ada jadwal kuis aktif saat ini.');
  } else {
    lines.push(`Kuis aktif: ${items.length}`);
    for (const item of items.slice(0, 15)) {
      lines.push(`• ${item.kode_mtk || '-'} ${item.paket || 'Kuis'}${item.dosen ? ` · ${item.dosen}` : ''}`);
      const periode = [item.ujian_mulai, item.ujian_selesai].filter(Boolean).join(' s/d ');
      if (periode) lines.push(`  Periode: ${periode}`);
      if (item.waktu) lines.push(`  Waktu: ${item.waktu}`);
      if (item.status || item.status_aksi) lines.push(`  Status: ${item.status || item.status_aksi}`);
    }
  }
  return withNav({
    embeds: textEmbeds('Kuis Perkuliahan', lines.join('\n'), COLORS.accent),
  }, 'kuis', 'refresh:kuis');
}

export async function viewUjian() {
  const [dashRes, utsRes] = await Promise.allSettled([
    mira.get('/v1/elearning/exams/dashboard'),
    mira.get('/v1/elearning/exams/uts'),
  ]);
  const dash = dashRes.status === 'fulfilled' ? dashRes.value : null;
  const uts = utsRes.status === 'fulfilled' ? utsRes.value : null;
  const lines = [];

  const today = Array.isArray(dash?.today_exams) ? dash.today_exams : [];
  lines.push(`Ujian hari ini: ${today.length}`);
  for (const exam of today.slice(0, 8)) {
    lines.push(`• ${exam.mata_kuliah || exam.kode_mtk || '-'}${exam.jam_mulai ? ` · ${exam.jam_mulai}${exam.jam_selesai ? `-${exam.jam_selesai}` : ''}` : ''}${exam.no_ruang ? ` · ${exam.no_ruang}` : ''}`);
  }

  const types = Array.isArray(dash?.types) ? dash.types : [];
  if (types.length) {
    lines.push('', 'Jenis ujian tersedia:');
    lines.push(types.map((type) => `• ${type.label || type.key}${type.description ? ` - ${type.description}` : ''}`).join('\n'));
  }

  const exams = Array.isArray(uts?.exams) ? uts.exams : [];
  if (exams.length) {
    lines.push('', `Jadwal UTS (${exams.length} ujian):`);
    for (const exam of exams.slice(0, 12)) {
      lines.push(`• ${exam.mata_kuliah || exam.kode_mtk || '-'}`);
      const when = [exam.hari || exam.tanggal_ujian, exam.jam_mulai ? `${exam.jam_mulai}${exam.jam_selesai ? `-${exam.jam_selesai}` : ''}` : exam.waktu]
        .filter(Boolean)
        .join(' · ');
      if (when) lines.push(`  ${when}`);
      const meta = [exam.no_ruang ? `Ruang ${exam.no_ruang}` : '', exam.status || ''].filter(Boolean).join(' · ');
      if (meta) lines.push(`  ${meta}`);
    }
  } else if (dashRes.status === 'rejected' && utsRes.status === 'rejected') {
    lines.push('', `Gagal ambil data ujian: ${dashRes.reason?.message || utsRes.reason?.message || '-'}`);
  }

  return withNav({
    embeds: textEmbeds('Ujian Online', lines.join('\n'), COLORS.accent),
  }, 'ujian', 'refresh:ujian');
}

export async function viewMateri() {
  const courses = await fetchCourses();
  const results = await mapLimit(courses, 3, async (course) => {
    const token = course?.tokens?.learning || course?.token_learning || null;
    if (!token) return { course, items: [], missing: true };
    try {
      const items = await mira.get('/v1/elearning/materials', { token });
      return { course, items: Array.isArray(items) ? items : [] };
    } catch (error) {
      return { course, error: error.message };
    }
  });
  const lines = [];
  for (const result of results) {
    const { course, items, error, missing } = result;
    lines.push(`• ${course.kode || '-'} - ${course.nama || '-'}`);
    if (missing) {
      lines.push('  Token bahan ajar tidak tersedia.');
    } else if (error) {
      lines.push(`  Gagal ambil bahan ajar: ${error}`);
    } else if (!items.length) {
      lines.push('  Belum ada bahan ajar.');
    } else {
      lines.push(`  ${items.length} berkas tersedia:`);
      for (const item of items.slice(0, 4)) {
        lines.push(`  - ${item.judul || item.file_name || 'Berkas'}${item.kategori ? ` (${item.kategori})` : ''}`);
      }
    }
  }
  if (!results.length) lines.push('Daftar matkul kosong.');
  return withNav({
    embeds: textEmbeds('Bahan Ajar', lines.join('\n'), COLORS.accent),
  }, 'materi', 'refresh:materi');
}

export function viewAbsenResults(payload, activePage = 'presensi') {
  if (payload?.error) {
    return withNav({ embeds: [{ title: 'Hasil Auto Absen', description: payload.error, color: COLORS.danger }] }, activePage, `refresh:${activePage}`);
  }
  const results = Array.isArray(payload?.results) ? payload.results : [];
  let submitted = 0;
  let already = 0;
  let noSession = 0;
  let failed = 0;
  const fields = results.slice(0, 25).map((result) => {
    let value;
    if (result.error) {
      value = `Gagal: ${result.error.message || result.error}`;
      failed += 1;
    } else if (result.outcome === 'no_token') {
      value = 'Token absen tidak tersedia';
      failed += 1;
    } else if (result.already) {
      value = 'Sudah absen hari ini';
      already += 1;
    } else {
      const presenceStep = (result.steps || []).find((step) => step.type === 'presence');
      if (presenceStep?.ok) {
        value = `Baru diabsen · ${presenceStep.status || 'Hadir'}`;
        submitted += 1;
      } else if (presenceStep && !presenceStep.ok) {
        value = `Gagal absen: ${presenceStep.message}`;
        failed += 1;
      } else {
        const qStep = (result.steps || []).find((step) => step.type === 'questionnaire');
        if (qStep?.ok) value = 'Kuesioner terkirim · menunggu sesi absen';
        else if (qStep && !qStep.ok) value = `Kuesioner gagal: ${qStep.message}`;
        else value = `Belum ada sesi${result.presence?.status_sesi ? ` · ${cap(result.presence.status_sesi)}` : ''}`;
        noSession += 1;
      }
    }
    return {
      name: `${result.code || '-'} · ${result.name || '-'}`.slice(0, 256),
      value: value.slice(0, 1024),
      inline: results.length > 1,
    };
  });
  const description = `**${submitted}** baru diabsen · **${already}** sudah absen · **${noSession}** belum ada sesi${failed ? ` · **${failed}** gagal` : ''}`;
  return withNav({
    embeds: [{
      title: 'Hasil Auto Absen',
      description,
      color: failed ? COLORS.warning : submitted ? COLORS.success : COLORS.accent,
      fields,
    }],
  }, activePage, `refresh:${activePage}`);
}

export function viewKuesionerResults(payload, activePage = 'presensi') {
  if (payload?.error) {
    return withNav({ embeds: [{ title: 'Hasil Isi Kuesioner', description: payload.error, color: COLORS.danger }] }, activePage, `refresh:${activePage}`);
  }
  const results = Array.isArray(payload?.results) ? payload.results : [];
  let sent = 0;
  let skipped = 0;
  let failed = 0;
  const fields = results.slice(0, 25).map((result) => {
    let value;
    if (result.error) {
      value = `Gagal: ${result.error}`;
      failed += 1;
    } else if (result.skipped) {
      value = `Tidak wajib · ${result.status}`;
      skipped += 1;
    } else if (result.qr?.ok) {
      value = `Terkirim (${result.qr.count}/${result.qr.total} jawaban)`;
      sent += 1;
    } else {
      value = `Gagal: ${result.qr?.message || 'kuesioner ditolak'}`;
      failed += 1;
    }
    return {
      name: `${result.code || '-'} · ${result.name || '-'}`.slice(0, 256),
      value: value.slice(0, 1024),
      inline: results.length > 1,
    };
  });
  const description = `**${sent}** kuesioner terkirim · **${skipped}** tidak wajib${failed ? ` · **${failed}** gagal` : ''}`;
  return withNav({
    embeds: [{
      title: 'Hasil Isi Kuesioner',
      description,
      color: failed ? COLORS.warning : COLORS.success,
      fields,
    }],
  }, activePage, `refresh:${activePage}`);
}

export async function viewStatus() {
  const { statusReport } = await import('./service.js');
  const text = await statusReport();
  return withNav(buildStatusView(text), 'auto', 'refresh:status');
}
