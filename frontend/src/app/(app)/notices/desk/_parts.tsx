"use client";

/* The dense case table and the side panel shared by My desk and All cases, so the two read as one place. */

import { Fragment, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, ChevronDown, ChevronUp, X } from "lucide-react";
import { noticesApi } from "@/lib/endpoints";
import type { NoticeDetail, NoticeNowAction, NoticeRaisedBy } from "@/lib/types";
import { Button, LoadError, SkeletonRows, Table, TD, TH, THead, TR } from "@/components/ui";
import { CaseTracker } from "../[id]/_case-tracker";
import { KeyDatesTable } from "../[id]/_case-overview";
import { RAISED_BY_CLASS, RAISED_BY_LABEL, dateOrUnavailable } from "../shared";

const MS_DAY = 86_400_000;
const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());

// Calendar days, not hours rounded up: something due at 18:00 today is "today", not "tomorrow".
const daysFrom = (iso: string, now = new Date()) =>
  Math.round((startOfDay(new Date(iso)).getTime() - startOfDay(now).getTime()) / MS_DAY);

/** "4 Dec · 3 days", red when overdue or within a day, amber within three. */
export function dueText(iso: string | null, now = new Date()): { text: string; cls: string } {
  if (!iso) return { text: "No date", cls: "text-slate-500" };
  const d = daysFrom(iso, now);
  const date = new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  const rel = d < 0 ? `${-d} ${d === -1 ? "day" : "days"} overdue` : d === 0 ? "today" : d === 1 ? "tomorrow" : `${d} days`;
  return { text: `${date} · ${rel}`, cls: d <= 1 ? "text-danger" : d <= 3 ? "text-warning" : "text-slate-600" };
}

export interface DeskItem {
  id: string; title: string; raisedBy: NoticeRaisedBy; court: string | null;
  next: string; who?: string | null; blocked?: string | null;
  dueAt?: string | null; hearing: string | null; paper?: string; orders?: string;
}
/** A "next" hearing already behind us means the court record has not been updated since; it must not read as upcoming. */
const hearingPassed = (iso: string, now = new Date()) =>
  new Date(iso + "T00:00:00").getTime() < new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();

export interface DeskSection { title?: string; items: DeskItem[] }
export type SortKey = "title" | "due" | "hearing";

/** Sorted copy; rows with no value go last whatever the direction, so "no date" never hides the urgent ones. */
export function sortItems(items: DeskItem[], key: SortKey | null, asc: boolean): DeskItem[] {
  if (!key) return items;
  const val = (i: DeskItem) => (key === "title" ? i.title.toLowerCase() : key === "due" ? i.dueAt ?? null : i.hearing ?? null);
  return [...items].sort((a, b) => {
    const x = val(a), y = val(b);
    if (x === y) return 0;
    if (x === null) return 1;
    if (y === null) return -1;
    return (x < y ? -1 : 1) * (asc ? 1 : -1);
  });
}

function SortTH({ k, label, sort, onSort, className }: {
  k: SortKey; label: string; sort: { key: SortKey | null; asc: boolean }; onSort: (k: SortKey) => void; className?: string;
}) {
  const on = sort.key === k;
  return (
    <TH className={className} aria-sort={on ? (sort.asc ? "ascending" : "descending") : "none"}>
      <button type="button" onClick={() => onSort(k)} className="inline-flex items-center gap-1 uppercase hover:text-slate-900">
        {label}{on ? (sort.asc ? <ChevronUp className="h-3 w-3" aria-hidden /> : <ChevronDown className="h-3 w-3" aria-hidden />) : null}
      </button>
    </TH>
  );
}

