"use client";

import { useState } from "react";
import { ExternalLink, Search, X } from "lucide-react";
import { useApi } from "@/lib/api";
import { safeExternalHref } from "@/lib/links";
import { Pager } from "@/components/Pager";
import { EmptyState, ErrorState, LoadingState, PageHeader, inputClass } from "@/components/dashboard-ui";

interface Term {
  id: number;
  name: string;
}

interface NewsItem {
  id: string;
  title: string;
  date: string;
  link: string;
  author: string;
  excerpt: string;
  featured_image?: string | null;
  categories?: Term[];
}

interface NewsPage {
  items: NewsItem[];
  pagination: { page: number; total_pages: number; total: number };
}

interface CategoryPage {
  items: (Term & { count: number; slug: string })[];
}

const PER_PAGE = 20;
const MAX_PAGE = 10000;
// Kategori WordPress kampus yang bukan topik berita.
const HIDDEN_CATEGORIES = new Set(["uncategorized", "foto", "video", "kalender", "blog"]);

function formatDate(raw: string) {
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return raw;
  return d.toLocaleDateString("id-ID", { day: "numeric", month: "long", year: "numeric" });
}

export default function BeritaPage() {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState<Term | null>(null);
  const [page, setPage] = useState(1);

  const params = new URLSearchParams({ per_page: String(PER_PAGE), page: String(page) });
  if (search) params.set("search", search);
  if (category) params.set("category_id", String(category.id));
  const newsApi = useApi<NewsPage>(`/v1/news?${params}`);
  const categoriesApi = useApi<CategoryPage>("/v1/news/categories?per_page=100", { refreshMs: null });

  const news = newsApi.data?.items ?? [];
  const totalPages = Math.min(MAX_PAGE, newsApi.data?.pagination.total_pages ?? 1);
  const categories = (categoriesApi.data?.items ?? [])
    .filter((c) => c.count > 0 && !HIDDEN_CATEGORIES.has(c.slug.toLowerCase()))
    .sort((a, b) => b.count - a.count);
  const filtered = Boolean(search || category);

  function goTo(p: number) {
    setPage(p);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function handleSearch(e: React.FormEvent) {
    e.preventDefault();
    setSearch(query.trim());
    setPage(1);
  }

  function pickCategory(c: Term | null) {
    setCategory(c);
    setPage(1);
  }

  const chip = (active: boolean) =>
    `min-h-9 px-3 rounded-pill text-xs font-semibold border transition-colors ${
      active ? "bg-[#0369A1] border-[#0369A1] text-white" : "bg-white border-stroke text-foreground hover:border-[#0369A1]/40"
    }`;

  return (
    <div className="min-w-0 space-y-6">
      <PageHeader
        title="Warta Berita Kampus"
        description="Berita resmi dari news.bsi.ac.id. Surat edaran dan warta kampus."
      />

      <div className="glass-card p-5 border-l-4 border-l-[#0369A1] space-y-4">
        <form onSubmit={handleSearch} className="flex flex-col sm:flex-row gap-3">
          <div className="relative flex-1">
            <Search className="w-4 h-4 text-secondary absolute left-3.5 top-1/2 -translate-y-1/2" aria-hidden="true" />
            <input
              type="search"
              aria-label="Cari berita kampus"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              maxLength={100}
              placeholder="Cari berita (misal: beasiswa, wisuda, prestasi)..."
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

        {categories.length > 0 && (
          <div className="pt-4 border-t border-stroke/60 flex flex-wrap gap-2" role="group" aria-label="Filter kategori berita">
            <button type="button" aria-pressed={!category} onClick={() => pickCategory(null)} className={chip(!category)}>
              Semua
            </button>
            {categories.map((c) => (
              <button
                key={c.id}
                type="button"
                aria-pressed={category?.id === c.id}
                onClick={() => pickCategory(c)}
                className={chip(category?.id === c.id)}
              >
                {c.name}
              </button>
            ))}
          </div>
        )}
      </div>

      {filtered && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary px-1">
          <span className="min-w-0 break-words">
            <strong className="text-foreground">
              {[search && `"${search}"`, category?.name].filter(Boolean).join(" di ")}
            </strong>
            {newsApi.data && ` | ${newsApi.data.pagination.total} berita`}
          </span>
          <button
            type="button"
            onClick={() => {
              setQuery("");
              setSearch("");
              pickCategory(null);
            }}
            className="inline-flex items-center gap-1 min-h-9 font-semibold text-[#0369A1] hover:underline"
          >
            <X className="w-3.5 h-3.5" aria-hidden="true" /> Hapus filter
          </button>
        </div>
      )}

      <div className="space-y-4">
        {newsApi.loading ? (
          <LoadingState label="Memuat warta berita kampus terkini" />
        ) : newsApi.error ? (
          <ErrorState error={newsApi.error} onRetry={newsApi.reload} />
        ) : news.length === 0 ? (
          <EmptyState
            title={filtered ? "Tidak ada berita yang cocok." : "Belum ada warta berita tersedia."}
            description={filtered ? "Coba kata kunci atau kategori lain." : "Arsip lengkapnya ada di news.bsi.ac.id."}
          />
        ) : (
          <>
            <ul className="grid gap-3.5">
              {news.map((item) => {
                const image = safeExternalHref(item.featured_image ?? "");
                return (
                  <li key={item.id} className="min-w-0">
                    <a
                      href={safeExternalHref(item.link) || "#"}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="flex flex-col sm:flex-row gap-4 rounded-[10px] border-[1px] border-stroke bg-white p-5 transition-colors hover:border-[#9CC6E0] hover:bg-[#FAFDFE] sm:p-6"
                    >
                      {image && (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          src={image}
                          alt=""
                          width={192}
                          height={128}
                          loading="lazy"
                          className="w-full sm:w-48 aspect-[3/2] object-cover rounded-[6px] border border-stroke bg-[#F0F7FB] shrink-0"
                        />
                      )}
                      <div className="min-w-0 flex-1">
                        <p className="font-mono text-xs text-secondary">
                          {formatDate(item.date)} · {item.author}
                        </p>
                        <h2 className="mt-1.5 break-words text-base font-semibold leading-snug text-foreground sm:text-lg">
                          {item.title}
                        </h2>
                        {item.categories?.length ? (
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {item.categories.map((c) => (
                              <span
                                key={c.id}
                                className="px-2 py-0.5 rounded-pill bg-[#F0F7FB] border border-stroke text-[11px] text-foreground"
                              >
                                {c.name}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        {item.excerpt && (
                          <p className="mt-2 line-clamp-3 break-words text-sm leading-relaxed text-secondary">
                            {item.excerpt}
                          </p>
                        )}
                        <span className="mt-3 inline-flex items-center gap-1.5 text-xs font-semibold text-[#0369A1] hover:underline">
                          <span>Baca selengkapnya di portal kampus</span>
                          <ExternalLink className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        </span>
                      </div>
                    </a>
                  </li>
                );
              })}
            </ul>
            <Pager page={page} total={totalPages} onChange={goTo} />
          </>
        )}
      </div>
    </div>
  );
}
