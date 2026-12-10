"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { Button, Field, Input, MessageBar, Modal, Select, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import { PRIORITY_TONE } from "./shared";
import type { LegalEntity, NoticeCategory, NoticePriority } from "@/lib/types";

export function OutgoingModal({ open, onClose, entities, categories }: {
  open: boolean; onClose: () => void; entities: LegalEntity[]; categories: NoticeCategory[];
}) {
  const router = useRouter();
  const qc = useQueryClient();
  const { notify } = useToast();
  const [subject, setSubject] = useState("");
  const [counterparty, setCounterparty] = useState("");
  const [entityId, setEntityId] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [noticeDate, setNoticeDate] = useState("");
  const [summary, setSummary] = useState("");
  const [priority, setPriority] = useState("");
  const [replyBy, setReplyBy] = useState("");

  const create = useMutation({
    mutationFn: () =>
      noticesApi.createOutgoing({
        subject: subject.trim(), counterparty_name: counterparty.trim(),
        legal_entity_id: entityId, category_id: categoryId,
        notice_date: noticeDate || null, summary: summary.trim() || null,
        priority: (priority || null) as NoticePriority | null,
        reply_deadline: replyBy ? { due_date: replyBy, title: "Reply deadline" } : null,
      }),
    onSuccess: (n) => {
      qc.invalidateQueries({ queryKey: ["notices"] });
      notify("Outgoing notice recorded.", "success");
      onClose();
      router.push(`/notices/${n.id}`);
    },
  });
  const ready = subject.trim() && counterparty.trim() && entityId && categoryId;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Record outgoing notice"
      footer={
        <>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button disabled={!ready || create.isPending} onClick={() => create.mutate()}>
            {create.isPending ? "Saving…" : "Record notice"}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {create.isError && <MessageBar intent="error">{create.error instanceof Error ? create.error.message : "Could not save."}</MessageBar>}
        <Field label="Subject"><Input value={subject} onChange={(e) => setSubject(e.target.value)} /></Field>
        <Field label="Counterparty"><Input value={counterparty} onChange={(e) => setCounterparty(e.target.value)} /></Field>
        <Field label="Legal entity">
          <Select value={entityId} onChange={(e) => setEntityId(e.target.value)}>
            <option value="">Choose…</option>
            {entities.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
          </Select>
        </Field>
        <Field label="Category">
          <Select value={categoryId} onChange={(e) => setCategoryId(e.target.value)}>
            <option value="">Choose…</option>
            {categories.filter((c) => c.active).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
        </Field>
        <Field label="Notice date"><Input type="date" value={noticeDate} onChange={(e) => setNoticeDate(e.target.value)} /></Field>
        <Field label="Priority">
          <Select value={priority} onChange={(e) => setPriority(e.target.value)}>
            <option value="">Decided by routing</option>
            {Object.keys(PRIORITY_TONE).map((p) => <option key={p} value={p}>{p}</option>)}
          </Select>
        </Field>
        <Field label="Summary"><Textarea rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} /></Field>
        <Field label="Reply deadline (optional)"><Input type="date" value={replyBy} onChange={(e) => setReplyBy(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}
