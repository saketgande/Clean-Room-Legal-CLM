"use client";

/* Case file (A4.3, matter brief): one header card (facts strip + intake bar), then five tabs: overview, papers, court record, activity, legal help. The server decides what is allowed (`allowed_actions`, `workflow.now`). */

import { use, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { courtApi, noticesApi } from "@/lib/endpoints";
import { useAuth } from "@/lib/auth";
import { can } from "@/lib/intake";
import { Breadcrumbs, CenterSpinner, LoadError, NotFound, useConfirm } from "@/components/ui";
import { useToast } from "@/components/toast";
import type { NoticeDetail, NoticeNowAction } from "@/lib/types";
import { SlidingTabs } from "../_apple";
import { ActionBar } from "./_action-bar";
import { ActionModal, type ActionKind } from "./_action-modals";
import { IntakeBar } from "./_intake-bar";
import { CourtPanel } from "./_court-panel";
import { NoticeHeader } from "./_header";
import { LegalRequestsTab } from "./_legal-requests-tab";
import { PapersTab } from "./_papers-tab";
import { SummaryTab } from "./_summary-tab";
import { Timeline } from "./_timeline";
import { caseUrl, resolveTab, type TabId } from "./_tabs";

export default function NoticeDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const qc = useQueryClient();
  const router = useRouter();
  const search = useSearchParams();
  const { user } = useAuth();
  const { notify } = useToast();
  const [kind, setKind] = useState<ActionKind | null>(null);
  const [offering, setOffering] = useState(false);
  const { confirm, dialog } = useConfirm();
  const { data: n, isLoading, error, refetch } = useQuery({ queryKey: ["notice", id], queryFn: () => noticesApi.get(id) });
  // Same key as the Overview and the Court tab, so one fetch serves all three.
  const { data: panel } = useQuery({ queryKey: ["notice-court", id], queryFn: () => courtApi.panel(id) });
  const update = (next: NoticeDetail) => { qc.setQueryData(["notice", id], next); qc.invalidateQueries({ queryKey: ["notices"] }); };

  // A merged paper notice's id returns its case file: show it under the case file's own address.
  useEffect(() => {
    if (n && n.id !== id) router.replace(`/notices/${n.id}${search.toString() ? `?${search.toString()}` : ""}`);
  }, [n, id, router, search]);

  const tab = resolveTab(search.get("tab"));
  const edit = search.get("edit") === "1" && tab === "papers";
  const doc = search.get("doc");
  const go = (t: TabId, opts: { edit?: boolean; doc?: string } = {}) => router.replace(caseUrl(id, t, opts));

  if (isLoading) return <CenterSpinner label="Loading notice" />;
  if (error) return <LoadError error={error} what="this notice" onRetry={() => refetch()} />;
  if (!n) return <NotFound title="Notice not found" backHref="/notices" backLabel="Back to notices" />;

  const acknowledge = async () => {
    try { update(await noticesApi.acknowledge(n.id)); notify("Acknowledged", "success"); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not acknowledge", "error"); }
  };

  const toggleHold = async () => {
    const on = !n.legal_hold;
    if (!(await confirm({
      title: on ? "Place on legal hold?" : "Release legal hold?",
      message: on
        ? "While on hold, this notice and its documents cannot be deleted or purged, even after it is closed. The hold is recorded in the audit log."
        : "The notice and its documents can be deleted or purged again under the normal retention rules. The release is recorded in the audit log.",
      confirmLabel: on ? "Place on hold" : "Release hold", tone: "primary",
    }))) return;
    try { update(await noticesApi.legalHold(n.id, on)); notify(on ? "Placed on legal hold" : "Legal hold released", "success"); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not change the legal hold", "error"); }
  };

  // The tracker's one button: some steps are a place on this page, the rest are the page's own dialogs.
  const onAction = (a: NoticeNowAction) => {
    if (a === "review") go("papers", { edit: true });
    else if (a === "open_court") go("court");
    else if (a === "acknowledge") void acknowledge();
    else if (a === "reassign" || a === "mark_sent" || a === "record_response" || a === "close") setKind(a);
  };

  return (
    <div className="flex flex-col gap-3.5 text-[13px]">
      {dialog}
      <Breadcrumbs items={[{ label: "My week", href: "/notices/desk" }, { label: n.ref }]} />
      <NoticeHeader notice={n} panel={panel} onChange={update}
        actions={
          <ActionBar allowed={n.allowed_actions} onPick={setKind} onAcknowledge={acknowledge} onAskLegal={() => go("legal")}
            legalHold={n.legal_hold} onLegalHold={toggleHold}
            onSettlementOffer={() => { setOffering(true); if (tab !== "summary") go("summary"); }} />}
        intake={<IntakeBar notice={n} isAdmin={can(user, "admin_panel:access")} onChange={update} onAction={onAction} onReload={() => refetch()} />} />

      <SlidingTabs label="Case sections" value={tab} onChange={go}
        items={[
          { id: "summary", label: "Overview" }, { id: "papers", label: "Papers" }, { id: "court", label: "Court record" },
          { id: "activity", label: "Activity", count: n.events.length }, { id: "legal", label: "Legal help", count: n.legal_requests || undefined },
        ]} />

      {/* key={tab}: each tab remounts, so its content cross-fades in instead of snapping. */}
      <div key={tab} className="flex animate-[na-fade_0.3s_ease-out] flex-col gap-3.5">
        {tab === "summary" && (
          <SummaryTab notice={n} onChange={update} onAction={setKind} onLegal={() => go("legal")}
            onPapers={(o) => go("papers", o)} offering={offering} onOfferDone={() => setOffering(false)} />
        )}
        {tab === "papers" && (
          <PapersTab notice={n} edit={edit} selected={doc} onSelect={(k) => go("papers", { doc: k })}
            onEdit={(on) => go("papers", { edit: on, doc: doc ?? undefined })} onChange={update} onAction={setKind} />
        )}
        {tab === "court" && <CourtPanel notice={n} onChange={update} />}
        {tab === "activity" && <Timeline events={n.events} />}
        {tab === "legal" && <LegalRequestsTab notice={n} onFiled={() => { void refetch(); }} />}
      </div>

      <ActionModal kind={kind} notice={n} onClose={() => setKind(null)} onChange={update} />
    </div>
  );
}
