"use client";

/* The All cases filter bar: quick views, top row, filter pills, attention toggles. Pure view over the URL params. */

import { useState, type ReactNode } from "react";
import { Check, ChevronDown, ListFilter, Search, X } from "lucide-react";
import { Input } from "@/components/ui";
import type { CaseListParams, CourtStatus, NoticeRaisedBy, NoticeRisk } from "@/lib/types";
import { RISK, STATUS } from "../_tone";
import { Segmented } from "../_apple";
import {
  AGE_OPTIONS, ATTENTION, CLEARED, PERIOD_OPTIONS, VIEWS, activeView, attentionLabel, hasFilters,
} from "./_params";

const DOT: Record<string, string> = {
  info: "bg-info", success: "bg-success", warning: "bg-warning", danger: "bg-danger", brand: "bg-brand-600", slate: "bg-slate-400", us: "bg-us",
};

const EASE = "ease-[cubic-bezier(0.2,0.8,0.2,1)]";

/** A native select dressed as a soft capsule: grey fill, no border, a chevron; blue-tinted while a value is set. */
function Pill({ label, value, onChange, dot, children }: {
  label: string; value: string | undefined; onChange: (v: string | undefined) => void; dot?: string; children: ReactNode;
}) {
  return (
    <label className={`relative inline-flex h-8 items-center gap-1.5 rounded-lg border pl-3 pr-7 text-[13px] font-medium transition-colors duration-200 ${EASE} ${
      value ? "border-brand-600/40 bg-brand-50 text-brand-700" : "border-slate-200 bg-slate-100 text-slate-700 hover:bg-slate-50"} focus-within:ring-2 focus-within:ring-brand-500/35`}>
      {dot && value && <span aria-hidden className={`h-2 w-2 rounded-full ${dot}`} />}
      <span className={value ? "text-brand-700/70" : "text-slate-500"}>{label}:</span>
      <select aria-label={`${label} filter`} value={value ?? ""} onChange={(e) => onChange(e.target.value || undefined)}
        className="max-w-[11rem] cursor-pointer appearance-none truncate bg-transparent text-[12px] font-medium focus:outline-none">
        <option value="">Any</option>
        {children}
      </select>
      <ChevronDown aria-hidden strokeWidth={1.75} className="pointer-events-none absolute right-2.5 h-3.5 w-3.5 opacity-70" />
    </label>
  );
}

/** A capsule toggle; the check fades and grows in when it is on. */
function Toggle({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick}
      className={`inline-flex h-8 items-center rounded-lg border px-3 text-[13px] font-medium transition-colors duration-200 ${EASE} ${
        on ? "border-brand-600 bg-brand-600 text-white" : "border-slate-200 bg-slate-100 text-slate-700 hover:bg-slate-50"}`}>
      <Check aria-hidden strokeWidth={2.25} className={`h-3.5 shrink-0 transition-all duration-300 ${EASE} ${on ? "mr-1 w-3.5 opacity-100" : "mr-0 w-0 opacity-0"}`} />
      {children}
    </button>
  );
}

/** An outlined white button, 32px tall, 8px radius, as in the toolbar of the reference design. */
const OUTLINE = "inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-100 px-3 text-[13px] font-medium text-slate-800 transition-colors hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/35";

