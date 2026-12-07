"use client";

/* Ask Legal, inline (not a modal): the form, what travels with the request, what happens next, and earlier requests. */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Check } from "lucide-react";
import { noticesApi } from "@/lib/endpoints";
import { Badge, Button, Card, CardHeader, CardTitle, Field, Input, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import { cn, fmtDate } from "@/lib/utils";
import type { AttachmentIn, LegalNeed, NoticeDetail, NoticeLegalRequests } from "@/lib/types";

export const MAX_FILES = 5;
export const NEEDS: { key: LegalNeed; label: string; hint: string }[] = [
  { key: "advice", label: "Advice on what to do", hint: "Should we settle, reply or contest?" },
  { key: "draft_reply", label: "Draft our reply", hint: "A written version or reply notice for us to file" },
  { key: "represent", label: "Represent us at the hearing", hint: "Brief or appoint counsel" },
  { key: "other", label: "Something else", hint: "Describe it below" },
];
const NEED_LABEL = Object.fromEntries(NEEDS.map((n) => [n.key, n.label])) as Record<LegalNeed, string>;
const SENT_WITH = ["Original document", "What Aegis read", "Court record and hearings", "Deadlines"];

/** Why the form cannot be sent yet, or null. Pure so the rules are tested without the DOM. */
export function validateAsk(need: LegalNeed | null, note: string, files: number): string | null {
  if (!need) return "Pick what you need.";
  if (need === "other" && note.trim().length < 3) return "Say what you need.";
  if (files > MAX_FILES) return `Add at most ${MAX_FILES} files.`;
  return null;
}

export const toAttachment = (f: File): Promise<AttachmentIn> =>
  new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onerror = () => reject(new Error(`Could not read ${f.name}`));
    r.onload = () => resolve({
      filename: f.name, mime_type: f.type || "application/octet-stream",
      content_b64: String(r.result).split(",")[1] ?? "",
    });
    r.readAsDataURL(f);
  });

export function LegalRequestsTab({ notice, onFiled }: { notice: NoticeDetail; onFiled?: () => void }) {
  const { notify } = useToast();
  const [data, setData] = useState<NoticeLegalRequests | null>(null);
  const [need, setNeed] = useState<LegalNeed | null>(null);
  const [note, setNote] = useState("");
  const [neededBy, setNeededBy] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    noticesApi.legalRequests(notice.id).then(setData).catch(() => setData({ items: [], workflow_name: null, workflow_steps: [] }));
  }, [notice.id]);
  useEffect(load, [load]);

  const send = async () => {
    const problem = validateAsk(need, note, files.length);
    setError(problem);
    if (problem || !need) return;
    setBusy(true);
    try {
      const attachments = await Promise.all(files.map(toAttachment));
      const r = await noticesApi.askLegal(notice.id, { need, note: note.trim() || null, needed_by: neededBy || null, attachments });
      notify(`Sent to Legal as ${r.ref}`, "success");
      setNeed(null); setNote(""); setNeededBy(""); setFiles([]);
      load(); onFiled?.();
    } catch (e) { notify(e instanceof Error ? e.message : "Could not send the request", "error"); }
    finally { setBusy(false); }
  };

  const steps = data?.workflow_steps ?? [];
  const closed = notice.status === "closed";

  return (
    <div className="flex flex-wrap items-start gap-4">
      <Card className="min-w-0 flex-[999_1_560px]">
        <CardHeader>
          <div>
            <CardTitle className="text-[15px]">Ask Legal for help</CardTitle>
            <p className="text-[12px] text-slate-500">Opens a Legal Intake request linked to this case. Legal sees the case, the document and what Aegis read, so you don&apos;t have to explain it again.</p>
          </div>
        </CardHeader>
        {closed ? (
          <p className="px-5 py-4 text-[13px] text-slate-600">This case is closed, so it cannot take new requests.</p>
        ) : (
          <>
            <div className="space-y-5 px-5 py-4">
              <fieldset>
                <legend className="mb-2 text-xs font-medium text-slate-700">What do you need?</legend>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {NEEDS.map((o) => (
                    <label key={o.key} className={cn("flex cursor-pointer items-start gap-2.5 rounded-[10px] border p-3",
                      need === o.key ? "border-brand-600 bg-brand-50" : "border-slate-300 bg-slate-100")}>
                      <input type="radio" name="need" className="mt-1" checked={need === o.key} onChange={() => setNeed(o.key)} />
                      <span><span className="block text-[13px] font-semibold text-slate-900">{o.label}</span><span className="text-[12px] text-slate-500">{o.hint}</span></span>
                    </label>
                  ))}
                </div>
              </fieldset>
              <Field label="Anything Legal should know"><Textarea rows={4} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Field label="Needed by"><Input type="date" value={neededBy} onChange={(e) => setNeededBy(e.target.value)} /></Field>
                <Field label="Add files" hint={files.length ? files.map((f) => f.name).join(", ") : `Up to ${MAX_FILES} files`}>
                  <Input type="file" multiple onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
                </Field>
              </div>
              {error && <p role="alert" className="text-[12px] text-danger">{error}</p>}
            </div>
            <div className="flex items-center gap-2 rounded-b-xl border-t border-slate-200 bg-slate-50 px-5 py-3">
              <span className="grow text-[12px] text-slate-600">You can follow the request here and in Legal Intake.</span>
              <Button loading={busy} onClick={send}>Send to Legal</Button>
            </div>
          </>
        )}
      </Card>

      <div className="flex min-w-0 flex-[1_1_340px] flex-col gap-4">
        <Card>
          <CardHeader><CardTitle>Sent with the request</CardTitle></CardHeader>
          <ul className="space-y-2 px-5 py-3.5 text-[13px] text-slate-700">
            {SENT_WITH.map((t) => <li key={t} className="flex items-center gap-2"><Check className="h-3.5 w-3.5 text-success" />{t}</li>)}
          </ul>
        </Card>
        <Card>
          <CardHeader><CardTitle>What happens next</CardTitle>{data?.workflow_name && <span className="text-[12px] text-slate-500">{data.workflow_name}</span>}</CardHeader>
          <div className="px-5 py-3.5 text-[13px]">
            {steps.length === 0 ? <p className="text-slate-600">Legal picks it up from Legal Intake.</p> : (
              <ol className="space-y-2.5">
                <li className="font-medium text-slate-900">Request filed <span className="text-[12px] font-normal text-slate-500">· You</span></li>
                {steps.map((s) => <li key={s} className="font-medium text-slate-900">{s}</li>)}
              </ol>
            )}
          </div>
        </Card>
        <Card>
          <CardHeader><CardTitle>Earlier requests</CardTitle></CardHeader>
          <div className="px-5 py-3.5 text-[13px]">
            {!data || data.items.length === 0 ? <p className="text-slate-600">None for this case yet.</p> : (
              <ul className="divide-y divide-slate-200">
                {data.items.map((r) => (
                  <li key={r.id} className="space-y-0.5 py-2 first:pt-0 last:pb-0">
                    <div className="flex items-center justify-between gap-2">
                      <Link href={`/intake?open=${r.id}`} className="font-mono text-[12px] font-medium text-brand-600 hover:underline">{r.ref}</Link>
                      <Badge tone="blue">{r.status}</Badge>
                    </div>
                    <div className="text-slate-900">{r.need ? NEED_LABEL[r.need] : (r.subject ?? "Request")}</div>
                    <div className="text-[12px] text-slate-500">
                      {[r.step, r.owner?.name, fmtDate(r.submitted_at)].filter(Boolean).join(" · ")}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
