export const DEFAULT_PRESET = Object.freeze({ mode: 'range', min: 4, max: 5 });

function isScore(value) {
  return Number.isInteger(value) && value >= 1 && value <= 5;
}

export function normalizePreset(input) {
  if (!input || typeof input !== 'object') return null;
  if (input.mode === 'range') {
    const min = Number(input.min);
    const max = Number(input.max);
    if (!isScore(min) || !isScore(max) || min > max) return null;
    return { mode: 'range', min, max };
  }
  if (input.mode === 'fixed') {
    const value = Number(input.value);
    if (!isScore(value)) return null;
    return { mode: 'fixed', value };
  }
  if (input.mode === 'map') {
    const values = {};
    for (const [key, raw] of Object.entries(input.values || {})) {
      const code = String(key).trim().toLowerCase();
      const value = Number(raw);
      if (/^f\d{1,2}$/.test(code) && isScore(value)) values[code] = value;
    }
    if (!Object.keys(values).length) return null;
    const fallback = Number(input.fallback);
    return { mode: 'map', values, fallback: isScore(fallback) ? fallback : 5 };
  }
  return null;
}

export function parsePreset(text) {
  const raw = String(text ?? '').trim().toLowerCase();
  if (!raw) throw new Error('Preset kosong. Contoh: 4-5, all5, all4, f31=5,f32=4');

  if (raw.includes('=')) {
    const values = {};
    let fallback = 5;
    for (const part of raw.split(/[,\s]+/).filter(Boolean)) {
      const eq = part.indexOf('=');
      if (eq === -1) throw new Error(`Format map tidak valid: ${part}. Contoh: f31=5,f32=4`);
      const key = part.slice(0, eq).trim();
      const num = Number(part.slice(eq + 1));
      if (!isScore(num)) throw new Error(`Nilai harus 1-5: ${part}`);
      if (key === 'default' || key === 'fallback') {
        fallback = num;
        continue;
      }
      const match = /^f(\d{1,2})$/.exec(key);
      if (!match) throw new Error(`Kode pertanyaan tidak valid: ${key}. Contoh: f31=5`);
      values[`f${Number(match[1])}`] = num;
    }
    if (!Object.keys(values).length) throw new Error('Preset map butuh minimal satu kode, contoh: f31=5,f32=4');
    return { mode: 'map', values, fallback };
  }

  const rangeMatch = /^(?:range\s+)?([1-5])\s*[-–]\s*([1-5])$/.exec(raw);
  if (rangeMatch) {
    const min = Number(rangeMatch[1]);
    const max = Number(rangeMatch[2]);
    if (min > max) throw new Error(`Rentang tidak valid: ${min}-${max} (min harus <= max)`);
    return { mode: 'range', min, max };
  }

  const fixedMatch = /^(?:all|semua)?\s*([1-5])$/.exec(raw);
  if (fixedMatch) return { mode: 'fixed', value: Number(fixedMatch[1]) };

  throw new Error('Preset tidak dikenali. Contoh: 4-5, all5, all4, f31=5,f32=4');
}

export function formatPreset(preset) {
  if (!preset) return '-';
  if (preset.mode === 'range') return `rentang ${preset.min}-${preset.max}`;
  if (preset.mode === 'fixed') return `semua ${preset.value}`;
  if (preset.mode === 'map') {
    const pairs = Object.entries(preset.values)
      .sort(([a], [b]) => Number(a.slice(1)) - Number(b.slice(1)))
      .map(([code, value]) => `${code}=${value}`)
      .join(', ');
    return `map ${pairs} (default ${preset.fallback ?? 5})`;
  }
  return '-';
}

export function buildAnswers(questionnaire, preset) {
  const sections = Array.isArray(questionnaire?.sections) ? questionnaire.sections : [];
  const questions = sections.flatMap((section) => section?.questions || []);
  const effective = normalizePreset(preset) || DEFAULT_PRESET;
  const answers = {};

  for (const question of questions) {
    const code = question?.code;
    const options = (question?.options || []).map((option) => String(option.value));
    if (!code || !options.length) continue;

    let chosen;
    if (effective.mode === 'map') {
      chosen = Object.hasOwn(effective.values, code)
        ? String(effective.values[code])
        : String(effective.fallback ?? 5);
    } else if (effective.mode === 'fixed') {
      chosen = String(effective.value);
    } else {
      const min = effective.mode === 'range' ? effective.min : 1;
      const max = effective.mode === 'range' ? effective.max : 5;
      const valid = options.filter((value) => {
        const num = Number(value);
        return Number.isFinite(num) && num >= min && num <= max;
      });
      if (valid.length) chosen = valid[Math.floor(Math.random() * valid.length)];
    }

    if (!chosen || !options.includes(chosen)) {
      const fallbackScore = effective.mode === 'map'
        ? (effective.fallback ?? 5)
        : effective.mode === 'fixed'
          ? effective.value
          : effective.max;
      if (options.includes(String(fallbackScore))) {
        chosen = String(fallbackScore);
      } else {
        const numeric = options.map(Number).filter(Number.isFinite);
        if (numeric.length) {
          numeric.sort((a, b) => Math.abs(a - fallbackScore) - Math.abs(b - fallbackScore) || b - a);
          chosen = String(numeric[0]);
        } else {
          chosen = options[0];
        }
      }
    }

    const numeric = Number(chosen);
    answers[code] = Number.isFinite(numeric) && chosen !== '' ? numeric : chosen;
  }

  const count = Object.keys(answers).length;
  return { answers, count, total: questions.length };
}