/** One line per case so a lawyer can scan 25+ cases a screen. Clicking a row opens the side panel; the title opens the case. */
export function DeskTable({ sections, selectedId, onSelect, showDue = false, compact = false }: {
  sections: DeskSection[]; selectedId: string | null; onSelect: (id: string) => void; showDue?: boolean;
  /** The side panel is open: keep case, side, next action, due and hearing; the rest are in the panel. */
  compact?: boolean;
}) {
  const [sort, setSort] = useState<{ key: SortKey | null; asc: boolean }>({ key: null, asc: true });
  const all = sections.flatMap((s) => s.items);
  const hasPaper = !compact && all.some((i) => i.paper != null);
  const cols = (compact ? 4 : 6) + (showDue ? 1 : 0) + (hasPaper ? 2 : 0);
  const onSort = (k: SortKey) => setSort((s) => ({ key: k, asc: s.key === k ? !s.asc : true }));
  return (
    <Table className="table-fixed">
      <THead className="bg-gradient-to-r from-brand-50 to-slate-50">
        <tr>
          <SortTH k="title" label="Case" sort={sort} onSort={onSort} className={compact ? "w-[40%]" : "w-[32%]"} />
          <TH className="w-[100px]">Filed</TH>
          {!compact && <TH className="w-[96px]">Court</TH>}
          <TH>Next action</TH>
          {!compact && <TH>With</TH>}
          {showDue && <SortTH k="due" label="Due" sort={sort} onSort={onSort} className="w-[130px]" />}
          <SortTH k="hearing" label="Next hearing" sort={sort} onSort={onSort} className="w-[150px]" />
          {hasPaper && <><TH className="w-[120px]">Paper notice</TH><TH className="w-[100px]">Orders</TH></>}
        </tr>
      </THead>
      <tbody>
        {sections.map((sec, si) => (
          <Fragment key={si}>
            {sec.title && (
              <tr className="bg-slate-50">
                <td colSpan={cols} className="px-3 pb-1.5 pt-3 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  {sec.title} <span className="tabular-nums">· {sec.items.length}</span>
                </td>
              </tr>
            )}
            {sortItems(sec.items, sort.key, sort.asc).map((i) => {
              const due = showDue ? dueText(i.dueAt ?? null) : null;
              return (
                <TR key={i.id} onClick={() => onSelect(i.id)} aria-selected={i.id === selectedId}
                  className={`cursor-pointer even:bg-slate-50/60 hover:bg-brand-50/60 ${i.id === selectedId ? "!bg-brand-50 shadow-[inset_3px_0_0_rgb(var(--color-brand-600))]" : ""}`}>
                  <TD className="truncate">
                    <Link href={`/notices/${i.id}`} title={i.title} onClick={(e) => e.stopPropagation()}
                      className="font-medium text-slate-900 hover:underline">{i.title}</Link>
                  </TD>
                  <TD><span className={`whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${RAISED_BY_CLASS[i.raisedBy]}`}>{i.raisedBy === "us" ? "By us" : "Against us"}</span></TD>
                  {!compact && <TD className="truncate" title={i.court ?? undefined}>{i.court ?? "—"}</TD>}
                  <TD className="truncate text-slate-900" title={i.next}>{i.next}</TD>
                  {!compact && (
                    <TD className="truncate" title={i.blocked ?? i.who ?? undefined}>
                      {i.blocked ? <span className="text-danger">Blocked: {i.blocked}</span> : i.who ?? "—"}
                    </TD>
                  )}
                  {due && <TD className={`whitespace-nowrap font-medium ${due.cls}`}>{due.text}</TD>}
                  <TD className={`whitespace-nowrap ${i.hearing && !hearingPassed(i.hearing) ? "text-slate-900" : "text-slate-500"}`}
                    title={i.hearing && hearingPassed(i.hearing) ? "This date has passed; the court record has no newer date" : undefined}>
                    {dateOrUnavailable(i.hearing)}{i.hearing && hearingPassed(i.hearing) ? " · passed" : ""}
                  </TD>
                  {hasPaper && <><TD className="truncate">{i.paper ?? "—"}</TD><TD className="truncate">{i.orders ?? "—"}</TD></>}
                </TR>
              );
            })}
          </Fragment>
        ))}
      </tbody>
    </Table>
  );
}

/** Page-only actions leave the preview for the case file, on the tab that holds them; the rest open its own modals. */
const ACTION_TAB: Partial<Record<NoticeNowAction, string>> = {
  review: "?tab=papers&edit=1", open_court: "?tab=court",
};

export function DeskPreview({ id, title, isAdmin, orders, onClose }: { id: string; title: string; isAdmin: boolean; orders?: number; onClose?: () => void }) {
  const router = useRouter();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["notice", id], queryFn: () => noticesApi.get(id) });
  const n = q.data;
  const update = (next: NoticeDetail) => { qc.setQueryData(["notice", id], next); qc.invalidateQueries({ queryKey: ["notices"] }); };
  const go = (a?: NoticeNowAction) => router.push(`/notices/${id}${(a && ACTION_TAB[a]) || ""}`);

  if (q.isLoading) return <SkeletonRows />;
  if (q.error || !n) return <LoadError error={q.error} what="this case" onRetry={() => q.refetch()} />;
  const papers = n.documents.filter((d) => d.role === "original").length;
  return (
    <div className="min-w-0 space-y-4 rounded-2xl border border-slate-200 bg-slate-50 p-4 xl:min-w-[380px]">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-slate-500">
            <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${RAISED_BY_CLASS[n.raised_by]}`}>{RAISED_BY_LABEL[n.raised_by]}</span>
            <span>{[n.ref, n.category?.name, n.court?.court_name].filter(Boolean).join(" · ")}</span>
          </div>
          <h2 title={title} className="line-clamp-3 break-words text-[15px] font-semibold leading-snug text-slate-900">{title}</h2>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <Link href={`/notices/${id}`}><Button size="sm" variant="outline" className="!rounded-full !px-3">Open case<ArrowUpRight className="h-3.5 w-3.5" aria-hidden /></Button></Link>
          {onClose && <button type="button" aria-label="Close the side panel" onClick={onClose} className="grid h-6 w-6 place-items-center rounded-full bg-slate-200/70 text-slate-600 hover:bg-slate-200"><X className="h-3.5 w-3.5" aria-hidden /></button>}
        </div>
      </div>
      <CaseTracker notice={n} isAdmin={isAdmin} onChange={update} onAction={go} onReload={() => q.refetch()} />
      <KeyDatesTable dates={n.key_dates} />
      <p className="text-[12.5px] text-slate-600">
        {papers} paper {papers === 1 ? "notice" : "notices"}
        {orders != null && <> · {orders} court {orders === 1 ? "order" : "orders"}</>}
        {n.legal_requests > 0 && <> · {n.legal_requests} legal {n.legal_requests === 1 ? "request" : "requests"}</>}
      </p>
    </div>
  );
}
