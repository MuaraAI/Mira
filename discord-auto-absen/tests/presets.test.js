import test from 'node:test';
import assert from 'node:assert/strict';
import { buildAnswers, formatPreset, parsePreset } from '../src/presets.js';

const questionnaire = {
  sections: [
    {
      title: 'F3',
      questions: [
        { code: 'f31', options: ['5', '4', '3', '2', '1'].map((value) => ({ value })) },
        { code: 'f32', options: ['5', '4', '3', '2', '1'].map((value) => ({ value })) },
        { code: 'f33', options: ['5', '3'].map((value) => ({ value })) },
      ],
    },
  ],
};

test('parsePreset menerima rentang, fixed, dan map', () => {
  assert.deepEqual(parsePreset('4-5'), { mode: 'range', min: 4, max: 5 });
  assert.deepEqual(parsePreset('range 2 - 4'), { mode: 'range', min: 2, max: 4 });
  assert.deepEqual(parsePreset('all5'), { mode: 'fixed', value: 5 });
  assert.deepEqual(parsePreset('semua 4'), { mode: 'fixed', value: 4 });
  assert.deepEqual(parsePreset('f31=5,f32=4,default=3'), {
    mode: 'map', values: { f31: 5, f32: 4 }, fallback: 3,
  });
});

test('parsePreset menolak input tidak valid', () => {
  assert.throws(() => parsePreset(''));
  assert.throws(() => parsePreset('5-4'));
  assert.throws(() => parsePreset('6'));
  assert.throws(() => parsePreset('x31=5'));
  assert.throws(() => parsePreset('f31=9'));
});

test('buildAnswers rentang selalu dalam batas dan hanya pakai opsi valid', () => {
  for (let i = 0; i < 30; i += 1) {
    const { answers, count } = buildAnswers(questionnaire, { mode: 'range', min: 4, max: 5 });
    assert.equal(count, 3);
    assert.ok(answers.f31 === 4 || answers.f31 === 5);
    assert.ok(answers.f32 === 4 || answers.f32 === 5);
    // f33 hanya punya opsi 5 dan 3 -> 5 yang valid untuk rentang 4-5
    assert.equal(answers.f33, 5);
  }
});

test('buildAnswers map memakai nilai per kode dan fallback untuk sisanya', () => {
  const { answers } = buildAnswers(questionnaire, {
    mode: 'map', values: { f31: 4, f32: 1 }, fallback: 3,
  });
  assert.equal(answers.f31, 4);
  assert.equal(answers.f32, 1);
  assert.equal(answers.f33, 3);
});

test('buildAnswers fixed memilih opsi terdekat bila nilai tidak tersedia', () => {
  const { answers } = buildAnswers(questionnaire, { mode: 'fixed', value: 4 });
  assert.equal(answers.f31, 4);
  // f33 tidak punya opsi 4; fallback ke opsi numerik terdekat (5 atau 3 sama-sama berjarak 1, pilih 5)
  assert.equal(answers.f33, 5);
});

test('formatPreset menghasilkan ringkasan yang bisa dibaca', () => {
  assert.equal(formatPreset({ mode: 'range', min: 4, max: 5 }), 'rentang 4-5');
  assert.equal(formatPreset({ mode: 'fixed', value: 5 }), 'semua 5');
  assert.equal(formatPreset({ mode: 'map', values: { f32: 4, f31: 5 }, fallback: 3 }), 'map f31=5, f32=4 (default 3)');
});
