"use client";

/* Retired page (Addendum A2): checking what Aegis read now lives inside the case. */

import { use, useEffect } from "react";
import { useRouter } from "next/navigation";
import { SkeletonRows } from "@/components/ui";

export default function Redirect({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  useEffect(() => { router.replace(`/notices/${id}?tab=document&edit=1`); }, [router, id]);
  return <SkeletonRows />;
}
