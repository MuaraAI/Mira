"use client";

import { useState } from "react";
import { Link2Off, RefreshCw } from "lucide-react";
import { apiFetch, ApiError, clearApiCache, notifyAuthChanged } from "@/lib/api";
import { ghostButtonClass, inputClass } from "@/components/dashboard-ui";
import { notifySecurityChanged } from "@/lib/security";
import type { MeLinks } from "@/components/CampusSystemsCard";

/** Tautan/lepas akun BSI.ID (E-KTM) untuk panel Sesi & Keamanan. */
export function BsiidLinkCard({
  me,
  onChanged,
}: {
  me: MeLinks | null;
  onChanged?: () => void;
}) {
  const linked = Boolean(me?.links?.bsiid?.linked);
  const needsRelink = me?.links?.bsiid?.status === "needs_relink";
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState<"link" | "unlink" | null>(null);
  const [feedback, setFeedback] = useState<{ ok: boolean; message: string } | null>(null);

  function refreshCaches() {
    clearApiCache("/v1/auth/me");
    clearApiCache("/v1/auth/security");
    clearApiCache("/v1/bsiid/");
    notifyAuthChanged();
    notifySecurityChanged();
    onChanged?.();
  }

  async function linkBsiid(event: React.FormEvent) {
    event.preventDefault();
    if (!password.trim() || busy) return;
    setBusy("link");
    setFeedback(null);
    try {
      await apiFetch("/v1/auth/credentials", {
        method: "POST",
        json: { system: "bsiid", password: password.trim() },
      });
      setFeedback({ ok: true, message: "BSI.ID berhasil ditautkan (beta, mode baca saja)." });
      setPassword("");
      refreshCaches();
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      setFeedback({
        ok: false,
        message: apiErr?.message ?? "Gagal menautkan BSI.ID. Coba lagi.",
      });
    } finally {
      setBusy(null);
    }
  }

  async function unlinkBsiid() {
    if (busy) return;
    setBusy("unlink");
    setFeedback(null);
    try {
      await apiFetch("/v1/auth/credentials/bsiid", { method: "DELETE" });
      setFeedback({ ok: true, message: "Tautan BSI.ID dilepas." });
      refreshCaches();
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      setFeedback({ ok: false, message: apiErr?.message ?? "Gagal melepas tautan BSI.ID." });
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-3 border-t border-stroke/60 pt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs font-bold uppercase tracking-wider text-secondary">
          Tautan BSI.ID (E-KTM)
          <span className="ml-2 border border-amber-300 bg-amber-100 px-1.5 py-0.5 font-mono text-[10px] font-bold text-amber-800">
            BETA
          </span>
        </p>
        <span
          className={`font-mono text-[10px] font-bold uppercase tracking-wider ${
            linked ? "text-[#0F766E]" : "text-secondary"
          }`}
        >
          {linked ? "Tertaut" : needsRelink ? "Perlu tautkan ulang" : "Belum tertaut"}
        </span>
      </div>

      {linked ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-[11px] leading-relaxed text-secondary">
            BSI.ID hanya dibaca untuk tagihan, angsuran, riwayat bayar, saldo BSI Pay, dan info biaya.
            Tidak ada pembayaran atau perubahan data yang dilakukan dari Mira.
          </p>
          <button
            type="button"
            onClick={unlinkBsiid}
            disabled={busy !== null}
            className={`${ghostButtonClass} shrink-0 text-xs text-[#BE123C] hover:border-[#BE123C]/40`}
          >
            <Link2Off className="h-3.5 w-3.5" aria-hidden="true" />
            {busy === "unlink" ? "Melepas..." : "Lepas tautan BSI.ID"}
          </button>
        </div>
      ) : (
        <form onSubmit={linkBsiid} className="space-y-2">
          <p className="text-[11px] leading-relaxed text-secondary">
            {needsRelink
              ? "Sesi BSI.ID atau password tersimpan sudah tidak berlaku. Tautkan ulang dengan password BSI.ID terbaru."
              : "Masukkan password BSI.ID (biasanya sama dengan password MyBest) untuk membuka layanan Biaya Kuliah di Mira."}
          </p>
          <div className="flex flex-col gap-2 sm:flex-row">
            <label className="sr-only" htmlFor="bsiid-password">
              Password BSI.ID
            </label>
            <input
              id="bsiid-password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              placeholder="Password BSI.ID"
              className={`${inputClass} min-w-0 flex-1`}
              required
            />
            <button
              type="submit"
              disabled={busy !== null}
              className={`${ghostButtonClass} shrink-0 text-xs`}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {busy === "link" ? "Memeriksa..." : "Tautkan BSI.ID"}
            </button>
          </div>
        </form>
      )}

      {feedback && (
        <p
          role="status"
          className={`text-xs leading-relaxed ${feedback.ok ? "text-[#0F766E]" : "text-[#BE123C]"}`}
        >
          {feedback.message}
        </p>
      )}
    </div>
  );
}
