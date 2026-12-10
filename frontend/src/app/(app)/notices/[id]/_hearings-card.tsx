"use client";

/* Hearings card (A5.5): next hearing, upcoming, past since the case file was opened, record outcome and add hearing
   as inline forms (never a popup). The older hearings from the court record are read-only and collapsed. */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { CalendarDays } from "lucide-react";
import { Button, CardBody, Input, Select, Textarea } from "@/components/ui";
import { Chip, OUTCOME_TONE, Section, courtWords } from "../_tone";
import { useToast } from "@/components/toast";
import type { Hearing, HearingList, NoticeDetail, OutcomeRequest, RulingResult } from "@/lib/types";
import { fmtDate } from "../shared";
import { OUTCOME_LABEL, RESULT_LABEL, needsResult } from "../desk/_week";
import { RECORDABLE, outcomeError } from "./_case-file";

const str = (v: unknown) => (typeof v === "string" && v ? v : null);

export function OutcomeForm({ h, suggestedNext, onSaved, onCancel, notice }: {
  h: Hearing; suggestedNext: string | null; notice: string; onSaved: (l: HearingList) => void; onCancel: () => void;
}) {
  const { notify } = useToast();
  const [outcome, setOutcome] = useState<OutcomeRequest["outcome"]>(h.outcome && h.outcome !== "moved" ? h.outcome : "adjourned");
  const [result, setResult] = useState<RulingResult | "">(h.result ?? "");
  const [nextDate, setNextDate] = useState(h.next_date ?? suggestedNext ?? "");
  const [note, setNote] = useState(h.note ?? "");
  const [busy, setBusy] = useState(false);
  const error = outcomeError({ outcome, result, nextDate }, h.hearing_date);

  const submit = async () => {
    if (error) { notify(error, "error"); return; }
    setBusy(true);
    try {
      onSaved(await noticesApi.recordOutcome(notice, h.id, {
        outcome, result: needsResult(outcome) ? (result || null) : null, next_date: nextDate || null, note: note.trim() || null,
      }));
    } catch (e) { notify(e instanceof Error ? e.message : "Could not record the outcome", "error"); }
    finally { setBusy(false); }
  };

  return (
    <div className="mt-2 space-y-2 rounded-lg bg-slate-50 p-3">
      <div className="grid gap-2 sm:grid-cols-3">
        <label className="text-[12px] text-slate-600">Outcome
          <Select aria-label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value as OutcomeRequest["outcome"])}>
            {RECORDABLE.map((o) => <option key={o} value={o}>{OUTCOME_LABEL[o]}</option>)}
          </Select>
        </label>
        {needsResult(outcome) && (
          <label className="text-[12px] text-slate-600">Result
            <Select aria-label="Result" value={result} onChange={(e) => setResult(e.target.value as RulingResult | "")}>
              <option value="">Choose…</option>
              {(Object.keys(RESULT_LABEL) as RulingResult[]).map((r) => <option key={r} value={r}>{RESULT_LABEL[r]}</option>)}
            </Select>
          </label>
        )}
        <label className="text-[12px] text-slate-600">Next date
          <Input type="date" aria-label="Next date" value={nextDate} min={h.hearing_date} onChange={(e) => setNextDate(e.target.value)} />
        </label>
      </div>
      <Textarea rows={2} aria-label="Note" placeholder="Note (optional)" maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} />
      <div className="flex gap-2">
        <Button size="sm" loading={busy} onClick={submit}>Save outcome</Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

