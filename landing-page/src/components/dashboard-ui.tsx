"use client";

import type { ReactNode } from "react";
import Image from "next/image";
import { ApiError } from "@/lib/api";

export const inputClass =
  "px-input min-h-11 w-full px-4 py-2.5 text-base sm:text-[13.5px] text-foreground placeholder:text-secondary/60";

export const primaryButtonClass =
  "px-btn inline-flex min-h-11 items-center justify-center gap-2 px-5 py-2.5 text-[13px] font-normal tracking-[0.015em]";

export const ghostButtonClass =
  "px-btn-ghost inline-flex min-h-11 items-center justify-center gap-2 px-4 py-2 text-[13px] font-normal";

export function LoadingState({ label = "Memuat data" }: { label?: string }) {
  const bar = "px-skeleton";
  return (
    <div role="status" aria-live="polite" aria-busy="true" className="min-w-0 space-y-3 py-2">
      <span className="sr-only">{label}...</span>
      {[78, 64, 70, 56].map((w) => (
        <div key={w} className="home-frame home-frame-soft flex items-center gap-3 p-3.5 sm:p-4">
          <div className={`${bar} h-9 w-9 shrink-0`} />
          <div className="min-w-0 flex-1 space-y-2">
            <div className={`${bar} h-3`} style={{ width: `${w}%` }} />
            <div className={`${bar} h-2.5 w-1/3`} />
          </div>
          <div className={`${bar} hidden h-6 w-14 sm:block`} />
        </div>
      ))}
    </div>
  );
}

/** Placeholder shimmer selama data belum tiba, mencegah lonjakan tata letak. */
export function Skeleton({ className = "h-4 w-24" }: { className?: string }) {
  return (
    <span
      className={`px-skeleton inline-block align-middle ${className}`}
      aria-hidden="true"
    />
  );
}

export function ErrorState({
  error,
  onRetry,
}: {
  error: ApiError | null;
  onRetry?: () => void;
}) {
  return (
    <div
      className="home-frame home-frame-danger p-8 text-center"
      role="alert"
    >
      <p className="font-mono text-xs uppercase tracking-widest text-[#BE123C]">
        {error?.code ?? "ERROR"}
      </p>
      <p className="mt-2 text-[13.5px] leading-relaxed text-secondary">
        {error?.message ?? "Terjadi kesalahan saat memuat data."}
      </p>
      {onRetry && (
        <button type="button" onClick={onRetry} className={`${ghostButtonClass} mt-5`}>
          Coba Lagi
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  mascot,
}: {
  title: string;
  description?: string;
  mascot?: string;
}) {
  return (
    <div
      className="home-frame home-frame-soft p-8 text-center"
      role="status"
      aria-live="polite"
    >
      {mascot && (
        <Image
          src={mascot}
          alt=""
          width={110}
          height={110}
          className="mx-auto mb-3 object-contain"
          aria-hidden="true"
        />
      )}
      <p className="text-[14.5px] text-foreground">{title}</p>
      {description && (
        <p className="mt-1.5 text-[13px] leading-relaxed text-secondary">{description}</p>
      )}
    </div>
  );
}

export function PageHeader({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="mb-4 border-b-2 border-[#CFE2EE] pb-3.5 sm:mb-6 sm:pb-5">
      <div className="flex items-start justify-between gap-3">
        <h1 className="font-home-display text-xl font-bold tracking-[-0.015em] text-foreground sm:text-[28px]">
          {title}
        </h1>
        {action}
      </div>
      {description && (
        <p className="mt-1 max-w-3xl text-xs leading-relaxed text-secondary sm:mt-2 sm:text-[13.5px]">
          {description}
        </p>
      )}
    </div>
  );
}

export function ChannelTypeBadge({ type }: { type: string }) {
  return (
    <span className="inline-flex items-center bg-[#F7FAFC] px-2 py-0.5 font-mono text-[10.5px] uppercase text-secondary shadow-[inset_0_0_0_2px_#CFE2EE]">
      {type}
    </span>
  );
}

export function ChannelActiveBadge({ active }: { active: boolean }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-xs ${
        active
          ? "bg-[#F0F7FB] text-[#0F766E] shadow-[inset_0_0_0_2px_#99D5CC]"
          : "bg-white text-secondary shadow-[inset_0_0_0_2px_#CFE2EE]"
      }`}
    >
      <span
        className={`h-1.5 w-1.5 ${active ? "bg-[#0F766E]" : "bg-secondary/50"}`}
        aria-hidden="true"
      />
      {active ? "Aktif" : "Belum Aktif"}
    </span>
  );
}
