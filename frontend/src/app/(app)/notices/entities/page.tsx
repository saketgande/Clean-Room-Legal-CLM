"use client";

import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { EmptyState, ErrorState, SkeletonRows } from "@/components/ui";
import { NoticesHeader } from "../_header";
import { AddEntity, EntityList } from "./_entity-list";
import { EntityDetail } from "./_entity-detail";

function EntitiesPage() {
  const router = useRouter();
  const preselect = useSearchParams().get("entity");
  const [selectedId, setSelectedId] = useState<string | null>(preselect);
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const viewer = summary.data?.viewer;
  const canSee = !!viewer?.can_see_all;
  // Distinct key: the header already caches the parties list under ["notices", "entities"].
  const overview = useQuery({ queryKey: ["notices", "entities-overview"], queryFn: noticesApi.entities, enabled: canSee });

  useEffect(() => { if (viewer && !viewer.can_see_all) router.replace("/notices/workflows"); }, [viewer, router]);

  const entities = overview.data?.entities ?? [];
  const selected = entities.find((e) => e.id === selectedId) ?? entities[0] ?? null;

  return (
    <div className="space-y-4">
      <NoticesHeader active="entities" />
      {!canSee || overview.isLoading ? <SkeletonRows /> : overview.error ? <ErrorState error={overview.error} /> : (
        <div className="flex flex-wrap items-start gap-4">
          <EntityList entities={entities} selectedId={selected?.id ?? null} onSelect={setSelectedId} />
          <div className="flex min-w-0 flex-[999_1_560px] flex-col gap-4">
            {viewer?.can_update && <AddEntity onPicked={setSelectedId} />}
            {selected && overview.data && viewer ? (
              <EntityDetail key={selected.id} entity={selected} search={overview.data.search} canUpdate={viewer.can_update} />
            ) : <EmptyState title="No entities yet" description="Add the first company or person to monitor above." />}
          </div>
        </div>
      )}
    </div>
  );
}

export default function NoticeEntitiesPage() {
  return <Suspense fallback={<SkeletonRows />}><EntitiesPage /></Suspense>;
}
