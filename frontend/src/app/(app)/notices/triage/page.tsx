"use client";

/* Retired page (Addendum A3): kept so old links land somewhere useful. */

import { useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { SkeletonRows } from "@/components/ui";
import { triageTarget } from "../_links";

export default function NoticesTriageRedirect() {
  const router = useRouter();
  const queue = useSearchParams().get("queue");
  useEffect(() => { router.replace(triageTarget(queue)); }, [router, queue]);
  return <SkeletonRows />;
}
