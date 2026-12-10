"use client";

/* One found case for a person to decide: score, the reasons, and the court record beside it. */

import { useEffect, useState } from "react";
import { AlertCircle, Check, Minus } from "lucide-react";
import { Button, Card, CardHeader, CardTitle, Input } from "@/components/ui";
import type { IdentifiedCase, ThresholdPair } from "@/lib/types";
import { reviewKeyAction } from "./_keys";
import { IDENTIFICATION_CLASS, IDENTIFICATION_LABEL, dateOrUnavailable, fmtDate, ourSide } from "../shared";

const Row = ({ icon, text }: { icon: React.ReactNode; text: string }) => (
  <div className="flex items-start gap-2 py-1 text-[13px] text-slate-700">{icon}<span>{text}</span></div>
);
const Kbd = ({ children }: { children: React.ReactNode }) => (
  <kbd className="ml-1 rounded border border-slate-300 bg-slate-100 px-1 font-mono text-[11px] text-slate-600">{children}</kbd>
);
const Label = ({ children }: { children: React.ReactNode }) => (
  <div className="mb-1 mt-3 text-[11px] font-semibold uppercase tracking-wide text-slate-500">{children}</div>
);

export function ReviewCase({ c, thresholds, busy, onDecide, onMove }: {
  c: IdentifiedCase; thresholds: ThresholdPair; busy: boolean;
  onDecide: (kind: "confirm" | "reject", reason: string) => void;
  onMove?: (dir: 1 | -1) => void;
}) {
  const [reason, setReason] = useState("");
  const open = c.status === "pending";
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const a = reviewKeyAction(e, busy);
      if (!a) return;
      if (a === "next" || a === "prev") onMove?.(a === "next" ? 1 : -1);
      else if (open) onDecide(a, reason);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, open, reason, onDecide, onMove]);
  const good = c.evidence.filter((e) => e.weight > 0);
  const doubts = c.evidence.filter((e) => e.weight < 0);
  const decided = c.status !== "pending";
  const pct = Math.round(c.score * 100);
  const retrieved = new Date(c.retrieved_at).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

  return (
    <div className="flex flex-wrap items-start gap-4">
      <Card className="min-w-0 flex-[999_1_520px]">
        <CardHeader>
          <div className="min-w-0">
            <CardTitle className="text-[15px]">{c.title}</CardTitle>
            <div className="font-mono text-[12px] text-slate-500">{[c.case_number, c.provider_case_id].filter(Boolean).join(" · ")}</div>
          </div>
          <span className={`rounded-full px-2 py-0.5 text-[12px] font-medium ${IDENTIFICATION_CLASS[c.identification]}`}>
            {IDENTIFICATION_LABEL[c.identification]} · {c.score.toFixed(2)}
          </span>
        </CardHeader>
        <div className="space-y-1.5 px-5 py-3">
          <div className="h-1.5 overflow-hidden rounded-full bg-slate-200" aria-hidden>
            <div className="h-full bg-warning" style={{ width: `${pct}%` }} />
          </div>
          <div className="flex flex-wrap justify-between gap-2 text-[12px] text-slate-500">
            <span>Below {thresholds.review_min.toFixed(2)}: unlikely</span>
            <span>{thresholds.review_min.toFixed(2)} to {thresholds.auto_min.toFixed(2)}: a person decides</span>
            <span>{thresholds.auto_min.toFixed(2)} and above: identified automatically</span>
          </div>
        </div>
        <div className="px-5 pb-3">
          <Label>Why it may be ours</Label>
          {good.length === 0 && <div className="text-[13px] text-slate-500">Nothing in the record points to us.</div>}
          {good.map((e, i) => <Row key={i} icon={<Check className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden />} text={e.detail} />)}
          <Label>Why Aegis is unsure</Label>
          {c.uncertainties.length + doubts.length === 0 && <div className="text-[13px] text-slate-500">Nothing in particular.</div>}
          {[...c.uncertainties, ...doubts.map((e) => e.detail)].map((t, i) => (
            <Row key={i} icon={<AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden />} text={t} />
          ))}
          {c.missing.length > 0 && <Label>Missing</Label>}
          {c.missing.map((t, i) => <Row key={i} icon={<Minus className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" aria-hidden />} text={t} />)}
          <div className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-500">Aegis&apos;s reading</div>
            <div className="text-[13px] text-slate-700">{c.ai_explanation ?? "Aegis has not explained this one yet."}</div>
          </div>
        </div>
        <div className="sticky bottom-0 flex flex-wrap items-center gap-2 rounded-b-xl border-t border-slate-200 bg-slate-50 px-5 py-3">
          {decided ? (
            <span className="text-[13px] text-slate-600">
              {c.status === "confirmed" ? "Confirmed" : "Marked not ours"}
              {c.decided_by_user ? ` by ${c.decided_by_user.name}` : c.decided_by === "auto" ? " automatically" : ""}
              {c.decision_reason ? `: ${c.decision_reason}` : ""}
            </span>
          ) : (
            <>
              <Input aria-label="Reason (optional)" placeholder="Reason (optional)" className="min-w-[200px] flex-1" value={reason} onChange={(e) => setReason(e.target.value)} />
              <Button variant="outline" disabled={busy} onClick={() => onDecide("reject", reason)}>Not ours <Kbd>N</Kbd></Button>
              <Button loading={busy} onClick={() => onDecide("confirm", reason)}>Confirm, it is ours <Kbd>C</Kbd></Button>
              <div className="basis-full text-[12px] text-slate-500">
                Confirming starts this case&apos;s workflow; your decision is kept in the audit trail. <Kbd>J</Kbd> next · <Kbd>K</Kbd> previous
              </div>
            </>
          )}
        </div>
      </Card>

      <Card className="min-w-0 flex-[1_1_340px]">
        <CardHeader>
          <CardTitle>Court record</CardTitle>
          <span className="text-[12px] text-slate-500">eCourtsIndia · retrieved {retrieved}</span>
        </CardHeader>
        <dl className="grid grid-cols-[120px_minmax(0,1fr)] gap-x-3 gap-y-2 px-5 py-3 text-[13px]">
          <dt className="text-slate-500">Court</dt><dd>{c.court_name ?? "Unavailable"}</dd>
          {c.parties.map((p, i) => (
            <div key={i} className="contents">
              <dt className="text-slate-500">{p.role.replace(/_/g, " ").replace(/^./, (m) => m.toUpperCase())}</dt>
              <dd>{p.name === c.matched_party ? <span className="rounded bg-brand-50 px-1 text-brand-700">{p.name}</span> : p.name}</dd>
            </div>
          ))}
          <dt className="text-slate-500">Our side</dt><dd>{ourSide(c)}</dd>
          <dt className="text-slate-500">Case filed</dt><dd>{c.filing_date ? fmtDate(c.filing_date) : "Unavailable"}</dd>
          <dt className="text-slate-500">Next hearing</dt><dd>{dateOrUnavailable(c.next_hearing_date)}</dd>
          <dt className="text-slate-500">Decided</dt><dd>{dateOrUnavailable(c.decision_date)}</dd>
          <dt className="text-slate-500">Status</dt><dd>{c.case_status ?? "Unavailable"}</dd>
        </dl>
      </Card>
    </div>
  );
}
