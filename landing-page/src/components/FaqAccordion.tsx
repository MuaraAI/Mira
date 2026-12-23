"use client";

import { useId, useState } from "react";

export interface FaqItem {
  q: string;
  a: string;
}

export function FaqAccordion({ items }: { items: readonly FaqItem[] }) {
  const baseId = useId();
  const [openMap, setOpenMap] = useState<Record<number, boolean>>({});

  function toggle(index: number) {
    setOpenMap((prev) => ({ ...prev, [index]: !prev[index] }));
  }

  return (
    <div className="space-y-3">
      {items.map(({ q, a }, index) => {
        const open = Boolean(openMap[index]);
        const buttonId = `${baseId}-btn-${index}`;
        const panelId = `${baseId}-panel-${index}`;

        return (
          <div
            key={q}
            className={`overflow-hidden bg-white transition-shadow duration-200 ${
              open
                ? "shadow-[0_0_0_2px_#0369A1,5px_5px_0_0_#9CC6E0]"
                : "shadow-[0_0_0_2px_#D9E5ED,4px_4px_0_0_#EAF3F9]"
            }`}
          >
            <button
              id={buttonId}
              type="button"
              aria-expanded={open}
              aria-controls={panelId}
              onClick={() => toggle(index)}
              className="flex min-h-[58px] w-full items-center justify-between gap-4 px-4 py-3.5 text-left transition-colors hover:bg-surface-alt/50 sm:px-5 sm:py-4"
            >
              <span className="flex min-w-0 items-baseline gap-3">
                <span className="shrink-0 font-mono text-[10.5px] font-bold tracking-[0.1em] text-[#0369A1]">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <span className="text-[13.5px] font-medium leading-snug tracking-[0.005em] text-foreground sm:text-[14.5px]">
                  {q}
                </span>
              </span>
              <span
                className={`flex h-6 w-6 shrink-0 items-center justify-center font-mono text-lg leading-none transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                  open ? "rotate-45 bg-[#0369A1] text-white" : "bg-[#EAF3F9] text-[#0369A1]"
                }`}
                aria-hidden="true"
              >
                +
              </span>
            </button>

            <div
              id={panelId}
              role="region"
              aria-labelledby={buttonId}
              aria-hidden={!open}
              className={`grid transition-[grid-template-rows,opacity] duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
                open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"
              }`}
            >
              <div className="overflow-hidden">
                <p className="border-t-[1px] border-stroke px-4 py-3.5 pl-[2.65rem] text-[13px] leading-[1.75] tracking-[0.012em] text-secondary sm:px-5 sm:py-4 sm:pl-[3.15rem]">
                  {a}
                </p>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
}
