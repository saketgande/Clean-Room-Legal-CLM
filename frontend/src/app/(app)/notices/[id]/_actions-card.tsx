"use client";

/* Actions and decisions (A5.15): every run of a notice workflow (opened, hearing coming, order, ruling, offer), its steps,
   and the one thing the viewer may do now. The server decides who may act (`now.can_act`); a decision needs a choice. */

import { useState } from "react";
import { noticesApi } from "@/lib/endpoints";
import { ListChecks } from "lucide-react";
import { Chip, Section } from "../_tone";
import { Button, CardBody, Field, Input, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import { cn } from "@/lib/utils";
import type { NoticeDetail, NoticeRun, NoticeTrigger, RunStep } from "@/lib/types";
import { fmtDate } from "../shared";

export const TRIGGER_LABEL: Record<NoticeTrigger, string> = {
  opened: "Case opened", hearing_upcoming: "Hearing coming up", order_direction: "Court order", ruling_against: "Ruling against us",
  settlement_offer: "Settlement offer",
};
const STATE_LABEL: Record<RunStep["state"], string> = { done: "Done", now: "Now", next: "Next", skipped: "Skipped" };
const day = (iso: string | null) => (iso ? fmtDate(iso.slice(0, 10)) : "");

function RunAction({ notice, run, step, onChange }: { notice: NoticeDetail; run: NoticeRun; step: RunStep; onChange: (n: NoticeDetail) => void }) {
  const { notify } = useToast();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [choice, setChoice] = useState("");
  const [rejecting, setRejecting] = useState(false);

  const send = async (decision: "done" | "approve" | "reject") => {
    if (step.options && !choice) { notify("Choose one option first.", "error"); return; }
    if (decision === "reject" && note.trim().length < 3) { notify("Say why you are sending it back (3+ characters).", "error"); return; }
    setBusy(true);
    try {
      onChange(await noticesApi.completeStep(notice.id, step.id, {
        decision, note: note.trim() || null, run_id: run.id, ...(step.options ? { choice } : {}),
      }));
      setNote(""); setChoice(""); setRejecting(false);
    } catch (e) { notify(e instanceof Error ? e.message : "Could not complete the step", "error"); }
    finally { setBusy(false); }
  };

  if (step.kind === "approval") {
    return (
      <div className="mt-2 space-y-2">
        {rejecting && <Textarea rows={2} aria-label="Why are you sending it back?" placeholder="Why are you sending it back?" value={note} onChange={(e) => setNote(e.target.value)} />}
        <div className="flex gap-2">
          {rejecting ? (
            <>
              <Button variant="danger" loading={busy} onClick={() => send("reject")}>Send back</Button>
              <Button variant="ghost" onClick={() => { setRejecting(false); setNote(""); }}>Cancel</Button>
            </>
          ) : (
            <>
              <Button loading={busy} onClick={() => send("approve")}>Approve</Button>
              <Button variant="outline" onClick={() => setRejecting(true)}>Send back</Button>
            </>
          )}
        </div>
      </div>
    );
  }
  return (
    <div className="mt-2 space-y-2">
      {step.options && (
        <fieldset className="space-y-1">
          <legend className="sr-only">Decision</legend>
          {step.options.map((o) => (
            <label key={o} className="flex items-center gap-2 text-[13px] text-slate-900">
              <input type="radio" name={`choice-${run.id}`} value={o} checked={choice === o} onChange={() => setChoice(o)} /> {o}
            </label>
          ))}
        </fieldset>
      )}
      <Textarea rows={2} aria-label="Note" placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
      <Button loading={busy} onClick={() => send("done")}>{step.options ? "Record decision" : "Mark done"}</Button>
    </div>
  );
}

function RunBlock({ notice, run, onChange }: { notice: NoticeDetail; run: NoticeRun; onChange: (n: NoticeDetail) => void }) {
  const cur = run.now ? run.steps.find((s) => s.id === run.now!.step_id) : undefined;
  return (
    <section aria-label={run.label} className="space-y-1.5">
      <h3 className="text-[13px] font-semibold text-slate-900">{run.label} <span className="font-normal text-slate-500">· {TRIGGER_LABEL[run.trigger]}</span></h3>
      <ol className="space-y-0.5 text-[13px]">
        {run.steps.map((s) => (
          <li key={s.id} data-state={s.state} className={cn("flex flex-wrap gap-x-2", s.state === "now" ? "font-semibold text-slate-900" : "text-slate-600", s.state === "skipped" && "opacity-60")}>
            <span className="w-14 shrink-0 text-[11px] uppercase tracking-wide text-slate-500">{STATE_LABEL[s.state]}</span>
            <span>{s.name}</span>
            {s.who && <span className="text-slate-500">· {s.who}</span>}
            {s.state !== "done" && s.due_at && <span className="text-slate-500">· due {day(s.due_at)}</span>}
          </li>
        ))}
      </ol>
      {run.now?.can_act && cur && <RunAction key={cur.id} notice={notice} run={run} step={cur} onChange={onChange} />}
    </section>
  );
}

function Decisions({ run }: { run: NoticeRun }) {
  const decided = run.steps.filter((s) => s.choice);
  return (
    <li className="text-[13px]">
      <span className="font-medium text-slate-900">{run.label}</span>
      {run.status === "cancelled" && <span className="text-slate-500"> · cancelled</span>}
      {decided.map((s) => (
        <span key={s.id} className="block text-slate-600">{s.name}: <Chip tone="success" dot={false}>{s.choice}</Chip>{s.who ? ` · ${s.who}` : ""}{s.done_at ? ` · ${day(s.done_at)}` : ""}</span>
      ))}
    </li>
  );
}

function OfferForm({ notice, onChange, onClose }: { notice: NoticeDetail; onChange: (n: NoticeDetail) => void; onClose: () => void }) {
  const { notify } = useToast();
  const [on, setOn] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      onChange(await noticesApi.settlementOffer(notice.id, { received_on: on, note: note.trim() || null }));
      notify("Settlement offer recorded", "success"); onClose();
    } catch (e) { notify(e instanceof Error ? e.message : "Could not record the offer", "error"); }
    finally { setBusy(false); }
  };
  return (
    <form aria-label="Record settlement offer" className="space-y-2 rounded-xl bg-slate-50 p-3"
      onSubmit={(e) => { e.preventDefault(); if (on) void save(); }}>
      <Field label="Offer received on"><Input type="date" required value={on} onChange={(e) => setOn(e.target.value)} /></Field>
      <Field label="Note"><Textarea rows={2} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <div className="flex gap-2">
        <Button type="submit" loading={busy} disabled={!on}>Record offer</Button>
        <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
      </div>
    </form>
  );
}

export function ActionsCard({ notice, onChange, offering = false, onOfferDone }: {
  notice: NoticeDetail; onChange: (n: NoticeDetail) => void; offering?: boolean; onOfferDone?: () => void;
}) {
  const [earlier, setEarlier] = useState(false);
  const open = notice.runs.filter((r) => r.status === "open");
  const past = notice.runs.filter((r) => r.status !== "open");
  if (!open.length && !past.length && !offering) return null;
  return (
    <Section id="actions" title="Actions and decisions" tone="brand" icon={<ListChecks className="h-3.5 w-3.5" />}>
      <CardBody className="space-y-4">
        {offering && <OfferForm notice={notice} onChange={onChange} onClose={() => onOfferDone?.()} />}
        {open.map((r) => <RunBlock key={r.id} notice={notice} run={r} onChange={onChange} />)}
        {past.length > 0 && (
          <div>
            <Button size="sm" variant="ghost" aria-expanded={earlier} onClick={() => setEarlier((e) => !e)}>Earlier ({past.length})</Button>
            {earlier && <ul className="mt-1 space-y-2">{past.map((r) => <Decisions key={r.id} run={r} />)}</ul>}
          </div>
        )}
      </CardBody>
    </Section>
  );
}
