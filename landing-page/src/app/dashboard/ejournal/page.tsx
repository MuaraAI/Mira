"use client";

import { useState } from "react";
import { Download, ExternalLink, FileText, ScrollText, Search, X } from "lucide-react";
import { useApi } from "@/lib/api";
import { safeExternalHref } from "@/lib/links";
import { Dropdown } from "@/components/Dropdown";
import { Pager } from "@/components/Pager";
import { EmptyState, ErrorState, LoadingState, PageHeader, inputClass } from "@/components/dashboard-ui";

interface Journal {
  name: string;
  slug: string;
  url: string;
}

interface Article {
  id: string;
  title: string;
  authors: string[];
  abstract: string;
  keywords: string[];
  date: string;
  doi: string;
  url: string;
  pdf_url: string;
  issue: string;
  pages: string;
}

interface ArticleList {
  journal_name: string;
  items: Article[];
  pagination: { page: number; total: number; total_pages: number };
}

const NO_REFRESH = { refreshMs: null };
const DEFAULT_JOURNAL = "ji";

function ArticleDetail({ a }: { a: Article }) {
  const pdf = safeExternalHref(a.pdf_url);
  const page = safeExternalHref(a.url);
  const doi = a.doi ? safeExternalHref(a.doi.startsWith("http") ? a.doi : `https://doi.org/${a.doi}`) : null;
  return (
    <div className="space-y-3 text-xs">
      <h3 className="font-bold text-foreground text-sm leading-snug break-words">{a.title}</h3>
      <p className="text-secondary break-words">{a.authors.join(", ")}</p>
      <p className="text-secondary">{[a.issue, a.pages && `hlm. ${a.pages}`, a.date].filter(Boolean).join(" | ")}</p>
      {a.abstract && (
        <div className="pt-2 border-t border-stroke/60">
          <span className="block text-[10px] font-mono uppercase text-secondary font-bold mb-1">Abstrak</span>
          <p className="text-foreground leading-relaxed max-h-60 overflow-y-auto break-words">{a.abstract}</p>
        </div>
      )}
      {a.keywords.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {a.keywords.map((k) => (
            <span key={k} className="px-2 py-0.5 rounded-pill bg-[#F0F7FB] border border-stroke text-[11px] text-foreground">
              {k}
            </span>
          ))}
        </div>
      )}
      <div className="pt-2 border-t border-stroke/60 flex flex-col gap-2">
        {pdf && (
          <a
            href={pdf}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 font-semibold text-[#0369A1] hover:underline"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" /> Unduh PDF
          </a>
        )}
        {page && (
          <a
            href={page}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 font-semibold text-[#0369A1] hover:underline"
          >
            Buka halaman artikel <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" />
          </a>
        )}
        {doi && (
          <a href={doi} target="_blank" rel="noopener noreferrer" className="text-secondary hover:underline break-all">
            DOI: {a.doi}
          </a>
        )}
      </div>
    </div>
  );
}

export default function EJournalPage() {
  const [journal, setJournal] = useState(DEFAULT_JOURNAL);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<Article | null>(null);

  const journalsApi = useApi<Journal[]>("/v1/ejournal/journals", NO_REFRESH);
  const params = new URLSearchParams({ page: String(page), per_page: "10" });
  if (search) params.set("search", search);
  const listApi = useApi<ArticleList>(`/v1/ejournal/journals/${journal}/articles?${params}`, NO_REFRESH);

  const items = listApi.data?.items ?? [];
  const options = (journalsApi.data ?? []).map((j) => ({ value: j.slug, label: j.name }));

  function reset() {
    setPage(1);
    setSelected(null);
  }

  function pickJournal(slug: string) {
    setJournal(slug);
    setQuery("");
    setSearch("");
    reset();
  }

  function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    setSearch(query.trim());
    reset();
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="E-Journal UBSI"
        description="Jelajahi artikel dari jurnal ilmiah UBSI, lengkap dengan abstrak, DOI, dan file PDF."
      />

      <div className="glass-card p-5 border-l-4 border-l-[#0369A1] space-y-3">
        <Dropdown
          ariaLabel="Pilih jurnal"
          caption="Jurnal"
          value={options.length ? journal : null}
          onChange={pickJournal}
          options={options}
        />
        <form onSubmit={handleSearch} className="flex flex-col sm:flex-row gap-3">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-secondary absolute left-3.5 top-1/2 -translate-y-1/2" aria-hidden="true" />
            <input
              type="search"
              aria-label="Cari judul, penulis, abstrak, atau kata kunci"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              maxLength={100}
              placeholder="Cari judul, penulis, atau kata kunci..."
              className={`${inputClass} pl-10`}
            />
          </div>
          <button
            type="submit"
            className="inline-flex items-center justify-center gap-1.5 min-h-11 px-5 py-2.5 rounded-pill bg-[#0369A1] hover:bg-[#075985] text-white text-xs sm:text-sm font-semibold transition-all shadow-sm shrink-0"
          >
            <Search className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Cari</span>
          </button>
        </form>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary px-1">
        <span className="min-w-0 break-words">
          <strong className="text-foreground">{search ? `Hasil pencarian "${search}"` : listApi.data?.journal_name || "Artikel terbaru"}</strong>
          {listApi.data && ` | ${listApi.data.pagination.total} artikel`}
        </span>
        {search && (
          <button
            type="button"
            onClick={() => {
              setQuery("");
              setSearch("");
              reset();
            }}
            className="inline-flex items-center gap-1 min-h-9 font-semibold text-[#0369A1] hover:underline"
          >
            <X className="w-3.5 h-3.5" aria-hidden="true" /> Hapus pencarian
          </button>
        )}
      </div>

      {listApi.loading ? (
        <LoadingState label="Memuat artikel jurnal (pertama kali bisa beberapa detik)..." />
      ) : listApi.error ? (
        <ErrorState error={listApi.error} onRetry={listApi.reload} />
      ) : items.length === 0 ? (
        <EmptyState
          mascot="/maskot/mura-buku-tumpuk.png"
          title="Tidak ada artikel yang cocok."
          description="Coba kata kunci lain atau pilih jurnal yang berbeda."
        />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2 space-y-3">
            {items.map((a) => {
              const active = selected?.id === a.id;
              return (
                <div key={a.id}>
                  <button
                    type="button"
                    onClick={() => setSelected(a)}
                    aria-pressed={active}
                    aria-label={`Lihat detail artikel ${a.title}`}
                    className={`glass-card p-4 sm:p-5 w-full text-left transition-all ${
                      active ? "border-[#0369A1] bg-[#F0F7FB]/60 shadow-sm" : "hover:border-[#0369A1]/30 hover:bg-[#F0F7FB]/30"
                    }`}
                  >
                    <div className="flex items-start gap-3">
                      <div className="w-8 h-8 rounded-sm bg-[#0369A1]/10 text-[#0369A1] flex items-center justify-center shrink-0 mt-0.5">
                        <FileText className="w-4 h-4" aria-hidden="true" />
                      </div>
                      <div className="min-w-0">
                        <h3 className="font-bold text-foreground text-sm sm:text-base leading-snug break-words">{a.title}</h3>
                        <p className="mt-1 text-xs text-secondary break-words">
                          {[a.authors.join(", "), a.date].filter(Boolean).join(" | ")}
                        </p>
                        {a.abstract && <p className="mt-2 text-xs text-foreground/80 line-clamp-2 break-words">{a.abstract}</p>}
                      </div>
                    </div>
                  </button>
                  {/* HP dan tablet: detail di bawah artikel yang ditap; desktop memakai panel samping. */}
                  {active && (
                    <div className="glass-card mt-2 p-4 lg:hidden">
                      <ArticleDetail a={a} />
                    </div>
                  )}
                </div>
              );
            })}
            <Pager
              page={page}
              total={listApi.data?.pagination.total_pages ?? 1}
              onChange={(p) => {
                setPage(p);
                setSelected(null);
              }}
            />
          </div>

          <div className="hidden lg:col-span-1 lg:block">
            <div className="glass-card p-5 sticky top-20 space-y-4">
              <h3 className="font-display font-bold text-sm text-foreground border-b border-stroke pb-3 flex items-center gap-2">
                <ScrollText className="w-4 h-4 text-[#0369A1]" aria-hidden="true" />
                <span>Detail Artikel</span>
              </h3>
              {selected ? (
                <ArticleDetail a={selected} />
              ) : (
                <div className="text-center py-8 text-xs text-secondary leading-relaxed">
                  Pilih salah satu artikel untuk melihat abstrak, kata kunci, dan file PDF-nya.
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
