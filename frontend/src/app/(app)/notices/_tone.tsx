"use client";

/* One colour language for the Notices module: court status, risk and hearing outcome each map to a semantic tone,
   and every page uses these chips and section shells so a status looks the same on My week, All cases, the case file
   and the Portfolio. Theme tokens only (they switch with dark mode). */

import type { ReactNode } from "react";
import { Info } from "lucide-react";
import { CountUp, IconTile } from "./_apple";
import type { CourtStatus, HearingOutcome, NoticeRisk } from "@/lib/types";

type Tone = "info" | "success" | "warning" | "danger" | "brand" | "slate" | "us";

const CHIP: Record<Tone, string> = {
  info: "bg-info-subtle text-info",
  success: "bg-success-subtle text-success",
  warning: "bg-warning-subtle text-warning",
  danger: "bg-danger-subtle text-danger",
  brand: "bg-brand-100 text-brand-700",
  slate: "bg-slate-200/70 text-slate-600",
  us: "bg-us-subtle text-us",
};
/** Soft left-to-right wash for a section header or tile: the tone's tint fading into the card surface. */
export const WASH: Record<Tone, string> = {
  info: "from-info-subtle", success: "from-success-subtle", warning: "from-warning-subtle", danger: "from-danger-subtle",
  brand: "from-brand-100", slate: "from-slate-200", us: "from-us-subtle",
};
const TOP: Record<Tone, string> = {
  info: "border-t-info", success: "border-t-success", warning: "border-t-warning", danger: "border-t-danger",
  brand: "border-t-brand-600", slate: "border-t-slate-300", us: "border-t-us",
};
// Tinted glow under the card, 8% of the tone.
const GLOW: Record<Tone, string> = {
  info: "shadow-[0_4px_18px_rgb(var(--color-info)/0.08)]", success: "shadow-[0_4px_18px_rgb(var(--color-success)/0.08)]",
  warning: "shadow-[0_4px_18px_rgb(var(--color-warning)/0.08)]", danger: "shadow-[0_4px_18px_rgb(var(--color-danger)/0.08)]",
  brand: "shadow-[0_4px_18px_rgb(var(--color-brand-600)/0.08)]", slate: "shadow-[0_4px_18px_rgb(var(--color-slate-400)/0.08)]",
  us: "shadow-[0_4px_18px_rgb(var(--color-us)/0.08)]",
};
const NUM: Record<Tone, string> = {
  info: "text-info", success: "text-success", warning: "text-warning", danger: "text-danger",
  brand: "text-brand-700", slate: "text-slate-900", us: "text-us",
};
const PILL: Record<Tone, string> = {
  info: "bg-info text-white", success: "bg-success text-white", warning: "bg-warning text-white", danger: "bg-danger text-white",
  brand: "bg-brand-600 text-white", slate: "bg-slate-500 text-white", us: "bg-us text-white",
};
export { WASH as TINT, NUM as NUMERAL };
const DOT: Record<Tone, string> = {
  info: "bg-info", success: "bg-success", warning: "bg-warning", danger: "bg-danger",
  brand: "bg-brand-600", slate: "bg-slate-400", us: "bg-us",
};
/** Left accent for a section or a row group. */
export const ACCENT: Record<Tone, string> = {
  info: "border-l-info", success: "border-l-success", warning: "border-l-warning", danger: "border-l-danger",
  brand: "border-l-brand-600", slate: "border-l-slate-300", us: "border-l-us",
};

export const STATUS: Record<CourtStatus, { label: string; tone: Tone }> = {
  hearing_scheduled: { label: "Hearing scheduled", tone: "info" },
  awaiting_update: { label: "Waiting for court", tone: "warning" },
  no_date: { label: "No date, active", tone: "brand" },
  stale: { label: "Stale", tone: "slate" },
  decided_to_close: { label: "Decided — to close", tone: "success" },
  pre_court: { label: "Notice stage", tone: "us" },
  closed: { label: "Closed", tone: "slate" },
};
export const RISK: Record<NoticeRisk, { label: string; tone: Tone }> = {
  high: { label: "High", tone: "danger" },
  medium: { label: "Medium", tone: "warning" },
  low: { label: "Low", tone: "success" },
};
export const OUTCOME_TONE: Record<HearingOutcome, Tone> = {
  adjourned: "slate", part_heard: "info", reserved: "brand", not_reached: "slate",
  order_passed: "info", decided: "success", moved: "slate", other: "slate",
};

