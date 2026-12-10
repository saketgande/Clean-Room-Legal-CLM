"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { useToast } from "@/components/toast";
import { Button, Card, CardHeader, CardTitle, Input } from "@/components/ui";
import { fmtRelative } from "@/lib/utils";
import type { NoticeEntity } from "@/lib/types";

/** Left column: the monitored entities with their counts. */
export function EntityList({ entities, selectedId, onSelect }: {
  entities: NoticeEntity[]; selectedId: string | null; onSelect: (id: string) => void;
}) {
  return (
    <Card className="min-w-0 flex-1 basis-[280px] overflow-hidden md:max-w-[320px]">
      <CardHeader><CardTitle>Monitored entities</CardTitle></CardHeader>
      <ul>
        {entities.map((e) => (
          <li key={e.id}>
            <button
              type="button"
              onClick={() => onSelect(e.id)}
              aria-current={e.id === selectedId}
              className={`block w-full border-b border-slate-200 px-4 py-3 text-left hover:bg-slate-50 ${e.id === selectedId ? "bg-brand-50" : ""}`}
            >
              <span className="block font-semibold text-slate-900">{e.name}</span>
              <span className="block text-[12px] text-slate-500">
                {e.aliases.length} names · {e.cases} cases · {e.to_review} to review
                {e.last_run?.finished_at ? ` | searched ${fmtRelative(e.last_run.finished_at)}` : ""}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** Find the entity first; create it only when it is new. */
export function AddEntity({ onPicked }: { onPicked: (id: string) => void }) {
  const qc = useQueryClient();
  const { notify } = useToast();
  const [name, setName] = useState("");
  const [missing, setMissing] = useState<string | null>(null);
  const fail = (e: Error) => notify(e.message, "error");
  const done = (id: string) => {
    qc.invalidateQueries({ queryKey: ["notices"] });
    onPicked(id); setName(""); setMissing(null);
  };

  const find = useMutation({
    mutationFn: () => noticesApi.searchNames.resolve(name.trim()),
    onSuccess: (r) => (r.entity ? done(r.entity.id) : setMissing(name.trim())),
    onError: fail,
  });
  const create = useMutation({
    mutationFn: (n: string) => noticesApi.searchNames.createEntity(n),
    onSuccess: (e) => done(e.id),
    onError: fail,
  });

  return (
    <Card className="px-5 py-4">
      <label htmlFor="notice-entity-q" className="text-[13px] font-medium text-slate-700">Add a company or person to monitor</label>
      <form className="mt-1.5 flex gap-2" onSubmit={(ev) => { ev.preventDefault(); if (name.trim()) find.mutate(); }}>
        <Input id="notice-entity-q" value={name} onChange={(ev) => { setName(ev.target.value); setMissing(null); }} />
        <Button type="submit" className="shrink-0 whitespace-nowrap" disabled={!name.trim() || find.isPending}>Find names</Button>
      </form>
      <p className="mt-1.5 text-[12px] text-slate-500">
        Aegis looks for the other names this entity appears under in court records. Nothing is searched in the courts until you confirm the names.
      </p>
      {missing && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-[13px] text-slate-600">
          <span>No entity called &quot;{missing}&quot;.</span>
          <Button size="sm" variant="outline" disabled={create.isPending} onClick={() => create.mutate(missing)}>
            Add it as a new legal entity
          </Button>
        </div>
      )}
    </Card>
  );
}
