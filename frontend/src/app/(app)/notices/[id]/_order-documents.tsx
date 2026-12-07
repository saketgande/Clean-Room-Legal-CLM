"use client";

/* Court orders as documents: one open/download flow shared by the Document tab and the Court record tab.
   An order not yet on file is fetched from the court record once (paid, can take minutes) after a confirm. */

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { courtApi } from "@/lib/endpoints";
import { Badge, Button, Modal, Spinner, useConfirm } from "@/components/ui";
import { useToast } from "@/components/toast";
import type { CourtOrder, CourtPanel, ID } from "@/lib/types";
import { fmtDate } from "../shared";
import { DocumentViewer } from "./_document-viewer";

export const orderLabel = (o: CourtOrder) =>
  `${o.kind === "judgment" ? "Judgment" : "Interim order"}${o.description ? ` · ${o.description}` : ""}`;

/** `open(order)` resolves to the order once its PDF is on file (confirming + downloading first if needed), else null. */
export function useOrderDocument(noticeId: ID) {
  const qc = useQueryClient();
  const { notify } = useToast();
  const { confirm, dialog } = useConfirm();
  const [busyId, setBusyId] = useState<ID | null>(null);

  const open = async (o: CourtOrder): Promise<CourtOrder | null> => {
    if (o.has_file) return o;
    if (!(await confirm({
      title: "Download this order from the court record?",
      message: "Download this order from the court record? It is a certified copy from eCourtsIndia, charged once to your account (about ₹1.75–₹5.25). Aegis will also read it for deadlines.",
      confirmLabel: "Download", tone: "primary",
    }))) return null;
    setBusyId(o.id);
    try {
      const next = await courtApi.fetchOrderDocument(noticeId, o.id);
      qc.setQueryData<CourtPanel>(["notice-court", noticeId], (p) => p && { ...p, orders: p.orders.map((x) => (x.id === next.id ? next : x)) });
      return next;
    } catch (e) {
      notify(e instanceof Error ? e.message : "Could not download the order", "error");
      return null;
    } finally { setBusyId(null); }
  };
  return { open, busyId, dialog };
}

/** The order's PDF in a dialog (Court record tab). */
export function OrderViewerModal({ noticeId, order, onClose }: { noticeId: ID; order: CourtOrder | null; onClose: () => void }) {
  return (
    <Modal open={!!order} onClose={onClose} title={order ? orderLabel(order) : ""} size="lg">
      {order && <DocumentViewer noticeId={noticeId} order={order} height={600} />}
    </Modal>
  );
}

export function OrderList({ orders, selectedId, busyId, onPick }: {
  orders: CourtOrder[]; selectedId: ID | null; busyId: ID | null; onPick: (o: CourtOrder) => void;
}) {
  if (orders.length === 0) return <p className="text-[13px] text-slate-500">No orders on the court record yet.</p>;
  return (
    <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200">
      {orders.map((o) => (
        <li key={o.id}>
          <Button variant="ghost" className={`h-auto w-full justify-start gap-2 px-3 py-2 text-left ${selectedId === o.id ? "bg-slate-50" : ""}`}
            disabled={busyId !== null} onClick={() => onPick(o)}>
            {busyId === o.id ? <Spinner /> : <FileText className="h-4 w-4 shrink-0 text-slate-500" />}
            <span className="min-w-0 flex-1 text-[13px]">
              <span className="font-medium text-slate-900">{o.order_date ? fmtDate(o.order_date) : "No date"}</span>
              <span className="text-slate-600"> · {orderLabel(o)}</span>
              {o.has_file && o.retrieved_at && <span className="block text-[12px] text-slate-500">Retrieved {new Date(o.retrieved_at).toLocaleDateString(undefined, { day: "numeric", month: "short" })}</span>}
              {busyId === o.id && <span className="block text-[12px] text-slate-500">Downloading from the court… this can take a few minutes.</span>}
            </span>
            {!o.has_file && busyId !== o.id && <Badge tone="slate">Not downloaded yet</Badge>}
          </Button>
        </li>
      ))}
    </ul>
  );
}
