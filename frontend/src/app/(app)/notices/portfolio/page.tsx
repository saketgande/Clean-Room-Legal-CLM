"use client";

/* Portfolio: an executive one-pager for the can-see-all view. It stays meaningful when risk and department are not set yet:
   the headline is court status and side, and the risk map only appears once something is rated. */

import { useState, type ReactNode } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { BarChart3, CalendarClock, CalendarDays, CheckCircle2, FileText, Gavel, Grid3x3, Map, PieChart, Briefcase, Hourglass, ShieldAlert, ShieldCheck, Sparkles } from "lucide-react";
import { EmptyState, ErrorState, SkeletonRows } from "@/components/ui";
import { noticesApi } from "@/lib/endpoints";
import type { CountRow, CourtStatus, NoticeWeek, Portfolio } from "@/lib/types";
import type { NoticePeriod } from "@/lib/types";
import { NoticesHeader } from "../_header";
import { CountUp, IconTile, Segmented } from "../_apple";
import { Chip, STATUS, StatusChip } from "../_tone";
import type { Tone } from "../_tone";
import { PillBars, QuarterArea, StatusDonut } from "./_charts";

const PERIODS: { id: NoticePeriod; label: string; long: string }[] = [
  { id: "30d", label: "30d", long: "in the last 30 days" }, { id: "90d", label: "90d", long: "in the last 90 days" },
  { id: "1y", label: "1y", long: "in the last year" }, { id: "all", label: "All", long: "since the start" },
];
const RISKS = ["high", "medium", "low", "none"] as const;
const OPEN_STATUSES: CourtStatus[] = ["hearing_scheduled", "awaiting_update", "no_date", "stale", "decided_to_close"];
const FIX_FIELDS: { key: FixKey; label: string }[] = [
  { key: "no_owner", label: "Owner" }, { key: "no_department", label: "Department" }, { key: "no_risk", label: "Risk" },
  { key: "no_counsel", label: "Counsel" }, { key: "outcome_missing", label: "Outcomes recorded" },
  { key: "orders_not_downloaded", label: "Orders downloaded" },
];
type FixKey = Portfolio["quality"][number]["key"];
const BAR: Record<Tone, string> = {
  info: "bg-info", success: "bg-success", warning: "bg-warning", danger: "bg-danger", brand: "bg-brand-600", slate: "bg-slate-400", us: "bg-us",
};
const HEAT: Record<string, string[]> = {
  high: ["bg-danger-subtle/40", "bg-danger-subtle/70", "bg-danger-subtle"],
  medium: ["bg-warning-subtle/40", "bg-warning-subtle/70", "bg-warning-subtle"],
  low: ["bg-success-subtle/40", "bg-success-subtle/70", "bg-success-subtle"],
  none: ["bg-slate-50", "bg-slate-50", "bg-slate-50"],
};
/** Plain card: hairline border, 12px radius, no shadow; a 24px tinted icon square, the title, a count pill and an optional action. */
function Section({ title, icon, count, tone = "brand", action, children }: {
  title: string; icon?: ReactNode; count?: number; tone?: Tone; action?: ReactNode; children: ReactNode;
}) {
  return (
    <section className="overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
      <header className="flex items-center gap-2.5 border-b border-slate-200 px-4 py-3">
        {icon && <IconTile tone={tone} size={24} radius={6}>{icon}</IconTile>}
        <h2 className="text-[14px] font-semibold text-slate-900">{title}</h2>
        {count !== undefined && <span className="rounded-md bg-slate-200/70 px-1.5 py-0.5 text-[11.5px] font-medium tabular-nums text-slate-700">{count}</span>}
        {action && <div className="ml-auto">{action}</div>}
      </header>
      <div>{children}</div>
    </section>
  );
}

