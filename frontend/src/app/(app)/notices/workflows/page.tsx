"use client";

/* The old Active workflows board is now My desk; old links and notifications keep their query string. */

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { SkeletonRows } from "@/components/ui";

function Redirect() {
  const router = useRouter();
  const qs = useSearchParams().toString();
  useEffect(() => { router.replace(`/notices/desk${qs ? `?${qs}` : ""}`); }, [router, qs]);
  return <SkeletonRows />;
}

export default function WorkflowsRedirectPage() {
  return <Suspense fallback={<SkeletonRows />}><Redirect /></Suspense>;
}
