"use client";

import { useEffect, useState } from "react";
import { ClipboardList, Send } from "lucide-react";
import { apiFetch, PERSIST_PREFIX } from "@/lib/api";
import { kuesionerPresetPatch, type KuesionerPresetId } from "@/lib/kuesioner-preset";

export interface PresenceQuestionnaireOption {
  value: string;
  label: string;
}

export interface PresenceQuestionnaireQuestion {
  code: string;
  statement: string;
  required: boolean;
  options: PresenceQuestionnaireOption[];
}

export interface PresenceQuestionnaireSection {
  title: string;
  questions: PresenceQuestionnaireQuestion[];
}

export interface PresenceQuestionnaireData {
  available: boolean;
  required: boolean;
  sections: PresenceQuestionnaireSection[];
  comment: { code: string; label: string } | null;
}

const PRESETS: { id: KuesionerPresetId; label: string }[] = [
  { id: "u5", label: "Semua Sangat Setuju" },
  { id: "u4", label: "Semua Setuju" },
  { id: "acak-atas", label: "Acak cenderung setuju (3-5)" },
  { id: "acak-tengah", label: "Acak netral (2-4)" },
  { id: "acak-bawah", label: "Acak cenderung kurang (1-3)" },
];

interface Draft {
  answers: Record<string, number>;
  comment: string;
}

function readDraft(key: string): Draft {
  try {
    return { answers: {}, comment: "", ...JSON.parse(sessionStorage.getItem(key) ?? "{}") };
  } catch {
    return { answers: {}, comment: "" };
  }
}

function writeDraft(key: string, draft: Draft | null) {
  try {
    if (draft) sessionStorage.setItem(key, JSON.stringify(draft));
    else sessionStorage.removeItem(key);
  } catch {
    /* penyimpanan browser diblokir: form tetap jalan tanpa draf */
  }
}

/**
 * Form kuesioner persepsi MyBest (gate presensi) yang dipakai dua tempat: section di
 * halaman Presensi dan modal dari kartu dashboard. `absenPath` "absen-mhs" untuk reguler,
 * path absen kuliah pengganti untuk sesi pengganti. Sukses submit memanggil `onSubmitted`
 * supaya pemanggil me-reload status presensi dari server. Jawaban disimpan per `draftId`
 * (kode mapel, bukan token karena token MyBest berganti) sampai berhasil terkirim.
 */
