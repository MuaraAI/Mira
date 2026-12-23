const COLORS = {
  ink: 0x072033,
  accent: 0x0369a1,
  success: 0x0f766e,
  warning: 0x9a3412,
  danger: 0xbe123c,
};

function button(label, customId, style = 2) {
  return { type: 2, label: String(label).slice(0, 80), custom_id: String(customId).slice(0, 100), style };
}

function actionRow(components) {
  return { type: 1, components };
}

function splitLines(text, limit = 3900) {
  const chunks = [];
  let current = '';
  for (const line of String(text || '').split('\n')) {
    if ((current + (current ? '\n' : '') + line).length > limit) {
      if (current) chunks.push(current);
      current = line.length > limit ? line.slice(0, limit) : line;
    } else {
      current += `${current ? '\n' : ''}${line}`;
    }
  }
  if (current) chunks.push(current);
  return chunks.length ? chunks : ['(kosong)'];
}

export function textEmbeds(title, text, color = COLORS.accent) {
  const chunks = splitLines(text).slice(0, 10);
  return chunks.map((chunk, index) => ({
    title: index === 0 ? title : `${title} (${index + 1})`,
    description: chunk,
    color,
  }));
}

export function buildMainMenuView({ auto, loaded, enabled, total, globalPreset, globalComment, beforeMin, afterMin, pollIntervalSec, lastCycleAt, pauseUntilMs, nowMs, formatPreset, formatTime }) {
  const fields = [
    { name: 'Auto global', value: auto ? 'AKTIF' : 'NONAKTIF', inline: true },
    { name: 'Matkul aktif', value: loaded ? `${enabled}/${total}` : '-', inline: true },
    { name: 'Preset global', value: formatPreset(globalPreset), inline: true },
    { name: 'Komentar global', value: globalComment ? `"${globalComment}"` : '(kosong)', inline: false },
    { name: 'Cek otomatis', value: `Sekitar jadwal kuliah (+/-${beforeMin}/${afterMin} menit, tiap ${pollIntervalSec} detik)`, inline: false },
  ];
  if (lastCycleAt) fields.push({ name: 'Siklus terakhir', value: formatTime(lastCycleAt), inline: true });
  if (pauseUntilMs > nowMs) fields.push({ name: 'Jeda rate-limit', value: `s/d ${formatTime(new Date(pauseUntilMs))}`, inline: true });

  const rows = [
    actionRow([
      button(auto ? 'Matikan Auto' : 'Nyalakan Auto', 'auto:toggle', auto ? 4 : 3),
      button('Absen Sekarang', 'act:absen', 1),
    ]),
    actionRow([
      button('Status Lengkap', 'menu:status'),
      button('Matkul & Auto', 'menu:courses'),
      button('Preset Global', 'presetmenu:global'),
    ]),
    actionRow([
      button('Log', 'menu:log'),
      button('Bantuan', 'menu:help'),
    ]),
  ];

  const embed = {
    title: 'Auto Absen MyBest',
    description: loaded
      ? 'Matkul yang sudah absen hari ini dilewati sampai jadwal berikutnya.'
      : 'Gagal ambil daftar matkul. Cek Log atau coba /matkul lagi.',
    color: auto ? COLORS.success : COLORS.ink,
    fields,
  };
  return { embeds: [embed], components: rows };
}

export function buildCoursesView({ courses, isCourseEnabled, getEffectiveConfig, formatPreset }) {
  if (!courses.length) {
    return {
      embeds: [{
        title: 'Matkul & Auto',
        description: 'Daftar matkul kosong (gagal ambil dari Mira). Coba lagi nanti.',
        color: COLORS.warning,
      }],
      components: [actionRow([button('Menu Utama', 'menu:main')])],
    };
  }

  const lines = courses.map((course) => {
    const code = String(course.kode);
    const on = isCourseEnabled(code);
    const cfg = getEffectiveConfig(code);
    return `${on ? '[ON]' : '[OFF]'} ${code} - ${course.nama} - ${course.hari || '-'} ${course.jam || ''} ${course.ruang || ''} (preset ${formatPreset(cfg.preset)})`;
  });
  const visible = courses.slice(0, 25);
  const options = visible.map((course) => {
    const code = String(course.kode);
    const on = isCourseEnabled(code);
    const schedule = `${course.hari || '-'} ${course.jam || ''}`.trim();
    return {
      label: `${on ? '[ON]' : '[OFF]'} ${code} ${course.nama}`.slice(0, 100),
      value: code.slice(0, 100),
      description: `${schedule} ${course.ruang || ''}`.trim().slice(0, 100) || 'Atur auto, preset, dan aksi',
      default: false,
    };
  });

  const rows = [
    {
      type: 1,
      components: [{
        type: 3,
        custom_id: 'course:select',
        placeholder: 'Pilih matkul untuk atur auto, preset, dan aksi',
        min_values: 1,
        max_values: 1,
        options,
      }],
    },
    actionRow([button('Menu Utama', 'menu:main')]),
  ];
  const extra = courses.length > 25 ? `\n\nMenampilkan 25 dari ${courses.length} matkul di menu pilih.` : '';
  return {
    embeds: [{
      title: 'Matkul & Auto Absen',
      description: `${lines.join('\n').slice(0, 3900)}${extra}`,
      color: COLORS.accent,
    }],
    components: rows,
  };
}

