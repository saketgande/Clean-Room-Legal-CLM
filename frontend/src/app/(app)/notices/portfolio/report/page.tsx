"use client";

/* Printable quarterly report. "Print / Save as PDF" is the browser's own print; the CSS below hides the app shell. */

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Download, Printer } from "lucide-react";
import { Button, EmptyState, ErrorState, SkeletonRows } from "@/components/ui";
import { useToast } from "@/components/toast";
import { noticesApi } from "@/lib/endpoints";
import { NoticesHeader } from "../../_header";
import { PillBars } from "../_charts";

export function currentQuarter(d = new Date()) {
  return `${d.getFullYear()}-Q${Math.floor(d.getMonth() / 3) + 1}`;
}
function recentQuarters(n = 8) {
  const d = new Date();
  let y = d.getFullYear(), q = Math.floor(d.getMonth() / 3) + 1;
  return Array.from({ length: n }, () => { const k = `${y}-Q${q}`; if (--q === 0) { q = 4; y -= 1; } return k; });
}

export default function QuarterlyReportPage() {
  const router = useRouter();
  const { notify } = useToast();
  const quarter = useSearchParams().get("quarter") || currentQuarter();
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary });
  const seeAll = !!summary.data?.viewer.can_see_all;
  const q = useQuery({ queryKey: ["notices", "report", quarter], queryFn: () => noticesApi.quarterlyReport(quarter), enabled: seeAll });
  const r = q.data;
  const quarters = Array.from(new Set([quarter, ...recentQuarters()]));
  return (
    <div className="space-y-4">
      <style>{`@media print { .aerail, header, nav, [data-print-hide] { display: none !important; } body { background: none; } }`}</style>
      <div data-print-hide><NoticesHeader active="portfolio" /></div>
      {summary.isLoading ? <SkeletonRows /> : !seeAll ? (
        <EmptyState title="The report is for the legal team leads" description="Ask a team lead for the quarterly report." />
      ) : (
        <>
          <div data-print-hide className="flex flex-wrap items-center gap-2">
            <label className="text-[13px] text-slate-600" htmlFor="quarter">Quarter</label>
            <select id="quarter" value={quarter} onChange={(e) => router.replace(`/notices/portfolio/report?quarter=${e.target.value}`)}
              className="rounded-full bg-slate-200/60 px-3 py-1 text-[13px] font-medium text-slate-800 transition-colors hover:bg-slate-200 focus:outline-none focus:ring-2 focus:ring-brand-500/35">
              {quarters.map((k) => <option key={k} value={k}>{k}</option>)}
            </select>
            <Button variant="outline" onClick={() => window.print()}><Printer className="h-4 w-4" aria-hidden />Print / Save as PDF</Button>
            <a href={`/api/notices/reports/quarterly?quarter=${quarter}&format=xlsx`} data-quarter={quarter}
              onClick={(e) => { e.preventDefault(); noticesApi.downloadQuarterlyXlsx(quarter).catch(() => notify("Could not download the Excel file", "error")); }}
              className="inline-flex items-center gap-1 text-[13px] font-medium text-brand-700 hover:underline"><Download className="h-4 w-4" aria-hidden />Download Excel</a>
            <Link href="/notices/portfolio" className="ml-auto text-[13px] text-slate-600 hover:underline">Back to portfolio</Link>
          </div>
          {q.isLoading ? <SkeletonRows /> : q.error || !r ? <ErrorState error={q.error} /> : (
            <article className="space-y-6 rounded-2xl border border-slate-200/70 bg-slate-100 p-6 shadow-card text-[13px] [&_td]:py-1 [&_th]:py-1 [&_thead]:border-b [&_thead]:border-slate-300 [&_tbody_tr]:border-b [&_tbody_tr]:border-slate-200 print:border-0 print:p-0">
              <h1 className="border-b border-slate-200 pb-3 text-[24px] font-bold tracking-[-0.03em] text-slate-900">Notices report, {r.quarter} ({r.start} to {r.end})</h1>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
                {([["New cases", r.new], ["Decided", r.decided]] as const).map(([l, n]) => (
                  <div key={l} className="rounded-2xl bg-slate-50 px-4 py-3"><p className="text-[30px] font-semibold leading-none tracking-[-0.03em] tabular-nums text-slate-900">{n}</p><p className="mt-1 text-[12.5px] font-medium text-slate-600">{l}</p></div>
                ))}
              </div>
              <p>Rulings: in favour {r.rulings.in_favour ?? 0}, against {r.rulings.against ?? 0}, partly {r.rulings.partly ?? 0}, neutral {r.rulings.neutral ?? 0}.</p>
              <section aria-label="Open cases by risk and department"><h2 className="mb-1.5 border-b border-slate-300 pb-1 text-[14px] font-semibold text-slate-900">Open cases at quarter end</h2>
                <table className="w-full"><thead><tr className="text-left"><th>Department</th><th>High</th><th>Medium</th><th>Low</th><th>No risk</th></tr></thead>
                  <tbody>{r.matrix.map((m) => <tr key={m.department ?? "none"}><td>{m.department ?? "No department"}</td><td>{m.high}</td><td>{m.medium}</td><td>{m.low}</td><td>{m.none}</td></tr>)}</tbody></table></section>
              <div className="grid gap-4 md:grid-cols-2">
                {([["By court", r.by_court], ["By entity", r.by_entity]] as const).map(([t, rows]) => (
                  <section key={t} aria-label={t}><h2 className="mb-1.5 border-b border-slate-300 pb-1 text-[14px] font-semibold text-slate-900">{t}</h2>
                    {rows.length === 0 ? <p className="text-slate-500">None.</p> : <PillBars rows={rows} limit={8} />}</section>
                ))}
              </div>
              <section aria-label="High-risk cases"><h2 className="mb-1.5 border-b border-slate-300 pb-1 text-[14px] font-semibold text-slate-900">High-risk cases</h2>
                {r.high_risk.length === 0 ? <p className="text-slate-500">None.</p> : (
                  <table className="w-full"><thead><tr className="text-left"><th>Case</th><th>Status</th><th>Last outcome</th><th>Next hearing</th></tr></thead>
                    <tbody>{r.high_risk.map((c) => <tr key={c.id}><td>{c.title}</td><td>{c.case_status ?? c.status}</td><td>{c.last_outcome?.replace("_", " ") ?? "-"}</td><td>{c.next_hearing_date ?? "-"}</td></tr>)}</tbody></table>)}</section>
              <section aria-label="Decisions taken"><h2 className="mb-1.5 border-b border-slate-300 pb-1 text-[14px] font-semibold text-slate-900">Decisions taken</h2>
                {r.decisions.length === 0 ? <p className="text-slate-500">None.</p> : (
                  <table className="w-full"><thead><tr className="text-left"><th>Case</th><th>Step</th><th>Choice</th><th>By</th><th>When</th></tr></thead>
                    <tbody>{r.decisions.map((d, i) => <tr key={i}><td>{d.title}</td><td>{d.step}</td><td>{d.choice}</td><td>{d.by}</td><td>{d.at.slice(0, 10)}</td></tr>)}</tbody></table>)}</section>
            </article>
          )}
        </>
      )}
    </div>
  );
}
