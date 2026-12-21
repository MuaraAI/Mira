"use client";

import { ExternalLink, History, Users } from "lucide-react";
import { GithubGlyph } from "@/components/SocialIcons";
import { useApi } from "@/lib/api";
import { ContributorList } from "@/components/ContributorList";
import { LoadingState, PageHeader } from "@/components/dashboard-ui";
import pkg from "../../../../package.json";

const REPO_URL = "https://github.com/MuaraAI/Mira";

// Render Markdown rilis GitHub sebagai elemen React (tanpa HTML mentah): heading, bullet, **tebal**, `kode`.
function inline(text: string) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={i} className="font-semibold text-foreground">{part.slice(2, -2)}</strong>
    ) : part.startsWith("`") && part.endsWith("`") ? (
      <code key={i} className="rounded-sm bg-[#F0F7FB] px-1 font-mono text-[11px]">{part.slice(1, -1)}</code>
    ) : (
      part
    ),
  );
}

function ReleaseNotes({ body }: { body: string }) {
  const lines = body.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  return (
    <div className="space-y-1.5 text-xs leading-relaxed text-secondary break-words">
      {lines.map((line, i) =>
        line.startsWith("#") ? (
          <p key={i} className="pt-2 font-semibold text-foreground">{inline(line.replace(/^#+\s*/, ""))}</p>
        ) : /^[-*]\s/.test(line) ? (
          <p key={i} className="pl-3 -indent-3">• {inline(line.slice(2))}</p>
        ) : (
          <p key={i}>{inline(line)}</p>
        ),
      )}
    </div>
  );
}

const dateFmt = new Intl.DateTimeFormat("id-ID", { day: "numeric", month: "long", year: "numeric" });

type GithubInfo = {
  releases: { tag: string; name: string; url: string; published_at: string; body: string }[];
  contributors: { login: string; avatar_url: string; profile_url: string; contributions: number }[];
};

// Dari backend Mira (/v1/github): server mengambil GitHub sekali, cache Redis 10 menit + data
// terakhir bila GitHub gagal. Browser menyimpan salinan agar kunjungan ulang instan.
export default function TentangPage() {
  const { data, loading } = useApi<GithubInfo>("/v1/github", { refreshMs: null, persistMs: 600_000 });
  const releases = (data?.releases ?? []).map((r) => ({ ...r, publishedAt: r.published_at }));
  const contributors = (data?.contributors ?? []).map((c) => ({
    login: c.login,
    avatarUrl: c.avatar_url,
    profileUrl: c.profile_url,
    contributions: c.contributions,
  }));

  return (
    <div className="space-y-6">
      <PageHeader
        title="Tentang Mira"
        description="Versi aplikasi, catatan rilis, dan orang-orang di balik Mira."
      />

      <div className="glass-card p-5 border-l-4 border-l-[#0369A1] flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.14em] text-secondary font-bold">Versi Aplikasi</p>
          <p className="mt-1 font-display text-2xl font-bold text-foreground">v{pkg.version}</p>
          <p className="mt-1 text-xs text-secondary">
            Open source (AGPL-3.0) untuk mahasiswa Universitas Bina Sarana Informatika. Didirikan oleh mahasiswa UBSI Pontianak.
          </p>
        </div>
        <a
          href={REPO_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex min-h-11 items-center gap-2 rounded-pill border border-stroke bg-white px-4 text-xs font-semibold text-foreground hover:border-[#0369A1]/40"
        >
          <GithubGlyph className="h-4 w-4" /> MuaraAI/Mira
        </a>
      </div>

      <section aria-labelledby="top-kontributor" className="glass-card overflow-hidden">
        <h2 id="top-kontributor" className="flex items-center gap-2 border-b border-stroke px-5 py-3 font-display text-sm font-bold text-foreground">
          <Users className="h-4 w-4 text-[#0369A1]" aria-hidden="true" /> Top 3 Kontributor
        </h2>
        {loading && !data ? (
          <div className="px-4 py-2">
            <LoadingState label="Memuat kontributor" />
          </div>
        ) : contributors.length ? (
          <ContributorList contributors={contributors} paginate={false} />
        ) : (
          <p className="px-5 py-6 text-center text-xs text-secondary">Daftar kontributor belum bisa dimuat dari GitHub.</p>
        )}
      </section>

      <section aria-labelledby="changelog" className="space-y-3">
        <h2 id="changelog" className="flex items-center gap-2 px-1 font-display text-sm font-bold text-foreground">
          <History className="h-4 w-4 text-[#0369A1]" aria-hidden="true" /> Changelog
        </h2>
        {loading && !data ? (
          <LoadingState label="Memuat catatan rilis" />
        ) : releases.length ? (
          releases.map((r, i) => (
            <details key={r.tag} open={i === 0} className="glass-card group p-4 sm:p-5">
              <summary className="flex cursor-pointer list-none flex-wrap items-baseline justify-between gap-2">
                <span className="min-w-0 break-words text-sm font-bold text-foreground group-open:text-[#0369A1]">
                  {r.name}
                </span>
                <span className="font-mono text-[11px] text-secondary">
                  {r.tag}
                  {r.publishedAt && ` | ${dateFmt.format(new Date(r.publishedAt))}`}
                </span>
              </summary>
              <div className="mt-3 border-t border-stroke/60 pt-3 space-y-3">
                <ReleaseNotes body={r.body} />
                {r.url && (
                  <a
                    href={r.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#0369A1] hover:underline"
                  >
                    Lihat di GitHub <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                  </a>
                )}
              </div>
            </details>
          ))
        ) : (
          <p className="glass-card p-5 text-center text-xs text-secondary">Catatan rilis belum bisa dimuat dari GitHub.</p>
        )}
      </section>
    </div>
  );
}
