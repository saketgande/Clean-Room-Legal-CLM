"use client";

import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Plus } from "lucide-react";
import { noticesApi } from "@/lib/endpoints";
import { MiniCard } from "./_mini-card";
import { Badge, Button, Field, Input, Modal, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import type { NoticeDeadline, NoticeDetail } from "@/lib/types";
import { DEADLINE_KIND_LABEL, canDo, daysLabel, deadlineTone, fmtDate } from "../shared";

type Dialog =
  | { kind: "add" }
  | { kind: "replace"; d: NoticeDeadline }
  | { kind: "cancel"; d: NoticeDeadline }
  | null;

export function DeadlinesPanel({ notice, onChange }: { notice: NoticeDetail; onChange: (n: NoticeDetail) => void }) {
  const { notify } = useToast();
  const [dialog, setDialog] = useState<Dialog>(null);
  const [date, setDate] = useState("");
  const [text, setText] = useState("");   // title (add), note (replace) or reason (cancel)
  const [busy, setBusy] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const active = notice.deadlines.filter((d) => d.state === "active");
  const history = notice.deadlines.filter((d) => d.state !== "active");
  const canAdd = canDo(notice.allowed_actions, "add_deadline");
  const canConfirm = canDo(notice.allowed_actions, "confirm_deadline");

  const run = async (fn: () => Promise<NoticeDetail>, done: string) => {
    setBusy(true);
    try { onChange(await fn()); setDialog(null); notify(done, "success"); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not save", "error"); }
    finally { setBusy(false); }
  };
  const open = (d: Dialog) => { setDate(d?.kind === "replace" ? d.d.due_date : ""); setText(""); setDialog(d); };

  const submit = () => {
    if (!dialog) return;
    if (dialog.kind === "add") return run(() => noticesApi.addDeadline(notice.id, { due_date: date, title: text.trim() }), "Deadline added");
    if (dialog.kind === "replace") return run(() => noticesApi.replaceDeadline(notice.id, dialog.d.id, { due_date: date, note: text.trim() }), "Deadline replaced");
    return run(() => noticesApi.cancelDeadline(notice.id, dialog.d.id, { reason: text.trim() }), "Deadline cancelled");
  };
  const valid = !!text.trim() && (dialog?.kind === "cancel" || !!date);

  const [first, ...rest] = active;
  const tone = first ? deadlineTone(first.days_to_due) : "slate";
  const bigClass = { red: "text-danger", amber: "text-warning", green: "text-success", slate: "text-slate-900", blue: "text-info", violet: "text-brand-700" }[tone];
  const actions = (d: NoticeDeadline) => (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {d.needs_confirmation && canConfirm && (
        <Button size="sm" onClick={() => run(() => noticesApi.confirmDeadline(notice.id, d.id), "Deadline confirmed")} disabled={busy}>
          <Check className="h-3.5 w-3.5" /> Confirm
        </Button>
      )}
      {canAdd && <Button size="sm" variant="outline" onClick={() => open({ kind: "replace", d })}>Replace</Button>}
      {canAdd && <Button size="sm" variant="ghost" onClick={() => open({ kind: "cancel", d })}>Cancel</Button>}
    </div>
  );

  return (
    <MiniCard title="Deadlines"
      action={canAdd ? <Button size="md" variant="outline" onClick={() => open({ kind: "add" })}><Plus className="h-3.5 w-3.5" /> Add</Button> : undefined}>
      <div className="space-y-3">
        {!first && <p className="text-[13px] text-slate-500">No active deadline.</p>}
        {first && (
          <div className={`rounded-lg border p-3 ${first.needs_confirmation ? "border-warning/20 bg-warning-subtle" : "border-slate-200 bg-slate-50"}`}>
            <p className={`text-[18px] font-semibold leading-tight ${bigClass}`}>{daysLabel(first.days_to_due)}</p>
            <p className="text-[13px] font-medium text-slate-900">{first.title ?? DEADLINE_KIND_LABEL[first.kind]} · {fmtDate(first.due_date)}</p>
            <p className="text-[12px] text-slate-600">
              {first.formula ? `Counted: ${first.formula} · ` : ""}{first.source_label}
              {first.needs_confirmation && <span className="text-warning"> · calculated, not yet confirmed</span>}
            </p>
            {actions(first)}
          </div>
        )}
        {rest.map((d) => (
          <div key={d.id} className="border-t border-slate-200 pt-2">
            <p className="text-[13px] text-slate-900">{d.title ?? DEADLINE_KIND_LABEL[d.kind]} · {fmtDate(d.due_date)}{" "}
              <Badge tone={deadlineTone(d.days_to_due)}>{daysLabel(d.days_to_due)}</Badge></p>
            <p className="text-[12px] text-slate-500">{d.source_label}{d.needs_confirmation && " · calculated, not yet confirmed"}</p>
            {actions(d)}
          </div>
        ))}
        {history.length > 0 && (
          <div>
            <button type="button" className="flex items-center gap-1 text-[12px] font-medium text-slate-600 hover:text-slate-900"
              onClick={() => setShowHistory((s) => !s)} aria-expanded={showHistory}>
              {showHistory ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              History ({history.length})
            </button>
            {showHistory && (
              <ul className="mt-2 space-y-1.5">
                {history.map((d) => (
                  <li key={d.id} className="text-[12px] text-slate-500">
                    <span className="line-through">{fmtDate(d.due_date)}</span> · {d.source_label} ·{" "}
                    {d.state === "cancelled" ? `cancelled${d.cancel_reason ? `: ${d.cancel_reason}` : ""}` : "replaced"}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
      <Modal open={!!dialog} onClose={() => setDialog(null)}
        title={dialog?.kind === "add" ? "Add a deadline" : dialog?.kind === "replace" ? "Replace deadline" : "Cancel deadline"}
        footer={<>
          <Button variant="outline" onClick={() => setDialog(null)}>Close</Button>
          <Button variant={dialog?.kind === "cancel" ? "danger" : "primary"} onClick={submit} loading={busy} disabled={!valid}>
            {dialog?.kind === "cancel" ? "Cancel deadline" : "Save"}
          </Button>
        </>}>
        <div className="space-y-3">
          {dialog?.kind !== "cancel" && <Field label="Due date"><Input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>}
          {dialog?.kind === "add"
            ? <Field label="What is due"><Input value={text} onChange={(e) => setText(e.target.value)} /></Field>
            : <Field label={dialog?.kind === "replace" ? "Why it changes" : "Reason"}>
                <Textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} /></Field>}
        </div>
      </Modal>
    </MiniCard>
  );
}
