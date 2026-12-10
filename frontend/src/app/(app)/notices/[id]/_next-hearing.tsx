"use client";

/* The next-hearing card at the top of the Overview: a date block, how far away it is, what it is listed for and, once a
   hearing has passed without an outcome, the inline form to record it. With no date from the court: Add hearing. */

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { Button, Input } from "@/components/ui";
import { useToast } from "@/components/toast";
import { courtWords } from "../_tone";
import type { Hearing, HearingList, NoticeDetail } from "@/lib/types";
import { properName } from "./_header";
import { OutcomeForm } from "./_hearings-card";

/** Whole days from today (local) to a YYYY-MM-DD date; negative once past. */
export function daysUntil(iso: string, now = new Date()): number {
  const t = new Date(`${iso}T00:00:00`).getTime();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  return Math.round((t - today) / 86_400_000);
}
export const inDays = (d: number) => (d === 0 ? "today" : d === 1 ? "tomorrow" : d > 1 ? `in ${d} days` : d === -1 ? "1 day ago" : `${-d} days ago`);

export function NextHearingCard({ notice: n, hearings, judge }: { notice: NoticeDetail; hearings: HearingList | undefined; judge: string | null }) {
  const { notify } = useToast();
  const qc = useQueryClient();
  const key = ["notice-hearings", n.id];
  const [recording, setRecording] = useState(false);
  const [adding, setAdding] = useState(false);
  const [date, setDate] = useState("");
  const [busy, setBusy] = useState(false);

  // The detail carries next_hearing and outcomes_due, so refresh it whenever the list changes.
  const saved = (l: HearingList) => { qc.setQueryData(key, l); void qc.invalidateQueries({ queryKey: ["notice", n.id] }); };
  const next: Pick<Hearing, "hearing_date" | "purpose"> | null = hearings?.upcoming[0] ?? n.next_hearing ?? null;
  const due = hearings?.can_record ? hearings.past.find((h) => h.outcome_due) ?? null : null;

  const add = async () => {
    if (!date) { notify("Pick the hearing date.", "error"); return; }
    setBusy(true);
    try { saved(await noticesApi.addHearing(n.id, { hearing_date: date, purpose: null })); setAdding(false); setDate(""); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not add the hearing", "error"); }
    finally { setBusy(false); }
  };

  const box = "rounded-xl border border-slate-200 bg-slate-100 px-4 py-4 text-[13px] text-slate-900";
  const d = next ? new Date(`${next.hearing_date}T00:00:00`) : null;
  const listed = courtWords(next?.purpose);

  return (
    <section className={box} aria-label="Next hearing">
      <div className="flex flex-wrap items-center gap-3.5">
        {d && next ? (
          <>
            <div className="flex w-[64px] flex-col items-center overflow-hidden rounded-xl border border-info/20 bg-info-subtle pb-2" aria-hidden>
              <span className="w-full bg-info py-0.5 text-center text-[10px] font-semibold uppercase tracking-[0.08em] text-white">{d.toLocaleDateString(undefined, { month: "short" })}</span>
              <span className="mt-1 text-[26px] font-semibold leading-none text-info">{d.getDate()}</span>
              <span className="mt-1 text-[11px] font-medium uppercase text-info/80">{d.toLocaleDateString(undefined, { weekday: "short" })}</span>
            </div>
            <div className="flex min-w-0 flex-1 basis-[260px] flex-col gap-0.5">
              <span className="text-[15px] font-semibold">Next hearing {inDays(daysUntil(next.hearing_date))}</span>
              <span className="text-slate-600">
                {[listed && `Listed for ${listed}`, judge && `before Justice ${properName(judge)}`].filter(Boolean).join(" · ") || "Listed by the court"}
              </span>
            </div>
          </>
        ) : (
          <div className="flex min-w-0 flex-1 basis-[260px] flex-col gap-0.5">
            <span className="text-[15px] font-semibold">No hearing date from the court yet</span>
            <span className="text-slate-600">It appears here when the court lists one.</span>
          </div>
        )}
        {due && !recording ? <Button size="md" variant="secondary" onClick={() => setRecording(true)}>Record outcome</Button>
          : !next && hearings?.can_add && !adding ? <Button size="md" variant="outline" onClick={() => setAdding(true)}>Add hearing</Button>
          : next && <span className="text-[12px] text-slate-500">Record the outcome after the hearing</span>}
      </div>
      {adding && (
        <div className="mt-3 flex flex-wrap items-end gap-2 rounded-xl bg-slate-50 p-3">
          <label className="text-[12px] text-slate-600">Hearing date
            <Input type="date" aria-label="Hearing date" value={date} onChange={(e) => setDate(e.target.value)} />
          </label>
          <Button size="sm" loading={busy} onClick={add}>Save hearing</Button>
          <Button size="sm" variant="ghost" onClick={() => setAdding(false)}>Cancel</Button>
        </div>
      )}
      {recording && due && (
        <OutcomeForm h={due} notice={n.id} suggestedNext={hearings?.upcoming.find((u) => u.hearing_date > due.hearing_date)?.hearing_date ?? null}
          onSaved={(l) => { saved(l); setRecording(false); }} onCancel={() => setRecording(false)} />
      )}
    </section>
  );
}
