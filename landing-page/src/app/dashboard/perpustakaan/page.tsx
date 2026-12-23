"use client";

import { useRef, useState } from "react";
import { BookOpen, Download, ExternalLink, Library, Search, X } from "lucide-react";
import { useApi, apiFetch } from "@/lib/api";
import { Dropdown } from "@/components/Dropdown";
import { Pager } from "@/components/Pager";
import { EmptyState, ErrorState, LoadingState, PageHeader, inputClass } from "@/components/dashboard-ui";
import { AkunPerpustakaan } from "./AkunPerpustakaan";

const COLLECTIONS = [
  { value: "buku", label: "Buku Teks" },
  { value: "semua", label: "Semua Koleksi" },
  { value: "ta", label: "Tugas Akhir" },
  { value: "skripsi", label: "Skripsi" },
  { value: "jurnal", label: "Jurnal" },
  { value: "prosiding", label: "Prosiding" },
  { value: "ebook", label: "E-Book" },
];
const KIND_LABEL: Record<string, string> = Object.fromEntries(COLLECTIONS.map((c) => [c.value, c.label]));

// Urutan dan label field detail; field lain dari backend diabaikan.
const DETAIL_FIELDS: [string, string][] = [
  ["penulis", "Penulis"],
  ["nama", "Nama"],
  ["nim", "NIM"],
  ["prodi", "Prodi"],
  ["kampus", "Kampus"],
  ["pembimbing", "Pembimbing"],
  ["penerbit", "Penerbit"],
  ["publisher", "Penerbit"],
  ["tahun", "Tahun"],
  ["edisi", "Edisi"],
  ["bahasa", "Bahasa"],
  ["isbn", "ISBN"],
  ["issn_isbn", "ISSN/ISBN"],
  ["kategori", "Kategori"],
  ["kode_klasifikasi", "Klasifikasi"],
  ["kode_buku", "Kode buku"],
  ["kode", "Kode"],
  ["tajuk_subjek", "Subjek"],
  ["deskripsi", "Fisik"],
  ["eksemplar", "Eksemplar"],
  ["stok", "Stok"],
  ["status_akses", "Akses"],
  ["disimpan_di", "Disimpan di"],
  ["terakhir_update", "Diperbarui"],
  ["dilihat", "Dilihat"],
];

interface LibItem {
  kind?: string;
  id: string;
  title: string;
  url: string;
  authors?: string[];
  publisher?: string | null;
  year?: number | null;
  classification?: string | null;
  copies?: number | null;
  views?: number | null;
  abstract?: string | null;
  cover_url?: string | null;
  category?: string | null;
}

interface SearchResponse {
  total_count: number;
  page_size?: number;
  items: LibItem[];
}

type Detail = Record<string, unknown> & {
  judul_buku?: string;
  judul?: string;
  sinopsis?: string;
  abstrak?: string;
  website?: string;
  login_required?: boolean;
  opsi_perpustakaan?: { kode: string; nama: string; stok: number }[];
};

interface DownloadsResponse {
  items: { no: number; nama: string; kategori: string; tanggal_update: string; url: string }[];
}

type Filter = { kind: "year"; from: string; to: string } | { kind: "publisher"; publisher: string };

const NO_REFRESH = { refreshMs: null };
const MAX_PAGE = 5000;
const isHttp = (u: unknown): u is string => typeof u === "string" && /^https?:\/\//.test(u);
const show = (v: unknown) => (Array.isArray(v) ? v.join(", ") : String(v));
const filled = (v: unknown) => v != null && v !== "" && !(Array.isArray(v) && v.length === 0);

function filterPath(f: Filter, page: number) {
  return f.kind === "year"
    ? `/v1/elibrary/filter/year?year_from=${f.from}&year_to=${f.to}&page=${page}`
    : `/v1/elibrary/filter/publisher?publisher=${encodeURIComponent(f.publisher)}&page=${page}`;
}

