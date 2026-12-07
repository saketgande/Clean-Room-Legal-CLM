"use client";

/* My week, "cause list": a header with scope, a numbers band, the next 14 days as one row per day, and on the right
   what waits on you, new court orders and the shape of the open cases. Scope lives in the URL. */

import { Suspense, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Gavel, PieChart, X } from "lucide-react";
import { Button, Field, Input, LoadError, Select, SkeletonRows, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import { noticesApi } from "@/lib/endpoints";
import { fmtRelative } from "@/lib/utils";
import type { CourtStatus, CourtUpdate, DiaryItem, HearingOutcome, NoticePeriod, NoticeScope, NoticeWeek, OutcomeDue, OutcomeRequest, RulingResult } from "@/lib/types";
import { IconTile, Segmented } from "../_apple";
import { NoticesHeader, StaleBar } from "../_header";
import { Chip, OUTCOME_TONE, STATUS, StatStrip, StatusChip, courtWords } from "../_tone";
import { fmtDate } from "../shared";
import { DeskPreview } from "./_parts";
import { OtherCases } from "./_other";
import { TRIGGER_LABEL } from "../[id]/_actions-card";
import { OUTCOME_LABEL, RESULT_LABEL, courtFullName, needsResult, stagePurpose } from "./_week";

const SCOPES: { id: NoticeScope; label: string }[] = [{ id: "mine", label: "Mine" }, { id: "team", label: "My team" }, { id: "all", label: "All cases" }];
const PERIOD_IDS: NoticePeriod[] = ["30d", "90d", "1y", "all"];
const FORM_OUTCOMES = (Object.keys(OUTCOME_LABEL) as HearingOutcome[]).filter((o) => o !== "moved") as OutcomeRequest["outcome"][];

// Dates are plain YYYY-MM-DD; worked in UTC so the browser's zone cannot shift a day.
const DAY = 86_400_000;
const WEEKDAY = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTH = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const addDays = (iso: string, n: number) => new Date(Date.parse(iso + "T00:00:00Z") + n * DAY).toISOString().slice(0, 10);
const parts = (iso: string) => { const d = new Date(iso + "T00:00:00Z"); return { wd: WEEKDAY[d.getUTCDay()]!, day: d.getUTCDate(), mon: MONTH[d.getUTCMonth()]!, monLong: MONTH_LONG[d.getUTCMonth()]! }; };
const text = (v: unknown) => (v == null || v === "" ? "" : typeof v === "string" ? v : JSON.stringify(v));

/** A court change as a sentence a person would say: an order by its description, else what changed. */
export function updateSentence(u: CourtUpdate): string {
  const to = text(u.new_value);
  if (u.kind === "decided") return "Decided";
  if (u.kind === "order") return courtWords(to) || "New order";
  if (u.kind === "status") {
    const s = STATUS[to as CourtStatus]?.label ?? courtWords(to);
    return s ? `Status changed to ${s}` : "Status changed";
  }
  return to ? `Stage changed to ${courtWords(to)}` : "Stage changed";
}

const CARD = "rounded-xl border border-slate-200 bg-slate-100";
const SEG: Record<CourtStatus, string> = { hearing_scheduled: "bg-info", awaiting_update: "bg-warning", no_date: "bg-brand-600", stale: "bg-slate-300", decided_to_close: "bg-success", pre_court: "bg-us", closed: "bg-slate-300" };

function OutcomeForm({ item, onClose }: { item: OutcomeDue; onClose: () => void }) {
  const qc = useQueryClient();
  const { notify } = useToast();
  const [outcome, setOutcome] = useState<OutcomeRequest["outcome"]>("adjourned");
  const [result, setResult] = useState<RulingResult | "">("");
  const [next, setNext] = useState(item.suggested_next_date ?? "");
  const [note, setNote] = useState("");
  const wantResult = needsResult(outcome);
  const save = useMutation({
    mutationFn: () => noticesApi.recordOutcome(item.notice_id, item.hearing_id, {
      outcome, result: wantResult ? (result || null) : null, next_date: next || null, note: note.trim() || null,
    }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["notices"] }); notify("Outcome recorded", "success"); onClose(); },
    onError: (e) => notify(e instanceof Error ? e.message : "Could not record the outcome", "error"),
  });
  return (
    <form aria-label="Record outcome" className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3"
      onSubmit={(e) => { e.preventDefault(); if (!wantResult || result) save.mutate(); }}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="truncate text-[13.5px] font-semibold text-slate-900">{item.title}</h2>
          <p className="text-[12.5px] text-slate-500">Hearing on {fmtDate(item.hearing_date)}{item.court_name ? ` · ${item.court_name}` : ""}</p>
        </div>
        <Button type="button" variant="ghost" aria-label="Close the side panel" onClick={onClose}><X className="h-4 w-4" aria-hidden /></Button>
      </div>
      {item.court_business && (
        <div className="rounded-lg bg-slate-100 p-2.5 text-[12.5px] text-slate-700">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">Court record says</div>
          <p>{item.court_business}</p>
        </div>
      )}
      <Field label="Outcome">
        <Select value={outcome} onChange={(e) => setOutcome(e.target.value as OutcomeRequest["outcome"])}>
          {FORM_OUTCOMES.map((o) => <option key={o} value={o}>{OUTCOME_LABEL[o]}</option>)}
        </Select>
      </Field>
      {wantResult && (
        <Field label="Result">
          <Select required value={result} onChange={(e) => setResult(e.target.value as RulingResult | "")}>
            <option value="">Choose a result</option>
            {(Object.keys(RESULT_LABEL) as RulingResult[]).map((r) => <option key={r} value={r}>{RESULT_LABEL[r]}</option>)}
          </Select>
        </Field>
      )}
      <Field label="Next date"><Input type="date" value={next} min={item.hearing_date} onChange={(e) => setNext(e.target.value)} /></Field>
      <Field label="Note"><Textarea rows={3} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
        <Button type="submit" disabled={save.isPending || (wantResult && !result)}>Save outcome</Button>
      </div>
    </form>
  );
}


