"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight, Download, ExternalLink, FileText, BookMarked, Search, X } from "lucide-react";
import { useApi, apiFetch } from "@/lib/api";
import { Dropdown } from "@/components/Dropdown";
import { EmptyState, ErrorState, LoadingState, PageHeader, inputClass } from "@/components/dashboard-ui";

const SEARCH_TYPES = [
  { value: "item", label: "Publikasi" },
  { value: "file", label: "File PDF" },
];

const FACETS = [
  { value: "years", label: "Tahun" },
  { value: "fields", label: "Bidang Ilmu" },
  { value: "categories", label: "Kategori" },
];

interface RepoItem {
  id: string;
  title: string;
  url: string;
  year: number | null;
  authors: string[];
  abstract: string;
  views: number | null;
}

interface RepoFile {
  file_id: string;
  filename: string;
  url: string;
  size?: string;
  downloads: number | null;
}

interface Listing<T> {
  page: number;
  total_pages: number;
  items: T[];
}

interface Facet {
  id: string;
  name: string;
  count: number | null;
  start?: number;
  end?: number;
}

// Data tahun dari kampus berisi entri rusak (mis. "Tahun 520220202"): tampilkan rentang wajar saja, terbaru dulu.
const MAX_YEAR = new Date().getFullYear() + 1;
const validYear = (n?: number) => n != null && n >= 1950 && n <= MAX_YEAR;
function visibleFacets(kind: string, items: Facet[]) {
  return kind === "years" ? items.filter((f) => validYear(f.start) && validYear(f.end)).reverse() : items;
}

interface ItemDetail extends RepoItem {
  keywords: string[];
  field: string;
  category: string;
  files: RepoFile[];
}

type Filter = { kind: string; id: string; name: string } | null;

const NO_REFRESH = { refreshMs: null };

