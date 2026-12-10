"use client";

/* Found cases: every case the court search found for one monitored entity, scored. */

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card, ErrorState, MessageBar, Select, SkeletonRows, useConfirm } from "@/components/ui";
import { useToast } from "@/components/toast";
import { courtApi, noticesApi } from "@/lib/endpoints";
import type { CaseIdentificationClass, DiscoveryRun, NoticeEntity } from "@/lib/types";
import { NoticesHeader } from "../_header";
import { Seg } from "../_seg";
import { dateOrUnavailable } from "../shared";
import { DiscoveryTable } from "./_discovery-table";

type Pill = "all" | CaseIdentificationClass;
type Decision = "all" | "pending";
const live = (r: DiscoveryRun | null | undefined) => r?.status === "queued" || r?.status === "running";

/** "name 2 of 6 · page 3" from the per-name progress the run reports. */
function progress(run: DiscoveryRun): string {
  const i = run.names.findIndex((n) => n.state === "pending");
  if (run.status === "queued" || i < 0) return run.status === "queued" ? "Queued" : "Finishing";
  return `name ${i + 1} of ${run.names.length} · page ${run.names[i].pages + 1}`;
}

function RunHeader({ run, entity, onAgain, busy }: { run: DiscoveryRun | null; entity: NoticeEntity; onAgain: () => void; busy: boolean }) {
  const running = live(run);
  const when = dateOrUnavailable((run?.finished_at ?? run?.started_at)?.slice(0, 10));
  const sub = !run ? "Not searched yet"
    : running ? `${progress(run)} · ${run.results} results so far`
    : run.status === "failed" ? run.failure_reason ?? "The search failed"
    : `${run.names.length} names searched · ${run.all_years ? "every year the court site has" : "last 30 days"} · ${run.results} results · ${run.distinct} distinct cases after ${run.duplicates_merged} duplicates were merged`;
  return (
    <Card className="flex flex-wrap items-center gap-6 px-5 py-3.5">
      <div className="min-w-0 flex-1">
        <div className="font-semibold text-slate-900">
          {entity.name}{run && ` · search ${running ? run.status : run.status === "succeeded" ? `finished ${when}` : run.status}`}
        </div>
        <div className="text-xs text-slate-500">{sub}</div>
      </div>
      {run && !running && (
        <div className="flex gap-2 text-xs font-medium">
          <span className="rounded-full bg-success-subtle px-2 py-0.5 text-success">{run.identified} identified</span>
          <span className="rounded-full bg-warning-subtle px-2 py-0.5 text-warning">{run.needs_review} need review</span>
          <span className="rounded-full bg-slate-50 px-2 py-0.5 text-slate-600">{run.unlikely} unlikely</span>
        </div>
      )}
      <Button variant="outline" size="sm" onClick={onAgain} disabled={busy || running}>Search again</Button>
    </Card>
  );
}

function Discovery() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const { notify } = useToast();
  const { confirm, dialog } = useConfirm();
  const [pill, setPill] = useState<Pill>("all");
  const [decision, setDecision] = useState<Decision>("all");
  const [chosen, setChosen] = useState<string | null>(params.get("entity"));

  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const canSee = !!summary.data?.viewer.can_see_all;
  useEffect(() => { if (summary.data && !canSee) router.replace("/notices"); }, [summary.data, canSee, router]);

  // Polls the entities overview (the run's live state) every 3 s while a search is queued or running.
  const overview = useQuery({
    queryKey: ["notices", "entities-overview"], queryFn: noticesApi.entities, enabled: canSee,
    refetchInterval: (q) => (q.state.data?.entities.some((e) => live(e.last_run)) ? 3000 : false),
  });
  const entities = overview.data?.entities.filter((e) => e.monitored) ?? [];
  const entity = entities.find((e) => e.id === chosen) ?? entities[0] ?? null;
  const running = live(entity?.last_run);

  const query = { legal_entity_id: entity?.id, identification: pill === "all" ? undefined : pill, decision: decision === "all" ? "decided" as const : "pending" as const, page_size: 200 };
  const found = useQuery({
    queryKey: ["notices", "discovery", query, entity?.last_run?.status, entity?.last_run?.results],
    queryFn: () => courtApi.discovery(query), enabled: !!entity,
  });
  // ponytail: counts come from the same response as the rows; the contract gives them per entity, not per pill.
  const counts = found.data?.counts;

  const again = useMutation({
    mutationFn: () => noticesApi.searchEntity(entity!.id),
    onSuccess: (r) => {
      if (!r.started && r.reason) notify(r.reason);
      qc.invalidateQueries({ queryKey: ["notices", "entities-overview"] });
    },
    onError: (e) => notify(e instanceof Error ? e.message : "The search could not be started", "error"),
  });

  async function searchAgain() {
    if (!entity || !overview.data) return;
    const names = new Set([entity.name, ...entity.aliases]).size;
    const searches = Math.ceil(names * entity.pages_per_name);
    const cost = (searches * overview.data.search.price_per_search_inr).toFixed(2);
    const ok = await confirm({
      title: "Search the courts again?",
      message: `Searches every year the court site has, for each of ${names} names. Estimated ${searches} searches, about ₹${cost}.`,
      confirmLabel: "Search again",
    });
    if (ok) again.mutate();
  }

  return (
    <div className="space-y-4">
      <NoticesHeader active="discovery" />
      {!canSee || overview.isLoading ? <SkeletonRows /> : overview.error ? <ErrorState error={overview.error} /> : !entity ? (
        <MessageBar intent="info">No entity is monitored yet. Confirm an entity&apos;s names under Entities to search the courts.</MessageBar>
      ) : (
        <>
          {entities.length > 1 && (
            <Select aria-label="Entity" className="max-w-xs" value={entity.id} onChange={(e) => setChosen(e.target.value)}>
              {entities.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}
            </Select>
          )}
          <RunHeader run={entity.last_run} entity={entity} onAgain={searchAgain} busy={again.isPending} />
          <Card>
            <div className="flex flex-wrap items-center gap-2.5 border-b border-slate-200 px-4 py-3">
              <Seg label="Show" value={pill} onChange={setPill} options={[
                { id: "all", label: "All", count: counts?.total }, { id: "identified", label: "Identified", count: counts?.identified },
                { id: "needs_review", label: "Needs review", count: counts?.needs_review }, { id: "unlikely", label: "Unlikely", count: counts?.unlikely },
              ]} />
              <Seg label="Status" value={decision} onChange={setDecision} options={[
                { id: "all", label: "Pending and decided" }, { id: "pending", label: "Pending only" },
              ]} />
              <span className="ml-auto text-xs text-slate-500">Dates from the court record; &quot;Unavailable&quot; means the record does not have it</span>
            </div>
            {found.isLoading ? <SkeletonRows /> : found.error ? <ErrorState error={found.error} /> : <DiscoveryTable items={found.data?.items ?? []} />}
          </Card>
        </>
      )}
      {dialog}
    </div>
  );
}

export default function DiscoveryPage() {
  return <Suspense fallback={<SkeletonRows />}><Discovery /></Suspense>;
}
