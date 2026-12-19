"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { X } from "lucide-react";
import { FocusDialog } from "@/components/FocusDialog";
import { lockScroll } from "@/lib/scroll-lock";
import pkg from "../../package.json";

const SEEN_KEY = "mira:seen-version";

// Perbarui setiap rilis. Versi tanpa entri di sini tetap dicatat diam-diam (tanpa popup).
const RELEASE_NOTES: Record<string, string[]> = {
  "5.0.0": [
    "E-Journal UBSI: 23 jurnal, pencarian artikel, abstrak, dan PDF.",
    "Repository Riset dan Perpustakaan dengan pencarian dan filter lengkap.",
    "Kuis essay, kuesioner presensi, diskusi, dan TOEFL MyBest langsung di Mira.",
    "Jadwal Ujian Online membaca kartu portal 2026 dan jam server untuk hitung mundur.",
    "Notifikasi tidak basi lagi: pengumuman dan jadwal ujian dikirim sekali saja.",
    "Dashboard lebih ringan: daftar tugas tidak menunggu mata kuliah yang lambat.",
  ],
};

export function WhatsNewModal() {
  const [open, setOpen] = useState(false);
  const notes = RELEASE_NOTES[pkg.version];

  useEffect(() => {
    try {
      const seen = localStorage.getItem(SEEN_KEY);
      if (seen === pkg.version) return;
      localStorage.setItem(SEEN_KEY, pkg.version);
      if (notes) setOpen(true);
    } catch {
      // localStorage diblokir (mode privat ketat): lewati popup.
    }
  }, [notes]);

  useEffect(() => {
    if (!open) return;
    return lockScroll();
  }, [open]);

  if (!open || !notes || typeof document === "undefined") return null;
  const close = () => setOpen(false);

  return createPortal(
    <div className="fixed inset-0 z-[70] flex items-end justify-center sm:items-center sm:p-4">
      <div className="modal-backdrop fixed inset-0 bg-[#072033]/55 backdrop-blur-[2px]" onClick={close} aria-hidden="true" />
      <FocusDialog
        open={open}
        onClose={close}
        labelledBy="whats-new-title"
        className="sheet-panel relative z-10 max-h-[92dvh] w-full overflow-y-auto rounded-t-[14px] border-[1px] border-stroke bg-white shadow-2xl sm:max-w-lg sm:rounded-[14px]"
      >
        <div className="flex items-center justify-between gap-3 border-b-[1px] border-stroke px-4 py-3 sm:px-6">
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-[#0369A1]">Versi baru</p>
          <button
            type="button"
            onClick={close}
            aria-label="Tutup info versi baru"
            className="-mr-1.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-[6px] text-secondary transition-colors hover:bg-[#F0F7FB] hover:text-foreground"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>
        <div className="p-4 sm:p-6">
          <h2 id="whats-new-title" className="font-home-display text-[clamp(1.25rem,3vw,1.6rem)] leading-[1.2] text-foreground">
            Mira v{pkg.version} sudah hadir
          </h2>
          <ul className="mt-4 space-y-2.5">
            {notes.map((note) => (
              <li key={note} className="flex gap-2.5 text-[13.5px] leading-[1.6] text-secondary sm:text-[14px]">
                <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#0369A1]/60" aria-hidden="true" />
                <span>{note}</span>
              </li>
            ))}
          </ul>
          <div className="mt-6 grid gap-2 sm:grid-cols-2">
            <Link
              href="/dashboard/tentang"
              onClick={close}
              className="inline-flex min-h-[44px] items-center justify-center rounded-[6px] border-[1px] border-[#072033] bg-[#072033] px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-[#0369A1]"
            >
              Lihat changelog lengkap
            </Link>
            <button
              type="button"
              onClick={close}
              className="inline-flex min-h-[44px] items-center justify-center rounded-[6px] border-[1px] border-stroke bg-white px-4 py-2 text-sm font-medium text-foreground transition-colors hover:border-[#072033]"
            >
              Oke, mengerti
            </button>
          </div>
        </div>
      </FocusDialog>
    </div>,
    document.body,
  );
}
