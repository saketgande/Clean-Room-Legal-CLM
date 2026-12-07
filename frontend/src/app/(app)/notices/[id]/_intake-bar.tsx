"use client";

/* The slim intake bar at the foot of the header card: "Intake · step n of m", a segmented progress bar, who is next and
   the one button for the current step. The server decides which step is current and whether the viewer may act
   (`now.can_act`); this file only draws it. Once the case is in court the intake steps are history: one line. */

import { useState } from "react";
import Link from "next/link";
import { AlertTriangle } from "lucide-react";
import { noticesApi, workflowsApi } from "@/lib/endpoints";
import { Button, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import { cn } from "@/lib/utils";
import type { NoticeDetail, NoticeNowAction, NoticeWorkflowStep } from "@/lib/types";
import { COURT_STATUS_LABEL } from "./_case-file";

const BUTTON_LABEL: Record<NoticeNowAction, string> = {
  review: "Check details", reassign: "Reassign", acknowledge: "Acknowledge", complete_step: "Mark done",
  approve_step: "Approve", mark_sent: "Mark as sent", record_response: "Record response",
  open_court: "Open court record", close: "Close case",
};
// Each step is a dot: it fills (and shows a check) when done; the current one wears a soft ring.
const SEGMENT: Record<NoticeWorkflowStep["state"], string> = {
  done: "bg-success", now: "bg-brand-600", next: "bg-slate-300", skipped: "border border-dashed border-slate-300",
};
/** "The owner confirms they have it." after the person's name reads as "Local Admin confirms they have it." */
const nextSentence = (needed: string | null, step: string) =>
  needed ? needed.replace(/^the (owner|reviewer|approver|team lead|assignee|person|requester)\s+/i, "") : `· ${step}`;
const BAR = "flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-slate-200 px-5 py-3 text-[13px] text-slate-900";

export function IntakeBar({ notice, isAdmin, onChange, onAction, onReload }: {
  notice: NoticeDetail; isAdmin: boolean; onChange: (n: NoticeDetail) => void;
  /** The page's own handlers (acknowledge, reassign, record response, close…). `complete_step` / `approve_step` are done here. */
  onAction: (a: NoticeNowAction) => void;
  /** Re-fetch the notice after the starter workflows were added. */
  onReload?: () => void;
}) {
  const { notify } = useToast();
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState("");
  const view = notice.workflow;

  if (!view || view.steps.length === 0) {
    const seed = async () => {
      setBusy(true);
      try { await workflowsApi.seedFlows(); notify("Starter workflows added", "success"); onReload?.(); }
      catch (e) { notify(e instanceof Error ? e.message : "Could not add the workflows", "error"); }
      finally { setBusy(false); }
    };
    return (
      <div className={BAR}>
        <span className="flex-1 text-slate-600">{isAdmin ? "No workflow is set up for notices yet. Add the starters and every case gets its steps." : "No workflow is set up for notices yet."}</span>
        {isAdmin && <Button size="md" variant="secondary" loading={busy} onClick={seed}>Add starter workflows</Button>}
      </div>
    );
  }

  if (view.in_court) {
    return (
      <div className={BAR}>
        <span className="text-[12px] font-medium text-slate-600">Intake done · {COURT_STATUS_LABEL[notice.court_status]}</span>
      </div>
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
    <div role="status" aria-label="Now" className={BAR}>
      <span className="text-[12px] font-medium text-slate-600">
        Intake{nowStep ? ` · step ${nowIdx + 1} of ${view.steps.length}` : ""}
      </span>
      <ol aria-label="Workflow steps" className="flex shrink-0 items-center gap-1">
        {view.steps.map((s) => (
          <li key={s.id} data-state={s.state} title={`${s.name}${s.state === "skipped" ? ` · ${s.note ?? "Skipped"}` : s.who ? ` · ${s.who}` : ""}`}
            className={cn("h-1 w-7 rounded-full transition-colors duration-300", SEGMENT[s.state])} />
        ))}
      </ol>
      <span className="min-w-0 flex-1 basis-[260px]">
        {view.now && nowStep ? (
          <>
            Next: <b>{nowStep.who ?? "Nobody yet"}</b> {nextSentence(view.now.needed, nowStep.name)}
            {view.now.pending && <span className="text-slate-600"> · Pending: {view.now.pending}</span>}
            {view.now.blocked && <span className="ml-2 inline-flex items-center gap-1 font-semibold text-danger"><AlertTriangle className="h-3.5 w-3.5" aria-hidden />Blocked: {view.now.blocked}</span>}
          </>
        ) : <span className="text-slate-600">No step is waiting.</span>}
      </span>
      {isAdmin && view.workflow_id && (
        <Link href={`/workflow-builder/${view.workflow_id}`} className="text-[12px] font-medium text-brand-600 hover:underline">Open in Workflows</Link>
      )}
      {canAct && action === "approve_step" && !rejecting && (
        <span className="flex gap-2">
          <Button size="md" variant="secondary" loading={busy} onClick={() => complete("approve")}>Approve</Button>
          <Button size="md" variant="outline" onClick={() => setRejecting(true)}>Reject</Button>
        </span>
      )}
      {canAct && action !== "approve_step" && (
        <Button size="md" variant="secondary" loading={busy} onClick={() => (action === "complete_step" ? complete("done") : onAction(action!))}>
          {BUTTON_LABEL[action!]}
        </Button>
      )}
      {canAct && action === "approve_step" && rejecting && (
        <div className="w-full space-y-2">
          <Textarea rows={2} aria-label="Why are you sending it back?" placeholder="Why are you sending it back?" value={note} onChange={(e) => setNote(e.target.value)} />
          <div className="flex gap-2">
            <Button size="md" variant="danger" loading={busy} onClick={() => complete("reject")}>Send back</Button>
            <Button size="md" variant="outline" onClick={() => { setRejecting(false); setNote(""); }}>Cancel</Button>
          </div>
        </div>
      )}
    </div>
  );
}
