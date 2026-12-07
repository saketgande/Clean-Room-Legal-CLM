"use client";

/* Court record panel (FR-059–FR-065, FR-073, FR-074, FR-076). Every value carries exactly one source label. */

import { Fragment, useEffect, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Section } from "../_tone";
import { ExternalLink, Gavel, RefreshCw } from "lucide-react";
import { courtApi } from "@/lib/endpoints";
import {
  Badge, Button, Card, CardBody, CardHeader, CardTitle, Field, Input, MessageBar, Modal, Spinner,
} from "@/components/ui";
import { useToast } from "@/components/toast";
import type {
  CourtCandidate, CourtHearing, CourtOrder, CourtPanel as Panel, CourtParty, CourtPartyRole, CourtRun, CourtSyncState, CourtValue, NoticeDetail,
} from "@/lib/types";
import { OrderViewerModal, useOrderDocument } from "./_order-documents";
import { COURT_LEVEL_LABEL, canDo, fmtDate, matchMethodText } from "../shared";
import { compareCase } from "./_match-compare";

const HOUR = 3600_000;
const COURT_SRC = "Court record (via eCourtsIndia)";
const fmtTime = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

export function syncText(p: Panel, now = Date.now()): string {
  const c = p.case;
  if (!c || c.sync_state === "not_verified") return "Not verified";
  if (c.sync_state === "failing") return "Check failing";
  const ago = c.last_success_at ? now - new Date(c.last_success_at).getTime() : 0;
  if (c.sync_state === "stale") return `Stale · ${Math.max(1, Math.floor(ago / (24 * HOUR)))} days`;
  return ago < HOUR ? "Synced just now" : ago < 48 * HOUR ? `Synced ${Math.floor(ago / HOUR)} h ago` : `Synced ${Math.floor(ago / (24 * HOUR))} d ago`;
}

const DOT: Record<CourtSyncState, string> = { ok: "bg-success", stale: "bg-warning", failing: "bg-danger", not_verified: "bg-slate-400" };
const FACT_LABEL = { next_hearing_date: "Next hearing", status: "Status", stage: "Stage", order: "Order" } as const;
const SIDE: Record<CourtPartyRole, string> = {
  petitioner: "Petitioner side", complainant: "Petitioner side", applicant: "Petitioner side", appellant: "Petitioner side",
  respondent: "Respondent side", accused: "Respondent side", other: "Other",
};
const SCHEDULE = { daily: "Checked daily", weekly: "Checked weekly", stopped: "Checks stopped" } as const;

/** Placeholders the court feed sends for "nothing": empty, dashes, or a zero (e.g. court number "0"). */
export const isBlank = (x: unknown) =>
  x == null || x === 0 || (typeof x === "string" && /^\s*([—–-]+|0+)?\s*$/.test(x));

const has = (v: CourtValue<unknown> | null | undefined): v is CourtValue<unknown> =>
  !!v && v.available && !isBlank(v.value) && !(Array.isArray(v.value) && v.value.length === 0);

/** "Court name · Tribunal"; just the level when the name is missing, "—" when both are. */
export const courtText = (c: { court_name: string | null; court_level: keyof typeof COURT_LEVEL_LABEL | null }) =>
  [isBlank(c.court_name) ? null : c.court_name, c.court_level && COURT_LEVEL_LABEL[c.court_level]].filter(Boolean).join(" · ") || "—";

function Dot({ state }: { state: CourtSyncState }) {
  return <span className={`inline-block h-2 w-2 shrink-0 rounded-full ${DOT[state]}`} aria-hidden />;
}

/** One value row: the value and (once) where it came from. Missing values never get a row (see the "Not in the court record yet" line). */
function Row({ label, v, text, mono }: { label: string; v: CourtValue<unknown>; text: string; mono?: boolean }) {
  return (
    <div className="flex items-start justify-between gap-3 py-1.5 text-[13px]">
      <dt className="w-32 shrink-0 text-slate-500">{label}</dt>
      <dd className="min-w-0 flex-1">
        <span className={`text-slate-900 ${mono ? "font-mono" : ""}`}>{text}</span>
        <span className="block text-[11px] text-slate-500">{v.label_text}</span>
      </dd>
    </div>
  );
}
const Plain = ({ label, children, mono }: { label: string; children: React.ReactNode; mono?: boolean }) => (
  <div className="flex gap-3 py-1.5 text-[13px]">
    <dt className="w-32 shrink-0 text-slate-500">{label}</dt>
    <dd className={`min-w-0 flex-1 text-slate-900 ${mono ? "font-mono" : ""}`}>{children}</dd>
  </div>
);

