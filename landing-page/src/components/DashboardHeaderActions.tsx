"use client";

import { useState } from "react";
import { Code2, Heart, Users } from "lucide-react";
import { TraktirModal } from "@/components/TraktirModal";
import { KomunitasModal } from "@/components/KomunitasModal";
import { KontribusiModal } from "@/components/KontribusiModal";

export function DashboardHeaderActions({ compact = false }: { compact?: boolean }) {
  const [traktirOpen, setTraktirOpen] = useState(false);
  const [komunitasOpen, setKomunitasOpen] = useState(false);
  const [kontribusiOpen, setKontribusiOpen] = useState(false);

  return (
    <>
      <div className="flex shrink-0 items-center gap-1.5">
        <button
          type="button"
          onClick={() => setTraktirOpen(true)}
          aria-label="Traktir Server Mira"
          title="Traktir Server Mira"
          aria-haspopup="dialog"
          aria-expanded={traktirOpen}
          className={`inline-flex shrink-0 items-center justify-center rounded-[6px] border-[1px] border-[#FECDD3] bg-[#FFF1F2] text-[#9F1239] transition-colors hover:border-[#9F1239] hover:bg-[#FFE4E6] ${
            compact ? "h-8 w-8" : "h-9 w-9"
          }`}
        >
          <Heart className="h-4 w-4 fill-current" aria-hidden="true" />
        </button>

        <button
          type="button"
          onClick={() => setKomunitasOpen(true)}
          aria-label="Gabung Komunitas MuaraAI"
          title="Gabung Komunitas MuaraAI"
          aria-haspopup="dialog"
          aria-expanded={komunitasOpen}
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-[6px] border-[1px] border-stroke bg-white font-medium text-foreground transition-colors hover:border-[#072033] hover:bg-[#F0F7FB] ${
            compact ? "h-8 w-8 justify-center" : "h-9 px-3 text-xs"
          }`}
        >
          <Users className="h-3.5 w-3.5 shrink-0 text-[#0369A1]" aria-hidden="true" />
          {!compact && <span>Komunitas</span>}
        </button>

        <button
          type="button"
          onClick={() => setKontribusiOpen(true)}
          aria-label="Ikut kembangkan Mira"
          title="Ikut kembangkan Mira"
          aria-haspopup="dialog"
          aria-expanded={kontribusiOpen}
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-[6px] border-[1px] border-stroke bg-white font-medium text-foreground transition-colors hover:border-[#072033] hover:bg-[#F0F7FB] ${
            compact ? "h-8 px-2.5 text-[11px]" : "h-9 px-3 text-xs"
          }`}
        >
          <Code2 className="h-3.5 w-3.5 shrink-0 text-[#0369A1]" aria-hidden="true" />
          <span>{compact ? "Kontribusi" : "Ikut Kembangkan"}</span>
        </button>
      </div>

      <TraktirModal open={traktirOpen} onClose={() => setTraktirOpen(false)} />
      <KomunitasModal open={komunitasOpen} onClose={() => setKomunitasOpen(false)} />
      <KontribusiModal open={kontribusiOpen} onClose={() => setKontribusiOpen(false)} />
    </>
  );
}
