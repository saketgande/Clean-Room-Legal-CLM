"use client";

/* Fix list: gaps in the case data, counted, each with the All cases table filtered to it and the same bulk bar. */

import { useState, type ReactNode } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, FileDown, FileQuestion, RefreshCw, Scale, SearchCheck, ShieldAlert, UserX, Building2 } from "lucide-react";
import { EmptyState, ErrorState, SkeletonRows } from "@/components/ui";
import { noticesApi } from "@/lib/endpoints";
import type { CaseListParams, FixSection } from "@/lib/types";
import { NoticesHeader } from "../_header";
import type { Tone } from "../_tone";
import { IconTile } from "../_apple";
import { StatStrip } from "../cases/_stats";
import { CasesPanel } from "../cases/_table";

type Key = FixSection["key"];
const TITLE: Record<Key, string> = {
  outcome_missing: "Outcomes missing", no_owner: "No owner", no_department: "No department", no_risk: "No risk",
  no_counsel: "No counsel", orders_not_downloaded: "Orders not downloaded", court_stale: "Court data out of date",
  found_to_review: "Found cases to review",
};
/** Sections that are a filter of All cases; the rest link out (there is no filter for them). */
const FILTER: Partial<Record<Key, CaseListParams>> = {
  outcome_missing: { outcome_missing: true }, no_owner: { no_owner: true }, no_department: { department: "none" },
  no_risk: { risk: "none" }, no_counsel: { no_counsel: true },
};
const TONE: Record<Key, Tone> = {
  outcome_missing: "danger", no_owner: "danger", no_department: "warning", no_risk: "warning",
  no_counsel: "info", orders_not_downloaded: "slate", court_stale: "brand", found_to_review: "brand",
};
const ic = "h-3.5 w-3.5";
const ICON: Record<Key, ReactNode> = {
  outcome_missing: <FileQuestion className={ic} strokeWidth={2} aria-hidden />, no_owner: <UserX className={ic} strokeWidth={2} aria-hidden />,
  no_department: <Building2 className={ic} strokeWidth={2} aria-hidden />, no_risk: <ShieldAlert className={ic} strokeWidth={2} aria-hidden />,
  no_counsel: <Scale className={ic} strokeWidth={2} aria-hidden />, orders_not_downloaded: <FileDown className={ic} strokeWidth={2} aria-hidden />,
  court_stale: <RefreshCw className={ic} strokeWidth={2} aria-hidden />, found_to_review: <SearchCheck className={ic} strokeWidth={2} aria-hidden />,
};
const LINK: Partial<Record<Key, { href: string; text: string }>> = {
  orders_not_downloaded: { href: "/notices/cases", text: "Open All cases. Court orders are listed but not downloaded; open a case and download them from its Court tab (this uses paid court lookups, so you confirm first)." },
  court_stale: { href: "/notices/cases?sort=last_move", text: "Open All cases sorted by last move. The court data for these cases is out of date." },
  found_to_review: { href: "/notices/review", text: "Open the review queue to confirm or dismiss found cases." },
};

function Embedded({ filter }: { filter: CaseListParams }) {
  const [extra, setExtra] = useState<CaseListParams>({});
  return <CasesPanel params={{ state: "active", ...filter, ...extra }} onParams={(p) => setExtra((e) => ({ ...e, ...p }))} emptyTitle="Nothing left to fix" />;
}

const EASE = "ease-[cubic-bezier(0.2,0.8,0.2,1)]";

