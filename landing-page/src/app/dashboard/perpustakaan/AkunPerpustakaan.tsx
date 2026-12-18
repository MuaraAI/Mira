"use client";

import { useState } from "react";
import Link from "next/link";
import { Lock } from "lucide-react";
import { type ApiError, useApi, useRequireSession } from "@/lib/api";
import { Pager } from "@/components/Pager";
import { SiakadGateNotice, siakadGateIssue } from "@/components/SiakadGateNotice";
import { EmptyState, ErrorState, LoadingState, primaryButtonClass } from "@/components/dashboard-ui";

const PER_PAGE = 20;
const NO_REFRESH = { refreshMs: null };

type Row = Record<string, unknown>;

const SECTIONS = [
  {
    key: "loans",
    label: "Pinjaman",
    title: "nib",
    cols: [
      ["tgl_pinjam", "Dipinjam"],
      ["tgl_harus_kembali", "Batas kembali"],
      ["tgl_kembali", "Dikembalikan"],
      ["telat", "Telat (hari)"],
      ["denda", "Denda"],
    ],
  },
  {
    key: "bookings",
    label: "Booking",
    title: "kode_booking",
    cols: [
      ["kode_buku", "Kode buku"],
      ["tgl_booking", "Tanggal booking"],
      ["tgl_ambil", "Tanggal ambil"],
      ["perpustakaan", "Perpustakaan"],
    ],
  },
  {
    key: "fines",
    label: "Denda",
    title: "nib",
    cols: [
      ["tgl_pinjam", "Dipinjam"],
      ["tgl_harus_kembali", "Batas kembali"],
      ["telat", "Telat (hari)"],
      ["denda", "Denda"],
    ],
  },
  {
    key: "proposals",
    label: "Usulan Buku",
    title: "judul",
    cols: [
      ["penulis", "Penulis"],
      ["penerbit", "Penerbit"],
      ["tahun", "Tahun"],
      ["tgl_entry", "Diusulkan"],
      ["alasan", "Alasan"],
    ],
  },
] as const;

interface Profile {
  nim: string | null;
  nama: string | null;
  kode_kampus: string | null;
  kode_prodi: string | null;
  kelas: string | null;
}

interface Dashboard {
  belum_pernah_pinjam: boolean;
  aktivitas: { waktu: string; teks: string }[];
}

interface Table {
  total: number;
  items: Row[];
}

const text = (v: unknown) => (v == null || v === "" ? "-" : String(v));

function GateError({ error, onRetry }: { error: ApiError; onRetry: () => void }) {
  const issue = siakadGateIssue(error);
  if (issue) return <SiakadGateNotice kind={issue} />;
  return <ErrorState error={error} onRetry={onRetry} />;
}

