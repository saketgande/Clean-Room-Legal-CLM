"use client";

/* Shows the original through the audited content endpoint (every view is logged
   server-side), so the file is fetched as a blob and shown from an object URL. */

import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import { courtApi, noticesApi } from "@/lib/endpoints";
import { Button, Spinner } from "@/components/ui";
import { useToast } from "@/components/toast";
import type { CourtOrder, ID, NoticeDocument } from "@/lib/types";

/** Either a notice document or a court order (always a PDF; its content URL differs). */
export function DocumentViewer({ noticeId, doc: noticeDoc, order, height = 560, page }: {
  noticeId: ID; doc?: NoticeDocument; order?: CourtOrder; height?: number; page?: number | null;
}) {
  const doc = noticeDoc ?? { id: order!.id, mime_type: "application/pdf", filename: `Court order${order!.order_date ? ` ${order!.order_date}` : ""}.pdf` };
  const { notify } = useToast();
  const [url, setUrl] = useState<string | null>(null);
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isText = doc.mime_type.startsWith("text/");

  useEffect(() => {
    let revoked: string | null = null;
    let live = true;
    setUrl(null); setText(null); setError(null);
    (order ? courtApi.orderBlob(noticeId, order.id) : noticesApi.documentBlob(noticeId, doc.id)).then(async (blob) => {
      if (!live) return;
      if (isText) { setText(await blob.text()); return; }
      revoked = URL.createObjectURL(blob);
      setUrl(revoked);
    }).catch((e: unknown) => live && setError(e instanceof Error ? e.message : "Could not open the document"));
    return () => { live = false; if (revoked) URL.revokeObjectURL(revoked); };
  }, [noticeId, doc.id, isText, !!order]);

  const download = () =>
    noticesApi.downloadDocument(noticeId, doc.id, doc.filename).catch((e: unknown) =>
      notify(e instanceof Error ? e.message : "Download failed", "error"));

  return (
    <div>
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="truncate text-[13px] font-medium text-slate-900">{doc.filename}</span>
        {!order && <Button variant="outline" size="sm" onClick={download}><Download className="h-3.5 w-3.5" /> Download</Button>}
      </div>
      <div className="overflow-hidden rounded-lg border border-slate-200 bg-slate-50" style={{ height }}>
        {error ? <p className="p-4 text-[13px] text-danger">{error}</p>
          : text !== null ? <pre className="h-full overflow-auto whitespace-pre-wrap p-4 text-[12px] text-slate-800">{text}</pre>
          : !url ? <div className="flex h-full items-center justify-center"><Spinner /></div>
          : doc.mime_type === "application/pdf" ? <iframe key={page ?? 0} src={page ? `${url}#page=${page}` : url} title={doc.filename} className="h-full w-full" />
          : doc.mime_type.startsWith("image/")
            // eslint-disable-next-line @next/next/no-img-element -- object URL, not optimisable
            ? <img src={url} alt={doc.filename} className="mx-auto h-full object-contain" />
          : <p className="p-4 text-[13px] text-slate-600">This file type can&apos;t be shown here. Use Download.</p>}
      </div>
    </div>
  );
}
