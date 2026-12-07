"use client";

/* The All cases table with its bulk bar and side panel, shared by All cases and the Fix list sections. */

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronUp, X } from "lucide-react";
import { Button, EmptyState, ErrorState, MessageBar, Select, SkeletonRows, TD, TH, THead, TR } from "@/components/ui";
import { useToast } from "@/components/toast";
import { noticesApi } from "@/lib/endpoints";
import type { BulkRequest, BulkResult, CaseListParams, CaseRow, NoticeRisk } from "@/lib/types";
import { OUTCOME_LABEL } from "../desk/_week";
import { Chip, OUTCOME_TONE, RiskChip, StatusChip } from "../_tone";
import { DeskPreview } from "../desk/_parts";
import { dateOrUnavailable } from "../shared";
import { PAGE_SIZE } from "./_params";
import { Pager } from "./_pager";

type SortKey = NonNullable<CaseListParams["sort"]>;
type Action = "set_department" | "set_risk" | "reassign" | "review_updates";

/** Plain header: secondary-grey 12px text, no band, a hairline underneath; sticky so it stays while rows scroll. */
export const TH_CLS = "sticky top-0 z-10 h-10 border-b border-slate-200 bg-slate-100 py-0 text-[12px] font-medium normal-case tracking-normal text-slate-500";
const STICKY = TH_CLS;
/** The one table look for All cases, the Fix list and My department: 44px rows, hairline separators, no zebra. */
export const TABLE_CLS = "w-full border-collapse text-[13px] [&_th]:border-b-0 [&_tbody_tr]:h-11 [&_tbody_tr]:border-slate-200 [&_tbody_td]:py-1";
export const ROW_CLS = "group transition-colors duration-200 hover:bg-slate-50";
/** Selected rows only: a brand tint and a 3px brand bar on the first cell. */
export const SEL_ROW = "!bg-brand-50";
export const SEL_BAR = "shadow-[inset_3px_0_0_rgb(var(--color-brand-600))]";

