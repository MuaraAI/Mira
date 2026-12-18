"use client";

import { useEffect } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { ArrowUpRight, Check, Github, X } from "lucide-react";
import { FocusDialog } from "@/components/FocusDialog";
import { WhatsAppGlyph } from "@/components/SocialIcons";
import { FOUNDER_WA_URL, GITHUB_URL } from "@/lib/public-links";
import { lockScroll } from "@/lib/scroll-lock";

const REQUIREMENTS = [
  "Mahasiswa aktif Universitas Bina Sarana Informatika (UBSI)",
  "Anggota Komunitas MuaraAI",
];

export function KontribusiModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    return lockScroll();
  }, [open]);

  if (!open || typeof document === "undefined") return null;

  return createPortal(
    <div className="fixed inset-0 z-[70] flex items-end justify-center sm:items-center sm:p-4">
      <div
        className="modal-backdrop fixed inset-0 bg-[#072033]/55 backdrop-blur-[2px]"
        onClick={onClose}
        aria-hidden="true"
      />

      <FocusDialog
        open={open}
        onClose={onClose}
        labelledBy="kontribusi-modal-title"
        className="sheet-panel relative z-10 max-h-[92dvh] w-full overflow-y-auto rounded-t-[14px] border-[1px] border-stroke bg-white shadow-2xl sm:max-w-xl sm:rounded-[14px]"
      >
        <div className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b-[1px] border-stroke bg-white/95 px-4 py-3 backdrop-blur-sm sm:px-6">
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-[#0369A1]">
            IKUT KEMBANGKAN MIRA
          </p>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tutup popup kontribusi"
            className="-mr-1.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-[6px] text-secondary transition-colors hover:bg-[#F0F7FB] hover:text-foreground"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <div className="p-4 sm:p-6">
          <h2
            id="kontribusi-modal-title"
            className="font-home-display text-[clamp(1.25rem,3vw,1.7rem)] leading-[1.18] tracking-[-0.01em] text-foreground"
          >
            Mau bantu ngembangin Mira?
          </h2>
          <p className="mt-3 text-[13.5px] leading-[1.7] text-secondary sm:text-[14px]">
            Mira dikerjain bareng secara terbuka di GitHub. Kalau kamu pengin ikut nambah fitur,
            benerin bug, atau ngerapihin tampilan, kamu bisa gabung jadi kontributor.
          </p>

          <div className="mt-5 rounded-[8px] border-[1px] border-stroke bg-surface-alt p-3.5">
            <p className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-secondary">Syarat</p>
            <ul className="mt-2 space-y-1.5">
              {REQUIREMENTS.map((item) => (
                <li key={item} className="flex items-start gap-2 text-[13.5px] text-foreground">
                  <Check className="mt-0.5 h-4 w-4 shrink-0 text-[#0369A1]" aria-hidden="true" />
                  {item}
                </li>
              ))}
            </ul>
          </div>

          <p className="mt-4 text-[13.5px] leading-[1.7] text-secondary sm:text-[14px]">
            Tertarik? Hubungi Founder / Maintainer MuaraAI lewat WhatsApp. Nama kamu bakal
            ditampilkan di{" "}
            <Link href="/#kontributor" onClick={onClose} className="font-medium text-[#0369A1] underline underline-offset-2">
              daftar kontributor
            </Link>{" "}
            website Mira.
          </p>

          <div className="mt-5 grid gap-2 sm:grid-cols-2">
            <a
              href={FOUNDER_WA_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="group inline-flex min-h-[44px] items-center justify-center gap-2 whitespace-nowrap rounded-[6px] border-[1px] border-[#072033] bg-[#072033] px-4 text-sm font-medium text-white transition-colors duration-200 hover:bg-[#0B2C45]"
            >
              <WhatsAppGlyph className="h-4 w-4 shrink-0 text-[#7DD3FC]" />
              Hubungi Founder
            </a>
            <a
              href={GITHUB_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="group inline-flex min-h-[44px] items-center justify-center gap-2 whitespace-nowrap rounded-[6px] border-[1px] border-[#072033] bg-white px-4 text-sm font-medium text-foreground transition-colors duration-200 hover:bg-[#F0F7FB]"
            >
              <Github className="h-4 w-4 shrink-0 text-[#0369A1]" aria-hidden="true" />
              Lihat Repo GitHub
              <ArrowUpRight className="h-3.5 w-3.5 shrink-0 text-secondary" aria-hidden="true" />
            </a>
          </div>
        </div>
      </FocusDialog>
    </div>,
    document.body
  );
}