export function FilterBar({ params, set, text, setText, total, seeAll, departments, entities, courts, stats, setStats }: {
  params: CaseListParams;
  set: (patch: Partial<CaseListParams>) => void;
  text: string; setText: (s: string) => void;
  total: number | undefined; seeAll: boolean;
  departments: string[]; entities: { id: string; name: string }[]; courts: string[];
  stats: boolean; setStats: (on: boolean) => void;
}) {
  // Collapsed by default: the search box and the quick views are always there, the filter capsules open on demand.
  const [open, setOpen] = useState(false);
  const nFilters = [params.raised_by, params.court_status, params.risk, params.department, params.court, params.legal_entity_id, params.age, params.period, ...ATTENTION.map((k) => params[k])].filter(Boolean).length;
  const state = params.state ?? "active";
  const view = activeView(params);
  const clearAll = () => set(CLEARED);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="-mx-1 max-w-full overflow-x-auto px-1 pb-0.5 [scrollbar-width:none]">
          <Segmented size="sm" key={view ? "on" : "off"} label="Quick views" value={view ?? ""} items={VIEWS.map((v) => ({ id: v.id as string, label: v.label }))}
            onChange={(id) => { const v = VIEWS.find((x) => x.id === id); if (v) set({ ...CLEARED, state: "active", ...v.set }); }} />
        </div>
        <Segmented<"active" | "history"> size="sm" label="Which cases" value={state} onChange={(v) => set({ state: v, period: undefined })} items={[
          { id: "active", label: "Active" }, { id: "history", label: "Decided" },
        ]} />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" aria-expanded={open} aria-controls="case-filters" onClick={() => setOpen(!open)} className={OUTLINE}>
          <ListFilter aria-hidden strokeWidth={1.75} className="h-4 w-4" />Filter
          {nFilters > 0 && <span className="rounded-md bg-brand-600 px-1.5 text-[11px] font-semibold tabular-nums text-white">{nFilters}</span>}
        </button>
        <label className={`${OUTLINE} relative pr-8 focus-within:ring-2 focus-within:ring-brand-500/35`}>
          <select aria-label="Sort by" value={params.sort ?? "hearing"} className="cursor-pointer appearance-none bg-transparent font-medium focus:outline-none"
            onChange={(e) => set({ sort: e.target.value as CaseListParams["sort"], desc: false })}>
            <option value="hearing">Sort: next hearing</option><option value="last_move">Sort: last move</option>
            <option value="title">Sort: title</option><option value="filed">Sort: filed</option><option value="risk">Sort: risk</option>
            {state === "history" && <option value="decided">Sort: decided</option>}
          </select>
          <ChevronDown aria-hidden strokeWidth={1.75} className="pointer-events-none absolute right-2.5 h-4 w-4 opacity-70" />
        </label>
        <span aria-hidden className="mx-1 h-5 w-px bg-slate-200" />
        <button type="button" role="switch" aria-checked={stats} onClick={() => setStats(!stats)} className="inline-flex h-8 items-center gap-2 rounded-lg text-[13px] font-medium text-slate-800">
          Show statistics
          <span aria-hidden className={`relative h-5 w-9 rounded-full transition-colors duration-200 ${stats ? "bg-brand-600" : "bg-slate-300"}`}>
            <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-slate-50 shadow transition-all duration-200 ${stats ? "left-[18px]" : "left-0.5"}`} />
          </span>
        </button>
        <div className="relative ml-auto">
          <Search aria-hidden strokeWidth={1.75} className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <Input aria-label="Search cases" className="h-8 w-72 pl-8 text-[13px]" placeholder="Search title, case number or ref"
            value={text} onChange={(e) => setText(e.target.value)} />
        </div>
        <span className="text-[13px] tabular-nums text-slate-600" aria-live="polite">
          {total == null ? "" : `${total} ${total === 1 ? "case" : "cases"}`}
        </span>
        {hasFilters(params) && (
          <button type="button" onClick={clearAll} className="inline-flex items-center gap-1 text-[13px] font-medium text-brand-700 hover:underline">
            <X className="h-3.5 w-3.5" aria-hidden />Clear all
          </button>
        )}
      </div>

      {/* The capsules stay mounted so filters set from the URL keep working; closed, they are hidden and out of the tab order. */}
      <div id="case-filters" className={`grid transition-[grid-template-rows,opacity] duration-300 ${EASE} ${open ? "visible grid-rows-[1fr] opacity-100" : "invisible grid-rows-[0fr] opacity-0"}`}>
       <div className="min-h-0 overflow-hidden">
        <div className="space-y-2.5 rounded-xl border border-slate-200 bg-slate-100 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Segmented<"any" | NoticeRaisedBy> label="Side" size="sm" value={params.raised_by ?? "any"}
          onChange={(v) => set({ raised_by: v === "any" ? undefined : v })}
          items={[{ id: "any", label: "All sides" }, { id: "us", label: "Filed by us" }, { id: "them", label: "Filed against us" }]} />
        <Pill label="Status" value={params.court_status} onChange={(v) => set({ court_status: v as CourtStatus | undefined })}
          dot={params.court_status ? DOT[STATUS[params.court_status]?.tone] : undefined}>
          {(Object.keys(STATUS) as CourtStatus[]).map((k) => <option key={k} value={k}>● {STATUS[k].label}</option>)}
        </Pill>
        <Pill label="Risk" value={params.risk} onChange={(v) => set({ risk: v as CaseListParams["risk"] })}
          dot={params.risk && params.risk !== "none" ? DOT[RISK[params.risk as NoticeRisk].tone] : undefined}>
          {(Object.keys(RISK) as NoticeRisk[]).map((k) => <option key={k} value={k}>● {RISK[k].label}</option>)}
          <option value="none">Not rated</option>
        </Pill>
        <Pill label="Department" value={params.department} onChange={(v) => set({ department: v })}>
          {departments.map((d) => <option key={d} value={d}>{d}</option>)}
          <option value="none">Not set</option>
        </Pill>
        {seeAll && (
          <Pill label="Court" value={params.court} onChange={(v) => set({ court: v })}>
            {courts.map((c) => <option key={c} value={c}>{c}</option>)}
          </Pill>
        )}
        <Pill label="Entity" value={params.legal_entity_id} onChange={(v) => set({ legal_entity_id: v })}>
          {entities.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
        </Pill>
        <Pill label="Case age" value={params.age} onChange={(v) => set({ age: v as CaseListParams["age"] })}>
          {AGE_OPTIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </Pill>
        {state === "history" && (
          <Pill label="Decided within" value={params.period} onChange={(v) => set({ period: v as CaseListParams["period"] })}>
            {PERIOD_OPTIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </Pill>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-0.5 text-[12px] font-medium text-slate-500">Needs attention</span>
        {ATTENTION.map((k) => (
          <Toggle key={k} on={!!params[k]} onClick={() => set({ [k]: params[k] ? undefined : true })}>{attentionLabel(k)}</Toggle>
        ))}
      </div>
        </div>
       </div>
      </div>
    </div>
  );
}
