"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { useToast } from "@/components/toast";
import { Badge, Button, Card, CardHeader, CardTitle, Input, MessageBar, Spinner } from "@/components/ui";
import type { AliasKind, AliasSuggestion, NoticeEntitiesOverview, NoticeEntity } from "@/lib/types";

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();
const hasName = (list: string[], n: string) => list.some((x) => same(x, n));

const KIND_LABEL: Record<AliasKind | "legal_name" | "confirmed", string> = {
  legal_name: "Legal name", confirmed: "Confirmed", court_record: "Court records", spelling: "Spelling",
  abbreviation: "Abbreviation", short_form: "Short form", former_name: "Former name", too_broad: "Too broad",
};
const kindTone = (k: keyof typeof KIND_LABEL) => (k === "too_broad" ? "amber" : k === "confirmed" ? "slate" : "violet");

interface Row { name: string; kind: keyof typeof KIND_LABEL; note: string | null }

/** The names to search for one entity. Mounted with key=entity.id so drafts never leak between entities. */
export function EntityDetail({ entity, search, canUpdate }: {
  entity: NoticeEntity; search: NoticeEntitiesOverview["search"]; canUpdate: boolean;
}) {
  const router = useRouter();
  const qc = useQueryClient();
  const { notify } = useToast();
  const confirmed = entity.aliases.filter((a) => !same(a, entity.name));
  const [rows, setRows] = useState<Row[]>(() => confirmed.map((name) => ({ name, kind: "confirmed", note: "Confirmed before" })));
  const [ticked, setTicked] = useState<string[]>(confirmed);
  const [extra, setExtra] = useState("");
  const [line, setLine] = useState<string | null>(null);
  const fail = (e: Error) => notify(e.message, "error");

  const suggest = useMutation({
    mutationFn: () => noticesApi.searchNames.suggest(entity.id),
    onSuccess: (r) => {
      const fresh: AliasSuggestion[] = r.suggestions.filter((s) => !hasName(rows.map((x) => x.name), s.name) && !same(s.name, entity.name));
      setRows((cur) => [...cur, ...fresh.map((s) => ({ name: s.name, kind: s.kind, note: s.note }))]);
      setTicked((t) => [...t, ...fresh.filter((s) => s.preselected).map((s) => s.name)]);
      setLine(r.ai_available ? null : r.ai_message ?? "AI suggestions are not available right now.");
    },
    onError: fail,
  });
  const confirm = useMutation({
    mutationFn: async () => {
      await noticesApi.searchNames.save(entity.id, ticked);
      return noticesApi.searchEntity(entity.id);
    },
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["notices"] });
      if (r.started) router.push(`/notices/discovery?entity=${entity.id}`);
      else setLine(r.reason ?? "The court search did not start. Your names are saved.");
    },
    onError: fail,
  });

  const addExtra = () => {
    const n = extra.trim();
    setExtra("");
    if (!n || same(n, entity.name)) return;
    if (!hasName(rows.map((r) => r.name), n)) setRows((cur) => [...cur, { name: n, kind: "spelling", note: "Added by you" }]);
    setTicked((t) => (hasName(t, n) ? t : [...t, n]));
  };
  const toggle = (n: string) => setTicked((t) => (hasName(t, n) ? t.filter((x) => !same(x, n)) : [...t, n]));

  // The legal name is always searched, so it counts toward the estimate.
  const names = ticked.length + 1;
  const searches = Math.ceil(names * entity.pages_per_name);
  const price = Math.ceil(searches * search.price_per_search_inr);

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{entity.name}</CardTitle>
          <div className="text-[12px] text-slate-500">Matches our legal entity on file{entity.added_by ? ` · added by ${entity.added_by.name}` : ""}</div>
        </div>
        {canUpdate && (
          <Button size="sm" variant="outline" disabled={suggest.isPending} onClick={() => suggest.mutate()}>
            {suggest.isPending ? <Spinner /> : null}Find more names
          </Button>
        )}
      </CardHeader>
      <div className="flex items-center gap-3 border-b border-slate-200 bg-slate-50 px-5 py-2.5">
        <span className="grow text-[11px] font-semibold uppercase tracking-wide text-slate-500">Names to search · tick the ones that are really this entity</span>
        <span className="text-[12px] text-slate-500">{names} of {rows.length + 1} selected</span>
      </div>
      <label className="flex items-start gap-3 border-b border-slate-200 px-5 py-3">
        <input type="checkbox" className="mt-0.5" checked disabled aria-label={entity.name} />
        <span className="min-w-0 flex-1">
          <span className="block font-medium text-slate-900">{entity.name}</span>
          <span className="block text-[12px] text-slate-500">Registered name</span>
        </span>
        <Badge tone="violet">{KIND_LABEL.legal_name}</Badge>
      </label>
      {rows.map((r) => (
        <label key={r.name} className="flex items-start gap-3 border-b border-slate-200 px-5 py-3">
          <input type="checkbox" className="mt-0.5" checked={hasName(ticked, r.name)} disabled={!canUpdate} onChange={() => toggle(r.name)} aria-label={r.name} />
          <span className="min-w-0 flex-1">
            <span className="block font-medium text-slate-900">{r.name}</span>
            {r.note && <span className="block text-[12px] text-slate-500">{r.note}</span>}
          </span>
          <Badge tone={kindTone(r.kind)}>{KIND_LABEL[r.kind]}</Badge>
        </label>
      ))}
      {canUpdate && (
        <div className="flex gap-2 border-b border-slate-200 px-5 py-2.5">
          <Input className="max-w-sm" value={extra} onChange={(e) => setExtra(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addExtra(); } }}
            placeholder="Add another name" aria-label="Add another name" />
          <Button variant="outline" disabled={!extra.trim()} onClick={addExtra}>Add</Button>
        </div>
      )}
      <div className="space-y-2 rounded-b-xl bg-slate-50 px-5 py-3">
        {line && <MessageBar intent="info">{line}</MessageBar>}
        {!search.on && <MessageBar intent="warning">{search.reason ?? "Court search is switched off."}</MessageBar>}
        <div className="flex flex-wrap items-center gap-3">
          <span className="grow text-[12px] text-slate-600">
            Searches every year the court site has, for each name. Estimated {searches} searches, about ₹{price}.
          </span>
          {canUpdate && (
            <Button disabled={!search.on || confirm.isPending} onClick={() => confirm.mutate()}>
              {confirm.isPending ? <Spinner /> : null}Confirm names and search courts
            </Button>
          )}
        </div>
      </div>
    </Card>
  );
}
