"use client";

/* Numbered pagination footer: "Showing a–b of n", « ‹ 1 2 … n › », and "Go to page". All wired to the one `page` param. */

import { useState } from "react";
import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight } from "lucide-react";

/** Page numbers to show: first, last, and a window of one either side of the current page, with null for a gap. */
export function pageList(page: number, pages: number): (number | null)[] {
  const keep = new Set([1, pages, page - 1, page, page + 1].filter((n) => n >= 1 && n <= pages));
  const out: (number | null)[] = [];
  [...keep].sort((a, b) => a - b).forEach((n, i, a) => { if (i && n - a[i - 1] > 1) out.push(null); out.push(n); });
  return out;
}

const SQ = "grid h-8 w-8 place-items-center rounded-lg border border-slate-200 bg-slate-100 text-[13px] font-medium tabular-nums text-slate-700 transition-colors hover:bg-slate-50 disabled:pointer-events-none disabled:opacity-40";

export function Pager({ page, pages, total, size, onPage }: { page: number; pages: number; total: number; size: number; onPage: (p: number) => void }) {
  const [go, setGo] = useState("");
  const jump = () => {
    const n = Math.min(pages, Math.max(1, Math.trunc(Number(go))));
    if (Number.isFinite(n) && go.trim() && n !== page) onPage(n);
    setGo("");
  };
  const icon = "h-3.5 w-3.5";
  return (
    <nav aria-label="Pagination" className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-4 py-3 text-[13px] text-slate-600">
      <span className="tabular-nums">Showing {(page - 1) * size + 1}–{Math.min(page * size, total)} of {total}</span>
      <span className="flex items-center gap-1.5">
        <button type="button" aria-label="First page" className={SQ} disabled={page <= 1} onClick={() => onPage(1)}><ChevronsLeft className={icon} aria-hidden /></button>
        <button type="button" aria-label="Previous page" className={SQ} disabled={page <= 1} onClick={() => onPage(page - 1)}><ChevronLeft className={icon} aria-hidden /></button>
        {pageList(page, pages).map((n, i) => n === null
          ? <span key={`gap${i}`} aria-hidden className="w-6 text-center text-slate-500">…</span>
          : <button key={n} type="button" aria-label={`Page ${n}`} aria-current={n === page ? "page" : undefined} onClick={() => onPage(n)}
              className={n === page ? `${SQ} !border-brand-600 !bg-brand-600 !text-white hover:!bg-brand-700` : SQ}>{n}</button>)}
        <button type="button" aria-label="Next page" className={SQ} disabled={page >= pages} onClick={() => onPage(page + 1)}><ChevronRight className={icon} aria-hidden /></button>
        <button type="button" aria-label="Last page" className={SQ} disabled={page >= pages} onClick={() => onPage(pages)}><ChevronsRight className={icon} aria-hidden /></button>
      </span>
      <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); jump(); }}>
        <label htmlFor="go-to-page" className="text-slate-500">Go to page</label>
        <input id="go-to-page" inputMode="numeric" value={go} onChange={(e) => setGo(e.target.value.replace(/\D/g, ""))}
          className="h-8 w-14 rounded-lg border border-slate-300 bg-slate-100 px-2 text-center text-[13px] tabular-nums text-slate-900 focus:outline-none focus:ring-2 focus:ring-brand-500/35" />
        <button type="submit" className="h-8 rounded-lg px-2 text-[13px] font-semibold text-slate-900 hover:bg-slate-50">Go</button>
      </form>
    </nav>
  );
}