function Pager({ page, total, onChange }: { page: number; total: number; onChange: (p: number) => void }) {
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

function FileLink({ f }: { f: RepoFile }) {
  return (
    <a
      href={f.url}
      target="_blank"
      rel="noopener noreferrer"
      className="flex items-start gap-2.5 p-3 rounded-sm border border-stroke bg-white hover:border-[#0369A1]/40 hover:bg-[#F0F7FB]/40 transition-colors"
    >
      <Download className="w-4 h-4 text-[#0369A1] shrink-0 mt-0.5" aria-hidden="true" />
      <span className="min-w-0">
        <span className="block text-xs font-semibold text-foreground break-words">{f.filename}</span>
        <span className="block text-[11px] text-secondary mt-0.5">
          {[f.size, f.downloads != null ? `${f.downloads}x diunduh` : ""].filter(Boolean).join(" | ")}
        </span>
      </span>
    </a>
  );
}

export default function RepositoryPage() {
  const [query, setQuery] = useState("");
  const [searchType, setSearchType] = useState("item");
  const [submitted, setSubmitted] = useState<{ q: string; type: string } | null>(null);
  const [filter, setFilter] = useState<Filter>(null);
  const [page, setPage] = useState(1);
  const [facetKind, setFacetKind] = useState("years");
  const [facetPage, setFacetPage] = useState(1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ItemDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const listPath = submitted
    ? `/v1/repository/search?q=${encodeURIComponent(submitted.q)}&type=${submitted.type}&page=${page}`
    : filter
      ? `/v1/repository/browse/${filter.kind}?id=${encodeURIComponent(filter.id)}&page=${page}`
      : `/v1/repository/recent?page=${page}`;
  const listApi = useApi<Listing<RepoItem | RepoFile>>(listPath, NO_REFRESH);
  const facetApi = useApi<Listing<Facet>>(`/v1/repository/browse/${facetKind}?page=${facetPage}`, NO_REFRESH);

  const isFileList = submitted?.type === "file";
  const items = listApi.data?.items ?? [];

  function reset() {
    setPage(1);
    setSelectedId(null);
    setDetail(null);
  }

  function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    setSubmitted({ q, type: searchType });
    setFilter(null);
    reset();
  }

  function pickFacet(f: Facet) {
    setFilter({ kind: facetKind, id: f.id, name: f.name });
    setSubmitted(null);
    reset();
  }

  function clearAll() {
    setSubmitted(null);
    setFilter(null);
    reset();
  }

  async function selectItem(id: string) {
    setSelectedId(id);
    setDetail(null);
    setDetailLoading(true);
    try {
      setDetail(await apiFetch<ItemDetail>(`/v1/repository/item/${id}`));
    } catch {
      // detail tetap null: tampil pesan gagal
    } finally {
      setDetailLoading(false);
    }
  }

  const label = submitted
    ? `Hasil pencarian "${submitted.q}"`
    : filter
      ? `${FACETS.find((f) => f.value === filter.kind)?.label}: ${filter.name}`
      : "Publikasi terbaru";

  const detailView = detailLoading ? (
    <LoadingState label="Memuat detail publikasi..." />
  ) : detail ? (
    <div className="space-y-3 text-xs">
      <h3 className="font-bold text-foreground text-sm leading-snug">{detail.title}</h3>
      <p className="text-secondary">
        {[detail.authors.join(", "), detail.year].filter(Boolean).join(" | ")}
      </p>
      {(detail.field || detail.category) && (
        <p className="text-secondary">{[detail.field, detail.category].filter(Boolean).join(" | ")}</p>
      )}
      {detail.abstract && (
        <div className="pt-2 border-t border-stroke/60">
          <span className="block text-[10px] font-mono uppercase text-secondary font-bold mb-1">Abstrak</span>
          <p className="text-foreground leading-relaxed max-h-60 overflow-y-auto">{detail.abstract}</p>
        </div>
      )}
      {detail.keywords.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {detail.keywords.map((k) => (
            <span key={k} className="px-2 py-0.5 rounded-pill bg-[#F0F7FB] border border-stroke text-[11px] text-foreground">
              {k}
            </span>
          ))}
        </div>
      )}
      <div className="pt-2 border-t border-stroke/60 space-y-2">
        <span className="block text-[10px] font-mono uppercase text-secondary font-bold">File Unduhan</span>
        {detail.files.length ? (
          detail.files.map((f) => <FileLink key={f.file_id} f={f} />)
        ) : (
          <p className="text-secondary">Tidak ada file yang bisa diunduh.</p>
        )}
      </div>
      <a
        href={detail.url}
        target="_blank"
        rel="noopener noreferrer"
        className="inline-flex items-center gap-1.5 font-semibold text-[#0369A1] hover:underline"
      >
        Buka di Repository UBSI <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
      </a>
    </div>
  ) : (
    <div className="text-center py-6 text-xs text-secondary">Gagal memuat detail publikasi.</div>
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Repository Riset UBSI"
        description="Cari skripsi, tugas akhir, dan penelitian dosen, lengkap dengan abstrak dan file unduhannya."
      />

      <div className="glass-card p-5 border-l-4 border-l-[#0369A1] space-y-4">
        <form onSubmit={handleSearch} className="flex flex-col sm:flex-row gap-3">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-secondary absolute left-3.5 top-1/2 -translate-y-1/2" aria-hidden="true" />
            <input
              type="search"
              aria-label="Cari judul, topik, atau penulis"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              maxLength={100}
              placeholder="Cari judul atau topik (misal: sistem informasi, machine learning)..."
              className={`${inputClass} pl-10`}
            />
          </div>
          <Dropdown
            ariaLabel="Pilih jenis pencarian"
            value={searchType}
            onChange={setSearchType}
            options={SEARCH_TYPES}
            className="sm:w-44 sm:shrink-0"
          />
          <button
            type="submit"
            className="inline-flex items-center justify-center gap-1.5 min-h-11 px-5 py-2.5 rounded-pill bg-[#0369A1] hover:bg-[#075985] text-white text-xs sm:text-sm font-semibold transition-all shadow-sm shrink-0"
          >
            <Search className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Cari</span>
          </button>
        </form>

        <div className="pt-4 border-t border-stroke/60 space-y-3">
          <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Jelajahi berdasarkan">
            <span className="text-[10px] font-mono uppercase text-secondary font-bold mr-1">Jelajahi</span>
            {FACETS.map((f) => (
              <button
                key={f.value}
                type="button"
                aria-pressed={facetKind === f.value}
                onClick={() => {
                  setFacetKind(f.value);
                  setFacetPage(1);
                }}
                className={`min-h-9 px-3 rounded-pill text-xs font-semibold border transition-colors ${
                  facetKind === f.value
                    ? "bg-[#0369A1] border-[#0369A1] text-white"
                    : "bg-white border-stroke text-foreground hover:border-[#0369A1]/40"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>

          {facetApi.loading ? (
            <p className="text-xs text-secondary">Memuat daftar...</p>
          ) : facetApi.error ? (
            <ErrorState error={facetApi.error} onRetry={facetApi.reload} />
          ) : (
            <>
              <div className="flex flex-wrap gap-2">
                {visibleFacets(facetKind, facetApi.data?.items ?? []).map((f) => {
                  const active = filter?.kind === facetKind && filter.id === f.id;
                  return (
                    <button
                      key={f.id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => pickFacet(f)}
                      className={`min-h-9 px-3 py-1.5 rounded-sm text-left text-xs border transition-colors ${
                        active
                          ? "border-[#0369A1] bg-[#F0F7FB] text-foreground font-semibold"
                          : "border-stroke bg-white text-foreground hover:border-[#0369A1]/40"
                      }`}
                    >
                      {f.name}
                      {f.count != null && <span className="ml-1.5 text-secondary">({f.count})</span>}
                    </button>
                  );
                })}
              </div>
              <Pager page={facetPage} total={facetApi.data?.total_pages ?? 1} onChange={setFacetPage} />
            </>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary px-1">
        <span className="min-w-0 break-words">
          <strong className="text-foreground">{label}</strong>
        </span>
        {(submitted || filter) && (
          <button
            type="button"
            onClick={clearAll}
            className="inline-flex items-center gap-1 min-h-9 font-semibold text-[#0369A1] hover:underline"
          >
            <X className="w-3.5 h-3.5" aria-hidden="true" /> Kembali ke terbaru
          </button>
        )}
      </div>

      {listApi.loading ? (
        <LoadingState label="Memuat repository..." />
      ) : listApi.error ? (
        <ErrorState error={listApi.error} onRetry={listApi.reload} />
      ) : items.length === 0 ? (
        <EmptyState
          mascot="/maskot/mura-buku-tumpuk.png"
          title="Tidak ada publikasi yang cocok."
          description="Coba kata kunci lain atau pilih filter yang berbeda."
        />
      ) : isFileList ? (
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {(items as RepoFile[]).map((f) => (
              <FileLink key={f.file_id} f={f} />
            ))}
          </div>
          <Pager page={page} total={listApi.data?.total_pages ?? 1} onChange={setPage} />
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2 space-y-3">
            {(items as RepoItem[]).map((it) => {
              const active = selectedId === it.id;
              return (
                <div key={it.id}>
                  <button
                    type="button"
                    onClick={() => selectItem(it.id)}
                    aria-pressed={active}
                    aria-label={`Lihat detail publikasi ${it.title}`}
                    className={`glass-card p-4 sm:p-5 w-full text-left transition-all ${
                      active ? "border-[#0369A1] bg-[#F0F7FB]/60 shadow-sm" : "hover:border-[#0369A1]/30 hover:bg-[#F0F7FB]/30"
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      <div className="w-8 h-8 rounded-sm bg-[#0369A1]/10 text-[#0369A1] flex items-center justify-center shrink-0 mt-0.5">
                        <FileText className="w-4 h-4" aria-hidden="true" />
                      </div>
                      <div className="min-w-0">
                        <h3 className="font-bold text-foreground text-sm sm:text-base leading-snug break-words">{it.title}</h3>
                        <p className="mt-1 text-xs text-secondary break-words">
                          {[it.authors.join(", "), it.year, it.views != null ? `${it.views}x dilihat` : ""]
                            .filter(Boolean)
                            .join(" | ")}
                        </p>
                        {it.abstract && <p className="mt-2 text-xs text-foreground/80 line-clamp-2">{it.abstract}</p>}
                      </div>
                    </div>
                  </button>
                  {/* HP dan tablet: detail di bawah item yang ditap; desktop memakai panel samping. */}
                  {active && (
                    <div className="glass-card mt-2 p-4 lg:hidden" role="status">
                      {detailView}
                    </div>
                  )}
                </div>
              );
            })}
            <Pager page={page} total={listApi.data?.total_pages ?? 1} onChange={(p) => { setPage(p); setSelectedId(null); }} />
          </div>

          <div className="hidden lg:col-span-1 lg:block">
            <div className="glass-card p-5 sticky top-20 space-y-4">
              <h3 className="font-display font-bold text-sm text-foreground border-b border-stroke pb-3 flex items-center gap-2">
                <BookMarked className="w-4 h-4 text-[#0369A1]" aria-hidden="true" />
                <span>Detail Publikasi</span>
              </h3>
              {selectedId ? (
                detailView
              ) : (
                <div className="text-center py-8 text-xs text-secondary leading-relaxed">
                  Pilih salah satu publikasi untuk melihat abstrak, kata kunci, dan file unduhannya.
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
