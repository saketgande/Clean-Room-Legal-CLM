"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { EmptyState, Table, TD, TH, THead, TR } from "@/components/ui";
import type { IdentifiedCase } from "@/lib/types";
import { IDENTIFICATION_CLASS, IDENTIFICATION_LABEL, UNAVAILABLE, caseNote, dateOrUnavailable, fmtDate, ourSide } from "../shared";

const unav = (v: string) => (v === UNAVAILABLE ? "text-slate-500 italic" : "");

/** A decided case has no next hearing: say so instead of "Unavailable", which would read as a gap in the record. */
function nextHearing(c: IdentifiedCase): string {
  if (c.decided_in_court && !c.next_hearing_date) return "None (decided)";
  return dateOrUnavailable(c.next_hearing_date);
}

export function DiscoveryTable({ items }: { items: IdentifiedCase[] }) {
  const router = useRouter();
  if (items.length === 0) return <EmptyState title="No cases here" description="Nothing matches these filters." />;
  return (
    <Table>
      <THead>
        <tr>
          <TH>Case</TH><TH>Court</TH><TH>Matched name</TH><TH>Filed</TH><TH>Next hearing</TH><TH>Status</TH><TH>Identification</TH>
        </tr>
      </THead>
      <tbody>
        {items.map((c) => {
          const filed = dateOrUnavailable(c.filing_date);
          const next = nextHearing(c);
          const note = caseNote(c);
          const status = c.decided_in_court && c.decision_date ? `Decided ${fmtDate(c.decision_date)}` : c.case_status ?? UNAVAILABLE;
          return (
            <TR key={c.id} className="cursor-pointer" onClick={() => router.push(`/notices/review?candidate=${c.id}`)}>
              <TD>
                <Link href={`/notices/review?candidate=${c.id}`} className="font-semibold text-slate-900 hover:underline" onClick={(e) => e.stopPropagation()}>
                  {c.title}
                </Link>
                <div className="text-xs text-slate-500">{c.case_number ?? UNAVAILABLE} · {ourSide(c)}</div>
              </TD>
              <TD>{c.court_name ?? UNAVAILABLE}</TD>
              <TD><span className="rounded bg-warning-subtle px-1">{c.matched_party ?? c.matched_aliases[0] ?? UNAVAILABLE}</span></TD>
              <TD><span className={unav(filed)}>{filed}</span></TD>
              <TD><span className={`font-semibold ${unav(next)}`}>{next}</span></TD>
              <TD><span className={unav(status)}>{status}</span></TD>
              <TD>
                <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ${IDENTIFICATION_CLASS[c.identification]}`}>
                  {IDENTIFICATION_LABEL[c.identification]} · {c.score.toFixed(2)}
                </span>
                {note && <div className="text-xs text-slate-500">{note}</div>}
              </TD>
            </TR>
          );
        })}
      </tbody>
    </Table>
  );
}
