"use client";

import { useEffect, useState } from "react";
import { Loader2, UserCheck } from "lucide-react";
import { apiFetch, clearApiCache, useApi, type AuthMeResponse } from "@/lib/api";

const AUTO_ABSEN_ENDPOINT = "/v1/elearning/auto-attendance";
// Sama dengan AUTO_ATTENDANCE_NIM di backend: menu hanya muncul untuk NIM ini.
const AUTO_ABSEN_NIM = "15260225";

interface AutoAbsenStatus {
  nim: string;
  enabled: boolean;
  locked: boolean;
  message?: string;
}

/**
 * Saklar presensi otomatis di halaman Presensi. Hanya tampil untuk NIM yang
 * dikunci; backend tetap menolak NIM lain walaupun request dipanggil langsung.
 */
export function AutoAbsenCard() {
  const meApi = useApi<AuthMeResponse>("/v1/auth/me");
  const eligible = meApi.data?.nim === AUTO_ABSEN_NIM;
  const statusApi = useApi<AutoAbsenStatus>(
    eligible ? AUTO_ABSEN_ENDPOINT : "",
    { skipCache: true, refreshMs: null }
  );
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ ok: boolean; message: string } | null>(null);

  useEffect(() => {
    if (statusApi.data) setEnabled(Boolean(statusApi.data.enabled));
  }, [statusApi.data]);

  if (!eligible) return null;

  async function toggle() {
    if (busy) return;
    const next = !enabled;
    setBusy(true);
    setFeedback(null);
    try {
      const result = await apiFetch<AutoAbsenStatus>(AUTO_ABSEN_ENDPOINT, {
        method: "POST",
        json: { enabled: next },
      });
      setEnabled(Boolean(result.enabled));
      clearApiCache(AUTO_ABSEN_ENDPOINT);
      setFeedback({
        ok: true,
        message:
          result.message ||
          (result.enabled ? "Auto Absen diaktifkan." : "Auto Absen dimatikan."),
      });
    } catch (error) {
      setFeedback({
        ok: false,
        message: error instanceof Error ? error.message : "Gagal mengubah Auto Absen.",
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      aria-labelledby="auto-absen-title"
      className="glass-card flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:justify-between sm:p-5"
      style={enabled ? { borderColor: "#0F766E" } : undefined}
    >
      <div className="flex min-w-0 items-start gap-3">
        <span className="px-icon h-10 w-10 shrink-0">
          <UserCheck className="h-5 w-5" aria-hidden="true" />
        </span>
        <div className="min-w-0">
          <h2 id="auto-absen-title" className="text-sm font-bold text-foreground">
            Auto Absen
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-secondary">
            Absen otomatis saat sesi presensi kelas dibuka. Hanya berlaku untuk NIM{" "}
            <span className="font-mono font-semibold text-foreground">{AUTO_ABSEN_NIM}</span>.
          </p>
          {feedback && (
            <p
              role="status"
              className={`mt-2 text-xs ${feedback.ok ? "text-[#0F766E]" : "text-[#BE123C]"}`}
            >
              {feedback.message}
            </p>
          )}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-3">
        <span
          className={`font-mono text-[10px] font-bold uppercase tracking-wider ${
            enabled ? "text-[#0F766E]" : "text-secondary"
          }`}
          aria-live="polite"
        >
          {statusApi.loading && !statusApi.data ? "Memuat..." : enabled ? "Aktif" : "Mati"}
        </span>
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          aria-label="Auto Absen"
          disabled={busy || statusApi.loading}
          onClick={toggle}
          className={`relative inline-flex h-7 w-12 shrink-0 items-center rounded-[999px] border transition-colors duration-200 disabled:opacity-60 ${
            enabled ? "border-[#0F766E] bg-[#0F766E]" : "border-[#CFE2EE] bg-[#EAF3F9]"
          }`}
        >
          <span
            className={`inline-flex h-5 w-5 items-center justify-center rounded-[999px] bg-white shadow-sm transition-transform duration-200 ${
              enabled ? "translate-x-[22px]" : "translate-x-1"
            }`}
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin text-[#0369A1]" aria-hidden="true" />}
          </span>
        </button>
      </div>
    </section>
  );
}
