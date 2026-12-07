"use client";

/* Pieces of the Papers tab that other tabs reuse: attach a file, and the date printed on the paper. */

import { useRef, useState } from "react";
import { Paperclip } from "lucide-react";
import { noticesApi } from "@/lib/endpoints";
import { Button, Input } from "@/components/ui";
import { useToast } from "@/components/toast";
import type { NoticeDetail, NoticeDocument } from "@/lib/types";
import { canDo, fmtDate } from "../shared";

export const mainDoc = (n: NoticeDetail): NoticeDocument | undefined => n.documents.find((d) => d.role === "original") ?? n.documents[0];

export function AttachButton({ notice, onChange, label = "Attach" }: { notice: NoticeDetail; onChange: (n: NoticeDetail) => void; label?: string }) {
  const { notify } = useToast();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  if (!canDo(notice.allowed_actions, "attach_document")) return null;
  const pick = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    try { onChange(await noticesApi.attach(notice.id, f)); notify("Document attached", "success"); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not attach", "error"); }
    finally { setBusy(false); }
  };
  return (
    <>
      <input ref={input} type="file" className="hidden" onChange={(e) => pick(e.target.files?.[0])} />
      <Button size="sm" variant="outline" loading={busy} onClick={() => input.current?.click()}><Paperclip className="h-3.5 w-3.5" /> {label}</Button>
    </>
  );
}

/** The date printed on the paper: read by Aegis, corrected by whoever may edit. Cleared with an empty box. */
export function DocumentDate({ notice, doc, onChange }: { notice: NoticeDetail; doc: NoticeDocument; onChange: (n: NoticeDetail) => void }) {
  const { notify } = useToast();
  const [value, setValue] = useState(doc.document_date ?? "");
  const [busy, setBusy] = useState(false);
  const canEdit = canDo(notice.allowed_actions, "edit");
  const save = async () => {
    setBusy(true);
    try { onChange(await noticesApi.setDocumentDate(notice.id, doc.id, { document_date: value || null })); notify("Document date saved", "success"); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not save the date", "error"); }
    finally { setBusy(false); }
  };
  return (
    <div className="flex flex-wrap items-center gap-2 text-[12px] text-slate-600">
      <span>Document date: {doc.document_date ? fmtDate(doc.document_date) : "Unavailable"}
        {doc.document_date_source && ` · ${doc.document_date_source === "person" ? "entered by a person" : "read by Aegis"}`}</span>
      {canEdit && (
        <>
          <Input type="date" aria-label="Document date" className="h-8 w-40" value={value} onChange={(e) => setValue(e.target.value)} />
          <Button size="sm" variant="outline" loading={busy} disabled={value === (doc.document_date ?? "")} onClick={save}>Save date</Button>
        </>
      )}
    </div>
  );
}
