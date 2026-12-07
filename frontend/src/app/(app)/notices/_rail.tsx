"use client";

/* The right rail of My week and All cases: a period switch and counts that each open All cases with that filter. */

import type { ReactNode } from "react";
import Link from "next/link";
import { ChevronRight, RefreshCw, TriangleAlert } from "lucide-react";
import type { CourtData, CountRow, NoticePeriod, WeekMetrics } from "@/lib/types";
import { fmtRelative } from "@/lib/utils";
import { Segmented } from "./_apple";
import { Chip, RISK, STATUS, type Tone } from "./_tone";

const DOT: Record<Tone, string> = {
  info: "bg-info", success: "bg-success", warning: "bg-warning", danger: "bg-danger", brand: "bg-brand-600", slate: "bg-slate-400", us: "bg-us",
};

export const PERIODS: { id: NoticePeriod; label: string }[] = [
  { id: "30d", label: "30d" }, { id: "90d", label: "90d" }, { id: "1y", label: "1y" }, { id: "all", label: "All" },
];

/** Link to All cases with one filter and the period. */
export const casesHref = (filter: string, period: NoticePeriod) => `/notices/cases?${filter}&period=${period}`;
/** The filter a count stands for, as params (period excluded); the same pairs `casesHref` carries. */
export const filterParams = (filter: string): Record<string, string> => Object.fromEntries(new URLSearchParams(filter));
type Pick = (filter: string) => void;

/** A small caption, then one white card whose rows are split by hairlines. */
function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="mb-1.5 px-3 text-[12px] font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      <ul className="divide-y divide-slate-200 overflow-hidden rounded-xl border border-slate-200 bg-slate-100">{children}</ul>
    </section>
  );
}

function Row({ filter, label, n, period, pick, tone = "slate" }: { filter: string; label: string; n: number; period: NoticePeriod; pick?: Pick; tone?: Tone }) {
  const cls = "group flex w-full items-center gap-2.5 px-3.5 py-2.5 text-left text-[13px] text-slate-900 transition-colors duration-200 ease-[cubic-bezier(0.2,0.8,0.2,1)] hover:bg-slate-50";
  const inner = (
    <>
      <span className={`h-2 w-2 shrink-0 rounded-full ${DOT[tone]}`} aria-hidden />
      <span className="min-w-0 flex-1 truncate">{label}</span>
      <span className="text-[13px] tabular-nums text-slate-500">{n}</span>
      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-400 transition-transform duration-200 group-hover:translate-x-0.5" strokeWidth={1.75} aria-hidden />
    </>
  );
  return (
    <li>
      {pick ? <button type="button" className={cls} onClick={() => pick(filter)}>{inner}</button>
        : <Link href={casesHref(filter, period)} className={cls}>{inner}</Link>}
    </li>
  );
}

const freshness = (c: CourtData): { text: string; warn: boolean } =>
  !c.sync_on ? { text: "Court sync is off — dates may be out of date", warn: true }
    : c.stale_cases > 0 ? { text: `${c.stale_cases} ${c.stale_cases === 1 ? "case has" : "cases have"} out-of-date court data`, warn: true }
      : { text: `Court data checked ${c.last_checked_at ? fmtRelative(c.last_checked_at) : "never"}`, warn: false };

export function NoticesRail({ metrics, courtData, period, onPeriod, onFilter }: {
  metrics: WeekMetrics; courtData: CourtData; period: NoticePeriod; onPeriod: (p: NoticePeriod) => void;
  /** In-place filtering (All cases): counts become buttons that call this instead of linking. */
  onFilter?: (params: Record<string, string>) => void;
}) {
  const st = (k: keyof WeekMetrics["status"]) => metrics.status?.[k] ?? 0;
  const pick: Pick | undefined = onFilter && ((f) => onFilter(filterParams(f)));
  const cs = (v: string) => `court_status=${v}`;
  const counts = (rows: CountRow[], param: string) =>
    rows.map((r) => {
      const tone = param === "risk" ? RISK[r.key as keyof typeof RISK]?.tone : undefined;
      return <Row key={r.key ?? "none"} filter={`${param}=${encodeURIComponent(r.key ?? "none")}`} label={r.label} n={r.count} period={period} pick={pick} tone={tone} />;
    });
  const f = freshness(courtData);
  return (
    <div className="space-y-4">
      <Segmented label="Period" value={period} onChange={onPeriod} size="sm" items={PERIODS} />
      <Section title="Type">
        <Row period={period} pick={pick} tone={STATUS.hearing_scheduled.tone} filter={cs("hearing_scheduled")} label="Ongoing: hearing scheduled" n={st("hearing_scheduled")} />
        <Row period={period} pick={pick} tone={STATUS.awaiting_update.tone} filter={cs("awaiting_update")} label="Ongoing: waiting for court update" n={st("awaiting_update")} />
        <Row period={period} pick={pick} tone={STATUS.no_date.tone} filter={cs("no_date")} label="Ongoing: no date" n={st("no_date")} />
        <Row period={period} pick={pick} tone={STATUS.stale.tone} filter={cs("stale")} label="Stale" n={st("stale")} />
        <Row period={period} pick={pick} tone={STATUS.decided_to_close.tone} filter={cs("decided_to_close")} label="Decided — to close" n={st("decided_to_close")} />
        <Row period={period} pick={pick} tone={STATUS.closed.tone} filter="state=history" label="Decided in the period" n={st("closed")} />
      </Section>
      <Section title="Department">{counts(metrics.department, "department")}</Section>
      <Section title="Risk">{counts(metrics.risk, "risk")}</Section>
      <Section title="Side">
        <Row period={period} pick={pick} tone="us" filter="raised_by=us" label="Filed by us" n={metrics.side?.us ?? 0} />
        <Row period={period} pick={pick} tone="info" filter="raised_by=them" label="Filed against us" n={metrics.side?.them ?? 0} />
      </Section>
      <Chip tone={f.warn ? "warning" : "success"} dot={false} className="!whitespace-normal w-full">
        {f.warn ? <TriangleAlert className="h-3.5 w-3.5 shrink-0" aria-hidden /> : <RefreshCw className="h-3.5 w-3.5 shrink-0" aria-hidden />}
        <span>{f.text}</span>
      </Chip>
    </div>
  );
}
