"use client";

/* My department: read-only list of the department's open cases and the steps asked of this viewer as business contact. */

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Building2, Inbox } from "lucide-react";
import { ErrorState, SkeletonRows, TD, TH, THead, TR } from "@/components/ui";
import { noticesApi } from "@/lib/endpoints";
import { NoticesHeader } from "../_header";
import { fmtDate } from "../shared";
import { Chip, OUTCOME_TONE, RiskChip, Section, StatusChip } from "../_tone";
import { Owner, ROW_CLS, TABLE_CLS, TH_CLS } from "../cases/_table";
import { OUTCOME_LABEL } from "../desk/_week";

const link = (id: string) => `/notices/${id}?tab=summary#actions`;

export default function DepartmentPage() {
  const q = useQuery({ queryKey: ["notices", "department"], queryFn: noticesApi.department });
  const d = q.data;
  return (
    <div className="space-y-4">
      <NoticesHeader active="department" />
      {q.isLoading ? <SkeletonRows /> : q.isError ? <ErrorState error={q.error} /> : d && (
        <>
          <Section title="Open cases in your department" icon={<Building2 size={14} strokeWidth={1.75} />} tone="brand" count={d.cases.length}>
              {d.cases.length === 0 ? <p className="px-5 py-4 text-[13px] text-slate-500">No open cases in your department.</p> : (
                <div className="max-h-[calc(100vh-14rem)] overflow-auto">
                <table className={TABLE_CLS}>
                  <THead className="bg-slate-100"><TR className="hover:bg-transparent">{["Case", "Status", "Risk", "Next hearing", "Last outcome", "Owner"].map((h) => <TH key={h} className={`${TH_CLS} ${h === "Next hearing" ? "text-right" : ""}`}>{h}</TH>)}</TR></THead>
                  <tbody>{d.cases.map((c) => (
                    <TR key={c.id} className={ROW_CLS}>
                      <TD><Link className="text-[13px] font-semibold text-slate-900 hover:underline" href={link(c.id)}>{c.title}</Link></TD>
                      <TD><StatusChip status={c.court_status} stale={c.court_data_stale} /></TD>
                      <TD><RiskChip risk={c.risk} /></TD>
                      <TD className="text-right tabular-nums">{c.next_hearing_date ? fmtDate(c.next_hearing_date) : "None"}</TD>
                      <TD>{c.last_outcome ? <Chip tone={OUTCOME_TONE[c.last_outcome]}>{OUTCOME_LABEL[c.last_outcome]}</Chip> : "None"}</TD>
                      <TD>{c.owner?.name ? <Owner name={c.owner.name} /> : <span className="text-slate-500">No owner</span>}</TD>
                    </TR>
                  ))}</tbody>
                </table>
                </div>
              )}
          </Section>
          <Section title="Asked of you" icon={<Inbox size={14} strokeWidth={1.75} />} tone="info" count={d.actions.length}>
            <div className="px-4 py-3">
              {d.actions.length === 0 ? <p className="text-[13px] text-slate-500">Nothing is asked of you right now.</p> : (
                <ul className="divide-y divide-slate-200 text-[13px]">{d.actions.map((a) => (
                  <li key={`${a.notice_id}:${a.step_id}`} className="flex items-center justify-between gap-3 py-2">
                    <Link className="font-medium text-brand-700 hover:underline" href={link(a.notice_id)}>{a.title}: {a.step_name}</Link>
                    <span className={a.overdue ? "text-danger" : "text-slate-500"}>{a.due_at ? `Due ${fmtDate(a.due_at)}` : "No due date"}</span>
                  </li>
                ))}</ul>
              )}
            </div>
          </Section>
        </>
      )}
    </div>
  );
}