export function HearingsCard({ notice: n }: { notice: NoticeDetail }) {
  const { notify } = useToast();
  const qc = useQueryClient();
  const key = ["notice-hearings", n.id];
  const { data, isError } = useQuery({ queryKey: key, queryFn: () => noticesApi.hearings(n.id) });
  const [recording, setRecording] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [date, setDate] = useState("");
  const [purpose, setPurpose] = useState("");
  const [busy, setBusy] = useState(false);
  const [showHistory, setShowHistory] = useState(false);

  // The detail carries next_hearing and outcomes_due, so refresh it whenever the list changes.
  const saved = (l: HearingList) => { qc.setQueryData(key, l); void qc.invalidateQueries({ queryKey: ["notice", n.id] }); };
  const add = async () => {
    if (!date) { notify("Pick the hearing date.", "error"); return; }
    setBusy(true);
    try {
      saved(await noticesApi.addHearing(n.id, { hearing_date: date, purpose: purpose.trim() || null }));
      setAdding(false); setDate(""); setPurpose("");
    } catch (e) { notify(e instanceof Error ? e.message : "Could not add the hearing", "error"); }
    finally { setBusy(false); }
  };

  const row = (h: Hearing, first = false) => (
    <li key={h.id} className="border-b border-slate-200 py-3 text-[13px] last:border-b-0">
      <div className="flex flex-wrap items-center gap-2.5">
        <span className={`grid h-11 w-11 shrink-0 place-items-center rounded-lg text-center leading-none ring-1 ring-inset ${first ? "bg-info-subtle text-info ring-info/20" : "bg-slate-50 text-slate-700 ring-slate-200"}`} aria-hidden>
          <span><span className="block text-[16px] font-semibold tabular-nums">{new Date(`${h.hearing_date}T00:00:00`).getDate()}</span>
          <span className="block text-[10px] font-semibold uppercase">{new Date(`${h.hearing_date}T00:00:00`).toLocaleDateString(undefined, { month: "short" })}</span></span>
        </span>
        <span className="font-medium text-slate-900">{fmtDate(h.hearing_date)}</span>
        {first && <Chip tone="info">Next</Chip>}
        {h.purpose && <span className="text-slate-600" title={h.purpose}><span className="text-slate-500">Listed for: </span>{courtWords(h.purpose)}</span>}
        {h.outcome && <Chip tone={OUTCOME_TONE[h.outcome]}>{OUTCOME_LABEL[h.outcome]}</Chip>}
        {h.outcome_due && <Chip tone="warning">Outcome due</Chip>}
        {h.outcome_due && data?.can_record && recording !== h.id && (
          <Button size="sm" variant="outline" className="ml-auto" onClick={() => setRecording(h.id)}>Record outcome</Button>
        )}
      </div>
      {h.outcome && (
        <p className="mt-1 text-[12px] text-slate-600">
          {[OUTCOME_LABEL[h.outcome], h.result && RESULT_LABEL[h.result], h.next_date && `next ${fmtDate(h.next_date)}`, h.note,
            h.recorded_by && `by ${h.recorded_by.name}`].filter(Boolean).join(" · ")}
        </p>
      )}
      {recording === h.id && (
        <OutcomeForm h={h} notice={n.id} suggestedNext={data?.upcoming.find((u) => u.hearing_date > h.hearing_date)?.hearing_date ?? null}
          onSaved={(l) => { saved(l); setRecording(null); }} onCancel={() => setRecording(null)} />
      )}
    </li>
  );

  return (
    <Section title="Hearings" tone="info" icon={<CalendarDays className="h-3.5 w-3.5" />}
      count={data ? data.upcoming.length + data.past.length : undefined}
      action={data?.can_add && !adding ? <Button size="sm" variant="outline" onClick={() => setAdding(true)}>Add hearing</Button> : undefined}>
      <CardBody className="space-y-3">
        {isError && <p className="text-[13px] text-slate-500">Could not load the hearings.</p>}
        {adding && (
          <div className="flex flex-wrap items-end gap-2 rounded-lg bg-slate-50 p-3">
            <label className="text-[12px] text-slate-600">Hearing date
              <Input type="date" aria-label="Hearing date" value={date} onChange={(e) => setDate(e.target.value)} />
            </label>
            <label className="min-w-[160px] flex-1 text-[12px] text-slate-600">Purpose
              <Input aria-label="Purpose" maxLength={300} value={purpose} onChange={(e) => setPurpose(e.target.value)} />
            </label>
            <Button size="sm" loading={busy} onClick={add}>Save hearing</Button>
            <Button size="sm" variant="ghost" onClick={() => setAdding(false)}>Cancel</Button>
          </div>
        )}
        {data && data.upcoming.length === 0 && data.past.length === 0 && (
          <p className="text-[13px] text-slate-500">No hearings tracked yet. They appear when the court gives a date, or add one from a paper notice.</p>
        )}
        {data && data.upcoming.length > 0 && <ul>{data.upcoming.map((h, i) => row(h, i === 0))}</ul>}
        {data && data.past.length > 0 && (
          <div className="space-y-1.5">
            <p className="text-[12px] font-medium text-slate-500">Past hearings since this case file was opened</p>
            <ul>{data.past.map((h) => row(h))}</ul>
          </div>
        )}
        {data && data.record_history.length > 0 && (
          <div>
            <button type="button" aria-expanded={showHistory} onClick={() => setShowHistory((v) => !v)}
              className="text-[12px] font-medium text-brand-600 hover:underline">
              Earlier hearings from the court record ({data.record_history.length})
            </button>
            {showHistory && (
              <ul className="mt-1.5 space-y-1 text-[12px] text-slate-600">
                {data.record_history.map((h, i) => (
                  <li key={i}>{[str(h.date) && fmtDate(str(h.date)), courtWords(str(h.purpose)), str(h.judge)].filter(Boolean).join(" · ")}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </CardBody>
    </Section>
  );
}
