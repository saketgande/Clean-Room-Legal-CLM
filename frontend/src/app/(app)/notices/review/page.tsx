"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { courtApi, noticesApi } from "@/lib/endpoints";
import { Button, Card, CardHeader, CardTitle, EmptyState, ErrorState, SkeletonRows, Table, TD, TH, THead, TR } from "@/components/ui";
import type { IdentifiedCase } from "@/lib/types";
import { UNAVAILABLE, dateOrUnavailable } from "../shared";
import { useToast } from "@/components/toast";
import { NoticesHeader } from "../_header";
import { ReviewCase } from "./_review-case";

type Sort = { key: "score" | "filed"; asc: boolean };
/** Sorted copy; a case with no filing date goes last either way. */
export function sortQueue(items: IdentifiedCase[], sort: Sort): IdentifiedCase[] {
  const v = (c: IdentifiedCase) => (sort.key === "score" ? c.score : c.filing_date);
  return [...items].sort((a, b) => {
    const x = v(a), y = v(b);
    if (x === y) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (x < y ? -1 : 1) * (sort.asc ? 1 : -1);
  });
}

/** All waiting cases at once, one line each, so a reviewer sees the size and shape of the queue before deciding. */
function QueueTable({ items, onOpen }: { items: IdentifiedCase[]; onOpen: (id: string) => void }) {
  const [sort, setSort] = useState<Sort>({ key: "score", asc: false });
  const flip = (key: Sort["key"]) => setSort((s) => ({ key, asc: s.key === key ? !s.asc : key === "filed" }));
  const arrow = (key: Sort["key"]) => (sort.key === key ? (sort.asc ? " ↑" : " ↓") : "");
  return (
    <Card className="overflow-hidden">
      <Table className="table-fixed">
        <THead>
          <tr>
            <TH className="w-[80px]" aria-sort={sort.key === "score" ? (sort.asc ? "ascending" : "descending") : "none"}>
              <button type="button" className="uppercase hover:text-slate-900" onClick={() => flip("score")}>Score{arrow("score")}</button>
            </TH>
            <TH className="w-[30%]">Case</TH>
            <TH>Matched name</TH>
            <TH className="w-[16%]">Court</TH>
            <TH className="w-[110px]" aria-sort={sort.key === "filed" ? (sort.asc ? "ascending" : "descending") : "none"}>
              <button type="button" className="uppercase hover:text-slate-900" onClick={() => flip("filed")}>Filed{arrow("filed")}</button>
            </TH>
            <TH className="w-[24%]">Why Aegis is unsure</TH>
          </tr>
        </THead>
        <tbody>
          {sortQueue(items, sort).map((c) => {
            const doubt = c.uncertainties[0] ?? c.evidence.find((e) => e.weight < 0)?.detail ?? "—";
            return (
              <TR key={c.id} className="cursor-pointer" onClick={() => onOpen(c.id)}>
                <TD className="font-semibold tabular-nums text-warning">{c.score.toFixed(2)}</TD>
                <TD className="truncate" title={c.title}>
                  <button type="button" className="font-medium text-slate-900 hover:underline" onClick={(e) => { e.stopPropagation(); onOpen(c.id); }}>{c.title}</button>
                </TD>
                <TD className="truncate">{c.matched_party ?? c.matched_aliases[0] ?? UNAVAILABLE}</TD>
                <TD className="truncate" title={c.court_name ?? undefined}>{c.court_name ?? UNAVAILABLE}</TD>
                <TD className="whitespace-nowrap">{dateOrUnavailable(c.filing_date)}</TD>
                <TD className="truncate" title={doubt}>{doubt}</TD>
              </TR>
            );
          })}
        </tbody>
      </Table>
    </Card>
  );
}

function ReviewPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const { notify } = useToast();
  const wanted = useSearchParams().get("candidate");

  const queue = useQuery({
    queryKey: ["notices", "review-queue"],
    queryFn: () => courtApi.discovery({ identification: "needs_review", decision: "pending", page_size: 200 }),
  });
  const paper = useQuery({ queryKey: ["notices", "paper-match"], queryFn: () => noticesApi.list({ tab: "confirm_match" }) });
  const items = queue.data?.items ?? [];
  const inQueue = items.findIndex((i) => i.id === wanted);
  const one = useQuery({
    queryKey: ["notices", "discovery-case", wanted],
    queryFn: () => courtApi.discoveryCase(wanted as string),
    enabled: !!wanted && inQueue < 0 && queue.isSuccess,
  });
  const idx = wanted ? inQueue : -1;
  const current = idx >= 0 ? items[idx] : wanted ? one.data : undefined;

  const move = (d: 1 | -1) => { if (idx >= 0 && items[idx + d]) go(items[idx + d].id); };
  const go = (id: string | undefined) => router.replace(id ? `/notices/review?candidate=${id}` : "/notices/review");
  const decide = useMutation<unknown, unknown, { kind: "confirm" | "reject"; reason: string }>({
    mutationFn: ({ kind, reason }) => {
      const body = { reason: reason.trim() || null };
      return kind === "confirm" ? courtApi.confirmCase(current!.id, body) : courtApi.rejectCase(current!.id, body);
    },
    onSuccess: async (_r, v) => {
      const next = items[idx + 1] ?? items.filter((i) => i.id !== current?.id)[0];
      notify(v.kind === "confirm" ? "Confirmed. The case's workflow has started." : "Marked as not ours.", "success");
      await qc.invalidateQueries({ queryKey: ["notices"] });
      go(next?.id);
    },
    // A 409 means someone else decided first; its message says what happened.
    onError: (e: unknown) => notify(e instanceof Error ? e.message : "Could not save the decision.", "error"),
  });

  const n = items.length;
  return (
    <div className="space-y-4">
      <NoticesHeader active="review" />
      {queue.isLoading ? <SkeletonRows /> : queue.error ? <ErrorState error={queue.error} /> : (
        <>
          {!wanted && n > 0 ? (
            <div className="space-y-2">
              <p className="text-[13px] text-slate-600">
                <span className="font-semibold text-slate-900">{n} found {n === 1 ? "case needs" : "cases need"} a person to decide.</span>{" "}
                Open one to see the evidence and decide; then <kbd>C</kbd> it is ours, <kbd>N</kbd> not ours, <kbd>J</kbd>/<kbd>K</kbd> next and previous.
              </p>
              <QueueTable items={items} onOpen={go} />
            </div>
          ) : current ? (
            <div className="flex flex-wrap items-start gap-4">
              {n > 0 && (
                <Card className="max-h-[70vh] min-w-0 flex-[1_1_240px] overflow-y-auto lg:max-w-[280px]">
                  <CardHeader><CardTitle>To review ({n})</CardTitle></CardHeader>
                  <ul className="divide-y divide-slate-200">
                    {items.map((i) => (
                      <li key={i.id}>
                        <button
                          type="button" onClick={() => go(i.id)} aria-current={i.id === current.id}
                          className={`block w-full px-4 py-2.5 text-left text-[13px] hover:bg-slate-50 ${i.id === current.id ? "bg-brand-50" : ""}`}
                        >
                          <div className="truncate font-medium text-slate-900">{i.title}</div>
                          <div className="truncate text-[12px] text-slate-500">{i.legal_entity?.name} · {i.score.toFixed(2)}</div>
                        </button>
                      </li>
                    ))}
                  </ul>
                </Card>
              )}
              <div className="min-w-0 flex-[999_1_560px] space-y-3">
                <div className="flex flex-wrap items-center gap-3 text-[13px]">
                  <Button variant="ghost" size="sm" onClick={() => go(undefined)}>← All {n} in a table</Button>
                  <span className="font-semibold text-slate-900">
                    {idx >= 0 ? `Case ${idx + 1} of ${n} to review` : "Case"}
                  </span>
                  {current.legal_entity && <span className="text-slate-500"> · {current.legal_entity.name}</span>}
                </div>
                <ReviewCase
                  key={current.id} c={current} thresholds={queue.data!.thresholds} busy={decide.isPending}
                  onDecide={(kind, reason) => decide.mutate({ kind, reason })} onMove={move}
                />
              </div>
            </div>
          ) : wanted && one.isLoading ? <SkeletonRows /> : wanted && one.error ? <ErrorState error={one.error} /> : (
            <EmptyState title="Nothing to review" description="Found cases that need a person to decide will appear here." />
          )}
          {(paper.data?.items.length ?? 0) > 0 && (
            <Card>
              <CardHeader><CardTitle>Paper notices to match</CardTitle></CardHeader>
              <ul className="divide-y divide-slate-200">
                {paper.data!.items.map((r) => (
                  <li key={r.id}>
                    <Link href={`/notices/${r.id}?tab=court`} className="flex items-center justify-between gap-3 px-5 py-2.5 text-[13px] hover:bg-slate-50">
                      <span className="font-medium text-slate-900">{r.subject ?? r.ref}</span>
                      <span className="text-slate-500">{r.ref} · Confirm the court match</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </>
      )}
    </div>
  );
}

export default function NoticesReviewPage() {
  return <Suspense fallback={<SkeletonRows />}><ReviewPage /></Suspense>;
}
