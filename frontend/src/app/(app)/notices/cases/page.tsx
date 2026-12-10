"use client";

/* All cases: every filter lives in the URL and shows as a removable chip; the rail filters in place. */

import { Suspense, useEffect, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { noticesApi, partiesApi } from "@/lib/endpoints";
import type { CaseListParams, NoticePeriod } from "@/lib/types";
import { SkeletonRows } from "@/components/ui";
import { NoticesHeader } from "../_header";
import { NoticesRail } from "../_rail";
import { PAGE_SIZE, chips, parseParams, toQuery } from "./_params";
import { FilterBar } from "./_filters";
import { StatStrip } from "./_stats";
import { CasesPanel } from "./_table";

const STATS_KEY = "notices.cases.stats";

function Cases() {
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const params = parseParams(new URLSearchParams(sp.toString()));
  const period: NoticePeriod = params.period ?? "all";
  const set = (patch: Partial<CaseListParams>) => {
    // Any filter change returns to page 1; only a page change keeps its own page.
    const next = { page: 1, ...patch };
    const q = toQuery({ ...params, ...next });
    router.replace(q ? `${pathname}?${q}` : pathname);
  };
  const clear = (k: keyof CaseListParams) => set({ [k]: undefined } as Partial<CaseListParams>);

  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const seeAll = !!summary.data?.viewer.can_see_all;
  const entities = useQuery({ queryKey: ["notices", "entities"], queryFn: () => partiesApi.entities() });
  const departments = useQuery({ queryKey: ["notices", "departments"], queryFn: noticesApi.departments });
  // Courts come from the portfolio; only people who see every case get the filter.
  const portfolio = useQuery({ queryKey: ["notices", "portfolio", "all"], queryFn: () => noticesApi.portfolio("all"), enabled: seeAll });
  const courts = (portfolio.data?.by_court ?? []).map((c) => c.label);
  // Same key as the table's own query, so this costs no extra request.
  const full: CaseListParams = { ...params, page: params.page ?? 1, page_size: PAGE_SIZE };
  const count = useQuery({ queryKey: ["notices", "cases", full], queryFn: () => noticesApi.cases(full) });
  const week = useQuery({
    queryKey: ["notices", "week", seeAll ? "all" : "mine", period],
    queryFn: () => noticesApi.week({ scope: seeAll ? "all" : "mine", period }),
    enabled: !!summary.data,
  });

  // The box types freely; the URL (and so the server) hears it after a pause.
  const [text, setText] = useState(params.q ?? "");
  useEffect(() => setText(params.q ?? ""), [params.q]);
  useEffect(() => {
    if (text === (params.q ?? "")) return;
    const t = setTimeout(() => set({ q: text.trim() || undefined }), 300);
    return () => clearTimeout(t);
  // set/params change every render; only the typed text may restart the timer
  }, [text]);

  /** A rail count sets its filter here (merged into the URL, back to page 1). */
  const railFilter = (f: Record<string, string>) => {
    const { state, ...rest } = parseParams(new URLSearchParams(f));
    set(f.state ? { state, ...rest } : rest);
  };

  // The statistics strip shows by default; the choice is remembered on this device (storage can be blocked, so guarded).
  const [stats, setStatsState] = useState(true);
  useEffect(() => { try { if (localStorage.getItem(STATS_KEY) === "0") setStatsState(false); } catch { /* blocked storage: keep the default */ } }, []);
  const setStats = (on: boolean) => { setStatsState(on); try { localStorage.setItem(STATS_KEY, on ? "1" : "0"); } catch { /* not remembered */ } };
  const byStatus: Record<string, number | undefined> = week.data?.metrics.status ?? {};
  const figure = (n: number | undefined) => (n == null ? "–" : n);

  const chipList = chips(params, (id) => entities.data?.find((e) => e.id === id)?.name ?? id);
  const state = params.state ?? "active";
  const rail = week.data && (
    <NoticesRail metrics={week.data.metrics} courtData={week.data.court_data} period={period}
      onPeriod={(p) => set({ period: p })} onFilter={railFilter} />
  );

  return (
    <div className="space-y-4">
      <NoticesHeader active="cases" />
      <FilterBar params={params} set={set} text={text} setText={setText} total={count.data?.total} seeAll={seeAll}
        departments={departments.data ?? []} entities={entities.data ?? []} courts={courts} stats={stats} setStats={setStats} />
      {stats && (
        <StatStrip items={[
          { label: "Open cases", value: figure(count.data?.counts.active), hint: "Active right now" },
          { label: "Hearing scheduled", value: figure(week.data && (byStatus.hearing_scheduled ?? 0)), hint: "With a date set" },
          { label: "Stale cases", value: figure(week.data && (byStatus.stale ?? 0)), hint: "Court data out of date" },
          { label: "Decided to close", value: figure(week.data && (byStatus.decided_to_close ?? 0)), hint: "Ready to close" },
        ]} />
      )}
      {chipList.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {chipList.map((c) => (
            <span key={c.key} className="inline-flex items-center gap-1 rounded-md bg-brand-50 py-0.5 pl-2.5 pr-1.5 text-[12px] font-medium text-brand-700">
              {c.label}
              <button type="button" aria-label={`Remove filter ${c.label}`} onClick={() => clear(c.key)} className="grid h-4 w-4 place-items-center rounded hover:bg-brand-100"><X className="h-3 w-3" strokeWidth={2} aria-hidden /></button>
            </span>
          ))}
        </div>
      )}
      <CasesPanel params={params} onParams={set} aside={rail || undefined}
        emptyTitle={state === "active" ? "No active cases" : "No decided cases"} />
    </div>
  );
}

export default function NoticeCasesPage() {
  return <Suspense fallback={<SkeletonRows />}><Cases /></Suspense>;
}
