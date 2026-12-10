"use client";

/* Local copy of the shared StatStrip (same props) because _tone.tsx did not export one yet: one card, N cells split by
   hairlines. Swap the import for the shared one when it lands. */

import type { ReactNode } from "react";
import type { Tone } from "../_tone";

export type StatItem = { label: string; value: ReactNode; hint?: string; delta?: { text: string; tone: Tone }; info?: string };

const DELTA: Partial<Record<Tone, string>> = { success: "bg-success-subtle text-success", danger: "bg-danger-subtle text-danger", warning: "bg-warning-subtle text-warning", info: "bg-info-subtle text-info" };

export function StatStrip({ items, label = "Statistics" }: { items: StatItem[]; label?: string }) {
  return (
    <section aria-label={label} className="grid grid-cols-2 divide-slate-200 overflow-hidden rounded-xl border border-slate-200 bg-slate-100 md:grid-cols-4 md:divide-x">
      {items.map((s) => (
        <div key={s.label} className="px-4 py-3">
          <p title={s.info} className="text-[12.5px] text-slate-600">{s.label}</p>
          <p className="mt-1 text-[24px] font-semibold leading-none tabular-nums text-slate-900">{s.value}</p>
          {(s.hint || s.delta) && (
            <p className="mt-1.5 flex items-center gap-1.5 text-[12px] text-slate-500">
              {s.hint}
              {s.delta && <span className={`rounded-md px-1.5 py-px text-[11px] font-medium ${DELTA[s.delta.tone] ?? "bg-slate-200 text-slate-700"}`}>{s.delta.text}</span>}
            </p>
          )}
        </div>
      ))}
    </section>
  );
}
