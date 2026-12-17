"use client";

import { useEffect, useState, useMemo, useCallback, useRef, Suspense } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import {
  CbtNavbar,
  CbtQuestionGrid,
  CbtQuestionView,
  CbtViolationModal,
  CbtFinishModal,
  CbtResultView,
} from "@/components/quiz";
import { useExamProctoring } from "@/hooks/useExamProctoring";
import { buildSimulationQuiz, evaluateSimulationScore } from "@/data/quiz-simulation";
import {
  DEFAULT_QUIZ_PACKAGE_ID,
  findQuizPackage,
  type SimulationQuestion,
  type SimulationResult,
} from "@/data/quiz-catalog";
import { apiFetch, ApiError } from "@/lib/api";
import { LoadingState, ErrorState } from "@/components/dashboard-ui";
import { ShieldCheck, Play, ArrowLeft } from "lucide-react";

interface LiveQuestionItem {
  no: number;
  id_soal: string;
}

interface LiveQuizQuestionsPayload {
  csrf_token?: string | null;
  waktu_akhir?: string | null;
  sisa_waktu?: string | null;
  finish_url?: string | null;
  total_soal: number;
  daftar_soal?: LiveQuestionItem[];
  current_soal?: {
    id_soal?: string | null;
    pertanyaan: string;
    opsi: Array<{ key: string; text: string; id_soal?: string; data_jawab?: string }>;
  } | null;
}

interface StandardQuestion {
  id: string;
  no: number;
  pertanyaan: string;
  kategori?: string;
  opsi: Array<{ key: string; text: string; data_jawab?: string }>;
  placeholder?: boolean;
}

