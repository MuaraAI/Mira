"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";

export function Pager({ page, total, onChange }: { page: number; total: number; onChange: (p: number) => void }) {
  if (total <= 1) return null;
  const btn =
    "inline-flex items-center justify-center min-h-11 min-w-11 rounded-pill border border-stroke bg-white text-foreground disabled:opacity-40 hover:border-[#0369A1]/40";
  return (
    <nav aria-label="Navigasi halaman" className="flex items-center justify-center gap-3 text-xs text-secondary">
      <button type="button" className={btn} disabled={page <= 1} onClick={() => onChange(page - 1)} aria-label="Halaman sebelumnya">
        <ChevronLeft className="w-4 h-4" aria-hidden="true" />
      </button>
      <span>
        Halaman <strong className="text-foreground">{page}</strong> dari {total}
      </span>
      <button type="button" className={btn} disabled={page >= total} onClick={() => onChange(page + 1)} aria-label="Halaman berikutnya">
        <ChevronRight className="w-4 h-4" aria-hidden="true" />
      </button>
    </nav>
  );
}