/** Overview card: the case in six lines; the whole record lives in the Court case tab. */
export function CourtSummaryCard({ notice, onOpen }: { notice: NoticeDetail; onOpen: () => void }) {
  const { data: p } = useQuery({ queryKey: ["notice-court", notice.id], queryFn: () => courtApi.panel(notice.id) });
  const c = p?.case;
  return (
    <Section title="Court case" tone="info" icon={<Gavel className="h-3.5 w-3.5" />}
      action={c ? <Button size="sm" variant="outline" onClick={onOpen}>Open court case</Button> : undefined}>
      <CardBody className="space-y-1 text-[13px]">
        {!p ? <Spinner /> : !c ? (
          <p className="text-slate-600">
            No court case linked.{" "}
            {canDo(notice.allowed_actions, "link_case") && p.gate.enabled && (
              <Link href={`/notices/${notice.id}?tab=court`} className="text-brand-700 underline">Find the case</Link>
            )}
          </p>
        ) : (
          <>
            <Plain label="CNR" mono>{c.provider_case_id}</Plain>
            <Plain label="Court">{courtText(c)}</Plain>
            <Plain label="Status">{has(p.values.status) ? String(p.values.status.value) : "—"}</Plain>
            <Plain label="Next hearing">{has(p.values.next_hearing_date) ? fmtDate(p.values.next_hearing_date.value as string) : "—"}</Plain>
            <p className="flex items-center gap-1.5 pt-1 text-[12px] text-slate-600">
              <Dot state={c.sync_state} />{syncText(p)} · checked {fmtTime(c.last_checked_at)}
              {p.match.method && ` · ${matchMethodText(p.match.method, p.match.linked_by)}`}
            </p>
          </>
        )}
      </CardBody>
    </Section>
  );
}

const cap = (x: string) => x.charAt(0).toUpperCase() + x.slice(1);
const daysAway = (iso: string) => Math.round((new Date(iso + "T00:00:00").getTime() - new Date(new Date().toDateString()).getTime()) / (24 * HOUR));