function QuizRoomContent() {
  const searchParams = useSearchParams();
  const router = useRouter();

  const mode = (searchParams.get("mode") || "simulasi") as "live" | "simulasi";
  const token = searchParams.get("token") || "";
  const quizUrl = searchParams.get("quiz_url") || "";
  const paketId = searchParams.get("paket_id") || DEFAULT_QUIZ_PACKAGE_ID;
  const simMeta = findQuizPackage(paketId);
  const paketTitle =
    searchParams.get("paket") ||
    (mode === "simulasi" ? `Quiz by Mira: ${simMeta.judul}` : "Kuis Perkuliahan MyBest");

  // State kuis
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const csrfTokenRef = useRef<string | null>(null);

  // Daftar soal & raw simulation questions
  const [questions, setQuestions] = useState<StandardQuestion[]>([]);
  const [simQuestions, setSimQuestions] = useState<SimulationQuestion[]>([]);
  const [currentIndex, setCurrentIndex] = useState(0);

  // State jawaban & ragu
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [raguMap, setRaguMap] = useState<Record<string, boolean>>({});

  // Countdown timer
  const [remainingSeconds, setRemainingSeconds] = useState(simMeta.durasi_menit * 60);
  // Jawaban live yang belum dikonfirmasi MyBest, per id soal. Tidak ada di sini = sudah tersimpan.
  const [saveState, setSaveState] = useState<Record<string, "saving" | "failed">>({});
  const saveSeqRef = useRef<Record<string, number>>({});
  const saveChainRef = useRef<Record<string, Promise<void>>>({});

  // Finish state & mobile grid
  const [finishModalOpen, setFinishModalOpen] = useState(false);
  const [mobileGridOpen, setMobileGridOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [isCompleted, setIsCompleted] = useState(false);
  const [finishUrl, setFinishUrl] = useState<string | null>(null);
  const [finishError, setFinishError] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState<Record<string, boolean>>({});
  const [simulationResult, setSimulationResult] = useState<SimulationResult | null>(null);
  // Proctoring Shield Hook
  const {
    examStarted,
    isFullscreen,
    strikes,
    warningModalOpen,
    warningReason,
    toastMessage,
    startExam,
    returnToExam,
    clearToast,
  } = useExamProctoring(!isCompleted);

  const timerIntervalRef = useRef<NodeJS.Timeout | null>(null);

  // Inisialisasi Data Soal
  const loadExamData = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      if (mode === "simulasi") {
        const simPkg = buildSimulationQuiz(paketId);
        setSimQuestions(simPkg.daftar_soal);
        setQuestions(
          simPkg.daftar_soal.map((q) => ({
            id: q.id,
            no: q.no,
            pertanyaan: q.pertanyaan,
            kategori: q.kategori,
            opsi: q.opsi,
          }))
        );
        setRemainingSeconds(simPkg.durasi_menit * 60);

        // Pulihkan progress lokal paket ini (kunci stabil per paket, bukan per sesi acak)
        const cacheKey = `mira_sim_answers_${simPkg.id}`;
        const saved = localStorage.getItem(cacheKey);
        if (saved) {
          try {
            setAnswers(JSON.parse(saved));
          } catch {}
        }
      } else {
        // Mode Live MyBest
        if (!token && !quizUrl) {
          throw new Error("Token kuis tidak ditemukan dalam URL parameter.");
        }

        const params = new URLSearchParams();
        if (quizUrl) params.set("quiz_url", quizUrl);
        else params.set("token", token);
        const res = await apiFetch<LiveQuizQuestionsPayload>(
          `/v1/elearning/quiz/questions?${params.toString()}`
        );

        if (!res) {
          throw new Error("Gagal mengambil lembar pertanyaan dari server MyBest.");
        }

        csrfTokenRef.current = res.csrf_token || null;
        setFinishUrl(res.finish_url || null);

        // MyBest menghitung mundur di browser dari waktu_akhir (WIB); sisa_waktu dari server biasanya "-- : -- : --".
        const deadline = res.waktu_akhir ? Date.parse(`${res.waktu_akhir} GMT+0700`) : NaN;
        if (!Number.isNaN(deadline)) {
          setRemainingSeconds(Math.max(0, Math.floor((deadline - Date.now()) / 1000)));
        } else if (res.sisa_waktu) {
          const parts = res.sisa_waktu.split(":").map((p) => parseInt(p.trim(), 10) || 0);
          if (parts.length === 3) {
            const secs = parts[0] * 3600 + parts[1] * 60 + parts[2];
            if (secs > 0) setRemainingSeconds(secs);
          }
        }

        if (res.current_soal) {
          // Adaptasi soal yang dikembalikan MyBest
          const liveList: StandardQuestion[] = [
            {
              id: String(res.current_soal.id_soal || "1"),
              no: 1,
              pertanyaan: res.current_soal.pertanyaan,
              opsi: res.current_soal.opsi.map((o) => ({ key: o.key, text: o.text, data_jawab: o.data_jawab })),
            },
          ];

          // Tambahkan placeholder untuk soal nomor berikutnya jika terdeteksi total_soal > 1
          if (res.daftar_soal && res.daftar_soal.length > 1) {
            res.daftar_soal.slice(1).forEach((item, idx) => {
              liveList.push({
                id: String(item.id_soal || idx + 2),
                no: item.no || idx + 2,
                pertanyaan: "",
                opsi: [],
                placeholder: true,
              });
            });
          }

          setQuestions(liveList);
        } else {
          throw new Error("Format lembar kuis MyBest tidak memuat butir soal aktif.");
        }
      }
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        setError(err);
      } else {
        const message = err instanceof Error ? err.message : "Terjadi kesalahan saat memuat lembar kuis.";
        setError(new ApiError("CBT_LOAD_ERROR", message, 500));
      }
    } finally {
      setLoading(false);
    }
  }, [mode, token, paketId]);

  useEffect(() => {
    loadExamData();
  }, [loadExamData]);

  // Countdown Timer Interval
  useEffect(() => {
    if (!examStarted || isCompleted) {
      clearTimeout(timerIntervalRef.current as NodeJS.Timeout);
      return;
    }

    timerIntervalRef.current = setInterval(() => {
      setRemainingSeconds((prev) => {
        if (prev <= 1) {
          clearTimeout(timerIntervalRef.current as NodeJS.Timeout);
          // Waktu habis -> buka finish modal secara otomatis
          setFinishModalOpen(true);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);

    return () => {
      clearTimeout(timerIntervalRef.current as NodeJS.Timeout);
    };
  }, [examStarted, isCompleted]);

  // Kirim satu jawaban ke MyBest. Per soal dikirim berurutan supaya pilihan terakhir yang menang.
  const saveAnswer = (question: StandardQuestion, optionKey: string) => {
    const seq = (saveSeqRef.current[question.id] ?? 0) + 1;
    saveSeqRef.current[question.id] = seq;
    const isLatest = () => saveSeqRef.current[question.id] === seq;
    setSaveState((prev) => ({ ...prev, [question.id]: "saving" }));

    const send = async () => {
      if (!isLatest()) return;
      let failed = false;
      try {
        const selectedOption = question.opsi.find((o) => o.key === optionKey);
        const res = await apiFetch<{ csrf_token?: string | null }>("/v1/elearning/quiz/answer", {
          method: "POST",
          json: {
            id_soal: question.id,
            data_jawab: selectedOption?.data_jawab || `${question.id}_${optionKey}`,
            csrf_token: csrfTokenRef.current || undefined,
          },
        });
        // Token bisa diganti backend saat sesi MyBest diperbarui di tengah ujian.
        if (res?.csrf_token) csrfTokenRef.current = res.csrf_token;
      } catch (err) {
        console.error("Auto-save answer error:", err);
        failed = true;
      }
      if (!isLatest()) return;
      setSaveState((prev) => {
        const { [question.id]: _settled, ...rest } = prev;
        return failed ? { ...rest, [question.id]: "failed" } : rest;
      });
    };
    saveChainRef.current[question.id] = (saveChainRef.current[question.id] ?? Promise.resolve()).then(send);
  };

  // Handler Pilih Jawaban (Auto-Save)
  const handleSelectOption = (optionKey: string) => {
    const activeQuestion = questions[currentIndex];
    if (!activeQuestion) return;
    setAnswers((prev) => ({ ...prev, [activeQuestion.id]: optionKey }));
    if (mode === "live") saveAnswer(activeQuestion, optionKey);
  };

  const goToQuestion = async (idx: number) => {
    setCurrentIndex(idx);
    const target = questions[idx];
    if (!target || !target.placeholder) return;
    setLoadFailed((prev) => ({ ...prev, [target.id]: false }));
    try {
      const res = await apiFetch<{ pertanyaan: string; opsi: Array<{ key: string; text: string; data_jawab?: string }> }>(
        `/v1/elearning/quiz/question?id_soal=${encodeURIComponent(target.id)}&no_urut=${target.no}`
      );
      setQuestions((prev) => prev.map((q, i) => (
        i === idx
          ? { ...q, pertanyaan: res.pertanyaan, opsi: res.opsi, placeholder: false }
          : q
      )));
    } catch (err) {
      console.error("Load question error:", err);
      setLoadFailed((prev) => ({ ...prev, [target.id]: true }));
    }
  };

  const handleToggleRagu = () => {
    const activeQuestion = questions[currentIndex];
    if (!activeQuestion) return;
    setRaguMap((prev) => ({
      ...prev,
      [activeQuestion.id]: !prev[activeQuestion.id],
    }));
  };

  const handleFinishExam = async () => {
    setSubmitting(true);
    setFinishError(null);
    try {
      if (mode === "simulasi") {
        const evaluated = evaluateSimulationScore(answers, simQuestions);
        setSimulationResult(evaluated);
        setIsCompleted(true);
        setFinishModalOpen(false);
      } else {
        if (!finishUrl) {
          throw new Error("Tautan selesai ujian tidak ditemukan. Selesaikan ujian lewat portal MyBest.");
        }
        await apiFetch("/v1/elearning/quiz/finish", {
          method: "POST",
          json: { finish_url: finishUrl },
        });
        setIsCompleted(true);
        setFinishModalOpen(false);
      }
    } catch (err) {
      console.error("Finish exam error:", err);
      const reason = err instanceof Error ? err.message : "Coba lagi.";
      setFinishError(`Ujian belum selesai. ${reason}`);
    } finally {
      setSubmitting(false);
    }
  };

  // Status nomor soal untuk CbtQuestionGrid
  const gridStatusItems = useMemo(() => {
    return questions.map((q) => ({
      id: q.id,
      no: q.no,
      isAnswered: Boolean(answers[q.id]) && saveState[q.id] !== "failed",
      isRagu: Boolean(raguMap[q.id]),
    }));
  }, [questions, answers, raguMap, saveState]);

  const failedQuestions = questions.filter((q) => saveState[q.id] === "failed");
  const unsavedCount = Object.keys(saveState).length;
  const syncStatus =
    mode === "simulasi"
      ? "offline"
      : failedQuestions.length > 0
        ? "error"
        : unsavedCount > 0
          ? "saving"
          : "saved";

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6 bg-slate-900 text-white">
        <LoadingState label="Menyiapkan lembar ujian online CBT..." />
      </div>
    );
  }

  if (error) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6 bg-slate-900">
        <div className="max-w-md w-full bg-white rounded-xl p-6 shadow-xl border border-slate-200">
          <ErrorState error={error} onRetry={loadExamData} />
          <button
            type="button"
            onClick={() => router.push("/dashboard/kuis")}
            className="mt-4 w-full py-2.5 rounded-lg border border-slate-300 hover:bg-slate-50 text-slate-700 text-xs font-semibold flex items-center justify-center gap-2"
          >
            <ArrowLeft className="w-4 h-4" aria-hidden="true" />
            <span>Kembali ke Menu Kuis</span>
          </button>
        </div>
      </div>
    );
  }

  // Tampilan Hasil Kuis Mode Simulasi Selesai
  if (isCompleted && mode === "simulasi" && simulationResult) {
    return (
      <div className="min-h-screen bg-slate-100 py-6">
        <CbtResultView
          judul={paketTitle}
          result={simulationResult}
          onRetry={() => {
            setIsCompleted(false);
            setSimulationResult(null);
            setAnswers({});
            setRaguMap({});
            // "Soal Baru" harus mulai dari lembar kosong: buang progres paket ini.
            try {
              localStorage.removeItem(`mira_sim_answers_${paketId}`);
            } catch {}
            loadExamData();
          }}
          onBackToDashboard={() => router.push("/dashboard/kuis")}
        />
      </div>
    );
  }

  // Tampilan Selesai Mode Live
  if (isCompleted && mode === "live") {
    return (
      <div className="min-h-screen flex items-center justify-center p-6 bg-slate-900">
        <div className="max-w-md w-full bg-white rounded-xl p-8 shadow-2xl border border-slate-200 text-center space-y-4">
          <div className="w-14 h-14 rounded-full bg-emerald-100 text-emerald-600 flex items-center justify-center mx-auto">
            <ShieldCheck className="w-8 h-8" aria-hidden="true" />
          </div>
          <h2 className="text-xl font-display font-bold text-slate-900">
            Ujian Telah Diselesaikan
          </h2>
          <p className="text-xs text-slate-600 leading-relaxed">
            {unsavedCount > 0
              ? `${unsavedCount} jawaban belum dikonfirmasi tersimpan. Periksa hasilnya di portal MyBest.`
              : "Seluruh berkas jawaban Anda telah terkirim dan tercatat di sistem MyBest LMS UBSI."}
          </p>
          <button
            type="button"
            onClick={() => router.push("/dashboard/kuis")}
            className="w-full py-2.5 rounded-lg bg-[#0369A1] hover:bg-[#0284C7] text-white text-xs font-bold transition-colors"
          >
            Kembali ke Halaman Kuis
          </button>
        </div>
      </div>
    );
  }

  const activeQuestion = questions[currentIndex];
  const answeredCount = gridStatusItems.filter((item) => item.isAnswered).length;
  const raguCount = Object.values(raguMap).filter(Boolean).length;
  const unansweredCount = questions.length - answeredCount;

  return (
    <div className="min-h-screen flex flex-col bg-slate-100">
      {/* Top CBT Navbar */}
      <CbtNavbar
        judul={paketTitle}
        subjudul={mode === "simulasi" ? simMeta.kategori : "Kuis Perkuliahan Resmi"}
        remainingSeconds={remainingSeconds}
        syncStatus={syncStatus}
        failedNos={failedQuestions.map((q) => q.no)}
        onRetrySave={() => failedQuestions.forEach((q) => saveAnswer(q, answers[q.id]))}
        isFullscreen={isFullscreen}
        onToggleFullscreen={async () => {
          if (document.fullscreenElement) {
            await document.exitFullscreen().catch(() => {});
          } else {
            await document.documentElement.requestFullscreen().catch(() => {});
          }
        }}
        onFinishClick={() => setFinishModalOpen(true)}
        onOpenGridMobile={() => setMobileGridOpen(true)}
      />
      {/* Hidden kick-banner marker (identik MyBest exam simulator) */}
      <div id="kick-banner" style={{ display: "none" }} />

      {/* Toast Peringatan Pasif (ID #toast identik MyBest) */}
      {toastMessage && (
        <div id="toast" role="status" className="pointer-events-none fixed inset-x-4 bottom-4 z-50 mx-auto w-fit max-w-full px-4 py-2 bg-slate-900/90 text-white rounded-lg shadow-lg border border-slate-700 text-xs font-medium flex items-center gap-2">
          <span>{toastMessage}</span>
          <button
            type="button"
            onClick={clearToast}
            aria-label="Tutup pemberitahuan"
            className="pointer-events-auto min-h-11 min-w-11 -my-2 -mr-4 text-slate-300 hover:text-white font-bold text-sm"
          >
            ×
          </button>
        </div>
      )}
      {/* Main CBT Container */}
      <main className="flex-1 max-w-7xl w-full mx-auto p-3 sm:p-6 grid grid-cols-1 lg:grid-cols-4 gap-4 sm:gap-6 items-start content-start">
        {/* Tombol Cepat Daftar Soal Khusus Layar Ponsel */}
        <div className="lg:hidden w-full flex items-center justify-between p-3 rounded-lg bg-white border border-slate-200 shadow-sm">
          <div className="text-xs">
            <span className="text-slate-500 font-mono text-[11px] block">Progres Ujian:</span>
            <span className="font-bold text-[#0369A1] font-mono">
              {answeredCount} dari {questions.length} Soal Terjawab
            </span>
            {mode === "live" && (unsavedCount > 0 || answeredCount > 0) && (
              <span className="mt-0.5 block text-[11px] text-slate-700 md:hidden" aria-live="polite">
                {syncStatus === "error"
                  ? "Ada jawaban belum tersimpan"
                  : syncStatus === "saving"
                    ? "Menyimpan jawaban..."
                    : "Jawaban tersimpan"}
              </span>
            )}
          </div>
          <button
            type="button"
            onClick={() => setMobileGridOpen(true)}
            className="min-h-11 px-3.5 py-1.5 rounded-md bg-[#0369A1] hover:bg-[#0284C7] text-white text-xs font-bold transition-all shadow-sm flex items-center gap-1.5"
          >
            <span>Daftar Soal</span>
          </button>
        </div>

        {/* Left Column: Grid Soal Desktop (Disembunyikan di HP karena digantikan Drawer Modal) */}
        <aside className="hidden lg:block lg:col-span-1">
          <CbtQuestionGrid
            total={questions.length}
            currentIndex={currentIndex}
            items={gridStatusItems}
            onSelectIndex={(idx) => goToQuestion(idx)}
          />
        </aside>

        {/* Right Column: Question & Answers View */}
        <section className="lg:col-span-3 w-full">
          {activeQuestion ? (
            <CbtQuestionView
              soal={activeQuestion}
              totalSoal={questions.length}
              selectedAnswer={answers[activeQuestion.id] || null}
              isRagu={Boolean(raguMap[activeQuestion.id])}
              onSelectOption={handleSelectOption}
              onToggleRagu={handleToggleRagu}
              onPrev={() => goToQuestion(Math.max(0, currentIndex - 1))}
              onNext={() => goToQuestion(Math.min(questions.length - 1, currentIndex + 1))}
              onFinish={() => setFinishModalOpen(true)}
              isFirst={currentIndex === 0}
              isLast={currentIndex === questions.length - 1}
              loadState={activeQuestion.placeholder ? (loadFailed[activeQuestion.id] ? "error" : "loading") : undefined}
              onRetryLoad={() => goToQuestion(currentIndex)}
            />
          ) : (
            <div className="p-8 bg-white rounded-lg border border-slate-200 text-center text-xs text-slate-500">
              Tidak ada butir soal yang tersedia.
            </div>
          )}
        </section>
      </main>

      {/* Drawer Modal Daftar Soal Khusus Ponsel / Tablet */}
      {mobileGridOpen && (
        <div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center p-0 sm:p-4 bg-slate-950/70 backdrop-blur-sm">
          <div
            className="fixed inset-0"
            onClick={() => setMobileGridOpen(false)}
            aria-hidden="true"
          />
          <div className="relative w-full max-w-md max-h-[80vh] overflow-y-auto bg-white rounded-t-2xl sm:rounded-xl shadow-2xl p-4 z-10 animate-in slide-in-from-bottom duration-200">
            <CbtQuestionGrid
              total={questions.length}
              currentIndex={currentIndex}
              items={gridStatusItems}
              onSelectIndex={(idx) => {
                goToQuestion(idx);
                setMobileGridOpen(false);
              }}
              onClose={() => setMobileGridOpen(false)}
            />
          </div>
        </div>
      )}

      {/* Start Exam Modal (ID #start-modal-backdrop, #btn-enter-fullscreen, #btn-skip-fullscreen identik MyBest) */}
      {!examStarted && (
        <div id="start-modal-backdrop" className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-md">
          <div className="modal-box w-full max-w-lg bg-white rounded-xl shadow-2xl border border-slate-200 p-6 sm:p-8 space-y-5 text-center">
            <div className="w-14 h-14 rounded-full bg-sky-100 text-[#0369A1] flex items-center justify-center mx-auto">
              <ShieldCheck className="w-8 h-8" aria-hidden="true" />
            </div>

            <div>
              <span className="text-[10px] font-mono font-bold uppercase tracking-wider text-[#0369A1] bg-[#0369A1]/10 px-2 py-0.5 rounded">
                {mode === "simulasi" ? "MODE SIMULASI MANDIRI" : "SISTEM UJIAN RESMI MYBEST"}
              </span>
              <h2 className="text-xl font-display font-bold text-slate-900 mt-2">
                Tata Tertib & Persiapan Ujian
              </h2>
              <p className="text-xs text-slate-600 mt-1">
                Harap baca petunjuk berikut sebelum memulai sesi pengerjaan soal.
              </p>
            </div>

            <div className="rules-list bg-slate-50 border border-slate-200 rounded-lg p-4 text-left text-xs text-slate-700 space-y-2">
              <p className="font-bold text-slate-900">Peraturan Pengerjaan CBT:</p>
              <ul className="list-disc list-inside space-y-1.5 text-slate-600 text-[11px]">
                <li>Ujian disarankan dilakukan dalam mode <strong>Layar Penuh (Fullscreen)</strong>.</li>
                <li>Setiap pilihan jawaban Anda akan <strong>tersimpan otomatis secara instan</strong>.</li>
                <li>Dilarang berpindah tab peramban atau membuka aplikasi lain selama ujian.</li>
                <li>Fitur klik kanan dan tombol pintasan salin teks dinonaktifkan oleh sistem.</li>
              </ul>
            </div>

            <div className="space-y-2 pt-2">
              <button
                type="button"
                id="btn-enter-fullscreen"
                onClick={startExam}
                className="btn-start w-full py-3 rounded-lg bg-[#0369A1] hover:bg-[#0284C7] text-white text-xs sm:text-sm font-bold transition-all shadow-md flex items-center justify-center gap-2"
              >
                <Play className="w-4 h-4 fill-current" aria-hidden="true" />
                <span>Masuk Mode Ujian (Fullscreen)</span>
              </button>

              <button
                type="button"
                id="btn-skip-fullscreen"
                onClick={() => {
                  // Fallback mulai ujian tanpa memicu fullscreen
                  startExam();
                }}
                className="text-[11px] text-slate-500 hover:text-slate-700 underline block mx-auto py-1"
              >
                Mulai Tanpa Fullscreen (Mode Jendela / Seluler)
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Violation Strike Modal */}
      <CbtViolationModal
        open={warningModalOpen}
        reason={warningReason}
        strikeCount={strikes}
        onReturn={returnToExam}
      />

      {/* Finish Confirmation Modal */}
      <CbtFinishModal
        open={finishModalOpen}
        totalSoal={questions.length}
        answeredCount={answeredCount}
        raguCount={raguCount}
        unansweredCount={unansweredCount}
        unsavedCount={unsavedCount}
        error={finishError}
        submitting={submitting}
        onCancel={() => {
          setFinishModalOpen(false);
          setFinishError(null);
        }}
        onConfirm={handleFinishExam}
      />
    </div>
  );
}

export default function QuizRoomPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen flex items-center justify-center p-6 bg-slate-900 text-white">
          <LoadingState label="Memuat ruang kuis CBT..." />
        </div>
      }
    >
      <QuizRoomContent />
    </Suspense>
  );
}