interface DayGroup { id: string; overdue: boolean; date: string; items: DiaryItem[] }
function dayGroups(items: DiaryItem[], today: string): DayGroup[] {
  const sorted = [...items].sort((a, b) => a.date.localeCompare(b.date));
  const groups: DayGroup[] = [];
  const od = sorted.filter((i) => i.overdue || i.date < today);
  if (od.length) groups.push({ id: "overdue", overdue: true, date: od[0]!.date, items: od });
  for (const i of sorted.filter((i) => !(i.overdue || i.date < today))) {
    const last = groups[groups.length - 1];
    if (last && !last.overdue && last.id === i.date) last.items.push(i);
    else groups.push({ id: i.date, overdue: false, date: i.date, items: [i] });
  }
  return groups;
}

function CauseItem({ i, picked, onPick }: { i: DiaryItem; picked: boolean; onPick: (id: string) => void }) {
  const listed = stagePurpose(i.stage, i.purpose);
  const meta = [i.overdue ? fmtDate(i.date) : "", courtFullName(i.court_name), i.case_number, listed !== "—" && `Listed for: ${listed}`].filter(Boolean).join(" · ");
  return (
    <div role="button" tabIndex={0} data-row onClick={() => onPick(i.notice_id)}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPick(i.notice_id); } }}
      className={`group/row -mx-2 flex cursor-pointer flex-col gap-1 rounded-lg px-2 py-1.5 transition-colors duration-200 ease-[cubic-bezier(0.2,0.8,0.2,1)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/35 ${picked ? "bg-brand-50" : "hover:bg-slate-50"}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-2.5 gap-y-1">
        <Link href={`/notices/${i.notice_id}`} title={i.title} onClick={(e) => e.stopPropagation()} className="text-[13.5px] font-semibold text-brand-600 transition-transform duration-200 ease-[cubic-bezier(0.2,0.8,0.2,1)] hover:underline group-hover/row:translate-x-0.5">{i.title}</Link>
        <span className="flex flex-wrap gap-1.5">
          {i.kind === "deadline" && <Chip tone="warning" dot={false}>Deadline · {i.deadline_label ?? "due"}</Chip>}
          {i.raised_by === "them" && <Chip tone="us" dot={false}>Against us</Chip>}
          {i.raised_by === "us" && <Chip tone="info" dot={false}>Filed by us</Chip>}
        </span>
      </div>
      {meta && <span className="text-slate-500">{meta}</span>}
      <span className="flex flex-wrap items-center gap-2 text-[12.5px] text-slate-500">
        <span>Owner: {i.owner?.name ?? "not set"} · {i.our_counsel ? `counsel ${i.our_counsel}` : "counsel not set"}</span>
        {i.court_status !== "hearing_scheduled" && <StatusChip status={i.court_status} stale={i.court_data_stale} />}
        {i.last_outcome && <Chip tone={OUTCOME_TONE[i.last_outcome]}>{OUTCOME_LABEL[i.last_outcome]}</Chip>}
      </span>
    </div>
  );
}

function CauseList({ w, picked, onPick }: { w: NoticeWeek; picked: string | null; onPick: (id: string) => void }) {
  const groups = dayGroups(w.diary, w.today);
  const firstUpcoming = groups.find((g) => !g.overdue)?.id;
  const c = w.court_data;
  return (
    <section className={`${CARD} min-w-0 overflow-hidden`}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
        <h2 className="text-[14px] font-semibold text-slate-900">Cause list · next 14 days</h2>
        <span className="text-[12.5px] text-slate-500">{c.sync_on ? `Court record checked ${c.last_checked_at ? fmtRelative(c.last_checked_at) : "never"}` : "Court sync is off"}</span>
      </div>
      {!groups.length && <p className="px-4 py-6 text-center text-slate-500">No hearings or deadlines in the next 14 days.</p>}
      {groups.map((g) => {
        const p = parts(g.date), first = g.id === firstUpcoming;
        const block = g.overdue ? "border-danger/30 bg-danger-subtle text-danger" : first || g.date < addDays(w.today, 7) ? "border-info/30 bg-info-subtle text-info" : "border-slate-200 bg-slate-50 text-slate-700";
        const dim = "opacity-75";
        return (
          <div key={g.id} data-group={g.id} className="grid border-b border-slate-200 last:border-b-0 [grid-template-columns:72px_minmax(0,1fr)]">
            <div className="p-3"><div className={`flex flex-col items-center gap-0.5 rounded-lg border px-1 py-1.5 ${block}`}>
              {g.overdue ? <span className="text-[12px] font-semibold uppercase" data-heading>Overdue</span> : (
                <>
                  <span className={`text-[12px] font-semibold uppercase ${dim}`} data-heading>{p.wd.slice(0, 3)}</span>
                  <span className="text-[18px] font-bold leading-tight">{p.day}</span>
                  <span className={`text-[12px] ${dim}`}>{p.mon}</span>
                </>
              )}
            </div></div>
            <div className="flex flex-col gap-1 px-4 py-2.5">
              {g.items.map((i) => <CauseItem key={`${i.notice_id}:${i.hearing_id ?? i.deadline_label}:${i.date}`} i={i} picked={i.notice_id === picked} onPick={onPick} />)}
            </div>
          </div>
        );
      })}
    </section>
  );
}

function Band({ w }: { w: NoticeWeek }) {
  const hearings = w.diary.filter((i) => i.kind === "hearing").length;
  const waiting = w.outcomes_due_total + w.actions_total;
  const orders = w.recent.filter((u) => u.kind === "order").length;
  const stale = w.metrics.status.stale ?? 0;
  // No deltas: the week payload carries no previous period to compare against, and none is invented here.
  return (
    <StatStrip items={[
      { label: "Hearings in the next 2 weeks", value: hearings, hint: "next 14 days", info: "Hearings on the cause list below" },
      { label: "Outcomes or decisions waiting", value: waiting, hint: waiting ? "need your input" : "all clear", info: "Hearing outcomes to record plus open actions" },
      { label: "New court orders this fortnight", value: orders, hint: "from the court record", info: "Orders the court record added recently" },
      { label: "Stale cases", value: stale, hint: stale ? "no movement in a year" : "all clear", info: "Open cases with no movement in a year" },
    ]} />
  );
}

function Waiting({ w, recording, setRecording }: { w: NoticeWeek; recording: OutcomeDue | null; setRecording: (o: OutcomeDue | null) => void }) {
  if (!w.outcomes_due.length && !w.actions.length) return (
    <section className="flex items-center gap-3 rounded-xl bg-success-subtle px-4 py-3 text-success">
      <CheckCircle2 className="h-6 w-6 shrink-0 [animation:na-pop_0.5s_cubic-bezier(0.2,0.8,0.2,1)_0.15s_both]" strokeWidth={1.75} aria-hidden />
      <div className="flex flex-col gap-0.5"><span className="font-bold">Nothing waiting on you</span><span>No hearing outcomes to record and no decisions due.</span></div>
    </section>
  );
  return (
    <>
      {w.outcomes_due.length > 0 && (
        <section className={`${CARD} overflow-hidden`}>
          <h2 className="border-b border-slate-200 px-4 py-2.5 text-[14px] font-semibold text-slate-900">Outcomes to record</h2>
          <ul className="divide-y divide-slate-200">
            {w.outcomes_due.map((i) => (
              <li key={i.hearing_id} className="px-4 py-3 text-[12.5px]">
                <div className="flex items-center gap-2">
                  <div className="min-w-0 flex-1">
                    <Link href={`/notices/${i.notice_id}`} className="line-clamp-1 font-semibold text-slate-900 hover:underline" title={i.title}>{i.title}</Link>
                    <p className="text-[12px] text-slate-500">Heard {fmtDate(i.hearing_date)}</p>
                  </div>
                  {i.can_record && recording?.hearing_id !== i.hearing_id && <Button variant="outline" onClick={() => setRecording(i)}>Record</Button>}
                </div>
                {recording?.hearing_id === i.hearing_id && <div className="mt-3"><OutcomeForm key={i.hearing_id} item={i} onClose={() => setRecording(null)} /></div>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {w.actions.length > 0 && (
        <section className={`${CARD} overflow-hidden`}>
          <h2 className="border-b border-slate-200 px-4 py-2.5 text-[14px] font-semibold text-slate-900">Actions and decisions</h2>
          <ul className="divide-y divide-slate-200">
            {w.actions.map((a) => (
              <li key={`${a.notice_id}:${a.run_id ?? ""}:${a.step_id}`} className="px-4 py-3 text-[12.5px]">
                <div className="flex items-center gap-2">
                  <Chip tone="brand" dot={false}>{a.kind}</Chip>
                  <span className="min-w-0 flex-1 truncate font-semibold text-slate-900" title={TRIGGER_LABEL[a.trigger]}>{a.step_name}</span>
                  {a.due_at && <span className={`whitespace-nowrap text-[12px] ${a.overdue ? "font-semibold text-danger" : "text-slate-500"}`}>{a.overdue ? "Overdue · " : "Due "}{fmtDate(a.due_at.slice(0, 10))}</span>}
                </div>
                <Link href={`/notices/${a.notice_id}?tab=summary#actions`} className="mt-0.5 line-clamp-1 text-slate-600 hover:underline" title={a.title}>{a.title}</Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function FromCourt({ items }: { items: CourtUpdate[] }) {
  const qc = useQueryClient();
  const { notify } = useToast();
  const [all, setAll] = useState(false);
  const review = useMutation({
    mutationFn: (u: CourtUpdate) => noticesApi.reviewUpdates(u.notice_id, { change_ids: [u.id] }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["notices"] }); notify("Marked as reviewed", "success"); },
    onError: (e) => notify(e instanceof Error ? e.message : "Could not mark it reviewed", "error"),
  });
  if (!items.length) return null;
  const shown = all ? items : items.slice(0, 3);
  return (
    <section className={`${CARD} overflow-hidden`}>
      <h2 className="flex items-center gap-2 border-b border-slate-200 px-4 py-2.5 text-[14px] font-semibold text-slate-900"><IconTile tone="info" size={24} radius={6}><Gavel strokeWidth={2} /></IconTile>From the court · {items.length} new {items.length === 1 ? "order" : "orders"}</h2>
      <ul>
        {shown.map((u) => (
          <li key={`${u.source}:${u.id}`} className="flex items-center gap-2 border-b border-slate-200 px-4 py-3">
            <div className="min-w-0 flex-1">
              <p className="font-semibold text-slate-900">{updateSentence(u)}</p>
              <p className="text-[12.5px] text-slate-500"><Link href={`/notices/${u.notice_id}`} className="hover:underline" title={u.title}>{u.title}</Link> · {fmtRelative(u.at)}</p>
            </div>
            {u.source !== "record" && u.can_review && <Button variant="outline" disabled={review.isPending} onClick={() => review.mutate(u)}>Review</Button>}
          </li>
        ))}
      </ul>
      {!all && items.length > 3 && <button type="button" onClick={() => setAll(true)} className="block w-full px-4 py-3 text-left font-semibold text-brand-600 hover:underline">See all {items.length} orders</button>}
    </section>
  );
}

