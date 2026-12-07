"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { Button, Field, Input, Modal, Select, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import type { NoticeDetail } from "@/lib/types";

export type ActionKind = "reassign" | "record_response" | "escalate" | "not_ours" | "move_to_intake" | "close" | "mark_sent" | "draft_reply";

const TITLE: Record<ActionKind, string> = {
  reassign: "Reassign", record_response: "Record response", escalate: "Escalate", not_ours: "Not ours",
  move_to_intake: "Move to Legal Intake", close: "Close notice", mark_sent: "Mark sent", draft_reply: "Draft reply",
};
const today = () => new Date().toISOString().slice(0, 10);

export function ActionModal({ kind, notice, onClose, onChange }: {
  kind: ActionKind | null; notice: NoticeDetail; onClose: () => void; onChange: (n: NoticeDetail) => void;
}) {
  const { notify } = useToast();
  const [text, setText] = useState("");
  const [date, setDate] = useState(today());
  const [owner, setOwner] = useState("");
  const [busy, setBusy] = useState(false);
  const { data: assignees } = useQuery({ queryKey: ["notice-assignees"], queryFn: noticesApi.assignees, enabled: kind === "reassign" });

  useEffect(() => { setText(kind === "draft_reply" ? notice.draft_reply ?? "" : ""); setDate(today()); setOwner(""); }, [kind, notice.draft_reply]);
  if (!kind) return null;

  const id = notice.id;
  const t = text.trim();
  // Which fields each action must have before it can be submitted.
  const valid = {
    reassign: !!owner, record_response: !!t && !!date, escalate: !!t, not_ours: !!t,
    move_to_intake: true, close: true, mark_sent: !!date, draft_reply: true,
  }[kind];
  const call = (): Promise<NoticeDetail> => {
    switch (kind) {
      case "reassign": return noticesApi.reassign(id, { owner_user_id: owner, reason: t || null });
      case "record_response": return noticesApi.recordResponse(id, { summary: t, responded_on: date });
      case "escalate": return noticesApi.escalate(id, { reason: t });
      case "not_ours": return noticesApi.notOurs(id, { reason: t });
      case "move_to_intake": return noticesApi.moveToIntake(id, { note: t || undefined });
      case "close": return noticesApi.close(id, { note: t || undefined });
      case "mark_sent": return noticesApi.markSent(id, { sent_on: date });
      case "draft_reply": return noticesApi.update(id, { draft_reply: text });
    }
  };
  const redraft = async () => {
    setBusy(true);
    try {
      const next = await noticesApi.draftReply(id);
      onChange(next);
      setText(next.draft_reply ?? "");
    } catch (e) { notify(e instanceof Error ? e.message : "Could not draft a reply", "error"); }
    finally { setBusy(false); }
  };
  const submit = async () => {
    setBusy(true);
    try { onChange(await call()); notify(`${TITLE[kind]} done`, "success"); onClose(); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not save", "error"); }
    finally { setBusy(false); }
  };
  const noteLabel = kind === "record_response" ? "What was sent" : kind === "reassign" || kind === "move_to_intake" || kind === "close" ? "Note (optional)" : "Reason";

  return (
    <Modal open onClose={onClose} title={TITLE[kind]} size={kind === "draft_reply" ? "lg" : "md"}
      footer={<>
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        {kind === "draft_reply" && (
          <Button variant="outline" onClick={redraft} loading={busy}>{notice.draft_reply || text ? "Redraft" : "Draft with AI"}</Button>
        )}
        <Button onClick={submit} loading={busy} disabled={!valid}>{kind === "draft_reply" ? "Save draft" : TITLE[kind]}</Button>
      </>}>
      <div className="space-y-3">
        {kind === "reassign" && (
          <Field label="New owner">
            <Select value={owner} onChange={(e) => setOwner(e.target.value)}>
              <option value="">Choose a person</option>
              {assignees?.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
            </Select>
          </Field>
        )}
        {(kind === "record_response" || kind === "mark_sent") && (
          <Field label={kind === "mark_sent" ? "Sent on" : "Responded on"}>
            <Input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
          </Field>
        )}
        {kind !== "mark_sent" && (
          <Field label={kind === "draft_reply" ? "Reply" : noteLabel}
            hint={kind === "draft_reply" ? "Nothing is sent from Aegis — copy this into your reply." : undefined}>
            <Textarea rows={kind === "draft_reply" ? 12 : 4} value={text} onChange={(e) => setText(e.target.value)} />
          </Field>
        )}
      </div>
    </Modal>
  );
}