export function AkunPerpustakaan() {
  const { hasSiakad, checking } = useRequireSession();
  const [section, setSection] = useState<(typeof SECTIONS)[number]["key"]>("loans");
  const [page, setPage] = useState(1);

  const profileApi = useApi<Profile>(hasSiakad ? "/v1/elibrary/me/profile" : "", NO_REFRESH);
  const dashApi = useApi<Dashboard>(hasSiakad ? "/v1/elibrary/me" : "", NO_REFRESH);
  const tableApi = useApi<Table>(
    hasSiakad ? `/v1/elibrary/me/${section}?page=${page}&per_page=${PER_PAGE}` : "",
    NO_REFRESH,
  );

  if (checking) return <LoadingState label="Memeriksa tautan SIAKAD..." />;

  if (!hasSiakad) {
    return (
      <div className="glass-card p-6 border-l-4 border-l-[#92400E] space-y-3">
        <div className="flex items-start gap-3">
          <Lock className="w-5 h-5 text-[#92400E] shrink-0 mt-0.5" aria-hidden="true" />
          <div className="space-y-1">
            <h2 className="font-display font-bold text-base text-foreground">Akun E-Library terbuka setelah SIAKAD tertaut</h2>
            <p className="text-sm text-secondary leading-relaxed">
              E-Library kampus memakai NIM dan password SIAKAD. Tautkan SIAKAD sekali di Sesi &amp; Keamanan, lalu riwayat
              pinjaman, booking, denda, dan usulan bukumu langsung tampil di sini.
            </p>
          </div>
        </div>
        <Link href="/dashboard/sesi" className={primaryButtonClass}>
          Tautkan SIAKAD
        </Link>
      </div>
    );
  }

  const current = SECTIONS.find((s) => s.key === section)!;
  const totalPages = Math.max(1, Math.ceil((tableApi.data?.total ?? 0) / PER_PAGE));
  const profile = profileApi.data;
  // Login dicatat tiap Mira memperbarui sesi E-Library: bukan aktivitas user, jadi disaring.
  const activities = (dashApi.data?.aktivitas ?? []).filter((a) => !/melakukan login/i.test(a.teks));

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="glass-card p-5 space-y-2">
          <span className="block text-[10px] font-mono uppercase text-secondary font-bold">Anggota E-Library</span>
          {profileApi.loading ? (
            <LoadingState label="Memuat profil..." />
          ) : profileApi.error ? (
            <GateError error={profileApi.error} onRetry={profileApi.reload} />
          ) : (
            <>
              <p className="font-bold text-foreground break-words">{text(profile?.nama)}</p>
              <p className="text-xs text-secondary font-mono">{text(profile?.nim)}</p>
              <p className="text-xs text-secondary">
                Kampus {text(profile?.kode_kampus)} | Prodi {text(profile?.kode_prodi)} | Kelas {text(profile?.kelas)}
              </p>
            </>
          )}
        </div>
        <div className="glass-card p-5 space-y-2 lg:col-span-2">
          <span className="block text-[10px] font-mono uppercase text-secondary font-bold">Aktivitas terakhir</span>
          {dashApi.loading ? (
            <LoadingState label="Memuat aktivitas..." />
          ) : dashApi.error ? (
            <GateError error={dashApi.error} onRetry={dashApi.reload} />
          ) : activities.length ? (
            <ul className="space-y-1.5 text-xs">
              {activities.slice(0, 5).map((a, i) => (
                <li key={i} className="flex flex-col sm:flex-row sm:gap-3">
                  <span className="font-mono text-secondary shrink-0">{a.waktu}</span>
                  <span className="text-foreground break-words">{a.teks}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-secondary">
              {dashApi.data?.belum_pernah_pinjam ? "Kamu belum pernah meminjam buku." : "Belum ada aktivitas."}
            </p>
          )}
        </div>
      </div>

      <div className="flex flex-wrap gap-2" role="group" aria-label="Pilih riwayat">
        {SECTIONS.map((s) => (
          <button
            key={s.key}
            type="button"
            aria-pressed={section === s.key}
            onClick={() => {
              setSection(s.key);
              setPage(1);
            }}
            className={`min-h-9 px-3 rounded-pill text-xs font-semibold border transition-colors ${
              section === s.key
                ? "bg-[#0369A1] border-[#0369A1] text-white"
                : "bg-white border-stroke text-foreground hover:border-[#0369A1]/40"
            }`}
          >
            {s.label}
          </button>
        ))}
      </div>

      {tableApi.loading ? (
        <LoadingState label={`Memuat ${current.label.toLowerCase()}...`} />
      ) : tableApi.error ? (
        <GateError error={tableApi.error} onRetry={tableApi.reload} />
      ) : !tableApi.data?.items.length ? (
        <EmptyState title={`Belum ada data ${current.label.toLowerCase()}.`} />
      ) : (
        <div className="space-y-3">
          {tableApi.data.items.map((row, i) => (
            <div key={i} className="glass-card p-4">
              <p className="font-bold text-sm text-foreground break-words">{text(row[current.title])}</p>
              <dl className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1 text-xs">
                {current.cols.map(([key, label]) => (
                  <div key={key} className="flex gap-2 min-w-0">
                    <dt className="text-secondary shrink-0">{label}:</dt>
                    <dd className="text-foreground break-words min-w-0">{text(row[key])}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
          <Pager page={page} total={totalPages} onChange={setPage} />
        </div>
      )}
    </div>
  );
}