function OpenCases({ w, seeAll }: { w: NoticeWeek; seeAll: boolean }) {
  const s = w.metrics.status;
  const order: CourtStatus[] = ["hearing_scheduled", "awaiting_update", "no_date", "stale", "decided_to_close"];
  const total = order.reduce((n, k) => n + (s[k] ?? 0), 0);
  const words: Record<string, string> = { hearing_scheduled: "scheduled", awaiting_update: "waiting", no_date: "no date", stale: "stale", decided_to_close: "decided" };
  return (
    <Link href={seeAll ? "/notices/portfolio" : "/notices/cases"} className={`${CARD} flex flex-col gap-2.5 overflow-hidden px-4 py-3`}>
      <span className="flex items-center gap-2 text-[14px] font-semibold text-slate-900"><IconTile tone="brand" size={24} radius={6}><PieChart strokeWidth={2} /></IconTile>{total} open cases</span>
      <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-[5px]" aria-hidden>
        {order.filter((k) => (s[k] ?? 0) > 0).map((k) => <span key={k} style={{ flex: s[k] }} className={`h-full ${SEG[k]}`} />)}
      </div>
      <span data-legend className="text-[12.5px] text-slate-500">{order.map((k) => `${s[k] ?? 0} ${words[k]}`).join(" · ")}</span>
    </Link>
  );
}

