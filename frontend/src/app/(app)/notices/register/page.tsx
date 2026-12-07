"use client";

/* Retired register (Addendum A3): Confirmed cases lists every notice, so old links land there. */

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { SkeletonRows } from "@/components/ui";
import { registerTarget } from "../_links";

function Redirect() {
  const router = useRouter();
  const target = registerTarget(new URLSearchParams(useSearchParams().toString()));
  useEffect(() => { router.replace(target); }, [router, target]);
  return <SkeletonRows />;
}

export default function NoticesRegisterRedirect() {
  return <Suspense fallback={<SkeletonRows />}><Redirect /></Suspense>;
}
