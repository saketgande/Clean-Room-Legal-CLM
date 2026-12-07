"use client";

/* Landing: old /notices?… links are sent on; a viewer who sees every notice and has no monitored entity starts at Entities,
   a can-see-all viewer who owns no open case starts at Portfolio, a department viewer who owns none at My department,
   everyone else at My desk. */

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { LoadError, SkeletonRows } from "@/components/ui";
import { legacyTarget } from "./_links";

function Landing() {
  const router = useRouter();
  const legacy = legacyTarget(new URLSearchParams(useSearchParams().toString()));
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary, enabled: !legacy });
  const seeAll = !!summary.data?.viewer.can_see_all;
  const entities = useQuery({ queryKey: ["notices", "entities-overview"], queryFn: noticesApi.entities, enabled: seeAll });

  const ready = !legacy && !!summary.data && (!seeAll || !!entities.data);
  const mine = useQuery({ queryKey: ["notices", "mine-open"], queryFn: () => noticesApi.cases({ mine: true, state: "active", page_size: 1 }), enabled: ready });
  const dept = useQuery({ queryKey: ["notices", "department"], queryFn: noticesApi.department, enabled: ready, retry: false });

  let target: string | null = legacy;
  if (!target && ready && seeAll && !entities.data!.entities.some((e) => e.monitored)) target = "/notices/entities";
  // Wait for both lookups; a failed one counts as "no" so landing never hangs on the department call.
  if (!target && ready && !mine.isLoading && !dept.isLoading) {
    const none = (mine.data?.total ?? 1) === 0;
    const isDept = !!dept.data && (dept.data.cases.length > 0 || dept.data.actions.length > 0);
    target = none && seeAll ? "/notices/portfolio" : none && isDept ? "/notices/department" : "/notices/desk";
  }
  useEffect(() => { if (target) router.replace(target); }, [target, router]);

  if (summary.isError) return <LoadError error={summary.error} what="notices" onRetry={() => summary.refetch()} />;
  return <SkeletonRows />;
}

export default function NoticesLandingPage() {
  return <Suspense fallback={<SkeletonRows />}><Landing /></Suspense>;
}