function Week() {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const viewer = summary.data?.viewer;
  const seeAll = !!viewer?.can_see_all;
  const rawScope = params.get("scope") as NoticeScope | null;
  const scope: NoticeScope = rawScope && SCOPES.some((s) => s.id === rawScope) && (rawScope !== "all" || seeAll) ? rawScope : "mine";
  const rawPeriod = params.get("period") as NoticePeriod | null;
  const period: NoticePeriod = rawPeriod && PERIOD_IDS.includes(rawPeriod) ? rawPeriod : "90d";
  const setScope = (v: string) => {
    const next = new URLSearchParams(params.toString());
    next.set("scope", v);
    router.replace(`${path ?? "/notices/desk"}?${next.toString()}`);
  };

  const [picked, setPicked] = useState<{ id: string; title: string } | null>(null);
  const [recording, setRecording] = useState<OutcomeDue | null>(null);
  const q = useQuery({ queryKey: ["notices", "week", scope, period], queryFn: () => noticesApi.week({ scope, period }), refetchInterval: 60_000 });
  const w = q.data;
  const pick = (id: string, title?: string) => { setRecording(null); setPicked({ id, title: title ?? w?.diary.find((d) => d.notice_id === id)?.title ?? "Case" }); };
  const t = w ? parts(w.today) : null;

  return (
    <div className="space-y-4 text-[13px]">
      <NoticesHeader active="desk" />
      <StaleBar count={summary.data?.court_stale ?? 0} isAdmin={!!viewer?.is_admin} />
      {q.isLoading ? <SkeletonRows /> : q.error || !w || !t ? <LoadError error={q.error} what="your week" onRetry={() => q.refetch()} /> : (
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex flex-col gap-0.5 [flex:1_1_400px]">
              <span className="text-[12px] font-semibold uppercase tracking-[0.06em] text-brand-600">Notices · My week</span>
              <h1 className="text-[20px] font-bold text-slate-900">{`${t.wd}, ${t.day} ${t.monLong}`}</h1>
            </div>
            <Segmented label="Scope" value={scope} onChange={setScope} items={SCOPES.filter((s) => s.id !== "all" || seeAll)} />
          </div>
          <Band w={w} />
          <div className="flex flex-wrap items-start gap-4">
            <div className="flex min-w-0 flex-col gap-4 [flex:999_1_640px]">
              <CauseList w={w} picked={picked?.id ?? null} onPick={pick} />
              <OtherCases w={w} scope={scope} picked={picked?.id ?? null} onPick={pick} />
            </div>
            <div className="flex min-w-[320px] flex-col gap-4 [flex:1_1_380px] xl:w-[400px] xl:flex-none xl:shrink-0">
              {picked && <DeskPreview key={picked.id} id={picked.id} title={picked.title} isAdmin={!!viewer?.is_admin} onClose={() => setPicked(null)} />}
              <Waiting w={w} recording={recording} setRecording={(o) => { setPicked(null); setRecording(o); }} />
              <FromCourt items={w.recent} />
              <OpenCases w={w} seeAll={seeAll} />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function MyWeekPage() {
  return <Suspense fallback={<SkeletonRows />}><Week /></Suspense>;
}