/** A metric card: label and a small icon square on top, the figure big, a hint underneath. A delta chip is shown only when given real data. */
function Metric({ n, label, tone, icon, hint, href, delta }: {
  n: number; label: string; tone: Tone; icon: ReactNode; hint?: string; href?: string; delta?: { text: string; tone: "success" | "danger" };
}) {
  const body = (
    <>
      <span className="flex items-center justify-between gap-2 text-[13px] text-slate-600">{label}<IconTile tone={tone} size={24} radius={6}>{icon}</IconTile></span>
      <span className="mt-2 flex items-baseline gap-2">
        <span className="text-[28px] font-semibold leading-none tracking-[-0.02em] tabular-nums text-slate-900"><CountUp n={n} /></span>
        {delta && <span className={`rounded-md px-1.5 py-px text-[11.5px] font-medium ${delta.tone === "success" ? "bg-success-subtle text-success" : "bg-danger-subtle text-danger"}`}>{delta.text}</span>}
      </span>
      {hint && <span className="mt-2 block text-[12px] text-slate-500">{hint}</span>}
    </>
  );
  const cls = "block rounded-xl border border-slate-200 bg-slate-100 p-4";
  return href ? <Link href={href} className={`${cls} transition-colors hover:bg-slate-50`}>{body}</Link> : <div className={cls}>{body}</div>;
}

