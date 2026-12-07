"use client";

/* Case history: ONE list, newest first. Upcoming hearings lead, then court orders, recorded hearing outcomes and court
   updates still to review by date, and the filing of the case last. Dates are YYYY-MM-DD, so they sort as text. */

import { useState, type ReactNode } from "react";
import { AlertCircle, Check, FileText, Flag, Gavel, type LucideIcon } from "lucide-react";
import { noticesApi } from "@/lib/endpoints";
import { Button } from "@/components/ui";
import { useToast } from "@/components/toast";
import { IconTile } from "../_apple";
import { Chip, OUTCOME_TONE, courtWords } from "../_tone";
import { fmtRelative } from "@/lib/utils";
import type { CourtOrder, CourtPanel, CourtUpdate, Hearing, HearingList, NoticeDetail } from "@/lib/types";
import { fmtDate } from "../shared";
import { OUTCOME_LABEL } from "../desk/_week";
import { orderLabel, useOrderDocument } from "./_order-documents";
import { paperKey } from "./_papers-tab";
import { Card } from "./_card";

export type HistoryRow =
  | { kind: "upcoming"; key: string; date: string; hearing: Hearing }
  | { kind: "order"; key: string; date: string | null; order: CourtOrder }
  | { kind: "outcome"; key: string; date: string; hearing: Hearing }
  | { kind: "update"; key: string; date: string; update: CourtUpdate }
  | { kind: "filed"; key: string; date: null; year: number | null; on: string | null; by: string | null };

const pending = (u: CourtUpdate) => u.source === "change" && !u.reviewed_at;

/** Pure: merge the sources into the displayed order (upcoming ascending first, then newest first, filing last). */
export function buildHistory(n: NoticeDetail, panel: CourtPanel | null | undefined, hearings: HearingList | undefined): HistoryRow[] {
  const upcoming: HistoryRow[] = (hearings?.upcoming ?? []).slice().sort((a, b) => a.hearing_date.localeCompare(b.hearing_date))
    .map((h) => ({ kind: "upcoming", key: `upcoming-${h.id}-${h.hearing_date}`, date: h.hearing_date, hearing: h }));
  const past: HistoryRow[] = [
    ...(panel?.orders ?? []).map((o): HistoryRow => ({ kind: "order", key: `order-${o.id}-${o.order_date ?? ""}`, date: o.order_date, order: o })),
    ...(hearings?.past ?? []).filter((h) => h.outcome).map((h): HistoryRow => ({ kind: "outcome", key: `hearing-${h.id}-${h.hearing_date}`, date: h.hearing_date, hearing: h })),
    ...n.court_updates.filter(pending).map((u): HistoryRow => ({ kind: "update", key: `update-${u.id}-${u.at}`, date: u.at.slice(0, 10), update: u })),
  ].sort((a, b) => (b.date ?? "").localeCompare(a.date ?? ""));
  const petitioner = panel?.values.parties.value?.find((p) => p.role === "petitioner" || p.role === "complainant" || p.role === "applicant" || p.role === "appellant")?.name ?? null;
  const filed: HistoryRow[] = panel?.case ? [{ kind: "filed", key: "filed", date: null, year: panel.case.filing_year, on: n.key_dates?.find((k) => k.key === "case_filed")?.value ?? null, by: petitioner }] : [];
  return [...upcoming, ...past, ...filed];
}