export function PresenceQuestionnaireForm({
  token,
  draftId,
  absenPath = "absen-mhs",
  onSubmitted,
}: {
  token: string;
  draftId: string;
  absenPath?: string;
  onSubmitted?: (message: string) => void;
}) {
  const [questionnaire, setQuestionnaire] = useState<PresenceQuestionnaireData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);
  const draftKey = `${PERSIST_PREFIX}kuesioner:${absenPath}:${draftId}`;
  const [answers, setAnswers] = useState<Record<string, number>>(() => readDraft(draftKey).answers);
  const [comment, setComment] = useState(() => readDraft(draftKey).comment);
  const [sending, setSending] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [missing, setMissing] = useState<string[]>([]);
  const [presetCodes, setPresetCodes] = useState<string[]>([]);

  const params = new URLSearchParams({ token });
  if (absenPath !== "absen-mhs") params.set("path", absenPath);
  const query = params.toString();

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    apiFetch<PresenceQuestionnaireData>(`/v1/elearning/presence/questionnaire?${query}`)
      .then((data) => {
        if (!cancelled) setQuestionnaire(data);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Kuesioner gagal dimuat.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [query, nonce]);

  useEffect(() => {
    const draft = readDraft(draftKey);
    setAnswers(draft.answers);
    setComment(draft.comment);
    setDone(false);
    setMessage(null);
    setError(null);
    setMissing([]);
    setPresetCodes([]);
  }, [draftKey]);

  useEffect(() => {
    writeDraft(draftKey, done ? null : { answers, comment });
  }, [answers, comment, done, draftKey]);

  useEffect(() => {
    setMissing((prev) => prev.filter((code) => answers[code] !== undefined));
  }, [answers]);

  const allQuestions = questionnaire?.sections.flatMap((s) => s.questions) ?? [];
  const answeredRequired = allQuestions.filter((q) => q.required && answers[q.code] !== undefined).length;
  const requiredTotal = allQuestions.filter((q) => q.required).length;

  function applyPreset(id: KuesionerPresetId) {
    if (!questionnaire) return;
    const patch = kuesionerPresetPatch(
      questionnaire.sections.flatMap((s) => s.questions),
      new Set(Object.keys(answers)),
      id,
      new Set(presetCodes),
    );
    setAnswers((prev) => {
      const next = { ...prev };
      for (const [code, value] of Object.entries(patch)) next[code] = Number(value);
      return next;
    });
    setPresetCodes((prev) => [...new Set([...prev, ...Object.keys(patch)])]);
  }

  async function submit() {
    if (!questionnaire) return;
    const missingNow = allQuestions.filter((q) => q.required && answers[q.code] === undefined).map((q) => q.code);
    if (missingNow.length > 0) {
      setMissing(missingNow);
      setError(null);
      document.getElementById(`presensi-q-${missingNow[0]}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    setMissing([]);
    setSending(true);
    setMessage(null);
    setError(null);
    try {
      const result = await apiFetch<{ success: boolean; message?: string }>(
        "/v1/elearning/presence/questionnaire",
        {
          method: "POST",
          json: {
            token,
            answers,
            komentar: comment.trim() || undefined,
            absen_path: absenPath,
          },
        },
      );
      if (!result.success) throw new Error(result.message || "Kuesioner gagal dikirim.");
      const okMessage = result.message || "Kuesioner berhasil dikirim. Sekarang presensi bisa dilakukan.";
      setMessage(okMessage);
      setDone(true);
      writeDraft(draftKey, null);
      onSubmitted?.(okMessage);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Kuesioner gagal dikirim.");
    } finally {
      setSending(false);
    }
  }

  if (done) {
    return (
      <div className="px-frame bg-[#F0FDF4] p-3 text-sm font-bold text-[#0F766E] [--px-line:#99D5CC]" role="status">
        {message || "Kuesioner berhasil dikirim."}
      </div>
    );
  }

  return (
    <div>
      {loading && (
        <p className="text-sm text-secondary" role="status">
          Memuat kuesioner...
        </p>
      )}

      {error && !questionnaire && (
        <div className="space-y-3">
          <div className="px-frame break-words bg-[#FFF1F2] p-3 text-sm text-[#BE123C] [--px-line:#FDA4AF]" role="alert">
            {error}
          </div>
          <button
            type="button"
            onClick={() => {
              setError(null);
              setNonce((n) => n + 1);
            }}
            className="px-btn inline-flex min-h-11 items-center justify-center gap-2 px-5 text-sm font-bold"
          >
            <ClipboardList className="h-4 w-4" aria-hidden="true" />
            Muat ulang kuesioner
          </button>
        </div>
      )}

      {questionnaire && (
        <div className="rounded-lg border border-dashed border-[#9DB8C4] p-3">
          <p className="text-xs font-bold text-foreground">Isi cepat: terapkan ke pertanyaan yang belum dijawab</p>
          <div className="mt-2 grid grid-cols-2 gap-2 sm:flex sm:flex-wrap">
            {PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                disabled={sending}
                onClick={() => applyPreset(p.id)}
                className="px-btn min-h-11 px-3 text-xs font-bold"
              >
                {p.label}
              </button>
            ))}
          </div>
          <p className="mt-2 text-[11px] text-secondary">
            Opsi acak dibuat dalam rentang nilai tersebut. Periksa dan ubah jawaban per pertanyaan sebelum mengirim.
          </p>
        </div>
      )}

      {questionnaire &&
        questionnaire.sections.map((section) => (
          <div key={section.title} className="mt-5">
            <h4 className="font-mono text-[11px] font-bold uppercase tracking-[0.14em] text-secondary">
              {section.title}
            </h4>
            <div className="mt-3 space-y-4">
              {section.questions.map((question) => (
                <fieldset
                  key={question.code}
                  id={`presensi-q-${question.code}`}
                  className={`rounded-lg p-3 ${missing.includes(question.code) ? "border-2 border-red-400 bg-red-50" : "border-2 border-stroke bg-white"}`}
                >
                  <legend className="float-left w-full text-sm font-semibold text-foreground">
                    {question.statement}
                    {question.required ? <span className="text-red-600"> *</span> : " (opsional)"}
                  </legend>
                  <div
                    className="clear-both grid gap-1 pt-2"
                    style={{ gridTemplateColumns: `repeat(${Math.min(question.options.length, 5)}, minmax(0, 1fr))` }}
                  >
                    {question.options.map((option) => (
                      <label
                        key={option.value}
                        className="flex min-h-11 cursor-pointer flex-col items-center gap-1.5 rounded-[6px] px-0.5 py-2 text-center text-[11px] leading-tight text-foreground [overflow-wrap:anywhere] has-[:checked]:bg-[#F0F7FB] has-[:checked]:font-bold sm:text-xs"
                      >
                        <input
                          type="radio"
                          name={`kuesioner-${question.code}`}
                          className="h-5 w-5 accent-[#0369A1]"
                          checked={answers[question.code] === Number(option.value)}
                          onChange={() => {
                            setPresetCodes((prev) => prev.filter((c) => c !== question.code));
                            setAnswers((prev) => ({ ...prev, [question.code]: Number(option.value) }));
                          }}
                        />
                        {option.label}
                      </label>
                    ))}
                  </div>
                </fieldset>
              ))}
            </div>
          </div>
        ))}

      {questionnaire?.comment && (
        <div className="mt-5">
          <label
            htmlFor="kuesioner-masukan"
            className="mb-2 block font-mono text-[10px] font-bold uppercase tracking-[0.14em] text-secondary"
          >
            {questionnaire.comment.label}
          </label>
          <textarea
            id="kuesioner-masukan"
            className="px-input min-h-24 w-full p-3 text-base sm:text-sm"
            placeholder="Tulis masukan untuk program studi (opsional)..."
            maxLength={1000}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
          />
        </div>
      )}

      {error && questionnaire && (
        <div className="px-frame mt-4 break-words bg-[#FFF1F2] p-3 text-sm text-[#BE123C] [--px-line:#FDA4AF]" role="alert">
          {error}
        </div>
      )}

      {missing.length > 0 && (
        <div className="px-frame mt-4 break-words bg-[#FFF1F2] p-3 text-sm text-[#BE123C] [--px-line:#FDA4AF]" role="alert">
          {missing.length} pertanyaan wajib belum dijawab. Bagian yang ditandai merah di atas wajib diisi dulu.
        </div>
      )}

      {questionnaire && (
        <div className="mt-5 flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={submit}
            disabled={sending}
            className="px-btn inline-flex min-h-11 items-center justify-center gap-2 px-5 text-sm font-bold"
          >
            <Send className="h-4 w-4" aria-hidden="true" />
            {sending ? "Mengirim kuesioner..." : "Kirim Kuesioner"}
          </button>
          <p className="text-xs text-secondary">
            {answeredRequired} dari {requiredTotal} pernyataan wajib terjawab
          </p>
        </div>
      )}
    </div>
  );
}
