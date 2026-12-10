"use client";

/* The one header card of the matter brief: chips, title and actions on top, a facts strip, then the slim intake bar. */

import { useState, type ReactNode } from "react";
import { noticesApi } from "@/lib/endpoints";
import { useToast } from "@/components/toast";
import { Chip, StatusChip } from "../_tone";
import { courtFullName } from "../desk/_week";
import type { CourtPanel, NoticeDetail } from "@/lib/types";
import { RAISED_BY_LABEL, STATUS_LABEL, canDo, fmtDate } from "../shared";

/** Courts print names in capitals; show them in Title Case. Mixed-case text is left alone. */
export const properName = (s: string) =>
  s === s.toUpperCase() ? s.toLowerCase().replace(/(^|[\s.'-])([a-z])/g, (_m, a: string, c: string) => a + c.toUpperCase()) : s;
const initialsOf = (name: string) => name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
const dash = (v: string | null | undefined) => v || "—";
/** "Fri 11 Dec 2026" */
export const fmtDay = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });

/** One cell of the facts strip: 12px secondary label over a 14px semibold value; hairlines come from the grid's gap. */
function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 bg-slate-100 px-4 py-3">
      <dt className="text-[12px] text-slate-500">{label}</dt>
      <dd className="break-words text-[14px] font-semibold text-slate-900">{children}</dd>
    </div>
  );
}

/** Our counsel: what is on file, else Aegis's best guess with a one-click "confirm" (only for people who may edit). */
function Counsel({ notice: n, onChange }: { notice: NoticeDetail; onChange?: (n: NoticeDetail) => void }) {
  const { notify } = useToast();
  const [busy, setBusy] = useState(false);
  if (n.our_counsel) return <>{properName(n.our_counsel)}</>;
  const guess = n.counsel_suggestions?.[0];
  if (!guess) return <span className="font-normal text-slate-500">Not set</span>;
  const confirm = async () => {
    setBusy(true);
    try { onChange?.(await noticesApi.update(n.id, { our_counsel: guess })); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not save", "error"); }
    finally { setBusy(false); }
  };
  return (
    <>
      {properName(guess)}{" "}
      {canDo(n.allowed_actions, "edit") && onChange
        ? <button type="button" disabled={busy} onClick={confirm} className="font-normal text-warning hover:underline">· confirm</button>
        : <span className="font-normal text-warning">· unconfirmed</span>}
    </>
  );
}

/** `actions` is the button row on the right; `intake` the bar under the facts; `panel` the court record when loaded. */
export function NoticeHeader({ notice: n, panel, actions, intake, onChange }: {
  notice: NoticeDetail; panel?: CourtPanel | null; actions?: ReactNode; intake?: ReactNode; onChange?: (n: NoticeDetail) => void;
}) {
  const court = courtFullName(n.court?.court_name ?? n.court_reference?.court_name ?? null);
  const caseNo = [n.court?.case_type ?? n.court_reference?.case_type, n.court?.case_number ?? n.court_reference?.case_number].filter(Boolean).join(" ");
  const judge = panel?.values.judges.value?.[0] ?? null;
  const next = n.next_hearing?.hearing_date ?? n.court?.next_hearing_date ?? null;
  const filedOn = n.key_dates?.find((k) => k.key === "case_filed")?.value ?? null;
  const filedYear = panel?.case?.filing_year ?? null;
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200 bg-slate-100 text-[13px] text-slate-900">
      <div className="flex flex-wrap items-start justify-between gap-4 px-5 pb-4 pt-4">
        <div className="flex min-w-0 flex-1 basis-[520px] flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <Chip tone={n.raised_by === "us" ? "us" : "info"} dot={false}>{RAISED_BY_LABEL[n.raised_by]}</Chip>
            {n.court_status
              ? <StatusChip status={n.court_status} stale={n.court_data_stale} />
              : <Chip tone="slate" dot={false}>{STATUS_LABEL[n.status]}</Chip>}
            {n.priority && <Chip tone={n.priority === "Critical" ? "danger" : n.priority === "High" ? "warning" : n.priority === "Medium" ? "info" : "slate"} dot={false}>Priority {n.priority.toLowerCase()}</Chip>}
            {n.legal_hold && <Chip tone="danger">Legal hold</Chip>}
            {n.court_data_stale && <span className="text-[12px] text-warning">Court data out of date</span>}
            <span className="font-mono text-[12px] text-slate-500">{n.ref}</span>
          </div>
          <h1 className="text-[20px] font-semibold leading-[1.25] text-slate-900">{n.subject ?? n.ref}</h1>
        </div>
        {actions}
      </div>
      {/* gap-px over a hairline-coloured track draws the dividers, whatever the column count */}
      <dl className="grid grid-cols-2 gap-px border-t border-slate-200 bg-slate-200 sm:grid-cols-4 lg:grid-cols-7">
        <Fact label="Court">{dash(court)}</Fact>
        <Fact label="Case">{dash(caseNo)}</Fact>
        <Fact label="Filed">{filedOn ? fmtDate(filedOn) : filedYear ? String(filedYear) : "—"}</Fact>
        <Fact label="Judge">{dash(judge && properName(judge))}</Fact>
        <Fact label="Next hearing"><span className={next ? "text-info" : ""}>{next ? fmtDay(next) : "—"}</span></Fact>
        <Fact label="Owner">
          <span className="flex items-center gap-2">
            {n.owner && <span aria-hidden className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-brand-600 text-[9px] font-semibold text-white">{initialsOf(n.owner.name)}</span>}
            {dash(n.owner?.name)}
          </span>
        </Fact>
        <Fact label="Our counsel"><Counsel notice={n} onChange={onChange} /></Fact>
      </dl>
      {intake}
    </div>
  );
}