/** One coloured section: tone icon tile, title, count pill, and a body that opens with a 0fr to 1fr grid-rows glide. */
function Block({ k, title, count, open, onToggle, children }: { k: Key; title: string; count: number; open?: boolean; onToggle?: () => void; children?: ReactNode }) {
  // The table mounts on first open and stays, so closing can animate and reopening keeps its place.
  const [mounted, setMounted] = useState(false);
  if (open && !mounted) setMounted(true);
  if (!count) {
    return (
      <p className="flex items-center gap-2 rounded-2xl bg-success-subtle px-4 py-2 text-[12.5px] font-medium text-success">
        <CheckCircle2 className="h-4 w-4" strokeWidth={1.75} aria-hidden />{title}: all clear
      </p>
    );
  }
  const shown = onToggle ? !!open : true;
  return (
    <div role="region" aria-label={title}>
      <section className="overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
        <header className="flex items-center gap-3 px-4 py-3">
          <IconTile tone={TONE[k]} size={24} radius={6}>{ICON[k]}</IconTile>
          <h2 className="text-[14px] font-semibold text-slate-900">{title}</h2>
          <span className="ml-auto rounded-md bg-slate-200/70 px-2 py-0.5 text-[12px] font-medium tabular-nums text-slate-700">{count}</span>
          {onToggle && (
            <button type="button" aria-expanded={open} onClick={onToggle}
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-slate-100 pl-3 pr-2 text-[13px] font-medium text-slate-800 transition-colors duration-200 hover:bg-slate-50">
              {open ? "Hide cases" : "Show cases"}
              <ChevronDown aria-hidden strokeWidth={1.75} className={`h-4 w-4 transition-transform duration-300 ${EASE} ${open ? "rotate-180" : ""}`} />
            </button>
          )}
        </header>
        <div className={`grid transition-[grid-template-rows,opacity] duration-300 ${EASE} ${shown ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"}`}>
          <div className="min-h-0 overflow-hidden" aria-hidden={!shown}>
            {(mounted || !onToggle) && <div className="space-y-2 border-t border-slate-200 p-3">{children}</div>}
          </div>
        </div>
      </section>
    </div>
  );
}

export default function FixListPage() {
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const seeAll = !!summary.data?.viewer.can_see_all;
  // One table open at a time keeps the page short.
  const [open, setOpen] = useState<Key | null>(null);
  const fix = useQuery({ queryKey: ["notices", "fix"], queryFn: noticesApi.fix, enabled: seeAll });
  const withGaps = (fix.data?.sections ?? []).filter((x) => x.count > 0);
  const total = withGaps.reduce((n, x) => n + x.count, 0);
  const biggest = withGaps.reduce<FixSection | undefined>((m, x) => (!m || x.count > m.count ? x : m), undefined);

  return (
    <div className="space-y-4">
      <NoticesHeader active="fix" />
      {summary.isLoading ? <SkeletonRows /> : !seeAll ? (
        <EmptyState title="The Fix list is for the legal team leads" description="Ask a team lead if a case is missing its owner, department or risk." />
      ) : fix.isLoading ? <SkeletonRows /> : fix.error || !fix.data ? <ErrorState error={fix.error} /> : (
        <div className="space-y-4">
          <StatStrip label="Gaps at a glance" items={[
            { label: "Gaps in total", value: total, hint: "Across every section" },
            { label: "Sections with gaps", value: `${withGaps.length} of ${fix.data.sections.length}` },
            { label: "Largest gap", value: biggest?.count ?? 0, hint: biggest ? TITLE[biggest.key] : "Nothing to fix" },
            { label: "Found cases to review", value: fix.data.sections.find((x) => x.key === "found_to_review")?.count ?? 0 },
          ]} />
          {fix.data.sections.map((s) => {
            const filter = FILTER[s.key];
            const link = LINK[s.key];
            return (
              <Block key={s.key} k={s.key} title={TITLE[s.key]} count={s.count} open={open === s.key}
                onToggle={filter ? () => setOpen(open === s.key ? null : s.key) : undefined}>
                {filter && <Embedded filter={filter} />}
                {link && <p className="text-[13px] text-slate-600"><Link href={link.href} className="font-medium text-brand-700 hover:underline">{link.text}</Link></p>}
              </Block>
            );
          })}
        </div>
      )}
    </div>
  );
}
