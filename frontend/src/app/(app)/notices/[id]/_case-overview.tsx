"use client";

/* The seven key dates with a source each. The server counts every date; nothing here substitutes one for another,
   so a missing date reads "Unavailable". Used by the case file's Summary and the desk's preview. */

import { Card } from "./_card";
import type { KeyDate } from "@/lib/types";
import { UNAVAILABLE, fmtDate } from "../shared";

const fmtTime = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** "9 Dec 2026 · in 8 days" for a hearing. A "next" hearing already in the past means the court
    record has not been updated since that listing, so say that rather than "588 days ago". */
const away = (iso: string, now = new Date()) => {
  const d = Math.round((new Date(iso + "T00:00:00").getTime() - new Date(now.toDateString()).getTime()) / 86400000);
  return d === 0 ? "today" : d > 0 ? `in ${d} day${d === 1 ? "" : "s"}` : "this date has passed; the court record has no newer date";
};

export function KeyDatesTable({ dates }: { dates: KeyDate[] }) {
  return (
    <Card title="Key dates" count={dates.length} flush>
      <table className="w-full text-left text-[13px]">
        <thead>
          <tr className="border-b border-slate-200">
            <th className="px-4 py-2 text-[12px] font-medium text-slate-500">Date</th><th className="px-4 py-2 text-[12px] font-medium text-slate-500">Value</th><th className="px-4 py-2 text-[12px] font-medium text-slate-500">Source</th>
          </tr>
        </thead>
        <tbody>
          {dates.map((d, i) => {
            const shown = d.at ? fmtTime(d.at) : d.value ? fmtDate(d.value) : null;
            const lead = d.key === "next_hearing";
            return (
              <tr key={d.key} className={`border-b border-slate-200 transition-colors last:border-0 hover:bg-slate-50`} data-first={i === 0}>
                <td className={`px-4 py-2 ${lead ? "font-semibold text-slate-900" : "text-slate-700"}`}>{d.label}</td>
                <td className={`px-4 py-2 ${lead ? "text-[15px] font-semibold text-slate-900" : "text-slate-900"}`}>
                  {shown ? <>{shown}{lead && d.value && <span className="font-normal text-slate-600"> · {away(d.value)}</span>}</> : <span className="text-slate-500">{UNAVAILABLE}</span>}
                </td>
                <td className="px-4 py-2 text-slate-600">{shown ? (d.source ?? "—") : (d.note ?? "—")}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}
