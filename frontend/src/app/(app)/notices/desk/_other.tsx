"use client";

/* My week, "Your other cases": the viewer's open cases that have no hearing or deadline in the 14-day diary,
   grouped by court status, so the page lists every case and not only the ones with a date. */

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { SkeletonRows } from "@/components/ui";
import { noticesApi } from "@/lib/endpoints";
import type { CaseListParams, CaseRow, CourtStatus, NoticeScope, NoticeWeek } from "@/lib/types";
import { RiskChip, StatusChip } from "../_tone";
import { fmtDate } from "../shared";
import { courtFullName } from "./_week";

const CARD = "rounded-xl border border-slate-200 bg-slate-100";
const GROUPS: { status: CourtStatus; title: string }[] = [
  { status: "hearing_scheduled", title: "Hearing later than 14 days" }, { status: "awaiting_update", title: "Waiting for the court" },
  { status: "no_date", title: "No date, active" }, { status: "stale", title: "Stale" }, { status: "decided_to_close", title: "Decided — to close" },
];
const STALE_CAP = 8;
const PARAMS: Record<NoticeScope, { params: CaseListParams; link: string }> = {
  mine: { params: { state: "active", mine: true, page_size: 100, sort: "last_move" }, link: "?mine=1" },
  team: { params: { state: "active", team: true, page_size: 100, sort: "last_move" }, link: "?team=1" },
  all: { params: { state: "active", page_size: 50, sort: "last_move" }, link: "" },
};

function Row({ c, picked, onPick }: { c: CaseRow; picked: boolean; onPick: (id: string, title: string) => void }) {
  const sub = [courtFullName(c.court_name), c.case_number].filter(Boolean).join(" · ");
  const when = c.next_hearing_date ? `Next hearing ${fmtDate(c.next_hearing_date)}` : c.last_move ? `Last movement ${fmtDate(c.last_move)}` : "—";
  return (
    <div role="button" tabIndex={0} data-row onClick={() => onPick(c.id, c.title)}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPick(c.id, c.title); } }}
      className={`flex min-h-11 cursor-pointer items-center gap-3 border-b border-slate-200 px-4 py-1 transition-colors duration-200 last:border-b-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/35 ${picked ? "bg-brand-50" : "hover:bg-slate-50"}`}>
      <div className="min-w-0 flex-1">
        <Link href={`/notices/${c.id}`} title={c.title} onClick={(e) => e.stopPropagation()} className="block truncate text-[13px] font-semibold text-brand-600 hover:underline">{c.title}</Link>
        {sub && <span className="block truncate text-[12px] text-slate-500">{sub}</span>}
      </div>
      <StatusChip status={c.court_status} stale={c.court_data_stale} />
      {c.risk && <RiskChip risk={c.risk} />}
      <span className="w-40 shrink-0 text-right text-[12px] text-slate-500">{when}</span>
    </div>
  );
}

export function OtherCases({ w, scope, picked, onPick }: { w: NoticeWeek; scope: NoticeScope; picked: string | null; onPick: (id: string, title: string) => void }) {
  const [allStale, setAllStale] = useState(false);
  const q = useQuery({ queryKey: ["notices", "desk-cases", scope], queryFn: () => noticesApi.cases(PARAMS[scope].params) });
  if (q.isLoading) return <section className={`${CARD} overflow-hidden px-4 py-3`}><SkeletonRows rows={3} /></section>;
  if (!q.data) return null;
  const inDiary = new Set(w.diary.map((d) => d.notice_id));
  const rest = q.data.items.filter((c) => !inDiary.has(c.id));
  // The list is capped (All: 50), so the true count is the server total less the shown cases that sit in the diary.
  const total = q.data.total - (q.data.items.length - rest.length);
  if (!rest.length) return null;
  const capped = q.data.total > q.data.items.length;
  return (
    <section className={`${CARD} overflow-hidden`}>
      <h2 className="border-b border-slate-200 px-4 py-2.5 text-[14px] font-semibold text-slate-900">Your other cases · {total}</h2>
      {GROUPS.map((g) => {
        // pre_court has no group of its own: it reads as "no date" rather than disappearing.
        const rows = rest.filter((c) => (c.court_status === "pre_court" ? "no_date" : c.court_status) === g.status);
        if (!rows.length) return null;
        const hide = g.status === "stale" && rows.length > STALE_CAP && !allStale;
        return (
          <div key={g.status} data-other={g.status}>
            <div className="border-b border-slate-200 bg-slate-50 px-4 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{g.title} · {rows.length}</div>
            {(hide ? [] : rows).map((c) => <Row key={c.id} c={c} picked={c.id === picked} onPick={onPick} />)}
            {hide && <button type="button" onClick={() => setAllStale(true)} className="block w-full px-4 py-3 text-left font-semibold text-brand-600 hover:underline">Show all {rows.length} stale</button>}
          </div>
        );
      })}
      {capped && <Link href={`/notices/cases${PARAMS[scope].link}`} className="block px-4 py-3 font-semibold text-brand-600 hover:underline">See all {q.data.total} in All cases →</Link>}
    </section>
  );
}