/** The description only when it says more than the kind already does ("Order" after "Interim order" adds nothing). */
const extra = (o: CourtOrder) => {
  const d = courtWords(o.description);
  return /^(interim |final )?(order|judg(e)?ment)$/i.test(d) ? "" : d;
};
export function CaseHistory({ notice: n, panel, hearings, onChange, onPapers }: {
  notice: NoticeDetail; panel: CourtPanel | null | undefined; hearings: HearingList | undefined;
  onChange: (n: NoticeDetail) => void; onPapers: (opts?: { doc?: string }) => void;
}) {
  const { notify } = useToast();
  const { open, busyId, dialog } = useOrderDocument(n.id);
  const [busy, setBusy] = useState<string | null>(null);
  const rows = buildHistory(n, panel, hearings);

  const review = async (id: string) => {
    setBusy(id);
    try { onChange(await noticesApi.reviewUpdates(n.id, { change_ids: [id], note: null })); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not mark reviewed", "error"); }
    finally { setBusy(null); }
  };

  type Drawn = { icon: LucideIcon; tone: "info" | "slate" | "success" | "danger"; title: ReactNode; sub: ReactNode; when: ReactNode; action: ReactNode };
  const draw = (r: HistoryRow): Drawn => {
    switch (r.kind) {
      case "upcoming": return {
        icon: Gavel, tone: "info", title: "Hearing", sub: r.hearing.purpose ? courtWords(r.hearing.purpose) : null,
        when: fmtDate(r.date),
        action: <Chip tone="info" dot={false}>Upcoming</Chip> };
      case "order": return {
        icon: FileText, tone: "slate", title: r.order.kind === "judgment" ? "Judgment" : "Interim order", sub: extra(r.order) || null,
        when: r.date ? fmtDate(r.date) : "No date",
        action: <Button size="md" variant="outline" disabled={busyId !== null} aria-label={`${r.order.has_file ? "Open" : "Download"} ${orderLabel(r.order)}`}
          onClick={async () => { if (await open(r.order)) onPapers({ doc: paperKey("o", r.order.id) }); }}>
          {r.order.has_file ? "Open" : "Download"}</Button> };
      case "outcome": return {
        icon: Check, tone: "success", title: "Hearing",
        sub: [r.hearing.purpose && courtWords(r.hearing.purpose), r.hearing.next_date && `next ${fmtDate(r.hearing.next_date)}`].filter(Boolean).join(" · ") || null,
        when: fmtDate(r.date),
        action: <Chip tone={OUTCOME_TONE[r.hearing.outcome!]} dot={false}>{OUTCOME_LABEL[r.hearing.outcome!]}</Chip> };
      case "update": return {
        icon: AlertCircle, tone: "danger", title: r.update.title, sub: "To review",
        when: fmtDate(r.date),
        action: r.update.can_review ? <Button size="md" variant="outline" disabled={busy === r.update.id} onClick={() => review(r.update.id)}>Review</Button> : null };
      case "filed": return {
        icon: Flag, tone: "success", title: "Case filed", sub: r.by ? `by ${r.by}` : null,
        when: r.on ? fmtDate(r.on) : r.year ?? "—", action: null };
    }
  };

  return (
    <Card title="Case history" label="Case history" flush
      action={<span className="hidden text-[12px] text-slate-500 sm:inline">From the court record{panel?.case?.last_success_at ? ` · checked ${fmtRelative(panel.case.last_success_at)}` : ""}</span>}>
      {dialog}
      {rows.length === 0 && <p className="px-4 py-3 text-slate-500">Nothing on the court record yet.</p>}
      <ul>
        {rows.map((r) => {
          const d = draw(r);
          const Icon = d.icon;
          return (
            <li key={r.key} data-kind={r.kind} className="flex min-h-[44px] items-center gap-3 border-t border-slate-200 px-4 py-2 first:border-t-0">
              <IconTile tone={d.tone} size={24}><Icon strokeWidth={2} /></IconTile>
              <div className="min-w-0 flex-1">
                <p className="truncate text-[13px] font-semibold text-slate-900">{d.title}</p>
                {d.sub && <p className="truncate text-[12px] text-slate-500">{d.sub}</p>}
              </div>
              <span className="w-[104px] shrink-0 text-[12px] tabular-nums text-slate-600">{d.when}</span>
              <div className="flex w-[96px] shrink-0 justify-end">{d.action}</div>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
