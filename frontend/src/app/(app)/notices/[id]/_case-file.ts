/* Case-file helpers shared by the header, hearings and updates cards (plan A5.3 labels, A5.5 outcome rules). */

import type { CourtStatus, HearingOutcome, NoticeRisk, RulingResult } from "@/lib/types";
import { needsResult } from "../desk/_week";

export const COURT_STATUS_LABEL: Record<CourtStatus, string> = {
  hearing_scheduled: "Hearing scheduled", awaiting_update: "Waiting for court update", no_date: "No date, active",
  stale: "Stale", decided_to_close: "Decided — to close", pre_court: "Notice stage", closed: "Closed / Decided",
};
export const RISK_LABEL: Record<NoticeRisk, string> = { high: "High", medium: "Medium", low: "Low" };

/** The outcomes a person may record ("moved" is only ever written by the court). */
export const RECORDABLE: Exclude<HearingOutcome, "moved">[] =
  ["adjourned", "part_heard", "reserved", "not_reached", "order_passed", "decided", "other"];

/** Same rules as the server (A5.5), so a bad form is stopped before it is sent. */
export function outcomeError(f: { outcome: string; result: RulingResult | ""; nextDate: string }, hearingDate: string): string | null {
  if (needsResult(f.outcome) && !f.result) return "Say what the court decided (a result is needed for this outcome).";
  if (f.nextDate && f.nextDate <= hearingDate) return "The next date must be after the hearing date.";
  return null;
}
