"use client";

import { useState } from "react";
import { ArrowUpRight } from "lucide-react";
import type { RepositoryContributor } from "@/lib/github";
import { CONTRIBUTOR_PROFILES } from "@/data/contributors";
import { Pager } from "@/components/Pager";

function formatCommits(count: number): string {
  return `${new Intl.NumberFormat("id-ID").format(count)} ${count === 1 ? "commit" : "commits"}`;
}

function avatarSrc(url: string): string {
  return `${url}${url.includes("?") ? "&" : "?"}s=80`;
}

/** Daftar kontributor urut commit terbanyak, `pageSize` per halaman. `paginate=false` hanya menampilkan halaman pertama (Top N). */
export function ContributorList({
  contributors,
  pageSize = 3,
  paginate = true,
}: {
  contributors: RepositoryContributor[];
  pageSize?: number;
  paginate?: boolean;
}) {
  const [page, setPage] = useState(1);
  const totalPages = paginate ? Math.ceil(contributors.length / pageSize) : 1;
  const start = (page - 1) * pageSize;
  const maxCommits = contributors[0]?.contributions || 1;

  return (
    <>
      <ul className="divide-y-[1px] divide-stroke">
        {contributors.slice(start, start + pageSize).map((contributor, i) => {
          const profile = CONTRIBUTOR_PROFILES[contributor.login.toLowerCase()];
          const sharePct = Math.max(6, Math.round((contributor.contributions / maxCommits) * 100));
          return (
            <li key={contributor.login} className="min-w-0">
              <a
                href={contributor.profileUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="group flex items-center gap-3.5 px-4 py-3.5 transition-colors hover:bg-[#FAFDFE] sm:px-5"
              >
                <span className="w-6 shrink-0 text-center font-mono text-[11px] font-bold text-secondary tabular-nums">
                  #{start + i + 1}
                </span>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={avatarSrc(contributor.avatarUrl)}
                  alt={`Avatar GitHub ${contributor.login}`}
                  width={40}
                  height={40}
                  loading="lazy"
                  decoding="async"
                  className="h-10 w-10 shrink-0 rounded-[9999px] border-[1px] border-stroke bg-[#F0F7FB] object-cover"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="min-w-0 break-words text-[14px] font-medium text-foreground group-hover:text-[#0369A1]">
                      {profile?.name ?? `@${contributor.login}`}
                    </span>
                    <span className="inline-flex shrink-0 items-center gap-1 font-mono text-[11.5px] text-secondary tabular-nums">
                      <span>{formatCommits(contributor.contributions)}</span>
                      <ArrowUpRight
                        className="h-3.5 w-3.5 opacity-50 transition-opacity group-hover:text-[#0369A1] group-hover:opacity-100"
                        aria-hidden="true"
                      />
                    </span>
                  </div>
                  <p className="mt-0.5 break-words text-[11.5px] text-secondary">
                    {profile ? `@${contributor.login} · ${profile.campus} · Kelas ${profile.className}` : `github.com/${contributor.login}`}
                  </p>
                  <div className="mt-1.5 h-[3px] overflow-hidden rounded-[9999px] bg-[#EAF3F9]">
                    <div
                      className="h-full rounded-[9999px] bg-[#0369A1] transition-all duration-300 group-hover:bg-[#072033]"
                      style={{ width: `${sharePct}%` }}
                    />
                  </div>
                </div>
              </a>
            </li>
          );
        })}
      </ul>
      {totalPages > 1 && (
        <div className="border-t-[1px] border-stroke px-4 py-3">
          <Pager page={page} total={totalPages} onChange={setPage} />
        </div>
      )}
    </>
  );
}
