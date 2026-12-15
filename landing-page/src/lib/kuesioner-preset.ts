export type KuesionerPresetId =
  | "u5"
  | "u4"
  | "u3"
  | "acak-atas"
  | "acak-tengah"
  | "acak-bawah";

export interface PresetQuestion {
  code: string;
  kind?: string;
  options: { value: string }[];
}

const UNIFORM: Record<string, number> = { u5: 5, u4: 4, u3: 3 };

// Rentang acak berbobot: [nilai, bobot]. Pusat rentang paling besar.
const BANDS: Record<string, [number, number][]> = {
  "acak-atas": [
    [5, 2],
    [4, 3],
    [3, 1],
  ],
  "acak-tengah": [
    [2, 1],
    [3, 3],
    [4, 1],
  ],
  "acak-bawah": [
    [1, 2],
    [2, 3],
    [3, 1],
  ],
};

function pickWeighted(band: [number, number][]): number {
  const total = band.reduce((sum, [, w]) => sum + w, 0);
  let r = Math.random() * total;
  for (const [value, weight] of band) {
    r -= weight;
    if (r < 0) return value;
  }
  return band[band.length - 1][0];
}

/**
 * Patch jawaban isi cepat: hanya pertanyaan radio (likert/choice) yang
 * belum dijawab. Mengembalikan patch code -> nilai string untuk digabung
 * pemanggil ke state jawaban masing-masing.
 */
export function kuesionerPresetPatch(
  questions: PresetQuestion[],
  answered: ReadonlySet<string>,
  preset: KuesionerPresetId
): Record<string, string> {
  const patch: Record<string, string> = {};
  const uniform = UNIFORM[preset];
  const band = BANDS[preset];
  for (const q of questions) {
    if (q.kind && q.kind !== "likert" && q.kind !== "choice") continue;
    if (answered.has(q.code)) continue;
    const allowed = q.options.map((o) => o.value);
    if (uniform !== undefined) {
      const v = String(uniform);
      if (allowed.includes(v)) patch[q.code] = v;
      continue;
    }
    if (!band) continue;
    const candidates = band.filter(([v]) => allowed.includes(String(v)));
    if (candidates.length === 0) continue;
    patch[q.code] = String(pickWeighted(candidates));
  }
  return patch;
}
