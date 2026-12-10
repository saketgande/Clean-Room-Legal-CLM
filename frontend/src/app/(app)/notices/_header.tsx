"use client";

/* Header, the two-space nav and the two modals shared by every Notices screen. */

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Plus, Upload } from "lucide-react";
import { noticesApi, partiesApi } from "@/lib/endpoints";
import { Button, MessageBar } from "@/components/ui";
import { UploadModal } from "./_upload-modal";
import { OutgoingModal } from "./_outgoing-modal";

export type NoticesNavTab = "desk" | "cases" | "entities" | "discovery" | "review" | "fix" | "portfolio" | "department";

/** `active` names the page; the sidebar's Notices section does the navigating, so the header only titles the page. */
export function NoticesHeader({ active: _active }: { active: NoticesNavTab }) {
  const [uploading, setUploading] = useState(false);
  const [outgoing, setOutgoing] = useState(false);
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const entities = useQuery({ queryKey: ["notices", "entities"], queryFn: () => partiesApi.entities() });
  const categories = useQuery({ queryKey: ["notices", "categories"], queryFn: noticesApi.categories });
  const viewer = summary.data?.viewer;

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="min-w-0">
          <h1 className="text-[22px] font-bold leading-tight tracking-[-0.02em] text-slate-900">Notices</h1>
          <p className="mt-0.5 max-w-[70ch] truncate text-[13px] text-slate-500">Court cases and legal notices for the companies we monitor, and what each one needs from you.</p>
        </div>
        {viewer?.can_create && (
          <div className="flex items-center gap-2">
            <Button size="lg" variant="outline" className="!h-9 !rounded-lg !px-3 !font-medium" onClick={() => setOutgoing(true)}><Plus className="h-4 w-4" strokeWidth={2} aria-hidden />Record a notice we sent</Button>
            <Button size="lg" variant="secondary" className="!h-9 !rounded-lg !px-3 !font-medium" onClick={() => setUploading(true)}><Upload className="h-4 w-4" strokeWidth={2} aria-hidden />Upload a paper notice</Button>
          </div>
        )}
      </div>
      <UploadModal open={uploading} onClose={() => setUploading(false)} />
      <OutgoingModal open={outgoing} onClose={() => setOutgoing(false)} entities={entities.data ?? []} categories={categories.data ?? []} />
    </>
  );
}

export function StaleBar({ count, isAdmin }: { count: number; isAdmin: boolean }) {
  if (count <= 0) return null;
  return (
    <MessageBar intent="warning">
      {count} court {count === 1 ? "case" : "cases"} couldn&apos;t be refreshed recently, so their hearing dates may be out of date.
      {isAdmin && <> <Link href="/admin" className="font-medium underline">View court data</Link></>}
    </MessageBar>
  );
}