export function buildCourseDetailView({ course, enabled, cfg, presetSource, commentSource, formatPreset }) {
  if (!course) {
    return {
      embeds: [{
        title: 'Matkul tidak ditemukan',
        description: 'Cek daftar matkul atau buka Matkul & Auto lagi.',
        color: COLORS.warning,
      }],
      components: [actionRow([button('Daftar Matkul', 'menu:courses')])],
    };
  }
  const code = String(course.kode);
  const embed = {
    title: `${code} - ${course.nama}`,
    description: `${course.hari || '-'} ${course.jam || ''} ${course.ruang || ''}`.trim(),
    color: enabled ? COLORS.success : COLORS.ink,
    fields: [
      { name: 'Auto matkul ini', value: enabled ? 'AKTIF' : 'NONAKTIF', inline: true },
      { name: 'Preset', value: `${formatPreset(cfg.preset)} (${presetSource})`, inline: true },
      { name: 'Komentar', value: `${cfg.comment ? `"${cfg.comment}"` : '(kosong)'} (${commentSource})`, inline: false },
    ],
  };
  const rows = [
    actionRow([
      button(enabled ? 'Matikan Auto Matkul Ini' : 'Nyalakan Auto Matkul Ini', `togglecourse:${code}`, enabled ? 4 : 3),
    ]),
    actionRow([
      button('Absen Matkul Ini', `act:absen:${code}`, 1),
      button('Isi Kuesioner', `act:kuesioner:${code}`),
    ]),
    actionRow([
      button('Atur Preset Matkul', `presetmenu:course:${code}`),
      button('Daftar Matkul', 'menu:courses'),
      button('Menu Utama', 'menu:main'),
    ]),
  ];
  return { embeds: [embed], components: rows };
}

export function buildPresetView({ scope, code = '', courseName = '', currentPreset, formatPreset }) {
  const isGlobal = scope === 'global';
  const prefix = isGlobal ? 'preset:global' : `preset:course:${code}`;
  const backId = isGlobal ? 'menu:main' : `course:${code}`;
  const description = [
    `Preset saat ini: ${formatPreset(currentPreset)}`,
    '',
    'Pilih preset cepat di bawah. Untuk preset map per kode pertanyaan pakai teks:',
    isGlobal ? '/preset f31=5,f32=4,default=3' : `/preset ${code} f31=5,f32=4,default=3`,
  ].join('\n');
  const embed = {
    title: isGlobal ? 'Preset Global' : `Preset Matkul ${code}${courseName ? ` - ${courseName}` : ''}`,
    description,
    color: COLORS.accent,
  };
  const rows = [
    actionRow([
      button('Rentang 4-5', `${prefix}:4-5`),
      button('Semua 5', `${prefix}:all5`),
    ]),
    actionRow([
      button('Semua 4', `${prefix}:all4`),
      button('Rentang 3-5', `${prefix}:3-5`),
    ]),
    actionRow([
      button('Reset', `${prefix}:reset`),
      button('Kembali', backId),
    ]),
  ];
  return { embeds: [embed], components: rows };
}

export function buildLogView(text) {
  return {
    embeds: textEmbeds('Log Aktivitas (20 terakhir, WIB)', text, COLORS.ink),
    components: [actionRow([button('Refresh', 'menu:log'), button('Menu Utama', 'menu:main')])],
  };
}

export function buildHelpView(helpText) {
  return {
    embeds: textEmbeds('Bantuan Auto Absen MyBest', helpText, COLORS.ink),
    components: [actionRow([button('Menu Utama', 'menu:main')])],
  };
}

export function buildResultView(text, { target = '', color = COLORS.accent } = {}) {
  const rows = target
    ? [actionRow([button('Kembali ke Matkul', `course:${target}`), button('Menu Utama', 'menu:main')])]
    : [actionRow([button('Log', 'menu:log'), button('Menu Utama', 'menu:main')])];
  return {
    embeds: textEmbeds('Hasil Auto Absen', text, color),
    components: rows,
  };
}

export function buildStatusView(text) {
  return {
    embeds: textEmbeds('Status Lengkap', text, COLORS.accent),
    components: [actionRow([button('Refresh', 'menu:status'), button('Menu Utama', 'menu:main')])],
  };
}

export function buildMessageView(title, text, color = COLORS.accent) {
  return {
    embeds: textEmbeds(title, text, color),
    components: [actionRow([button('Menu Utama', 'menu:main')])],
  };
}

export const NAV_PAGES = [
  ['ringkasan', 'Ringkasan'],
  ['jadwal', 'Jadwal'],
  ['tugas', 'Tugas'],
  ['presensi', 'Presensi'],
  ['nilai', 'Nilai'],
  ['kuis', 'Kuis'],
  ['ujian', 'Ujian'],
  ['materi', 'Bahan Ajar'],
  ['auto', 'Auto Absen'],
  ['log', 'Log'],
];

export function navRows(activePage = '', refreshId = '') {
  return [
    {
      type: 1,
      components: [{
        type: 3,
        custom_id: 'page:nav',
        placeholder: 'Pindah halaman...',
        min_values: 1,
        max_values: 1,
        options: NAV_PAGES.map(([id, label]) => ({
          label,
          value: id,
          description: `Buka halaman ${label}`,
          default: id === activePage,
        })),
      }],
    },
    actionRow([
      button('Refresh', refreshId || (activePage ? `refresh:${activePage}` : 'refresh:ringkasan'), 1),
    ]),
  ];
}

/** Tambahkan navigasi halaman umum di bagian bawah view; total baris komponen dibatasi 5. */
export function withNav(view, activePage = '', refreshId = '') {
  const components = [...(view.components || []).slice(0, 3), ...navRows(activePage, refreshId)];
  return { ...view, components };
}

export { button, actionRow, COLORS };
