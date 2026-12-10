"use client";

/* Overview of the matter brief. Main column: next hearing, case history (one list), parties, then the decisions and the
   reading kept under a disclosure. Right column: case details, deadlines, a Papers summary, ownership, Legal help.
   The papers, the court record and the orders open in their own tabs; this page only points at them. */

import { useState, type ReactNode } from "react";
import { ChevronRight, SlidersHorizontal } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { courtApi, noticesApi } from "@/lib/endpoints";
import { Button } from "@/components/ui";
import type { CourtParty, NoticeDetail } from "@/lib/types";
import { canDo } from "../shared";
import type { ActionKind } from "./_action-modals";
import { ActionsCard } from "./_actions-card";
import { Card } from "./_card";
import { CaseBasics } from "./_case-basics";
import { KeyDatesTable } from "./_case-overview";
import { CaseHistory } from "./_case-history";
import { DeadlinesPanel } from "./_deadlines-panel";
import { MiniCard } from "./_mini-card";
import { NextHearingCard } from "./_next-hearing";
import { OwnershipPanel } from "./_ownership-panel";
import { ReadingPanel } from "./_reading-panel";

const cap = (s: string) => s[0].toUpperCase() + s.slice(1);
const link = "text-[12px] font-semibold text-brand-600 hover:underline";

/** A grouped-card disclosure: the body is always mounted and opens by animating its grid row from 0fr to 1fr. */
function Disclosure({ title, children }: { title: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="flex min-h-[44px] w-full items-center justify-between gap-2 px-4 text-left text-[13px] font-semibold">
        {title}
        <ChevronRight aria-hidden strokeWidth={1.75} className={`h-4 w-4 text-slate-500 transition-transform duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)] ${open ? "rotate-90" : ""}`} />
      </button>
      <div className={`grid transition-[grid-template-rows] duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)] ${open ? "grid-rows-[1fr]" : "grid-rows-[0fr]"}`}>
        <div className="min-h-0 overflow-hidden" inert={!open}>
          <div className="space-y-3 px-4 pb-4">{children}</div>
        </div>
      </div>
    </section>
  );
}

export function SummaryTab({ notice: n, onChange, onAction, onPapers, onLegal, offering, onOfferDone }: {
  notice: NoticeDetail; onChange: (n: NoticeDetail) => void; onAction: (k: ActionKind) => void;
  /** Open the Papers tab, on one paper (`d:`/`o:` key), or in check mode. */
  onPapers: (opts?: { doc?: string; edit?: boolean }) => void; onCourt?: () => void; onLegal: () => void;
  /** The settlement-offer form is open in the Actions card (from the More menu). */
  offering?: boolean; onOfferDone?: () => void;
}) {
  // Same query keys as the Court tab and the old hearings card, so one fetch serves each.
  const { data: p } = useQuery({ queryKey: ["notice-court", n.id], queryFn: () => courtApi.panel(n.id) });
  const { data: hearings } = useQuery({ queryKey: ["notice-hearings", n.id], queryFn: () => noticesApi.hearings(n.id) });
  const orders = p?.orders ?? [];
  const docs = n.documents.filter((d) => d.role === "original");
  const parties = (p?.values.parties.available ? (p.values.parties.value as CourtParty[] | null) : null) ?? n.parties ?? [];
  const roles = [...new Set(parties.map((x) => x.role))];
  const judge = p?.values.judges.value?.[0] ?? null;
  const downloaded = orders.filter((o) => o.has_file).length;

  return (
    <div className="flex flex-wrap items-start gap-4 text-[13px]">
      <div className="flex min-w-0 flex-[999_1_600px] flex-col gap-3.5">
        <NextHearingCard notice={n} hearings={hearings} judge={judge} />
        <CaseHistory notice={n} panel={p} hearings={hearings} onChange={onChange} onPapers={onPapers} />

        {parties.length > 0 && (
          <Card title="Parties" flush>
            <div className="grid grid-cols-1 gap-px bg-slate-200 sm:grid-cols-2">
              {roles.map((r) => (
                <div key={r} className="flex flex-col gap-1 bg-slate-100 px-4 py-3">
                  <span className="text-[12px] text-slate-500">{cap(r)}</span>
                  <span className="text-[14px] font-semibold">
                    {parties.filter((x) => x.role === r).map((x) => `${x.name}${p?.our_party && x.name === p.our_party ? " (us)" : ""}`).join(", ")}
                  </span>
                </div>
              ))}
            </div>
          </Card>
        )}

        {(n.runs.length > 0 || offering) && <ActionsCard notice={n} onChange={onChange} offering={offering} onOfferDone={onOfferDone} />}

        <Disclosure title="What Aegis read from the papers">
          <ReadingPanel notice={n} edit={false} onEdit={() => onPapers({ edit: true })} onPage={() => onPapers()} onChange={onChange}
            onNotOurs={canDo(n.allowed_actions, "not_ours") ? () => onAction("not_ours") : undefined} />
          <KeyDatesTable dates={n.key_dates} />
        </Disclosure>
      </div>

      <aside aria-label="Case details" className="min-w-0 flex-[1_1_300px] overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
        <h2 className="flex min-h-[48px] items-center gap-2 px-4 text-[14px] font-semibold text-slate-900">
          <span className="grid h-6 w-6 place-items-center rounded-md bg-brand-100 text-brand-700"><SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={2} /></span>
          Case details
        </h2>
        <MiniCard title="Details"><CaseBasics notice={n} onChange={onChange} /></MiniCard>
        <DeadlinesPanel notice={n} onChange={onChange} />
        <MiniCard title="Papers" action={<Button size="md" variant="outline" onClick={() => onPapers()}>Open</Button>}>
          <p className="text-slate-600">
            {docs.length === 0 ? "No paper notice." : `${docs.length} paper notice${docs.length === 1 ? "" : "s"}.`}{" "}
            {orders.length === 0 ? "No court orders yet."
              : `${orders.length} court order${orders.length === 1 ? "" : "s"}, ${downloaded === 0 ? "none" : downloaded} downloaded${downloaded === 0 ? " yet" : ""}.`}
          </p>
        </MiniCard>
        <OwnershipPanel notice={n} onReassign={() => onAction("reassign")} />
        <MiniCard title="Legal help" action={<Button size="md" variant="outline" onClick={onLegal}>{n.legal_requests > 0 ? "Open" : "Ask Legal"}</Button>}>
          <p className="text-slate-600">
            {n.legal_requests > 0
              ? `${n.legal_requests} request${n.legal_requests === 1 ? "" : "s"} sent to Legal for this case.`
              : "None yet. Ask Legal for advice, a drafted reply or someone to attend the hearing."}
          </p>
        </MiniCard>
      </aside>
    </div>
  );
}
