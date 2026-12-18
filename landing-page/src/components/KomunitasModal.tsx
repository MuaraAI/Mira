"use client";

import { useEffect } from "react";
import { createPortal } from "react-dom";
import Image from "next/image";
import { X } from "lucide-react";
import { FocusDialog } from "@/components/FocusDialog";
import { COMMUNITY_LINKS, COMMUNITY_TOPICS } from "@/components/SocialIcons";
import { lockScroll } from "@/lib/scroll-lock";

export function KomunitasModal({ open, onClose }: { open: boolean; onClose: () => void }) {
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
        labelledBy="komunitas-modal-title"
        className="sheet-panel relative z-10 max-h-[92dvh] w-full overflow-y-auto rounded-t-[14px] border-[1px] border-stroke bg-white shadow-2xl sm:max-w-2xl sm:rounded-[14px]"
      >
        <div className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b-[1px] border-stroke bg-white/95 px-4 py-3 backdrop-blur-sm sm:px-6">
          <p className="font-mono text-[11px] uppercase tracking-[0.16em] text-[#0369A1]">
            KOMUNITAS MUARA AI
          </p>
          <button
            type="button"
            onClick={onClose}
            aria-label="Tutup popup komunitas"
            className="-mr-1.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-[6px] text-secondary transition-colors hover:bg-[#F0F7FB] hover:text-foreground"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <div className="grid gap-6 p-4 sm:p-6 lg:grid-cols-[1fr_auto] lg:items-center">
          <div className="min-w-0">
            <h2
              id="komunitas-modal-title"
              className="font-home-display text-[clamp(1.25rem,3vw,1.7rem)] leading-[1.18] tracking-[-0.01em] text-foreground"
            >
              Gabung komunitas, terbuka untuk umum
            </h2>
            <p className="mt-3 text-[13.5px] leading-[1.7] text-secondary sm:text-[14px]">
              Siapa pun bisa join, nggak harus mahasiswa UBSI. Tempat ngobrol soal AI, pamer
              project, bagi ilmu, sampai kasih saran atau laporin masalah di Mira langsung ke tim
              pembuatnya.
            </p>

            <ul className="mt-4 flex flex-wrap gap-1.5">
              {COMMUNITY_TOPICS.map((topic) => (
                <li
                  key={topic}
                  className="rounded-[6px] border-[1px] border-stroke bg-surface-alt px-2.5 py-1 text-[12px] text-foreground"
                >
                  {topic}
                </li>
              ))}
            </ul>

            <div className="mt-5 grid gap-2 sm:grid-cols-2">
              {COMMUNITY_LINKS.map(({ id, short, href, icon: Icon }) => (
                <a
                  key={id}
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="group inline-flex min-h-[44px] items-center justify-center gap-2 whitespace-nowrap rounded-[6px] border-[1px] border-[#072033] bg-white px-4 py-2 text-sm font-medium text-foreground transition-colors duration-200 hover:bg-[#072033] hover:text-white"
                >
                  <Icon className="h-4 w-4 shrink-0 text-[#0369A1] transition-colors group-hover:text-[#7DD3FC]" />
                  Gabung {short}
                </a>
              ))}
            </div>
          </div>

          {/* QR hanya di layar lebar: di HP, tombol di atas langsung membuka WhatsApp. */}
          <figure className="hidden w-[188px] rounded-[8px] border-[1px] border-stroke bg-white p-3 text-center lg:block">
            <Image
              src="/komunitas/whatsapp-qr.svg"
              alt="Kode QR untuk bergabung ke grup WhatsApp MuaraAI General"
              width={160}
              height={160}
              unoptimized
              className="mx-auto h-[160px] w-[160px]"
            />
            <figcaption className="mt-2.5 text-[11px] leading-snug text-secondary">
              Scan pakai kamera HP untuk join grup WhatsApp
            </figcaption>
          </figure>
        </div>
      </FocusDialog>
    </div>,
    document.body
  );
}