const AVATAR = ["bg-brand-50 text-brand-700", "bg-info-subtle text-info", "bg-success-subtle text-success", "bg-warning-subtle text-warning", "bg-danger-subtle text-danger", "bg-us-subtle text-us"];
/** A name always lands on the same colour (a small stable hash), so a person is recognisable across rows. */
const avatarTone = (name: string) => AVATAR[[...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % AVATAR.length];

/** Initials disc (colour from the name) beside an owner name; an optional second line (counsel) sits under it. */
export function Owner({ name, sub }: { name: string; sub?: string | null }) {
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("");
  return (
    <span className="inline-flex max-w-full items-center gap-2">
      <span aria-hidden className={`grid h-[22px] w-[22px] shrink-0 place-items-center rounded-full text-[10px] font-semibold ${avatarTone(name)}`}>{initials}</span>
      <span className="min-w-0">
        <span className="block truncate leading-tight text-slate-800">{name}</span>
        {sub && <span className="block truncate text-[11.5px] leading-tight text-slate-500">{sub}</span>}
      </span>
    </span>
  );
}

/** Hard failures name the case, so a person knows which row to open. */
export function bulkSummary(r: BulkResult, titleOf: (id: string) => string): string {
  const head = `${r.done.length} done, ${r.failed.length} not changed`;
  return r.failed.length ? `${head}: ${r.failed.map((f) => `${titleOf(f.notice_id)} (${f.reason})`).join("; ")}` : head;
}

function BulkBar({ ids, onClear, titleOf }: { ids: string[]; onClear: () => void; titleOf: (id: string) => string }) {
  const qc = useQueryClient();
  const { notify } = useToast();
  const [action, setAction] = useState<Action>("set_department");
  const [dept, setDept] = useState("");
  const [risk, setRisk] = useState<NoticeRisk | "">("");
  const [owner, setOwner] = useState("");
  const [team, setTeam] = useState("");
  const [result, setResult] = useState<BulkResult | null>(null);
  // The bar mounts below its resting place and slides up one frame later.
  const [shown, setShown] = useState(false);
  useEffect(() => { if (!ids.length) { setShown(false); return; } const t = requestAnimationFrame(() => setShown(true)); return () => cancelAnimationFrame(t); }, [ids.length > 0]);
  const departments = useQuery({ queryKey: ["notices", "departments"], queryFn: noticesApi.departments });
  const assignees = useQuery({ queryKey: ["notice-assignees"], queryFn: noticesApi.assignees, enabled: action === "reassign" });
  const ready = action === "set_department" ? !!dept : action === "set_risk" ? !!risk : action === "reassign" ? !!owner : true;
  const run = useMutation({
    mutationFn: (b: BulkRequest) => noticesApi.bulk(b),
    onSuccess: (r) => { setResult(r); onClear(); qc.invalidateQueries({ queryKey: ["notices"] }); },
    onError: (e) => notify(e instanceof Error ? e.message : "Could not apply that to the cases", "error"),
  });
  const apply = () => run.mutate({
    notice_ids: ids, action,
    ...(action === "set_department" ? { department: dept } : {}), ...(action === "set_risk" ? { risk: risk || null } : {}),
    ...(action === "reassign" ? { owner_user_id: owner, ...(team ? { team_id: team } : {}) } : {}),
  });
  const sel = "h-7 w-auto rounded-lg py-0 text-[12px]";
  const act = (a: Action, label: string) => (
    <button key={a} type="button" aria-pressed={action === a} onClick={() => setAction(a)}
      className={`h-7 whitespace-nowrap rounded-lg border px-2.5 text-[12.5px] font-medium transition-colors ${action === a ? "border-slate-900 bg-slate-900 text-slate-50" : "border-slate-200 bg-slate-100 text-slate-800 hover:bg-slate-50"}`}>{label}</button>
  );
  return (
    <>
      <div aria-live="polite">{result && <div className="border-b border-slate-200 p-3"><MessageBar intent={result.failed.length ? "warning" : "success"}>{bulkSummary(result, titleOf)}</MessageBar></div>}</div>
      {ids.length > 0 && (
        <div role="toolbar" aria-label="Bulk actions"
          className={`absolute bottom-20 left-1/2 z-20 flex max-w-[calc(100%-1rem)] -translate-x-1/2 flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-slate-100 px-3 py-2 text-[13px] shadow-lg transition-all duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)] ${shown ? "translate-y-0 opacity-100" : "translate-y-6 opacity-0"}`}>
          <span className="whitespace-nowrap font-medium tabular-nums text-slate-900">{ids.length} selected</span>
          <span aria-hidden className="h-5 w-px bg-slate-200" />
          {act("set_department", "Set department")}{act("set_risk", "Set risk")}{act("reassign", "Assign owner")}{act("review_updates", "Mark reviewed")}
          {action === "set_department" && (
            <Select aria-label="Department" className={sel} value={dept} onChange={(e) => setDept(e.target.value)}>
              <option value="">Choose a department</option>
              {(departments.data ?? []).map((d) => <option key={d} value={d}>{d}</option>)}
            </Select>
          )}
          {action === "set_risk" && (
            <Select aria-label="Risk" className={sel} value={risk} onChange={(e) => setRisk(e.target.value as NoticeRisk | "")}>
              <option value="">Choose a risk</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option>
            </Select>
          )}
          {action === "reassign" && (
            <>
              <Select aria-label="Owner" className={sel} value={owner} onChange={(e) => setOwner(e.target.value)}>
                <option value="">Choose a person</option>
                {assignees.data?.users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
              </Select>
              <Select aria-label="Team" className={sel} value={team} onChange={(e) => setTeam(e.target.value)}>
                <option value="">No team change</option>
                {assignees.data?.teams.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </Select>
            </>
          )}
          <Button size="md" variant="secondary" onClick={apply} loading={run.isPending} disabled={!ready}>Apply</Button>
          <button type="button" aria-label="Clear selection" onClick={onClear} className="grid h-7 w-7 place-items-center rounded-lg text-slate-500 hover:bg-slate-50 hover:text-slate-900"><X className="h-4 w-4" aria-hidden /></button>
        </div>
      )}
    </>
  );
}

function SortTH({ k, label, params, onParams, right }: { k: SortKey; label: string; params: CaseListParams; onParams: (p: Partial<CaseListParams>) => void; right?: boolean }) {
  const on = (params.sort ?? "hearing") === k;
  return (
    <TH className={`${STICKY} ${right ? "text-right" : ""}`} aria-sort={on ? (params.desc ? "descending" : "ascending") : "none"}>
      <button type="button" onClick={() => onParams({ sort: k, desc: on ? !params.desc : false, page: 1 })} className="inline-flex items-center gap-1 hover:text-slate-900">
        {label}{on ? (params.desc ? <ChevronDown className="h-3 w-3" aria-hidden /> : <ChevronUp className="h-3 w-3" aria-hidden />) : null}
      </button>
    </TH>
  );
}

export function CasesPanel({ params, onParams, aside, emptyTitle = "No cases match" }: {
  params: CaseListParams; onParams: (patch: Partial<CaseListParams>) => void;
  /** Shown beside the table while no case is open (All cases puts the rail here). */
  aside?: ReactNode; emptyTitle?: string;
}) {
  const [sel, setSel] = useState<string[]>([]);
  const [picked, setPicked] = useState<string | null>(null);
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const full: CaseListParams = { ...params, page: params.page ?? 1, page_size: PAGE_SIZE };
  const cases = useQuery({ queryKey: ["notices", "cases", full], queryFn: () => noticesApi.cases(full) });
  const data = cases.data;
  // A different filter or page is a different list: a ticked row from before must not ride along into a bulk change.
  const key = JSON.stringify(full);
  useEffect(() => setSel([]), [key]);
  const items = data?.items ?? [];
  const allOn = items.length > 0 && items.every((r) => sel.includes(r.id));
  const toggle = (id: string) => setSel((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const current = items.find((r) => r.id === picked);
  const titleOf = (id: string) => items.find((r) => r.id === id)?.title ?? id;

  const row = (r: CaseRow) => {
    const who = r.owner?.name ?? r.workflow?.who;
    const subline = [r.court_name, r.stage].filter(Boolean).join(" · ");
    return (
    <TR key={r.id} onClick={() => setPicked(r.id)} className={`cursor-pointer ${ROW_CLS} ${sel.includes(r.id) || r.id === picked ? SEL_ROW : ""}`}>
      <TD className={`w-10 ${sel.includes(r.id) ? SEL_BAR : ""}`} onClick={(e) => e.stopPropagation()}>
        <input type="checkbox" aria-label={`Select ${r.title}`} checked={sel.includes(r.id)} onChange={() => toggle(r.id)} />
      </TD>
      <TD className="max-w-[300px]">
        <Link href={`/notices/${r.id}`} title={r.title} onClick={(e) => e.stopPropagation()} className="block truncate text-[13px] font-semibold leading-tight text-slate-900 hover:underline">{r.title}</Link>
        {subline && <span title={subline} className="block truncate text-[11.5px] leading-tight text-slate-500">{subline}</span>}
      </TD>
      <TD className="whitespace-nowrap"><StatusChip status={r.court_status} stale={r.court_data_stale} /></TD>
      <TD className="whitespace-nowrap"><RiskChip risk={r.risk} /></TD>
      <TD className="truncate">{r.department ?? "—"}</TD>
      <TD className="whitespace-nowrap text-right tabular-nums">{dateOrUnavailable(r.next_hearing_date)}</TD>
      <TD className="whitespace-nowrap">{r.last_outcome ? <Chip tone={OUTCOME_TONE[r.last_outcome]}>{OUTCOME_LABEL[r.last_outcome]}</Chip> : "—"}</TD>
      <TD className="max-w-[200px]">
        {who ? <Owner name={who} sub={r.our_counsel} /> : <span className="text-slate-500">Unassigned</span>}
        {r.workflow?.blocked && <span title={r.workflow.blocked} className="ml-1.5 rounded-md bg-warning-subtle px-1.5 py-0.5 text-[11px] font-semibold text-warning">Blocked</span>}
      </TD>
      <TD className="text-right tabular-nums">{r.to_review ? <span className="inline-block min-w-5 rounded-full bg-danger-subtle px-1.5 text-center text-[11.5px] font-semibold text-danger ring-1 ring-inset ring-danger/20">{r.to_review}</span> : "—"}</TD>
    </TR>
    );
  };

  return (
    <div className="flex flex-col items-start gap-4 xl:flex-row">
      <section aria-label="Cases" className="relative w-full min-w-0 flex-1 overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
        <BulkBar ids={sel} onClear={() => setSel([])} titleOf={titleOf} />
        {cases.isLoading ? <SkeletonRows /> : cases.error ? <ErrorState error={cases.error} /> : !items.length ? (
          <EmptyState title={emptyTitle} description="Nothing matches these filters." />
        ) : (
          <div className={`max-h-[calc(100vh-12rem)] overflow-auto ${sel.length ? "pb-16" : ""}`}>
            <table className={TABLE_CLS}>
              <THead className="bg-slate-100">
                <tr>
                  <TH className={`w-10 ${STICKY}`}>
                    <input type="checkbox" aria-label="Select all on this page" checked={allOn} onChange={() => setSel(allOn ? [] : items.map((r) => r.id))} />
                  </TH>
                  <SortTH k="title" label="Case · court" params={params} onParams={onParams} />
                  <TH className={STICKY}>Status</TH>
                  <SortTH k="risk" label="Risk" params={params} onParams={onParams} />
                  <TH className={STICKY}>Department</TH>
                  <SortTH k="hearing" label="Next hearing" params={params} onParams={onParams} right />
                  <TH className={STICKY}>Last outcome</TH><TH className={STICKY}>Owner</TH><TH className={`${STICKY} text-right`}>To review</TH>
                </tr>
              </THead>
              <tbody>{items.map(row)}</tbody>
            </table>
          </div>
        )}
        {data && data.total > 0 && <Pager page={data.page} pages={pages} total={data.total} size={data.page_size} onPage={(p) => onParams({ page: p })} />}
      </section>
      {current ? (
        <aside aria-label="Selected case" className="w-full shrink-0 xl:sticky xl:top-4 xl:w-[440px]">
          <DeskPreview key={current.id} id={current.id} title={current.title} orders={current.orders}
            isAdmin={!!summary.data?.viewer.is_admin} onClose={() => setPicked(null)} />
        </aside>
      ) : aside ? <aside className="w-full shrink-0 xl:sticky xl:top-4 xl:w-[300px]">{aside}</aside> : null}
    </div>
  );
}
