import test from 'node:test';
import assert from 'node:assert/strict';
import { isCourseActiveNow, parseCourseSchedule, wibParts } from '../src/schedule.js';

const selasa = { hari: 'Selasa', jam: '09:10-10:50', jadwal: { hari: 'Selasa', jam: '09:10-10:50' } };

test('wibParts membaca hari dan jam dalam WIB dari tanggal UTC', () => {
  // 2026-12-22T02:00:00Z = Selasa 09:00 WIB
  const parts = wibParts(new Date('2026-12-22T02:00:00Z'));
  assert.equal(parts.dayName, 'selasa');
  assert.equal(parts.minutes, 9 * 60);
});

test('parseCourseSchedule membaca hari dan rentang jam', () => {
  assert.deepEqual(parseCourseSchedule(selasa), { day: 'selasa', startMin: 9 * 60 + 10, endMin: 10 * 60 + 50 });
  assert.deepEqual(parseCourseSchedule({ hari: 'jumat', jam: '07:30-09:10' }), { day: 'jumat', startMin: 7 * 60 + 30, endMin: 9 * 60 + 10 });
  assert.equal(parseCourseSchedule({ hari: 'Selasa', jam: '-' }), null);
});

test('jendela aktif mulai 15 menit sebelum jam kuliah sampai 15 menit setelah selesai', () => {
  const before = { beforeMin: 15, afterMin: 15 };
  // Selasa WIB: 08:54, 08:55, 09:30, 10:50, 11:05, 11:06
  assert.equal(isCourseActiveNow(selasa, new Date('2026-12-22T01:54:00Z'), before), false);
  assert.equal(isCourseActiveNow(selasa, new Date('2026-12-22T01:55:00Z'), before), true);
  assert.equal(isCourseActiveNow(selasa, new Date('2026-12-22T02:30:00Z'), before), true);
  assert.equal(isCourseActiveNow(selasa, new Date('2026-12-22T03:50:00Z'), before), true);
  assert.equal(isCourseActiveNow(selasa, new Date('2026-12-22T04:05:00Z'), before), true);
  assert.equal(isCourseActiveNow(selasa, new Date('2026-12-22T04:06:00Z'), before), false);
});

test('course tidak aktif di hari lain', () => {
  // Rabu 09:30 WIB = 2026-12-23T02:30:00Z
  assert.equal(isCourseActiveNow(selasa, new Date('2026-12-23T02:30:00Z'), { beforeMin: 15, afterMin: 15 }), false);
});

test('course tanpa jadwal valid fallback tetap dicek', () => {
  assert.equal(isCourseActiveNow({ hari: '', jam: '' }, new Date('2026-12-22T02:30:00Z')), true);
});
