"use client";

/* Portfolio charts: a status donut, a grouped quarter column chart and a pill bar list. Local to the Portfolio on
   purpose (small, themed with CSS variables so dark mode follows, no hex). Animation stops for reduced motion. */

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Area, AreaChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Tone } from "../_tone";

/** Every chart colour is a theme variable; the triplets switch with dark mode. */
export const VAR: Record<Tone, string> = {
  info: "rgb(var(--color-info))", success: "rgb(var(--color-success))", warning: "rgb(var(--color-warning))",
  danger: "rgb(var(--color-danger))", brand: "rgb(var(--color-brand-500))", slate: "rgb(var(--color-slate-500) / 0.55)", us: "rgb(var(--color-us-series))",
};
const GRID = "rgb(var(--color-slate-200))";
const MUTED = "rgb(var(--color-slate-500))";
const EASE = "cubic-bezier(0.2,0.8,0.2,1)";

/** True when the person asked for less motion; recharts animation is then switched off. */
export function useReducedMotion() {
  const [reduced, setReduced] = useState(false);
  useEffect(() => { setReduced(!!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches); }, []);
  return reduced;
}

export type DonutPart = { key: string; label: string; n: number; tone: Tone; href: string };

/** Thin ring, rounded segment ends, the total in the centre, and a legend that lists (and links) every segment. */
export function StatusDonut({ parts, total, unit = "open" }: { parts: DonutPart[]; total: number; unit?: string }) {
  const router = useRouter();
  const reduced = useReducedMotion();
  const live = parts.filter((p) => p.n > 0);
  // An empty portfolio still draws a ring, so the card does not collapse.
  const data = live.length ? live : [{ key: "none", label: "None", n: 1, tone: "slate" as Tone, href: "/notices/cases" }];
  return (
    <div className="flex flex-wrap items-center gap-6">
      <div className="relative h-[190px] w-[190px] shrink-0" role="img" aria-label={`Open cases by court status, ${total} in total`}>
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie data={data} dataKey="n" nameKey="label" innerRadius="76%" outerRadius="96%" cornerRadius={8} paddingAngle={live.length > 1 ? 4 : 0}
              stroke="none" startAngle={90} endAngle={-270} isAnimationActive={!reduced} animationDuration={900} animationEasing="ease-out"
              onClick={(d: { href?: string }) => d.href && live.length && router.push(d.href)}>
              {data.map((p) => <Cell key={p.key} fill={VAR[p.tone]} className={live.length ? "cursor-pointer outline-none" : ""} />)}
            </Pie>
          </PieChart>
        </ResponsiveContainer>
        <div className="pointer-events-none absolute inset-0 grid place-content-center text-center">
          <span data-testid="donut-total" className="text-[34px] font-semibold leading-none tracking-[-0.03em] tabular-nums text-slate-900">{total}</span>
          <span className="mt-1 text-[12px] font-medium text-slate-500">{unit}</span>
        </div>
      </div>
      <ul className="min-w-[200px] flex-1 space-y-1 text-[13px]">
        {parts.map((p) => (
          <li key={p.key}>
            <Link href={p.href} className="flex items-center gap-2.5 rounded-lg px-2 py-1.5 transition-colors duration-200 hover:bg-slate-50">
              <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: VAR[p.tone] }} aria-hidden />
              <span title={`${p.label}: ${p.n}`} className="min-w-0 flex-1 truncate text-slate-700">{p.label}</span>
              <span className="tabular-nums font-semibold text-slate-900">{p.n}</span>
              <span className="w-9 text-right text-[12px] tabular-nums text-slate-500">{total ? `${Math.round((p.n / total) * 100)}%` : "0%"}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

type TipRow = { name?: string | number; value?: number | string; color?: string; dataKey?: string | number };
/** Tooltip pill: the quarter, then one labelled figure per series. */
export function ChartTip({ active, payload, label }: { active?: boolean; payload?: TipRow[]; label?: string | number }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-100 px-3 py-2 text-[12.5px] shadow-md">
      <p className="mb-1 font-semibold text-slate-900">{label}</p>
      {payload.map((r) => (
        <p key={String(r.dataKey ?? r.name)} className="flex items-center gap-2 text-slate-600">
          <span className="h-2 w-2 rounded-full" style={{ background: r.color }} aria-hidden />
          <span>{r.name}</span><span className="ml-auto pl-4 font-semibold tabular-nums text-slate-900">{r.value}</span>
        </p>
      ))}
    </div>
  );
}

/** New versus decided per quarter: two smooth lines with a gradient fill, dashed horizontal grid, no axis lines. */
export function QuarterArea({ trend }: { trend: { quarter: string; new: number; decided: number }[] }) {
  const reduced = useReducedMotion();
  const data = trend.map((t) => ({ quarter: t.quarter, New: t.new, Decided: t.decided }));
  const series: [string, string, string][] = [["New", VAR.brand, "pf-new"], ["Decided", VAR.success, "pf-decided"]];
  return (
    <div className="h-[240px] w-full" role="img" aria-label="New and decided cases per quarter">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
          <defs>
            {series.map(([, c, id]) => (
              <linearGradient key={id} id={id} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={c} stopOpacity={0.28} /><stop offset="100%" stopColor={c} stopOpacity={0} />
              </linearGradient>
            ))}
          </defs>
          <CartesianGrid vertical={false} stroke={GRID} strokeDasharray="4 5" />
          <XAxis dataKey="quarter" axisLine={false} tickLine={false} tick={{ fill: MUTED, fontSize: 11 }} tickMargin={8} />
          <YAxis axisLine={false} tickLine={false} allowDecimals={false} tick={{ fill: MUTED, fontSize: 11 }} />
          <Tooltip content={<ChartTip />} cursor={{ stroke: GRID, strokeDasharray: "4 4" }} wrapperStyle={{ outline: "none" }} />
          {series.map(([k, c, id], i) => (
            <Area key={k} type="monotone" dataKey={k} stroke={c} strokeWidth={2} fill={`url(#${id})`} dot={false}
              activeDot={{ r: 4, strokeWidth: 2, stroke: c, fill: "rgb(var(--color-slate-100))" }}
              isAnimationActive={!reduced} animationDuration={700} animationBegin={i * 120} animationEasing="ease-out" />
          ))}
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

const RANK: Tone[] = ["brand", "info", "us", "warning", "success"];

/** A ranked list: name left, figure right, a thin bar underneath whose width glides in from zero. Colours cycle unless a tone is given. */
export function PillBars({ rows, href, limit = 6, tone }: {
  rows: { key: string | null; label: string; count: number }[]; href?: (r: { key: string | null; label: string }) => string; limit?: number; tone?: Tone;
}) {
  const [on, setOn] = useState(false);
  useEffect(() => { const t = requestAnimationFrame(() => setOn(true)); return () => cancelAnimationFrame(t); }, []);
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <ul className="space-y-3 text-[13px]">
      {rows.slice(0, limit).map((r, i) => {
        const name = <span className="truncate text-slate-800">{r.label}</span>;
        return (
          <li key={r.key ?? "none"}>
            <div className="flex items-baseline justify-between gap-3">
              <span className="min-w-0 truncate">{href ? <Link href={href(r)} className="hover:underline">{name}</Link> : name}</span>
              <span className="tabular-nums font-medium text-slate-900">{r.count}</span>
            </div>
            <span className="mt-1.5 block h-1 overflow-hidden rounded-full bg-slate-200/60">
              <span className="block h-full rounded-full" style={{
                width: on ? `${Math.max((r.count / max) * 100, 4)}%` : "0%", background: VAR[tone ?? RANK[i % RANK.length]],
                transition: `width 700ms ${EASE} ${i * 60}ms`,
              }} />
            </span>
          </li>
        );
      })}
      {rows.length > limit && <li className="text-[12px] text-slate-500">+{rows.length - limit} more</li>}
    </ul>
  );
}
