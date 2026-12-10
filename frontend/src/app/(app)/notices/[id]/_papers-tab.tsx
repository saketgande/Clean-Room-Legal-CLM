"use client";

/* Papers: every document of the case in one place. A strip picks what the viewer shows: the paper notices (A) and the
   court's orders (C); the reading panel sits beside it, in check mode when `edit` is on. */

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileText, ScrollText } from "lucide-react";
import { IconTile } from "../_apple";
import { courtApi } from "@/lib/endpoints";
import { Badge, Card, CardBody, CardHeader, CardTitle } from "@/components/ui";
import type { CourtOrder, NoticeDetail } from "@/lib/types";
import { RECEIVED_VIA_LABEL, canDo, dateOrUnavailable, fmtDate } from "../shared";
import type { ActionKind } from "./_action-modals";
import { AttachButton, DocumentDate, mainDoc } from "./_document-tab";
import { DocumentViewer } from "./_document-viewer";
import { orderLabel, useOrderDocument } from "./_order-documents";
import { ReadingPanel } from "./_reading-panel";

const kb = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

/** `?doc=` value: `d:<document id>` for a paper, `o:<order id>` for a court order. */
export const paperKey = (kind: "d" | "o", id: string) => `${kind}:${id}`;

export function PapersTab({ notice: n, edit, selected, onSelect, onEdit, onChange, onAction }: {
  notice: NoticeDetail; edit: boolean; selected: string | null; onSelect: (key: string) => void;
  onEdit: (on: boolean) => void; onChange: (n: NoticeDetail) => void; onAction: (k: ActionKind) => void;
}) {
  const [page, setPage] = useState<number | null>(null);
  // Same query key as the Court tab, so one fetch serves both.
  const { data: court } = useQuery({ queryKey: ["notice-court", n.id], queryFn: () => courtApi.panel(n.id) });
  const orders = court?.orders ?? [];
  const { open, busyId, dialog } = useOrderDocument(n.id);

  const shownOrder: CourtOrder | undefined = selected?.startsWith("o:") ? orders.find((o) => o.id === selected.slice(2) && o.has_file) : undefined;
  const shownDoc = shownOrder ? undefined : (n.documents.find((d) => selected === paperKey("d", d.id)) ?? mainDoc(n));
  const pickOrder = async (o: CourtOrder) => { if (await open(o)) onSelect(paperKey("o", o.id)); };

  const tile = (active: boolean) =>
    `flex w-44 shrink-0 items-start gap-2 rounded-lg border px-3 py-2 text-left text-[12px] transition-colors disabled:opacity-60 ${active ? "border-brand-600 bg-brand-50" : "border-slate-200 hover:bg-slate-50"}`;

  return (
    <div className="space-y-4">
      {dialog}
      <div className="flex gap-2 overflow-x-auto pb-1" role="list" aria-label="Documents">
        {n.documents.map((d) => (
          <button key={d.id} type="button" role="listitem" className={tile(shownDoc?.id === d.id)} onClick={() => onSelect(paperKey("d", d.id))}>
            <IconTile tone="brand" size={24}><FileText strokeWidth={2} /></IconTile>
            <span className="min-w-0">
              <span className="block truncate font-medium text-slate-900">{d.filename}</span>
              <span className="block text-slate-500">Paper notice · {dateOrUnavailable(d.document_date)}</span>
            </span>
          </button>
        ))}
        {orders.map((o) => (
          <button key={o.id} type="button" role="listitem" className={tile(shownOrder?.id === o.id)} disabled={busyId !== null} onClick={() => pickOrder(o)}>
            <IconTile tone="slate" size={24}><ScrollText strokeWidth={2} /></IconTile>
            <span className="min-w-0">
              <span className="block truncate font-medium text-slate-900">{orderLabel(o)}</span>
              <span className="block text-slate-500">{o.order_date ? fmtDate(o.order_date) : "No date"}</span>
              {busyId === o.id ? <span className="block text-slate-500">Downloading…</span> : !o.has_file && <Badge tone="slate">Not downloaded</Badge>}
            </span>
          </button>
        ))}
        {n.documents.length === 0 && orders.length === 0 && <p className="text-[13px] text-slate-500">No documents yet.</p>}
        <div className="shrink-0 self-center"><AttachButton notice={n} onChange={onChange} /></div>
      </div>

      <div className="flex flex-wrap items-start gap-4">
        <Card className="min-w-0 overflow-hidden" style={{ flex: "1 1 520px" }}>
          <CardHeader>
            <div className="flex items-baseline gap-2">
              <CardTitle>{shownOrder ? "Court order" : shownDoc ? "Original document" : "Documents"}</CardTitle>
              {page && !shownOrder && <span className="text-[12px] text-slate-500">Showing page {page}</span>}
            </div>
          </CardHeader>
          <CardBody className="space-y-3">
            {shownOrder ? <DocumentViewer noticeId={n.id} order={shownOrder} height={640} />
              : shownDoc ? (
                <>
                  <DocumentViewer noticeId={n.id} doc={shownDoc} height={640} page={page} />
                  <p className="text-[12px] text-slate-500">
                    {kb(shownDoc.size_bytes)} · SHA-256 <span className="font-mono">{shownDoc.sha256.slice(0, 12)}</span>
                    {" · "}text: {shownDoc.extraction_method ?? shownDoc.text_status}
                    {shownDoc.extraction_quality != null && ` (quality ${Math.round(shownDoc.extraction_quality * 100)}%)`}
                    {n.received_via && ` · received by ${RECEIVED_VIA_LABEL[n.received_via]}`}
                    {n.received_on && ` on ${fmtDate(n.received_on)}`}
                  </p>
                  <DocumentDate key={shownDoc.id} notice={n} doc={shownDoc} onChange={onChange} />
                </>
              ) : (
                <p className="text-[13px] text-slate-500">{canDo(n.allowed_actions, "attach_document") ? "Attach the notice when it arrives." : "No notice document attached."}</p>
              )}
          </CardBody>
        </Card>
        <div className="min-w-0" style={{ flex: "1 1 380px" }}>
          <ReadingPanel notice={n} edit={edit} onEdit={onEdit} onPage={setPage} onChange={onChange}
            onNotOurs={canDo(n.allowed_actions, "not_ours") ? () => onAction("not_ours") : undefined} />
        </div>
      </div>
    </div>
  );
}