export function Chip({ tone, children, dot = false, className = "" }: {
  tone: Tone; children: ReactNode; dot?: boolean; className?: string;
}) {
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-0.5 text-[12px] font-medium ${CHIP[tone]} ${className}`}>
      {dot && <span className={`h-1.5 w-1.5 rounded-full ${DOT[tone]}`} aria-hidden />}
      {children}
    </span>
  );
}

export function StatusChip({ status, stale }: { status: CourtStatus; stale?: boolean }) {
  const s = STATUS[status];
  return (
    <span className="inline-flex items-center gap-1">
      <Chip tone={s.tone}>{s.label}</Chip>
      {stale && <span title="Court data is out of date" className="h-2 w-2 rounded-full bg-warning" aria-label="Court data out of date" />}
    </span>
  );
}

export function RiskChip({ risk }: { risk: NoticeRisk | null | undefined }) {
  if (!risk) return <span className="text-[12px] text-slate-400">Not rated</span>;
  return <Chip tone={RISK[risk].tone}>{RISK[risk].label}</Chip>;
}

/** A titled block: a white card, a 14px title with an optional icon and count, the action on the right, a hairline under. */
export function Section({ title, icon, count, tone = "brand", action, children, id }: {
  title: string; icon?: ReactNode; count?: number; tone?: Tone; action?: ReactNode; children: ReactNode; id?: string;
}) {
  return (
    <section id={id} className="overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
      <header className="flex items-center gap-2 border-b border-slate-200 px-4 py-2.5">
        {icon && <IconTile tone={tone} size={24} radius={6}>{icon}</IconTile>}
        <h2 className="text-[14px] font-semibold text-slate-900">{title}</h2>
        {count !== undefined && (
          <span className="rounded-md bg-slate-200/70 px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-slate-600">{count}</span>
        )}
        {action && <div className="ml-auto text-[12.5px]">{action}</div>}
      </header>
      <div>{children}</div>
    </section>
  );
}

/** A KPI tile: a plain white card with the number and its label (an icon, when given, sits small in the corner). */
export function Kpi({ n, label, tone = "brand", hint, onClick, active, icon }: {
  n: number | string | undefined; label: string; tone?: Tone; hint?: string; onClick?: () => void; active?: boolean; icon?: ReactNode;
}) {
  const body = (
    <>
      {icon && <span className="absolute right-3 top-3"><IconTile tone={tone} size={24} radius={6}>{icon}</IconTile></span>}
      <span className="text-[24px] font-bold leading-none tabular-nums text-slate-900">{n ?? "–"}</span>
      <span className="mt-1.5 text-[12.5px] font-medium text-slate-600">{label}</span>
      {hint && <span className="mt-0.5 text-[11.5px] text-slate-500">{hint}</span>}
    </>
  );
  const cls = `relative flex flex-col rounded-xl border bg-slate-100 px-4 pb-3 pt-4 text-left ${active ? "border-brand-600 ring-2 ring-brand-200" : "border-slate-200"}`;
  return onClick
    ? <button type="button" onClick={onClick} aria-pressed={active} className={`${cls} hover:border-slate-300`}>{body}</button>
    : <div className={cls}>{body}</div>;
}

export interface StatItem {
  label: string; value: number | string; hint?: string; info?: string;
  delta?: { text: string; tone: "success" | "danger" | "slate" };
}
const DELTA = { success: "bg-success-subtle text-success", danger: "bg-danger-subtle text-danger", slate: "bg-slate-200/70 text-slate-600" } as const;
/** One white card split into equal cells by vertical hairlines: label + info icon, a big number, a caption with an optional delta chip. */
export function StatStrip({ items }: { items: StatItem[] }) {
  return (
    <div className="grid overflow-hidden rounded-xl border border-slate-200 bg-slate-100 [grid-template-columns:repeat(auto-fit,minmax(200px,1fr))]">
      {items.map((it, k) => (
        <div key={it.label} className={`flex flex-col gap-1.5 px-4 py-3.5 ${k > 0 ? "border-l border-slate-200" : ""}`}>
          <span className="flex items-center gap-1.5 text-[12px] text-slate-500">
            {it.label}
            {it.info && <span title={it.info} className="inline-flex"><Info className="h-3.5 w-3.5 text-slate-400" strokeWidth={1.75} aria-label={it.info} /></span>}
          </span>
          <span className="text-[24px] font-bold leading-none tracking-[-0.02em] text-slate-900" data-band>
            {typeof it.value === "number" ? <CountUp n={it.value} /> : it.value}
          </span>
          {(it.hint || it.delta) && (
            <span className="flex items-center gap-1.5 text-[12px] text-slate-500">
              {it.hint}
              {it.delta && <span className={`rounded-md px-1.5 py-px text-[11px] font-medium ${DELTA[it.delta.tone]}`}>{it.delta.text}</span>}
            </span>
          )}
        </div>
      ))}
    </div>
  );
}

// Court listing words, as the eCourts record prints them ("FRESH MATTERS and IAS"), made readable: sentence case and
// the abbreviations a non-lawyer trips on spelled out. ponytail: a short fixed list; add a word when a court uses a new one.
const COURT_ABBR: [RegExp, string][] = [
  [/\bIAS\b|\bI\.A\.S?\b|\bIAs\b/g, "interim applications (IAs)"],
  [/\bIA\b/g, "interim application (IA)"],
  [/\bCMS\b|\bCMs\b/g, "civil miscellaneous applications (CMs)"],
  [/\bROP\b/g, "record of proceedings (ROP)"],
];
/** "FRESH MATTERS and IAS" → "Fresh matters and interim applications (IAs)". The raw text belongs in a title. */
export function courtWords(raw: string | null | undefined): string {
  const t = (raw ?? "").trim();
  if (!t) return "";
  // Shout-case words of 4+ letters become lower case; short caps (A P S E B, HC) and anything in brackets stay.
  let s = t.split(/(\([^)]*\))/).map((part) => part.startsWith("(") ? part
    : part.replace(/\b(?:[A-Z]{4,}|FOR|AND|THE|OF|IN|ON|TO|BY|AT)\b/g, (w) => w.toLowerCase())).join("");
  for (const [re, full] of COURT_ABBR) s = s.replace(re, full);
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export type { Tone };
