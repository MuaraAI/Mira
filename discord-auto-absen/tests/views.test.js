import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildCourseDetailView,
  buildCoursesView,
  buildMainMenuView,
  buildPresetView,
  navRows,
  textEmbeds,
  withNav,
} from '../src/views.js';

const formatPreset = (preset) => {
  if (preset.mode === 'range') return `rentang ${preset.min}-${preset.max}`;
  if (preset.mode === 'fixed') return `semua ${preset.value}`;
  return 'map';
};

const formatTime = () => '23 Des 2026 10.00 WIB';

test('main menu menampilkan status auto dan tombol toggle yang sesuai', () => {
  const offView = buildMainMenuView({
    auto: false,
    loaded: true,
    enabled: 2,
    total: 4,
    globalPreset: { mode: 'range', min: 4, max: 5 },
    globalComment: '',
    beforeMin: 30,
    afterMin: 60,
    pollIntervalSec: 15,
    lastCycleAt: null,
    pauseUntilMs: 0,
    nowMs: 1000,
    formatPreset,
    formatTime,
  });
  const labels = offView.components.flatMap((row) => row.components.map((item) => item.label));
  assert.ok(labels.includes('Nyalakan Auto'));
  assert.ok(!labels.includes('Matikan Auto'));
  assert.equal(offView.embeds[0].fields[0].value, 'NONAKTIF');

  const onView = buildMainMenuView({
    auto: true,
    loaded: true,
    enabled: 4,
    total: 4,
    globalPreset: { mode: 'fixed', value: 5 },
    globalComment: 'Mantap',
    beforeMin: 15,
    afterMin: 15,
    pollIntervalSec: 15,
    lastCycleAt: new Date(),
    pauseUntilMs: 0,
    nowMs: 1000,
    formatPreset,
    formatTime,
  });
  const onLabels = onView.components.flatMap((row) => row.components.map((item) => item.label));
  assert.ok(onLabels.includes('Matikan Auto'));
  assert.equal(onView.embeds[0].fields[0].value, 'AKTIF');
});

test('daftar matkul memakai select menu dan fallback kosong', () => {
  const view = buildCoursesView({
    courses: [
      { kode: '104', nama: 'Bahasa Inggris I', hari: 'Selasa', jam: '09:10-10:50', ruang: 'EN2-P1' },
      { kode: '105', nama: 'Pendidikan Pancasila', hari: 'Rabu', jam: '15:50-17:30', ruang: 'EL2-P1' },
    ],
    isCourseEnabled: (code) => code === '104',
    getEffectiveConfig: () => ({ preset: { mode: 'range', min: 4, max: 5 }, comment: '' }),
    formatPreset,
  });
  const select = view.components[0].components[0];
  assert.equal(select.type, 3);
  assert.equal(select.options.length, 2);
  assert.match(select.options[0].label, /^\[ON\] 104/);
  assert.match(select.options[1].label, /^\[OFF\] 105/);
  assert.equal(view.components[1].components[0].custom_id, 'menu:main');

  const empty = buildCoursesView({
    courses: [],
    isCourseEnabled: () => true,
    getEffectiveConfig: () => ({ preset: null, comment: '' }),
    formatPreset,
  });
  assert.match(empty.embeds[0].description, /kosong/);
});

test('detail matkul menampilkan tombol toggle, absen, kuesioner, preset', () => {
  const view = buildCourseDetailView({
    course: { kode: '104', nama: 'Bahasa Inggris I', hari: 'Selasa', jam: '09:10-10:50', ruang: 'EN2-P1' },
    enabled: true,
    cfg: { preset: { mode: 'range', min: 4, max: 5 }, comment: 'Mantap' },
    presetSource: 'override',
    commentSource: 'global',
    formatPreset,
  });
  const ids = view.components.flatMap((row) => row.components.map((item) => item.custom_id));
  assert.deepEqual(ids, [
    'togglecourse:104',
    'act:absen:104',
    'act:kuesioner:104',
    'presetmenu:course:104',
    'menu:courses',
    'menu:main',
  ]);
  assert.equal(view.embeds[0].fields[0].value, 'AKTIF');
});

test('preset view punya tombol cepat global dan per matkul', () => {
  const globalView = buildPresetView({
    scope: 'global',
    currentPreset: { mode: 'range', min: 4, max: 5 },
    formatPreset,
  });
  const globalIds = globalView.components.flatMap((row) => row.components.map((item) => item.custom_id));
  assert.ok(globalIds.includes('preset:global:4-5'));
  assert.ok(globalIds.includes('preset:global:reset'));
  assert.ok(globalIds.includes('menu:main'));

  const courseView = buildPresetView({
    scope: 'course',
    code: '104',
    courseName: 'Bahasa Inggris I',
    currentPreset: { mode: 'range', min: 4, max: 5 },
    formatPreset,
  });
  const courseIds = courseView.components.flatMap((row) => row.components.map((item) => item.custom_id));
  assert.ok(courseIds.includes('preset:course:104:all5'));
  assert.ok(courseIds.includes('course:104'));
});

test('textEmbeds memecah teks panjang menjadi beberapa embed', () => {
  const lines = Array.from({ length: 120 }, (_, index) => `baris ${index} ${'x'.repeat(60)}`).join('\n');
  const embeds = textEmbeds('Log', lines);
  assert.ok(embeds.length > 1);
  for (const embed of embeds) {
    assert.ok(embed.description.length <= 3900);
  }
});

test('navigasi halaman punya select semua section dan tombol refresh', () => {
  const rows = navRows('tugas', 'refresh:tugas:all');
  assert.equal(rows.length, 2);
  const select = rows[0].components[0];
  assert.equal(select.custom_id, 'page:nav');
  const values = select.options.map((item) => item.value);
  for (const page of ['ringkasan', 'jadwal', 'tugas', 'presensi', 'nilai', 'kuis', 'ujian', 'materi', 'auto', 'log']) {
    assert.ok(values.includes(page), `missing ${page}`);
  }
  assert.equal(rows[1].components[0].custom_id, 'refresh:tugas:all');
  assert.ok(select.options.find((item) => item.value === 'tugas').default);
});

test('withNav menambahkan navigasi tanpa melebihi 5 baris komponen', () => {
  const base = {
    embeds: [],
    components: Array.from({ length: 4 }, () => ({ type: 1, components: [] })),
  };
  const view = withNav(base, 'presensi', 'refresh:presensi');
  assert.equal(view.components.length, 5);
  assert.equal(view.components[4].components.at(-1).custom_id, 'refresh:presensi');
});