const empty = (t: string) => <p className="px-4 py-3 text-[13px] text-slate-500">{t}</p>;
const fmtDate = (d: string) => new Date(`${d}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** One flat stacked bar; segments keep a 2px gap and may link. */
function Stack({ parts, label }: { parts: { key: string; n: number; tone: Tone; href?: string; title: string }[]; label: string }) {
  const total = parts.reduce((s, p) => s + p.n, 0);
  return (
    <div role="img" aria-label={label} className="flex h-3.5 w-full gap-[2px] overflow-hidden rounded-full bg-slate-50">
      {total > 0 && parts.filter((p) => p.n > 0).map((p) => {
        const seg = <span title={p.title} className={`block h-full ${BAR[p.tone]}`} style={{ width: "100%" }} />;
        return <div key={p.key} style={{ width: `${(p.n / total) * 100}%` }}>{p.href ? <Link href={p.href} aria-label={p.title} className="block h-full hover:opacity-80">{seg}</Link> : seg}</div>;
      })}
    </div>
  );
}

function Hero({ w, period, setPeriod }: { w: NoticeWeek; period: NoticePeriod; setPeriod: (p: NoticePeriod) => void }) {
  const us = w.metrics.side.us ?? 0, them = w.metrics.side.them ?? 0, open = us + them;
  const st = w.metrics.status;
  const cap = PERIODS.find((x) => x.id === period)?.long ?? "";
  const p = w.metrics.period;
  const ic = { strokeWidth: 1.75 } as const;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-[13px] text-slate-600">Period figures count cases {cap}.</p>
        <Segmented<NoticePeriod> label="Period" size="sm" value={period} onChange={setPeriod} items={PERIODS.map((x) => ({ id: x.id, label: x.label }))} />
      </div>
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <Metric n={open} label="Open cases" tone="brand" icon={<Briefcase {...ic} />} hint={`${us} filed by us, ${them} against us`} href="/notices/cases" />
        <Metric n={st.hearing_scheduled ?? 0} label="Hearing scheduled" tone="info" icon={<CalendarClock {...ic} />} hint="With a date set" href="/notices/cases?court_status=hearing_scheduled" />
        <Metric n={st.stale ?? 0} label="Stale" tone="slate" icon={<Hourglass {...ic} />} hint="Court data out of date" href="/notices/cases?court_status=stale" />
        <Metric n={st.decided_to_close ?? 0} label="Decided to close" tone="success" icon={<CheckCircle2 {...ic} />} hint="Ready to close" href="/notices/cases?court_status=decided_to_close" />
      </div>
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <Metric n={p.new ?? 0} label="New cases" tone="info" icon={<Sparkles {...ic} />} hint={cap} />
        <Metric n={p.heard ?? 0} label="Hearings held" tone="brand" icon={<CalendarDays {...ic} />} hint={cap} />
        <Metric n={p.rulings ?? 0} label="Rulings recorded" tone="warning" icon={<Gavel {...ic} />} hint={cap} />
        <Metric n={p.decided ?? 0} label="Decided" tone="success" icon={<CheckCircle2 {...ic} />} hint={cap} />
      </div>
    </div>
  );
}

function StatusCard({ w }: { w: NoticeWeek }) {
  const open = (w.metrics.side.us ?? 0) + (w.metrics.side.them ?? 0);
  const parts = OPEN_STATUSES.map((s) => ({
    key: s, label: STATUS[s].label, n: w.metrics.status[s] ?? 0, tone: STATUS[s].tone, href: `/notices/cases?court_status=${s}`,
  }));
  return (
    <Section title="Open cases by status" icon={<PieChart size={14} strokeWidth={1.75} />} tone="brand">
      <div className="space-y-4 p-4">
        <StatusDonut parts={parts} total={open} />
        <p className="flex flex-wrap gap-2"><Chip tone="info" dot={false}>{w.metrics.side.us ?? 0} filed by us</Chip><Chip tone="us" dot={false}>{w.metrics.side.them ?? 0} against us</Chip></p>
      </div>
    </Section>
  );
}

function Attention({ p, w }: { p: Portfolio; w: NoticeWeek }) {
  const hearings = w.diary.filter((d) => d.kind === "hearing").slice(0, 6);
  const sub = "border-t border-slate-200 first:border-t-0";
  const h = (t: string, n: number) => <h3 className="flex items-center gap-2 bg-slate-50 px-4 py-1.5 text-[12px] font-semibold uppercase tracking-wide text-slate-500">{t}<span className="tabular-nums">{n}</span></h3>;
  return (
    <Section title="Needs leadership attention" icon={<ShieldAlert size={14} strokeWidth={2} />} tone="danger">
      <div className={sub}>{h("Decisions waiting", p.decisions.length)}
        {p.decisions.length === 0 ? empty("No decisions waiting.") : (
          <ul className="space-y-1 p-2 text-[13px]">
            {p.decisions.map((d) => (
              <li key={`${d.notice_id}-${d.step_id}`} className={`flex items-center justify-between gap-3 rounded-lg px-2 py-1.5 ${d.can_act ? "bg-brand-50" : ""}`}>
                <Link className="truncate font-medium text-brand-700 hover:underline" href={`/notices/${d.notice_id}`}>{d.title}</Link>
                <span className="flex shrink-0 items-center gap-2 text-slate-600">{d.step_name}{d.can_act && <Chip tone="brand" dot={false}>Yours</Chip>}{d.overdue && <Chip tone="danger" dot={false}>Overdue</Chip>}</span>
              </li>
            ))}
          </ul>
        )}</div>
      <div className={sub}>{h("High-risk cases", p.high_risk.length)}
        {p.high_risk.length === 0 ? empty("No high-risk open cases.") : (
          <ul className="divide-y divide-slate-200 text-[13px]">
            {p.high_risk.map((c) => (
              <li key={c.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-4 py-2">
                <Link className="min-w-0 flex-1 truncate font-medium text-brand-700 hover:underline" href={`/notices/${c.id}`}>{c.title}</Link>
                <StatusChip status={c.court_status} stale={c.court_data_stale} />
                <span className="w-24 text-slate-600">{c.next_hearing_date ? fmtDate(c.next_hearing_date) : "No hearing"}</span>
                <span className="w-28 truncate text-slate-500">{c.owner?.name ?? "No owner"}</span>
              </li>
            ))}
          </ul>
        )}</div>
      <div className={sub}>{h("Hearings in the next 14 days", hearings.length)}
        {hearings.length === 0 ? empty("No hearings in the next 14 days.") : (
          <ul className="divide-y divide-slate-200 text-[13px]">
            {hearings.map((d) => (
              <li key={`${d.notice_id}-${d.hearing_id ?? d.date}`} className="flex items-center gap-3 px-4 py-2">
                <span className="grid h-10 w-11 shrink-0 place-items-center rounded-lg bg-info-subtle text-[12px] font-semibold leading-tight text-info">{fmtDate(d.date)}</span>
                <div className="min-w-0"><Link className="block truncate font-medium text-brand-700 hover:underline" href={`/notices/${d.notice_id}`}>{d.title}</Link>
                  <span className="block truncate text-[12px] text-slate-500">{d.court_name ?? "Court not set"}</span></div>
              </li>
            ))}
          </ul>
        )}</div>
    </Section>
  );
}

function Where({ p, w, open }: { p: Portfolio; w: NoticeWeek; open: number }) {
  const { department, risk, side } = w.metrics;
  const unset = (rows: CountRow[]) => rows.every((r) => r.key === null);
  const bothUnset = unset(department) && unset(risk);
  const us = side.us ?? 0, them = side.them ?? 0;
  const lbl = "mb-2 text-[12px] font-semibold uppercase tracking-wide text-slate-500";
  return (
    <Section title="Where the cases are" icon={<Map size={14} strokeWidth={2} />} tone="info">
      <div className="space-y-5 p-4">
        <div><p className={lbl}>By court</p>
          {p.by_court.length === 0 ? <p className="text-[13px] text-slate-500">No court set on any case.</p> : <PillBars rows={p.by_court} limit={6} />}
          {p.by_court.length > 6 && <p className="mt-1 text-[12px] text-slate-500">+{p.by_court.length - 6} more courts</p>}</div>
        <div><p className={lbl}>Side</p>
          <Stack label="Filed by us versus against us" parts={[{ key: "us", n: us, tone: "info", title: `Filed by us: ${us}` }, { key: "them", n: them, tone: "us", title: `Against us: ${them}` }]} />
          <p className="mt-1.5 flex justify-between text-[12.5px] text-slate-600"><span>Filed by us <b className="tabular-nums text-slate-900">{us}</b></span><span>Against us <b className="tabular-nums text-slate-900">{them}</b></span></p></div>
        {bothUnset ? (
          <div className="rounded-xl border border-warning/25 bg-warning-subtle p-3 text-[13px]">
            <p className="text-slate-800">Risk and department aren&apos;t set on {open} cases yet. Set them to see the risk map.</p>
            <Link href="/notices/fix" className="mt-2 inline-flex rounded-lg bg-brand-600 px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-brand-700">Set them now</Link>
          </div>
        ) : (
          <>
            <div><p className={lbl}>By department</p><PillBars rows={department} tone="info" /></div>
            <div><p className={lbl}>By risk</p><PillBars rows={risk} tone="warning" /></div>
          </>
        )}
      </div>
    </Section>
  );
}

function RiskMap({ matrix }: { matrix: Portfolio["matrix"] }) {
  const dept = (d: string | null) => encodeURIComponent(d ?? "none");
  const colTot = RISKS.map((r) => matrix.reduce((n, m) => n + m[r], 0));
  const step = (n: number) => (n >= 5 ? 2 : n >= 3 ? 1 : 0);
  return (
    <Section title="Risk map" icon={<Grid3x3 size={14} strokeWidth={2} />} tone="warning">
      <div className="overflow-x-auto p-3">
        <table className="w-full border-separate border-spacing-1 text-[13px]">
          <thead><tr className="text-left text-slate-500"><th scope="col" className="px-2">Department</th>{RISKS.map((r) => <th key={r} scope="col" className="px-2 text-center capitalize">{r === "none" ? "No risk" : r}</th>)}<th scope="col" className="px-2 text-center">Total</th></tr></thead>
          <tbody>
            {matrix.map((row) => (
              <tr key={row.department ?? "none"}>
                <th scope="row" className="px-2 text-left font-medium text-slate-900">{row.department ?? "No department"}</th>
                {RISKS.map((r) => (
                  <td key={r} className={`rounded-xl px-2 py-2 text-center tabular-nums transition-colors duration-200 ${row[r] ? HEAT[r][step(row[r])] : "bg-slate-50/60"}`}>
                    {row[r] ? <Link className="font-medium text-brand-700 hover:underline" href={`/notices/cases?department=${dept(row.department)}&risk=${r}`}>{row[r]}</Link> : <span className="text-slate-400">0</span>}
                  </td>
                ))}
                <td className="px-2 text-center font-semibold tabular-nums text-slate-900">{row.high + row.medium + row.low + row.none}</td>
              </tr>
            ))}
          </tbody>
          <tfoot><tr className="text-slate-600"><th scope="row" className="px-2 text-left">Total</th>{colTot.map((n, i) => <td key={RISKS[i]} className="px-2 text-center font-semibold tabular-nums">{n}</td>)}<td className="px-2 text-center font-semibold tabular-nums text-slate-900">{colTot.reduce((a, b) => a + b, 0)}</td></tr></tfoot>
        </table>
      </div>
    </Section>
  );
}

const RULING: { key: "in_favour" | "against" | "partly" | "neutral" | "not_recorded"; label: string; tone: Tone }[] = [
  { key: "in_favour", label: "In favour", tone: "success" }, { key: "against", label: "Against", tone: "danger" },
  { key: "partly", label: "Partly", tone: "warning" }, { key: "neutral", label: "Neutral", tone: "slate" }, { key: "not_recorded", label: "Not recorded", tone: "brand" },
];

/** Grouped columns per quarter (recharts); the sr-only table carries the same figures. */
export function Trend({ trend }: { trend: Portfolio["trend"] }) {
  return (
    <Section title="Last 8 quarters" icon={<BarChart3 size={14} strokeWidth={2} />} tone="brand">
      <div className="space-y-4 p-4">
        <QuarterArea trend={trend} />
        <p className="flex flex-wrap items-center gap-4 text-[12px] text-slate-600">
          <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-brand-500" aria-hidden />New</span>
          <span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-success" aria-hidden />Decided</span>
        </p>
        <div>
          <p className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-slate-500">Ruling results</p>
          {/* Nine identical "not recorded" bars say nothing: one line until an outcome with a result exists. */}
          {trend.every((t) => t.in_favour + t.against + t.partly + t.neutral === 0) ? (
            <p className="rounded-lg bg-slate-50 px-3 py-2 text-[12.5px] text-slate-600">
              No ruling results recorded yet. They appear when an owner records a hearing outcome as order passed or decided.
            </p>
          ) : <>
          <div className="space-y-1.5">
            {trend.map((t) => (
              <div key={t.quarter} className="flex items-center gap-2 text-[11.5px] text-slate-500"><span className="w-16 shrink-0">{t.quarter}</span>
                <div className="flex-1"><Stack label={`Rulings in ${t.quarter}`} parts={RULING.map((r) => ({ key: r.key, n: t[r.key], tone: r.tone, title: `${t.quarter} ${r.label}: ${t[r.key]}` }))} /></div></div>
            ))}
          </div>
          <p className="mt-2 flex flex-wrap gap-x-4 text-[12px] text-slate-600">{RULING.map((r) => <span key={r.key} className="inline-flex items-center gap-1.5"><span className={`h-2 w-2 rounded-sm ${BAR[r.tone]}`} aria-hidden />{r.label}</span>)}</p>
          </>}
        </div>
        <table className="sr-only">
          <caption>New and decided cases and rulings by quarter</caption>
          <thead><tr><th scope="col">Quarter</th><th scope="col">New</th><th scope="col">Decided</th><th scope="col">In favour</th><th scope="col">Against</th><th scope="col">Partly</th><th scope="col">Neutral</th><th scope="col">Result not recorded</th></tr></thead>
          <tbody>{trend.map((t) => <tr key={t.quarter}><th scope="row">{t.quarter}</th><td>{t.new}</td><td>{t.decided}</td><td>{t.in_favour}</td><td>{t.against}</td><td>{t.partly}</td><td>{t.neutral}</td><td>{t.not_recorded}</td></tr>)}</tbody>
        </table>
      </div>
    </Section>
  );
}

function Quality({ p, open }: { p: Portfolio; open: number }) {
  return (
    <Section title="Data quality" icon={<ShieldCheck size={14} strokeWidth={2} />} tone="success" action={<Link href="/notices/fix" className="text-[12.5px] font-medium text-brand-700 hover:underline">Fix gaps</Link>}>
      <ul className="grid gap-x-8 gap-y-4 p-4 md:grid-cols-2 xl:grid-cols-3">
        {FIX_FIELDS.map((f) => {
          const missing = p.quality.find((q) => q.key === f.key)?.count ?? 0;
          const pct = open > 0 ? Math.max(0, Math.round((1 - missing / open) * 100)) : 100;
          const tone: Tone = pct >= 90 ? "success" : pct >= 50 ? "warning" : "danger";
          return (
            <li key={f.key}>
              <Link href="/notices/fix" className="block hover:opacity-80">
                <div className="flex justify-between text-[13px]"><span className="text-slate-700">{f.label}</span><span className="tabular-nums font-semibold text-slate-900">{pct}%</span></div>
                <div role="progressbar" aria-label={f.label} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} className="mt-1 h-2 overflow-hidden rounded-full bg-slate-50"><div className={`h-full rounded-full ${BAR[tone]}`} style={{ width: `${pct}%` }} /></div>
                <p className="mt-1 text-[11.5px] text-slate-500">{missing} missing</p>
              </Link>
            </li>
          );
        })}
      </ul>
    </Section>
  );
}

export function PortfolioView({ p, w, period, setPeriod }: { p: Portfolio; w: NoticeWeek; period: NoticePeriod; setPeriod: (x: NoticePeriod) => void }) {
  const open = (w.metrics.side.us ?? 0) + (w.metrics.side.them ?? 0);
  const rated = p.matrix.some((m) => m.department !== null || m.high + m.medium + m.low > 0);
  return (
    <div className="space-y-4">
      <Hero w={w} period={period} setPeriod={setPeriod} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Trend trend={p.trend} />
        <StatusCard w={w} />
      </div>
      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Attention p={p} w={w} />
        <Where p={p} w={w} open={open} />
      </div>
      {rated && <RiskMap matrix={p.matrix} />}
      <Quality p={p} open={open} />
    </div>
  );
}

export default function PortfolioPage() {
  const [period, setPeriod] = useState<NoticePeriod>("90d");
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const seeAll = !!summary.data?.viewer.can_see_all;
  const q = useQuery({ queryKey: ["notices", "portfolio", period], queryFn: () => noticesApi.portfolio(period), enabled: seeAll });
  const wk = useQuery({ queryKey: ["notices", "portfolio-week", period], queryFn: () => noticesApi.week({ scope: "all", period }), enabled: seeAll });
  return (
    <div className="space-y-4">
      <NoticesHeader active="portfolio" />
      {summary.isLoading ? <SkeletonRows /> : !seeAll ? (
        <EmptyState title="The portfolio is for the legal team leads" description="Ask a team lead for the portfolio view." />
      ) : (
        <>
          <div className="flex items-center justify-end">
            <Link href="/notices/portfolio/report" className="inline-flex h-7 items-center gap-1.5 rounded-full bg-brand-50 px-3 text-[12px] font-medium text-brand-700 transition-colors duration-200 hover:bg-brand-100"><FileText size={14} strokeWidth={1.75} />Quarterly report</Link>
          </div>
          {q.isLoading || wk.isLoading ? <SkeletonRows /> : q.error || wk.error || !q.data || !wk.data ? <ErrorState error={q.error ?? wk.error} /> : <PortfolioView p={q.data} w={wk.data} period={period} setPeriod={setPeriod} />}
        </>
      )}
    </div>
  );
}