function Katalog() {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("buku");
  const [submitted, setSubmitted] = useState({ q: "algoritma", opsi: "buku" });
  const [filter, setFilter] = useState<Filter | null>(null);
  const [yearFrom, setYearFrom] = useState("");
  const [yearTo, setYearTo] = useState("");
  const [publisher, setPublisher] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<LibItem | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const detailReq = useRef(0);

  const listApi = useApi<SearchResponse>(
    filter
      ? filterPath(filter, page)
      : `/v1/elibrary/search?q=${encodeURIComponent(submitted.q)}&opsi=${submitted.opsi}&page=${page}`,
    NO_REFRESH,
  );
  const downloadsApi = useApi<DownloadsResponse>("/v1/elibrary/downloads?per_page=20", NO_REFRESH);

  const items = listApi.data?.items ?? [];
  const totalCount = listApi.data?.total_count ?? 0;
  const totalPages = Math.min(MAX_PAGE, Math.max(1, Math.ceil(totalCount / (listApi.data?.page_size || 10))));
  const itemKind = (it: LibItem) => it.kind || (filter || submitted.opsi === "semua" ? "buku" : submitted.opsi);

  function reset() {
    detailReq.current += 1;
    setPage(1);
    setSelected(null);
    setDetail(null);
    setDetailLoading(false);
  }

  function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    if (!query.trim()) return;
    setSubmitted({ q: query.trim(), opsi: category });
    setFilter(null);
    reset();
  }

  function applyYear(e: React.FormEvent) {
    e.preventDefault();
    if (!/^\d{4}$/.test(yearFrom) || !/^\d{4}$/.test(yearTo)) return;
    const [from, to] = Number(yearFrom) <= Number(yearTo) ? [yearFrom, yearTo] : [yearTo, yearFrom];
    setFilter({ kind: "year", from, to });
    reset();
  }

  function applyPublisher(e: React.FormEvent) {
    e.preventDefault();
    if (!publisher.trim()) return;
    setFilter({ kind: "publisher", publisher: publisher.trim() });
    reset();
  }

  async function handleSelect(it: LibItem) {
    const req = ++detailReq.current;
    setSelected(it);
    setDetail(null);
    setDetailLoading(true);
    try {
      const data = await apiFetch<Detail>(`/v1/elibrary/item/${itemKind(it)}/${encodeURIComponent(it.id)}`);
      if (req === detailReq.current) setDetail(data);
    } catch {
      // detail tetap null: tampil pesan gagal
    } finally {
      if (req === detailReq.current) setDetailLoading(false);
    }
  }

  const label = filter
    ? filter.kind === "year"
      ? `Buku terbitan ${filter.from} s/d ${filter.to}`
      : `Buku penerbit "${filter.publisher}"`
    : `Kata kunci "${submitted.q}" (${KIND_LABEL[submitted.opsi] ?? submitted.opsi})`;

  const longText = detail?.sinopsis || detail?.abstrak;
  const detailView = detailLoading ? (
    <LoadingState label="Memuat detail koleksi..." />
  ) : detail && selected ? (
    <div className="space-y-3 text-xs">
      <h3 className="font-bold text-foreground text-sm leading-snug break-words">
        {detail.judul_buku || detail.judul || selected.title}
      </h3>
      <dl className="grid grid-cols-1 gap-y-1">
        {DETAIL_FIELDS.filter(([k]) => filled(detail[k])).map(([k, l]) => (
          <div key={k} className="flex gap-2 min-w-0">
            <dt className="text-secondary shrink-0 w-24">{l}</dt>
            <dd className="text-foreground break-words min-w-0">{show(detail[k])}</dd>
          </div>
        ))}
      </dl>
      {detail.opsi_perpustakaan?.length ? (
        <div className="pt-2 border-t border-stroke/60">
          <span className="block text-[10px] font-mono uppercase text-secondary font-bold mb-1.5">Stok per perpustakaan</span>
          <div className="flex flex-wrap gap-1.5">
            {detail.opsi_perpustakaan.map((o) => (
              <span key={o.kode} className="px-2 py-0.5 rounded-pill bg-[#F0F7FB] border border-stroke text-[11px] text-foreground">
                {o.nama} <strong>{o.stok}</strong>
              </span>
            ))}
          </div>
        </div>
      ) : null}
      {longText && (
        <div className="pt-2 border-t border-stroke/60">
          <span className="block text-[10px] font-mono uppercase text-secondary font-bold mb-1">
            {detail.sinopsis ? "Sinopsis" : "Abstrak"}
          </span>
          <p className="text-foreground leading-relaxed max-h-60 overflow-y-auto whitespace-pre-line">{longText}</p>
        </div>
      )}
      {detail.login_required && (
        <p className="p-2.5 rounded-sm bg-[#FFF7ED] border border-[#FCD34D] text-[#92400E] leading-relaxed">
          E-Book dibaca langsung di E-Library kampus dengan akun anggota (NIM dan password SIAKAD).
        </p>
      )}
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        {isHttp(detail.website) && (
          <a href={detail.website} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 font-semibold text-[#0369A1] hover:underline">
            Website jurnal <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
          </a>
        )}
        {isHttp(selected.url) && (
          <a href={selected.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 font-semibold text-[#0369A1] hover:underline">
            Buka di E-Library <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
          </a>
        )}
      </div>
    </div>
  ) : (
    <div className="text-center py-6 text-xs text-secondary">Gagal memuat detail koleksi.</div>
  );

  const smallInput = `${inputClass} min-w-0 flex-1 sm:w-28 sm:flex-none`;
  const ghostBtn = "min-h-11 px-4 rounded-pill border border-stroke bg-white text-xs font-semibold text-foreground hover:border-[#0369A1]/40";

  return (
    <div className="space-y-6">
      <div className="glass-card p-5 border-l-4 border-l-[#0369A1] space-y-4">
        <form onSubmit={handleSearch} className="flex flex-col sm:flex-row gap-3">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-secondary absolute left-3.5 top-1/2 -translate-y-1/2" aria-hidden="true" />
            <input
              type="search"
              aria-label="Cari judul, topik, atau pengarang"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              maxLength={100}
              placeholder="Cari judul, topik, pengarang (misal: Python, Jaringan, Akuntansi)..."
              className={`${inputClass} pl-10`}
            />
          </div>
          <Dropdown
            ariaLabel="Pilih jenis koleksi perpustakaan"
            value={category}
            onChange={setCategory}
            options={COLLECTIONS}
            className="sm:w-52 sm:shrink-0"
          />
          <button
            type="submit"
            className="inline-flex items-center justify-center gap-1.5 min-h-11 px-5 py-2.5 rounded-pill bg-[#0369A1] hover:bg-[#075985] text-white text-xs sm:text-sm font-semibold transition-all shadow-sm shrink-0"
          >
            <Search className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Cari Koleksi</span>
          </button>
        </form>

        <div className="pt-4 border-t border-stroke/60 grid grid-cols-1 xl:grid-cols-2 gap-3">
          <form onSubmit={applyYear} className="flex flex-wrap items-center gap-2">
            <span className="text-[10px] font-mono uppercase text-secondary font-bold w-full sm:w-auto">Tahun terbit</span>
            <div className="flex items-center gap-2 w-full sm:w-auto">
              <input aria-label="Dari tahun" inputMode="numeric" maxLength={4} placeholder="2020" value={yearFrom} onChange={(e) => setYearFrom(e.target.value.replace(/\D/g, ""))} className={smallInput} />
            <span className="text-secondary text-xs">s/d</span>
            <input aria-label="Sampai tahun" inputMode="numeric" maxLength={4} placeholder="2024" value={yearTo} onChange={(e) => setYearTo(e.target.value.replace(/\D/g, ""))} className={smallInput} />
            </div>
            <button type="submit" className={ghostBtn}>Terapkan</button>
          </form>
          <form onSubmit={applyPublisher} className="flex flex-wrap items-center gap-2">
            <span className="text-[10px] font-mono uppercase text-secondary font-bold w-full sm:w-auto">Penerbit</span>
            <input aria-label="Nama penerbit" maxLength={100} placeholder="Andi, Deepublish..." value={publisher} onChange={(e) => setPublisher(e.target.value)} className={`${inputClass} flex-1 min-w-0`} />
            <button type="submit" className={ghostBtn}>Terapkan</button>
          </form>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary px-1">
        <span className="min-w-0 break-words">
          <strong className="text-foreground">{label}</strong> | {totalCount} hasil
        </span>
        {filter && (
          <button type="button" onClick={() => { setFilter(null); reset(); }} className="inline-flex items-center gap-1 min-h-9 font-semibold text-[#0369A1] hover:underline">
            <X className="w-3.5 h-3.5" aria-hidden="true" /> Hapus filter
          </button>
        )}
      </div>

      {listApi.loading ? (
        <LoadingState label="Mencari koleksi perpustakaan..." />
      ) : listApi.error ? (
        <ErrorState error={listApi.error} onRetry={listApi.reload} />
      ) : items.length === 0 ? (
        <EmptyState mascot="/maskot/mura-buku-tumpuk.png" title="Tidak ada koleksi yang cocok." description="Coba kata kunci lain atau ganti jenis koleksi." />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2 space-y-3">
            {items.map((b) => {
              const active = selected?.id === b.id;
              const meta = [b.authors?.join(", "), b.year, b.publisher].filter(Boolean).join(" | ");
              const extra = [
                submitted.opsi === "semua" && !filter && b.kind ? KIND_LABEL[b.kind] ?? b.kind : null,
                b.category,
                b.classification ? `Klas. ${b.classification}` : null,
                b.copies != null ? `${b.copies} eksemplar` : null,
                b.views != null ? `${b.views}x dilihat` : null,
              ].filter(Boolean).join(" | ");
              return (
                <div key={`${b.kind}-${b.id}`}>
                  <button
                    type="button"
                    onClick={() => handleSelect(b)}
                    aria-pressed={active}
                    aria-label={`Lihat rincian ${b.title}`}
                    className={`glass-card p-4 sm:p-5 w-full text-left transition-all ${
                      active ? "border-[#0369A1] bg-[#F0F7FB]/60 shadow-sm" : "hover:border-[#0369A1]/30 hover:bg-[#F0F7FB]/30"
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      {isHttp(b.cover_url) ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={b.cover_url} alt="" width={40} height={56} loading="lazy" className="w-10 h-14 object-cover rounded-sm border border-stroke bg-[#F0F7FB] shrink-0" />
                      ) : (
                        <div className="w-8 h-8 rounded-sm bg-[#0369A1]/10 text-[#0369A1] flex items-center justify-center shrink-0 mt-0.5">
                          <BookOpen className="w-4 h-4" aria-hidden="true" />
                        </div>
                      )}
                      <div className="min-w-0">
                        <h3 className="font-bold text-foreground text-sm sm:text-base leading-snug break-words">{b.title}</h3>
                        {meta && <p className="mt-1 text-xs text-secondary break-words">{meta}</p>}
                        {extra && <p className="mt-0.5 text-[11px] text-secondary break-words">{extra}</p>}
                        {b.abstract && <p className="mt-2 text-xs text-foreground/80 line-clamp-2">{b.abstract}</p>}
                      </div>
                    </div>
                  </button>
                  {/* HP dan tablet: rincian tepat di bawah item yang ditap; desktop memakai panel samping. */}
                  {active && (
                    <div className="glass-card mt-2 p-4 lg:hidden" role="status">
                      {detailView}
                    </div>
                  )}
                </div>
              );
            })}
            <Pager page={page} total={totalPages} onChange={(p) => { detailReq.current += 1; setPage(p); setSelected(null); setDetail(null); setDetailLoading(false); }} />
          </div>

          <div className="hidden lg:col-span-1 lg:block">
            <div className="glass-card p-5 sticky top-20 space-y-4">
              <h3 className="font-display font-bold text-sm text-foreground border-b border-stroke pb-3 flex items-center gap-2">
                <Library className="w-4 h-4 text-[#0369A1]" aria-hidden="true" />
                <span>Rincian Koleksi</span>
              </h3>
              {selected ? (
                detailView
              ) : (
                <div className="text-center py-8 text-xs text-secondary leading-relaxed">
                  Pilih salah satu koleksi untuk melihat rincian, stok per perpustakaan, sinopsis, atau abstraknya.
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {downloadsApi.data?.items.length ? (
        <section aria-labelledby="h-panduan" className="space-y-3">
          <h2 id="h-panduan" className="font-display font-bold text-sm text-foreground px-1">File Panduan Perpustakaan</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {downloadsApi.data.items.filter((d) => isHttp(d.url)).map((d) => (
              <a
                key={d.url}
                href={d.url}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-start gap-2.5 p-3 rounded-sm border border-stroke bg-white hover:border-[#0369A1]/40 hover:bg-[#F0F7FB]/40 transition-colors"
              >
                <Download className="w-4 h-4 text-[#0369A1] shrink-0 mt-0.5" aria-hidden="true" />
                <span className="min-w-0">
                  <span className="block text-xs font-semibold text-foreground break-words">{d.nama}</span>
                  <span className="block text-[11px] text-secondary mt-0.5">{[d.kategori, d.tanggal_update?.slice(0, 10)].filter(Boolean).join(" | ")}</span>
                </span>
              </a>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}

const TABS = [
  { value: "katalog", label: "Katalog" },
  { value: "akun", label: "Akun Saya" },
] as const;

export default function PerpustakaanPage() {
  const [tab, setTab] = useState<(typeof TABS)[number]["value"]>("katalog");

  return (
    <div className="space-y-6">
      <PageHeader
        title="Perpustakaan Kampus (E-Library)"
        description="Cari buku, TA, skripsi, jurnal, prosiding, dan e-book. Tautkan SIAKAD untuk melihat pinjaman, booking, dan dendamu."
      />
      <div className="flex gap-2" role="group" aria-label="Pilih tampilan perpustakaan">
        {TABS.map((t) => (
          <button
            key={t.value}
            type="button"
            aria-pressed={tab === t.value}
            onClick={() => setTab(t.value)}
            className={`min-h-11 px-5 rounded-pill text-xs sm:text-sm font-semibold border transition-colors ${
              tab === t.value ? "bg-[#0369A1] border-[#0369A1] text-white" : "bg-white border-stroke text-foreground hover:border-[#0369A1]/40"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === "katalog" ? <Katalog /> : <AkunPerpustakaan />}
    </div>
  );
}
