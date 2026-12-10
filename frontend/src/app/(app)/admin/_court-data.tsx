"use client";

/** Admin → Notices → Court data: sync switch, spend, health, provider, entity names, budget and schedule. */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { SecHead } from "./_admin-kit";
import {
  Badge, Button, Card, CardBody, CardHeader, CardTitle, CenterSpinner, ErrorState, Field, Input, MessageBar,
  Table, TD, TH, THead, TR,
} from "@/components/ui";
import { useToast } from "@/components/toast";
import { courtApi, noticeAdminApi } from "@/lib/endpoints";
import { fmtDateTime } from "@/lib/utils";
import type { CourtAdminOverview, CourtProviderStatus } from "@/lib/types";

const inr = (n: number) => `₹${n.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
const KEY = ["court-admin"];

export function CourtDataTab() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: KEY, queryFn: noticeAdminApi.courtOverview });
  if (isLoading) return <CenterSpinner />;
  if (error || !data) return <ErrorState error={error} />;
  const set = (o: CourtAdminOverview) => qc.setQueryData(KEY, o);
  const { gate, spend, health, schedule } = data;

  return (
    <div className="space-y-6">
      <SecHead title="Court data" desc="Court records pulled from the data provider, what it costs, and how healthy the sync is." />
      {!gate.enabled && gate.environment === "production" && (
        <MessageBar intent="warning">Court sync is off in production until eCourtsIndia&apos;s written terms are received.</MessageBar>
      )}
      {gate.warning && <MessageBar intent="warning">{gate.warning}</MessageBar>}

      <Card>
        <CardHeader><CardTitle>Spend this month</CardTitle></CardHeader>
        <CardBody className="space-y-3">
          <p className="text-[13px]">
            {inr(spend.total_inr)} spent{spend.budget_inr != null ? ` of ${inr(spend.budget_inr)} budget` : " (no budget set)"}
          </p>
          {spend.pct_of_budget != null && (
            <div className="h-2 w-full overflow-hidden rounded bg-slate-200" role="progressbar" aria-valuenow={Math.round(spend.pct_of_budget)} aria-valuemin={0} aria-valuemax={100}>
              <div className={`h-full ${spend.pct_of_budget >= 100 ? "bg-danger" : spend.pct_of_budget >= 80 ? "bg-warning" : "bg-brand-600"}`} style={{ width: `${Math.min(100, spend.pct_of_budget)}%` }} />
            </div>
          )}
          <Table>
            <THead><TR><TH>Purpose</TH><TH>Calls</TH><TH>Each</TH><TH>Cost</TH></TR></THead>
            <tbody>{spend.by_purpose.map((p) => (
              <TR key={p.purpose}>
                <TD>{p.purpose.replace(/_/g, " ")}</TD><TD>{p.calls}</TD>
                <TD>{p.calls ? inr(p.cost_inr / p.calls) : "—"}</TD><TD>{inr(p.cost_inr)}</TD>
              </TR>
            ))}</tbody>
          </Table>
        </CardBody>
      </Card>

      <Card>
        <CardHeader><CardTitle>Sync health</CardTitle></CardHeader>
        <CardBody>
          <div className="flex flex-wrap gap-2">
            <Badge tone="green">{health.ok} up to date</Badge>
            <Badge tone="amber">{health.stale} stale</Badge>
            <Badge tone="amber">{health.not_verified} not verified</Badge>
            <Badge tone="red">{health.failing} failing</Badge>
            <Badge tone="slate">{health.stopped} stopped</Badge>
            <Badge tone="blue">{health.total} linked cases</Badge>
          </div>
          <RefreshStale health={health} enabled={gate.enabled} onQueued={() => qc.invalidateQueries({ queryKey: KEY })} />
        </CardBody>
      </Card>

      <ProviderCard provider={data.provider} onChecked={(p) => set({ ...data, provider: p })} />

      <Card>
        <CardHeader><CardTitle>Legal entity names</CardTitle></CardHeader>
        <CardBody className="space-y-2">
          <p className="text-[12px] text-slate-500">The names we search court records under. Edit them on the Entities &amp; counterparties tab.</p>
          {data.aliases.length === 0 ? <p className="text-[13px] text-slate-500">No legal entities yet.</p> : (
            <ul className="space-y-1 text-[13px]">{data.aliases.map((a) => (
              <li key={a.legal_entity_id}><span className="font-medium">{a.name}</span>{" "}
                <span className="text-slate-500">{a.aliases.length ? a.aliases.join(", ") : "no other names"}</span></li>
            ))}</ul>
          )}
        </CardBody>
      </Card>

      <IdentificationCard />

      <BudgetForm data={data} onSaved={set} />

      <Card>
        <CardHeader><CardTitle>Schedule</CardTitle></CardHeader>
        <CardBody className="space-y-3 text-[13px] text-slate-600">
          <ScheduleForm data={data} onSaved={set} />
          <p>Daily check at {schedule.sync_time_ist} IST, weekly check {schedule.weekly_when}. New cases are looked for at {schedule.discovery_time_ist} IST.</p>
          <p>A case is stale after {schedule.stale_days.daily} days (daily) or {schedule.stale_days.weekly} days (weekly), and not verified after {schedule.failures_before_not_verified} failed tries.</p>
        </CardBody>
      </Card>
    </div>
  );
}

/** One press queues a paid check for every case the stale banner counts. The cost is shown and confirmed first, in
    the page (the viewer shows no confirm dialogs). */
function RefreshStale({ health, enabled, onQueued }: { health: CourtAdminOverview["health"]; enabled: boolean; onQueued: () => void }) {
  const { notify } = useToast();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!health.refreshable) return <p className="mt-3 text-[12px] text-slate-500">No case needs a fresh check right now.</p>;
  async function go() {
    setBusy(true);
    try {
      const r = await noticeAdminApi.refreshStale();
      notify(r.queued ? `Checking ${r.queued} ${r.queued === 1 ? "case" : "cases"} now` : "Those cases are already being checked", "success");
      setAsking(false);
      onQueued();
    } catch (e) { notify(e instanceof Error ? e.message : "Could not start the checks", "error"); }
    finally { setBusy(false); }
  }
  return (
    <div className="mt-3 space-y-2">
      <p className="text-[13px]">{health.refreshable} {health.refreshable === 1 ? "case needs" : "cases need"} a fresh check. Refreshing {health.refreshable === 1 ? "it" : "them"} costs about {inr(health.refresh_estimate_inr)}, more if new court orders are found.</p>
      {asking ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={go} loading={busy}>Yes, refresh {health.refreshable} for about {inr(health.refresh_estimate_inr)}</Button>
          <Button size="sm" variant="outline" onClick={() => setAsking(false)} disabled={busy}>Cancel</Button>
        </div>
      ) : (
        <Button size="sm" variant="outline" onClick={() => setAsking(true)} disabled={!enabled}>Refresh stale cases</Button>
      )}
    </div>
  );
}

/** How often cases are checked. Saved with the budget; the sync reads it on its next daily run. */
function ScheduleForm({ data, onSaved }: { data: CourtAdminOverview; onSaved: (o: CourtAdminOverview) => void }) {
  const { notify } = useToast();
  const s = data.settings;
  const [auto, setAuto] = useState(s.auto_checks);
  const [every, setEvery] = useState(String(s.check_every_days));
  const [soon, setSoon] = useState(String(s.daily_window_days));
  const [busy, setBusy] = useState(false);
  const ok = (v: string) => Number.isInteger(Number(v)) && Number(v) >= 1 && Number(v) <= 30;
  const dirty = auto !== s.auto_checks || Number(every) !== s.check_every_days || Number(soon) !== s.daily_window_days;
  async function save() {
    setBusy(true);
    try {
      onSaved(await noticeAdminApi.updateCourtSettings({ auto_checks: auto, check_every_days: Number(every), daily_window_days: Number(soon) }));
      notify("Schedule saved", "success");
    } catch (e) { notify(e instanceof Error ? e.message : "Save failed", "error"); }
    finally { setBusy(false); }
  }
  return (
    <div className="space-y-3 rounded-lg border border-slate-200 p-3">
      <label className="flex items-center gap-2 font-medium text-slate-900" htmlFor="court-auto">
        <input id="court-auto" type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
        Check cases automatically
      </label>
      {!auto && <p className="text-[12px] text-slate-500">Paused: cases are only checked when someone presses Refresh. Their dates will go stale.</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Check quiet cases every (days)" hint="Cases with no hearing or deadline coming up."><Input type="number" min={1} max={30} value={every} onChange={(e) => setEvery(e.target.value)} disabled={!auto} /></Field>
        <Field label="Check daily when a hearing or deadline is within (days)"><Input type="number" min={1} max={30} value={soon} onChange={(e) => setSoon(e.target.value)} disabled={!auto} /></Field>
      </div>
      <div className="flex justify-end"><Button size="sm" onClick={save} loading={busy} disabled={!dirty || !ok(every) || !ok(soon)}>Save schedule</Button></div>
    </div>
  );
}

function ProviderCard({ provider, onChecked }: { provider: CourtProviderStatus; onChecked: (p: CourtProviderStatus) => void }) {
  const { notify } = useToast();
  const [busy, setBusy] = useState(false);
  async function check() {
    setBusy(true);
    try { onChecked(await noticeAdminApi.providerCheck()); notify("Provider checked", "success"); }
    catch (e) { notify(e instanceof Error ? e.message : "Check failed", "error"); }
    finally { setBusy(false); }
  }
  const key = !provider.configured ? "No key set" : provider.key_valid === false ? "Key rejected" : provider.key_valid ? "Key valid" : "Not checked yet";
  return (
    <Card>
      <CardHeader>
        <CardTitle>Data provider</CardTitle>
        <Button size="sm" variant="outline" onClick={check} loading={busy}>Check provider</Button>
      </CardHeader>
      <CardBody className="space-y-1 text-[13px]">
        <p><Badge tone={provider.key_valid ? "green" : provider.configured ? "red" : "slate"}>{key}</Badge></p>
        <p className="text-slate-500">Last checked: {provider.last_checked_at ? fmtDateTime(provider.last_checked_at) : "never"}</p>
        {provider.out_of_credits_since && <p className="text-danger">Out of credits since {fmtDateTime(provider.out_of_credits_since)}</p>}
        {provider.last_error_code && <p className="text-slate-500">Last error: {provider.last_error_code}</p>}
      </CardBody>
    </Card>
  );
}

function BudgetForm({ data, onSaved }: { data: CourtAdminOverview; onSaved: (o: CourtAdminOverview) => void }) {
  const { notify } = useToast();
  const s = data.settings;
  const [budget, setBudget] = useState(s.monthly_budget_inr != null ? String(s.monthly_budget_inr) : "");
  const [t1, setT1] = useState(String(s.alert_thresholds_pct[0] ?? 80));
  const [t2, setT2] = useState(String(s.alert_thresholds_pct[1] ?? 100));
  const [busy, setBusy] = useState(false);
  const ts = [Number(t1), Number(t2)];
  const bad = (budget !== "" && !(Number(budget) >= 0)) || ts.some((n) => !(n > 0 && n <= 100)) || ts[0] >= ts[1];

  async function save() {
    setBusy(true);
    try {
      onSaved(await noticeAdminApi.updateCourtSettings({ monthly_budget_inr: budget === "" ? null : Number(budget), alert_thresholds_pct: ts }));
      notify("Saved", "success");
    } catch (e) { notify(e instanceof Error ? e.message : "Save failed", "error"); }
    finally { setBusy(false); }
  }
  return (
    <Card>
      <CardHeader><CardTitle>Budget and alerts</CardTitle></CardHeader>
      <CardBody className="space-y-3">
        <div className="grid grid-cols-3 gap-3">
          <Field label="Monthly budget (₹)"><Input type="number" min={0} value={budget} onChange={(e) => setBudget(e.target.value)} /></Field>
          <Field label="First alert at (% of budget)"><Input type="number" min={1} max={100} value={t1} onChange={(e) => setT1(e.target.value)} /></Field>
          <Field label="Second alert at (% of budget)" hint={ts[0] >= ts[1] ? "Must be higher than the first." : undefined}><Input type="number" min={1} max={100} value={t2} onChange={(e) => setT2(e.target.value)} /></Field>
        </div>
        <div className="flex justify-end"><Button onClick={save} loading={busy} disabled={bad}>Save</Button></div>
      </CardBody>
    </Card>
  );
}

const BAND_LABEL = { identified: "Identified", needs_review: "Needs review", unlikely: "Unlikely" } as const;

/** Thresholds for scoring found cases; the table shows what they would have decided over cases a person already labelled. */
function IdentificationCard() {
  const { notify } = useToast();
  const qc = useQueryClient();
  const saved = useQuery({ queryKey: ["court-identification"], queryFn: () => courtApi.identificationSettings() });
  const [auto, setAuto] = useState<string | null>(null);
  const [review, setReview] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const autoV = auto ?? (saved.data ? String(saved.data.auto_min) : "");
  const reviewV = review ?? (saved.data ? String(saved.data.review_min) : "");
  const a = Number(autoV), r = Number(reviewV);
  const valid = autoV !== "" && reviewV !== "" && a >= 0 && a <= 1 && r >= 0 && r <= 1 && r < a;
  const preview = useQuery({
    queryKey: ["court-identification", "preview", a, r],
    queryFn: () => courtApi.identificationSettings({ auto_min: a, review_min: r }),
    enabled: valid && !!saved.data,
  });
  const v = (valid ? preview.data : saved.data)?.validation;

  async function save() {
    setBusy(true);
    try {
      const out = await courtApi.saveIdentificationSettings({ auto_min: a, review_min: r });
      qc.setQueryData(["court-identification"], out);
      setAuto(null); setReview(null);
      notify("Saved", "success");
    } catch (e) { notify(e instanceof Error ? e.message : "Save failed", "error"); }
    finally { setBusy(false); }
  }
  if (saved.isLoading) return <CenterSpinner />;
  if (saved.error || !saved.data) return <ErrorState error={saved.error} />;
  return (
    <Card>
      <CardHeader><CardTitle>How cases are identified</CardTitle></CardHeader>
      <CardBody className="space-y-3">
        <p className="text-[12px] text-slate-500">Applies to cases found from now on; Search again re-checks pending ones.</p>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Identified automatically at or above (0 to 1)"><Input type="number" step="0.01" min={0} max={1} value={autoV} onChange={(e) => setAuto(e.target.value)} /></Field>
          <Field label="Needs review at or above (0 to 1)" hint={valid || reviewV === "" ? undefined : "Must be lower than the first, and both between 0 and 1."}>
            <Input type="number" step="0.01" min={0} max={1} value={reviewV} onChange={(e) => setReview(e.target.value)} /></Field>
        </div>
        {v && (
          <div className="space-y-2">
            <p className="text-[13px]">{v.labelled} cases a person has already decided.</p>
            {v.labelled > 0 && (
              <Table>
                <THead><TR><TH>Band</TH><TH>Ours</TH><TH>Not ours</TH></TR></THead>
                <tbody>{v.bands.map((b) => <TR key={b.band}><TD>{BAND_LABEL[b.band]}</TD><TD>{b.ours}</TD><TD>{b.not_ours}</TD></TR>)}</tbody>
              </Table>
            )}
            <p className="text-[13px]">{v.wrong_auto} not ours would be identified automatically; {v.missed} ours would be unlikely.</p>
            {v.note && <p className="text-[12px] text-slate-500">{v.note}</p>}
          </div>
        )}
        <div className="flex justify-end"><Button onClick={save} loading={busy} disabled={!valid}>Save</Button></div>
      </CardBody>
    </Card>
  );
}
