"use client";

/* The next-step banner: a thin segmented stepper, "Next · step n of m · who" and the one primary button for the current step.
   The server decides which step is current and whether the viewer may act (`now.can_act`); this file only draws it. */

import { useState } from "react";
import Link from "next/link";
import { noticesApi, workflowsApi } from "@/lib/endpoints";
import { Button, Card, CardHeader, CardTitle, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import { cn } from "@/lib/utils";
import { AlertTriangle, Check, History } from "lucide-react";
import type { NoticeDetail, NoticeNowAction, NoticeWorkflowStep, NoticeWorkflowView } from "@/lib/types";
import { RAISED_BY_LABEL } from "../shared";
import { COURT_STATUS_LABEL } from "./_case-file";

const short = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "";

const BUTTON_LABEL: Record<NoticeNowAction, string> = {
  review: "Check details", reassign: "Reassign", acknowledge: "Acknowledge", complete_step: "Mark done",
  approve_step: "Approve", mark_sent: "Mark as sent", record_response: "Record response",
  open_court: "Open court record", close: "Close case",
};

const SEGMENT: Record<NoticeWorkflowStep["state"], string> = {
  done: "bg-success", now: "bg-brand-600", next: "bg-slate-300", skipped: "bg-slate-200",
};

export function CaseTracker({ notice, isAdmin, onChange, onAction, onReload }: {
  notice: NoticeDetail;
  isAdmin: boolean;
  onChange: (n: NoticeDetail) => void;
  /** The page's own handlers (acknowledge, reassign, record response, close…). `complete_step` / `approve_step` are done here. */
  onAction: (a: NoticeNowAction) => void;
  /** Re-fetch the notice after the starter workflows were added. */
  onReload?: () => void;
}) {
  const { notify } = useToast();
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  const [steps, setSteps] = useState(false);
  const view = notice.workflow;

  if (!view || view.steps.length === 0) {
    const seed = async () => {
      setBusy(true);
      try { await workflowsApi.seedFlows(); notify("Starter workflows added", "success"); onReload?.(); }
      catch (e) { notify(e instanceof Error ? e.message : "Could not add the workflows", "error"); }
      finally { setBusy(false); }
    };
    return (
      <Card>
        <CardHeader><CardTitle>Workflow</CardTitle></CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 text-[13px] text-slate-600">
          <span>{isAdmin ? "No workflow is set up for notices yet. Add the starters and every case gets its steps." : "No workflow is set up for notices yet."}</span>
          {isAdmin && <Button size="md" loading={busy} onClick={seed}>Add starter workflows</Button>}
        </div>
      </Card>
    );
  }

  // Once the case is in court the intake steps are history: one line, steps on request (A5.7).
  if (view.in_court && !steps) {
    return (
      <Card className="border-info/30 bg-info-subtle">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-[13px]">
          <span className="flex items-center gap-2 font-medium text-info"><History className="h-4 w-4" aria-hidden />Intake done · {COURT_STATUS_LABEL[notice.court_status]}</span>
          <Button size="sm" variant="ghost" aria-expanded={false} onClick={() => setSteps(true)}>Show steps</Button>
        </div>
      </Card>
    );
  }

  const nowIdx = view.steps.findIndex((s) => s.state === "now");
  const nowStep = view.steps[nowIdx];
  const action = view.now?.action ?? null;
  const canAct = !!view.now?.can_act && !!action;

  const complete = async (decision: "done" | "approve" | "reject") => {
    if (decision === "reject" && note.trim().length < 3) { notify("Say why you are sending it back (3+ characters).", "error"); return; }
    setBusy(true);
    try {
      onChange(await noticesApi.completeStep(notice.id, view.now!.step_id, { decision, note: note.trim() || null }));
      setRejecting(false); setNote("");
    } catch (e) { notify(e instanceof Error ? e.message : "Could not complete the step", "error"); }
    finally { setBusy(false); }
  };

  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-3 text-[12px] text-slate-500">
        <span>{[view.workflow_name, RAISED_BY_LABEL[notice.raised_by].toLowerCase()].filter(Boolean).join(" · ")}</span>
        {view.in_court && <button type="button" className="font-medium text-brand-600 hover:underline" onClick={() => setSteps(false)}>Hide steps</button>}
        {isAdmin && view.workflow_id && (
          <Link href={`/workflow-builder/${view.workflow_id}`} className="font-medium text-brand-600 hover:underline">Open in Workflows</Link>
        )}
      </div>
      <ol aria-label="Workflow steps" className="flex gap-1.5 px-4 pb-3 pt-2">
        {view.steps.map((s) => (
          <li key={s.id} data-state={s.state} title={s.state === "skipped" ? (s.note ?? "Skipped") : [s.who, short(s.state === "done" ? s.done_at : s.due_at)].filter(Boolean).join(" · ")}
            className={cn("min-w-0 flex-1", s.state === "skipped" && "opacity-60")}>
            <div className={cn("h-2 rounded-full", SEGMENT[s.state], s.state === "skipped" && "border border-dashed border-slate-400 bg-transparent")} />
            <div className={cn("mt-1.5 flex items-center gap-1 truncate text-[11.5px]",
              s.state === "now" ? "font-semibold text-brand-700" : s.state === "done" ? "text-success" : "text-slate-500")}>
              {s.state === "done" && <Check className="h-3 w-3 shrink-0" aria-hidden />}
              <span className="truncate">{s.name}</span>
            </div>
          </li>
        ))}
      </ol>
      {view.now && nowStep && (
        <div role="status" aria-label="Now" className="mx-3 mb-3 rounded-xl border border-brand-200 bg-brand-50 px-4 py-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0 space-y-0.5 text-[13px]">
              <p className="text-slate-600">
                Next · step {nowIdx + 1} of {view.steps.length} · {nowStep.who ?? "Nobody yet"}
              </p>
              <p className="font-semibold text-slate-900">{nowStep.name}</p>
              {(view.now.needed || view.now.pending) && (
                <p className="text-slate-700">
                  {view.now.needed && <>Needed: {view.now.needed}</>}
                  {view.now.needed && view.now.pending && " · "}
                  {view.now.pending && <>Pending: {view.now.pending}</>}
                </p>
              )}
              {view.now.blocked && <p className="flex items-center gap-1.5 font-semibold text-danger"><AlertTriangle className="h-3.5 w-3.5" aria-hidden />Blocked: {view.now.blocked}</p>}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {canAct && action === "approve_step" && !rejecting && (
                <>
                  <Button loading={busy} onClick={() => complete("approve")}>Approve</Button>
                  <Button variant="outline" onClick={() => setRejecting(true)}>Reject</Button>
                </>
              )}
              {canAct && action !== "approve_step" && (
                <Button loading={busy} onClick={() => (action === "complete_step" ? complete("done") : onAction(action!))}>
                  {BUTTON_LABEL[action!]}
                </Button>
              )}
            </div>
          </div>
          {canAct && action === "approve_step" && rejecting && (
            <div className="mt-3 space-y-2">
              <Textarea rows={2} aria-label="Why are you sending it back?" placeholder="Why are you sending it back?" value={note} onChange={(e) => setNote(e.target.value)} />
              <div className="flex gap-2">
                <Button variant="danger" loading={busy} onClick={() => complete("reject")}>Send back</Button>
                <Button variant="ghost" onClick={() => { setRejecting(false); setNote(""); }}>Cancel</Button>
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