/** Candidate cases compared with the notice, one row per detail; used for "needs confirmation" and for a search. */
function Candidates({ notice, items, canLink, busy, onLink, onLeave }: {
  notice: NoticeDetail; items: CourtCandidate[]; canLink: boolean; busy: boolean;
  onLink: (c: CourtCandidate) => void; onLeave?: () => void;
}) {
  return (
    <div className="space-y-3">
      {items.map((c) => (
        <div key={c.id} className="rounded-lg border border-slate-200">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3 py-2">
            <div className="text-[13px]">
              <span className="font-semibold text-slate-900">{[c.case_type, c.case_number].filter(Boolean).join(" ") || c.provider_case_id}</span>
              <span className="text-slate-500"> · {courtText(c)}</span>
              {c.matched_party && <span className="block text-[12px] text-slate-500">Matched on {c.matched_party}{c.similar_name ? " (similar name)" : ""}</span>}
            </div>
            {canLink && <Button size="sm" loading={busy} onClick={() => onLink(c)}>Link this case</Button>}
          </div>
          <table className="w-full text-[12px]">
            <thead><tr className="bg-brand-50 text-left"><th className="px-3 py-1.5 text-[10.5px] font-semibold uppercase tracking-[0.06em] text-brand-700">Detail</th><th className="px-3 py-1.5 text-[10.5px] font-semibold uppercase tracking-[0.06em] text-brand-700">Notice says</th><th className="px-3 py-1.5 text-[10.5px] font-semibold uppercase tracking-[0.06em] text-brand-700">Court record says</th><th /></tr></thead>
            <tbody>
              {compareCase(notice, c).map((r) => (
                <tr key={r.label} className="border-t border-slate-200 transition-colors odd:bg-slate-100 even:bg-slate-50 hover:bg-brand-50">
                  <td className="px-3 py-1 text-slate-600">{r.label}</td>
                  <td className="px-3 py-1 text-slate-900">{r.notice ?? "—"}</td>
                  <td className="px-3 py-1 text-slate-900">{r.record ?? "—"}</td>
                  <td className={`px-3 py-1 text-right font-medium ${r.verdict === "same" ? "text-success" : r.verdict === "differs" ? "text-danger" : "text-slate-500"}`}>
                    {r.verdict === "same" ? "Same" : r.verdict === "differs" ? "Differs" : "Cannot tell"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {canLink && onLeave && <Button variant="outline" size="sm" disabled={busy} onClick={onLeave}>None of these: leave unlinked</Button>}
    </div>
  );
}

export function CourtPanel({ notice }: { notice: NoticeDetail; onChange?: (n: NoticeDetail) => void }) {
  const qc = useQueryClient();
  const { notify } = useToast();
  const key = ["notice-court", notice.id];
  const { data: p, error } = useQuery({ queryKey: key, queryFn: () => courtApi.panel(notice.id) });
  const [run, setRun] = useState<CourtRun | null>(null);
  const [allEntries, setAllEntries] = useState(false);
  const [busy, setBusy] = useState(false);
  const [dialog, setDialog] = useState<"facts" | "history" | null>(null);
  const orderDoc = useOrderDocument(notice.id);
  const [viewing, setViewing] = useState<CourtOrder | null>(null);
  const [found, setFound] = useState<CourtCandidate[]>([]);
  const [q, setQ] = useState({ caseNumber: "", party: "" });
  const refreshAll = () => { qc.invalidateQueries({ queryKey: key }); qc.invalidateQueries({ queryKey: ["notice", notice.id] }); };

  // Poll the run every 3 s until it finishes (FR-063).
  // A run already in progress when the panel loads (last_run) is polled too.
  const cur = run ?? p?.last_run ?? null;
  const runId = cur && cur.status !== "done" && cur.status !== "failed" ? cur.id : null;
  useEffect(() => {
    if (!runId) return;
    const t = setInterval(async () => {
      try {
        const r = await courtApi.run(notice.id, runId);
        setRun(r);
        if (r.status === "done" || r.status === "failed") refreshAll();
      } catch { /* next tick retries */ }
    }, 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, notice.id]);

  const refresh = async () => {
    setBusy(true);
    try {
      const r = await courtApi.refresh(notice.id);
      if (r.run) setRun(r.run); else notify(r.message, "info");
      refreshAll();
    } catch (e) { notify(e instanceof Error ? e.message : "Could not refresh", "error"); refreshAll(); }
    finally { setBusy(false); }
  };
  const act = async (fn: () => Promise<Panel>) => {
    setBusy(true);
    try { qc.setQueryData(key, await fn()); setFound([]); refreshAll(); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not save", "error"); }
    finally { setBusy(false); }
  };
  const search = async () => {
    setBusy(true);
    try {
      const list = await courtApi.search(notice.id, { case_number: q.caseNumber.trim() || null, party_name: q.party.trim() || null });
      setFound(list);
      if (list.length === 0) notify("No matching case found", "info");
    } catch (e) { notify(e instanceof Error ? e.message : "Search failed", "error"); }
    finally { setBusy(false); }
  };

  if (error) return <Card><CardBody><MessageBar intent="error">Could not load the court record.</MessageBar></CardBody></Card>;
  if (!p) return <Card><CardBody><Spinner /></CardBody></Card>;

  const canLink = canDo(notice.allowed_actions, "link_case");
  const canRefresh = canDo(notice.allowed_actions, "refresh_court");
  const canFacts = canDo(notice.allowed_actions, "enter_court_facts");
  const c = p.case;
  const filed = notice.key_dates?.find((k) => k.key === "case_filed")?.value ?? null;
  const v = p.values;
  const running = !!runId;
  // Only a run seen in progress this session reports an outcome; an old finished last_run stays quiet.
  const outcome = !run ? null : run.status === "failed" || run.result === "failed"
    ? `Failed: ${run.error_message ?? "the court record could not be checked"}`
    : run.status === "done" ? (run.result === "updated" ? "Updated" : "No changes") : null;

  // Fields the record lacks collapse into one line instead of repeating "not available" per row.
  const valueRows: { label: string; v: CourtValue<unknown> | null; text: (x: never) => string }[] = [
    { label: "Last hearing", v: v.last_hearing_date, text: fmtDate as never },
    { label: "Decision date", v: v.decision_date, text: fmtDate as never },
    { label: "Disposal", v: v.disposal_type, text: String as never },
    { label: "Service status", v: v.service_details, text: ((l: string[]) => l.join("; ")) as never },
  ];
  const missing = [
    ...(has(v.status) ? [] : ["Status"]), ...(has(v.next_hearing_date) ? [] : ["Next hearing"]),
    ...valueRows.filter((r) => r.v && !has(r.v)).map((r) => r.label),
    ...(has(v.parties) ? [] : ["Parties"]), ...(has(v.advocates) ? [] : ["Advocates"]),
  ];
  const parties = has(v.parties) ? (v.parties.value as CourtParty[]) : [];
  const ours = (p.our_party ?? notice.legal_entity?.name)?.toLowerCase();
  const isUs = (name: string) => !!ours && (p.our_party ? name.toLowerCase() === ours : name.toLowerCase().includes(ours));
  const left = parties.filter((x) => SIDE[x.role] === "Petitioner side");
  const right = parties.filter((x) => SIDE[x.role] !== "Petitioner side");
  const nextHearing = has(v.next_hearing_date) ? (v.next_hearing_date.value as string) : null;
  const nextPurpose = p.hearings.find((h) => h.date === nextHearing)?.purpose ?? null;
  const away = nextHearing ? daysAway(nextHearing) : null;
  const facts = p.manual_facts.filter((f) => !f.replaced_at);
  const pending = p.candidates.filter((x) => x.status === "pending");
  const candidates = found.length ? found : p.match.state === "needs_confirmation" ? pending : [];

  // Hearings and orders as one list, newest first; an order carries the deadline Aegis read from it.
  const entries = [
    ...p.hearings.map((h, i) => ({ id: `h${i}`, date: h.date as string | null, h, o: null as CourtOrder | null })),
    ...p.orders.map((o) => ({ id: o.id, date: o.order_date, h: null as CourtHearing | null, o })),
  ].sort((a, b) => (b.date ?? "").localeCompare(a.date ?? ""));
  const shown = allEntries ? entries : entries.slice(0, 6);
  const title = c ? [c.case_type, c.case_number].filter(Boolean).join(" ") || c.provider_case_id : "Court record";

  return (
    <div className="space-y-4">
      {orderDoc.dialog}
      <OrderViewerModal noticeId={notice.id} order={viewing} onClose={() => setViewing(null)} />
      {!p.gate.enabled && <MessageBar intent="warning">Court data is switched off. Values show as Not verified.</MessageBar>}

      {candidates.length > 0 && (
        <Card>
          <CardHeader><CardTitle>{found.length ? "Cases found" : "Is this the right case?"}</CardTitle></CardHeader>
          <CardBody className="space-y-2">
            <p className="text-[12px] text-slate-500">Compared with what the notice says. A blank side is &ldquo;cannot tell&rdquo;, not a mismatch.</p>
            <Candidates notice={notice} items={candidates} canLink={canLink} busy={busy}
              onLink={(x) => act(() => courtApi.link(notice.id, x.id))}
              onLeave={found.length ? undefined : () => act(() => courtApi.leaveUnlinked(notice.id))} />
          </CardBody>
        </Card>
      )}

      {!c ? (
        <Card>
          <CardHeader><CardTitle>Court record</CardTitle></CardHeader>
          <CardBody className="space-y-3 text-[13px]">
            <p className="font-medium text-slate-900">No court case linked</p>
            {p.match.reason && <p className="text-slate-600">{p.match.reason}</p>}
            {canLink && p.gate.enabled && (
              <div className="flex flex-wrap items-end gap-2">
                <Field label="Case number"><Input value={q.caseNumber} onChange={(e) => setQ({ ...q, caseNumber: e.target.value })} /></Field>
                <Field label="Party name"><Input value={q.party} onChange={(e) => setQ({ ...q, party: e.target.value })} /></Field>
                <Button variant="outline" loading={busy} disabled={!q.caseNumber.trim() && q.party.trim().length < 2} onClick={search}>Search the court records</Button>
              </div>
            )}
          </CardBody>
        </Card>
      ) : (
        <>
          <Card>
            <CardHeader>
              <div>
                <CardTitle>{title}</CardTitle>
                <p className="text-[12px] text-slate-500">The court&apos;s own record of this case. The paper you received is under &ldquo;Notice document&rdquo;.</p>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <span className="flex items-center gap-1.5 text-[12px] text-slate-700"><Dot state={c.sync_state} />{syncText(p)}</span>
                {!p.refresh.allowed && p.refresh.next_allowed_at && (
                  <span className="text-[12px] text-slate-500">Available again at {hhmm(p.refresh.next_allowed_at)}</span>
                )}
                {running && <span className="text-[12px] text-slate-500">Checking the court record…</span>}
                {outcome && !running && <span className="text-[12px] text-slate-700">{outcome}</span>}
                {canRefresh && (
                  <Button size="sm" variant="outline" loading={busy || running} disabled={!p.refresh.allowed || running} onClick={refresh}>
                    <RefreshCw className="h-3.5 w-3.5" /> Refresh now
                  </Button>
                )}
                <a href={p.official_portal_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-[12px] text-brand-700 underline">
                  Official portal <ExternalLink className="h-3 w-3" />
                </a>
              </div>
            </CardHeader>
            <div className="grid grid-cols-1 border-b border-slate-200 sm:grid-cols-2 lg:grid-cols-4">
              <div className="space-y-1 p-4">
                <div className="text-[12px] text-slate-500">Next hearing</div>
                <div className="text-lg font-semibold text-slate-900">{nextHearing ? fmtDate(nextHearing) : "—"}</div>
                {nextHearing && <div className="text-[12px] text-slate-500">{[nextPurpose, away != null ? (away === 0 ? "today" : away > 0 ? `${away} days away` : `${-away} days ago`) : null].filter(Boolean).join(" · ")}</div>}
              </div>
              <div className="space-y-1 p-4">
                <div className="text-[12px] text-slate-500">Status</div>
                <div className="text-[13px] font-semibold text-slate-900">{has(v.status) ? String(v.status.value) : "—"}</div>
                {has(v.stage) && <div className="text-[12px] text-slate-500">Stage: {String(v.stage.value)}</div>}
              </div>
              <div className="space-y-1 p-4">
                <div className="text-[12px] text-slate-500">Court</div>
                <div className="text-[13px] text-slate-900">{courtText(c)}</div>
                {(has(v.judges) || has(v.court_number)) && (
                  <div className="text-[12px] text-slate-500">{[has(v.court_number) ? `Court ${String(v.court_number.value)}` : null, has(v.judges) ? (v.judges.value as string[]).join("; ") : null].filter(Boolean).join(" · ")}</div>
                )}
              </div>
              <div className="space-y-1 p-4">
                <div className="text-[12px] text-slate-500">Filed</div>
                <div className="text-[13px] text-slate-900">{filed ? fmtDate(filed) : (c.filing_year ?? "—")}</div>
                <div className="font-mono text-[12px] text-slate-500">CNR {c.provider_case_id}</div>
              </div>
            </div>
            <p className="px-4 py-2 text-[11px] text-slate-500">
              {COURT_SRC} · checked {fmtTime(c.last_checked_at)} · {SCHEDULE[c.check_frequency]} · {p.refresh.remaining_this_hour} refreshes left this hour
              {p.match.method && ` · ${matchMethodText(p.match.method, p.match.linked_by)}`}
            </p>
            {parties.length > 0 && (
              <div className="grid grid-cols-1 items-start gap-3 border-t border-slate-200 p-4 sm:grid-cols-[1fr_auto_1fr]">
                {[left, right].map((side, i) => (
                  <Fragment key={i}>
                    {i === 1 && <div className="hidden pt-5 text-center text-slate-400 sm:block">v.</div>}
                    <div>
                      <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{side[0] ? cap(side[0].role) : i === 0 ? "Petitioner side" : "Respondent side"}</div>
                      {side.length === 0 ? <p className="text-[13px] text-slate-400">—</p> : side.map((x, j) => (
                        <p key={j} className="mt-1 flex flex-wrap items-center gap-2 text-[13px] font-semibold text-slate-900">
                          {x.name}{isUs(x.name) && <Badge tone="violet">Us</Badge>}
                        </p>
                      ))}
                    </div>
                  </Fragment>
                ))}
              </div>
            )}
            {has(v.advocates) && <p className="border-t border-slate-200 px-4 py-2 text-[12px] text-slate-600">Advocates: {(v.advocates.value as string[]).join("; ")}</p>}
            {valueRows.some((r) => has(r.v)) && (
              <dl className="divide-y divide-slate-200 border-t border-slate-200 px-4">
                {valueRows.filter((r) => has(r.v)).map((r) => <Row key={r.label} label={r.label} v={r.v!} text={r.text(r.v!.value as never)} />)}
              </dl>
            )}
            {missing.length > 0 && <p className="border-t border-slate-200 px-4 py-2 text-[12px] italic text-slate-500">Not in the court record yet: {missing.join(", ")}.</p>}
          </Card>

          <div className="flex flex-wrap items-start gap-4">
            <Card className="min-w-0" style={{ flex: "999 1 460px" }}>
              <CardHeader><CardTitle>Hearings and orders</CardTitle><span className="text-[12px] text-slate-500">Newest first</span></CardHeader>
              <CardBody>
                {entries.length === 0 ? <p className="text-[13px] text-slate-500">No hearings or orders on record.</p> : (
                  <>
                    <ol className="space-y-4">
                      {shown.map((e) => {
                        const dl = e.o ? notice.deadlines.find((d) => d.court_order_id === e.o!.id && d.state === "active") : null;
                        return (
                          <li key={e.id} className="text-[13px]">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-semibold text-slate-900">{e.date ? fmtDate(e.date) : "No date"}</span>
                              {e.h && e.date === nextHearing && <Badge tone="violet">Next</Badge>}
                              <span className="text-slate-600">{e.h ? [e.h.purpose, e.h.judge].filter(Boolean).join(" · ") : `${cap(e.o!.kind)} order${e.o!.description ? ` · ${e.o!.description}` : ""}`}</span>
                            </div>
                            {e.o && (
                              <p className="mt-1 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-[12px] text-slate-600">
                                {dl ? <>Aegis read it: <Badge tone="blue">Deadline found</Badge> added as a deadline ({fmtDate(dl.due_date)}).</>
                                  : e.o.deadline_state === "read" ? <Badge tone="blue">Deadline found</Badge>
                                  : e.o.deadline_state === "none_found" ? "Aegis read it: no deadline in it"
                                  : e.o.text_state === "unavailable" || e.o.deadline_state === "no_text" ? "Text not available" : "Aegis has not read it yet"}
                                {" "}
                                <button className="text-brand-700 underline" disabled={orderDoc.busyId !== null}
                                  onClick={async () => { const o = await orderDoc.open(e.o!); if (o) setViewing(o); }}>
                                  {orderDoc.busyId === e.o.id ? "Downloading from the court…" : "Open order"}
                                </button>
                              </p>
                            )}
                          </li>
                        );
                      })}
                    </ol>
                    {entries.length > 6 && !allEntries && (
                      <button className="mt-3 text-[12px] text-brand-700 underline" onClick={() => setAllEntries(true)}>Show all</button>
                    )}
                  </>
                )}
              </CardBody>
            </Card>

            <div className="min-w-0 space-y-4" style={{ flex: "1 1 320px" }}>
              <Card>
                <CardHeader>
                  <CardTitle>Latest changes</CardTitle>
                  <button className="text-[12px] text-brand-700 underline" onClick={() => setDialog("history")}>Full history</button>
                </CardHeader>
                <CardBody>
                  {p.recent_changes.length === 0 ? <p className="text-[13px] text-slate-500">No changes since it was linked.</p> : (
                    <ul className="space-y-1 text-[12px]">
                      {p.recent_changes.slice(0, 5).map((ch) => (
                        <li key={ch.id}>{ch.field}: {String(ch.old_value ?? "—")} → {String(ch.new_value ?? "—")}
                          <span className="text-slate-500"> · {fmtTime(ch.fetched_at)}</span></li>
                      ))}
                    </ul>
                  )}
                </CardBody>
              </Card>
              {(canFacts || canLink) && (
                <Card>
                  <CardBody className="space-y-2">
                    <p className="text-[13px] font-medium text-slate-900">Court record wrong or late?</p>
                    <p className="text-[12px] text-slate-500">Enter the correct hearing date or status by hand. It is marked &ldquo;Entered by you&rdquo; until the court record catches up.</p>
                    <div className="flex flex-wrap gap-2">
                      {canFacts && <Button size="sm" variant="outline" onClick={() => setDialog("facts")}>Enter a correction</Button>}
                      {canLink && <Button size="sm" variant="ghost" disabled={busy} onClick={() => act(() => courtApi.unlink(notice.id))}>Unlink this case</Button>}
                    </div>
                  </CardBody>
                </Card>
              )}
            </div>
          </div>
        </>
      )}

      {facts.length > 0 && (
        <Card>
          <CardHeader><CardTitle>Entered by hand</CardTitle></CardHeader>
          <CardBody>
            <ul className="space-y-1 text-[13px]">
              {facts.map((f) => (
                <li key={f.id}>{FACT_LABEL[f.field]}: {typeof f.value === "string" ? f.value : JSON.stringify(f.value)}
                  <span className="text-[12px] text-slate-500"> · Entered by {f.entered_by.name}</span></li>
              ))}
            </ul>
          </CardBody>
        </Card>
      )}

      <FactsModal open={dialog === "facts"} onClose={() => setDialog(null)} noticeId={notice.id}
        onSaved={(next) => { qc.setQueryData(key, next); refreshAll(); setDialog(null); }} />
      <HistoryModal open={dialog === "history"} onClose={() => setDialog(null)} noticeId={notice.id} />
    </div>
  );
}

function FactsModal({ open, onClose, noticeId, onSaved }: { open: boolean; onClose: () => void; noticeId: string; onSaved: (p: Panel) => void }) {
  const { notify } = useToast();
  const [date, setDate] = useState("");
  const [status, setStatus] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      onSaved(await courtApi.enterFacts(noticeId, {
        next_hearing_date: date || null, status: status.trim() || null,
        order: note.trim() && date ? { order_date: date, description: note.trim() } : null,
      }));
      notify("Facts saved", "success");
    } catch (e) { notify(e instanceof Error ? e.message : "Could not save", "error"); }
    finally { setBusy(false); }
  };
  return (
    <Modal open={open} onClose={onClose} title="Enter court facts"
      footer={<><Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button loading={busy} disabled={!date && !status.trim()} onClick={save}>Save</Button></>}>
      <div className="space-y-3">
        <p className="text-[12px] text-slate-500">Shown as &quot;Entered by you&quot; until the court record confirms it.</p>
        <Field label="Next hearing date"><Input type="date" value={date} onChange={(e) => setDate(e.target.value)} /></Field>
        <Field label="Status"><Input value={status} onChange={(e) => setStatus(e.target.value)} /></Field>
        <Field label="Note (recorded as an order on the date above)"><Input value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}

function HistoryModal({ open, onClose, noticeId }: { open: boolean; onClose: () => void; noticeId: string }) {
  const { data } = useQuery({ queryKey: ["notice-court-history", noticeId], queryFn: () => courtApi.history(noticeId), enabled: open });
  return (
    <Modal open={open} onClose={onClose} title="Full history" size="lg">
      {!data ? <Spinner /> : (
        <div className="space-y-4 text-[12px]">
          <section>
            <h4 className="font-semibold text-slate-700">Checks ({data.total_runs})</h4>
            <ul className="space-y-1">
              {data.runs.map((r) => (
                <li key={r.id}>{fmtTime(r.queued_at)} · {r.trigger} · {r.result ?? r.status}
                  {r.error_message && <span className="text-danger"> · {r.error_message}</span>}</li>
              ))}
            </ul>
          </section>
          <section>
            <h4 className="font-semibold text-slate-700">Changes ({data.total_changes})</h4>
            <ul className="space-y-1">
              {data.changes.map((ch) => (
                <li key={ch.id}>{fmtTime(ch.fetched_at)} · {ch.field}: {String(ch.old_value ?? "—")} → {String(ch.new_value ?? "—")}</li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </Modal>
  );
}
