"use client";

import { Button } from "@/components/ui";
import { Chip } from "../_tone";
import { MiniCard } from "./_mini-card";
import { fmtDateTime } from "@/lib/utils";
import type { NoticeDetail } from "@/lib/types";
import { canDo, waitingText } from "../shared";

const PICKED: Record<string, string> = {
  rotation: "picked by rotation", team_lead: "the team lead", default_team: "default team",
  default_team_lead: "default team lead", none: "not routed",
};
const initials = (name: string) => name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();

export function OwnershipPanel({ notice: n, onReassign }: { notice: NoticeDetail; onReassign: () => void }) {
  const { ack, routing } = n;
  const waiting = waitingText(n.waiting_minutes);
  const limit = ack.limit_minutes ? waitingText(ack.limit_minutes) : null;
  return (
    <MiniCard title="Ownership"
      action={canDo(n.allowed_actions, "reassign") ? <Button size="md" variant="outline" onClick={onReassign}>Reassign</Button> : undefined}>
      <div className="space-y-3">
        <div className="flex items-center gap-3">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-brand-50 text-[11px] font-semibold text-brand-700" aria-hidden>
            {n.owner ? initials(n.owner.name) : "?"}
          </span>
          <div className="min-w-0 flex-1">
            <p className="font-medium text-slate-900">{n.owner?.name ?? "Unassigned"}</p>
            <p className="text-[12px] text-slate-500">Owner{routing.via ? ` · ${PICKED[routing.via]}` : ""}</p>
          </div>
          {!n.owner
            ? <Chip tone="slate" className="shrink-0">No owner yet</Chip>
            : ack.acknowledged_at
            ? <Chip tone="success" className="shrink-0">Acknowledged {fmtDateTime(ack.acknowledged_at)}</Chip>
            : <Chip tone="warning" className="shrink-0">Not acknowledged{waiting ? ` · ${waiting}` : ""}</Chip>}
        </div>
        {limit && n.owner && !ack.acknowledged_at && (
          <p className="text-[12px] text-slate-600">The team lead is the backup: takes over if not acknowledged in {limit}.</p>
        )}
        <p className="text-slate-600">
          <span className="text-slate-500">Team</span> {n.team?.name ?? "—"}
          {routing.rule && <> · <span className="text-slate-500">rule</span> &ldquo;{routing.rule.name}&rdquo;</>}
        </p>
      </div>
    </MiniCard>
  );
}
