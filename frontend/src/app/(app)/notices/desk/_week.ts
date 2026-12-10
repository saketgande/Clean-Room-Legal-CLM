/* Pure helpers for My week: how the diary is grouped and when an outcome needs a result. */

import type { DiaryItem, HearingOutcome, RulingResult } from "@/lib/types";
import { courtWords } from "../_tone";

export const OUTCOME_LABEL: Record<HearingOutcome, string> = {
  adjourned: "Adjourned", part_heard: "Part heard", reserved: "Reserved", not_reached: "Not reached",
  order_passed: "Order passed", decided: "Decided", moved: "Moved", other: "Other",
};
export const RESULT_LABEL: Record<RulingResult, string> = { in_favour: "In our favour", against: "Against us", partly: "Partly", neutral: "Neutral" };
/** A result is asked for only when the court actually ruled. */
export const needsResult = (o: string) => o === "order_passed" || o === "decided";

// Diary grouping (dates are plain YYYY-MM-DD; compared as UTC days so the browser's zone cannot shift them).
const DAY = 86_400_000;
const utcDay = (iso: string) => Date.parse(iso.slice(0, 10) + "T00:00:00Z");
/** Monday of the week holding `d`, in days. */
const weekStart = (d: number) => d - ((new Date(d).getUTCDay() + 6) % 7) * DAY;

export interface DiaryGroup { id: string; title: string; danger?: boolean; items: DiaryItem[] }
/** Overdue deadlines first, then today, tomorrow, this week, next week; anything later is "Later". Empty groups are dropped. */
export function groupDiary(items: DiaryItem[], today: string): DiaryGroup[] {
  const t = utcDay(today), w = weekStart(t);
  const groups: DiaryGroup[] = [
    { id: "overdue", title: "Overdue", danger: true, items: [] }, { id: "today", title: "Today", items: [] },
    { id: "tomorrow", title: "Tomorrow", items: [] }, { id: "week", title: "This week", items: [] },
    { id: "next", title: "Next week", items: [] }, { id: "later", title: "Later", items: [] },
  ];
  const at = (id: string) => groups.find((g) => g.id === id)!;
  for (const i of [...items].sort((a, b) => a.date.localeCompare(b.date))) {
    const d = utcDay(i.date);
    const id = i.overdue || d < t ? "overdue" : d === t ? "today" : d === t + DAY ? "tomorrow"
      : weekStart(d) === w ? "week" : weekStart(d) === w + 7 * DAY ? "next" : "later";
    at(id).items.push(i);
  }
  return groups.filter((g) => g.items.length > 0);
}


/** Purpose then stage, once when they are the same words (the court often repeats one in the other). */
export const stagePurpose = (stage: string | null, purpose: string | null): string => {
  const a = courtWords(purpose), b = courtWords(stage);
  return (a && b && a.toLowerCase() !== b.toLowerCase() ? `${a} · ${b}` : a || b) || "—";
};

const COURT_FULL: Record<string, string> = {
  DLHC: "Delhi High Court", APHC: "Andhra Pradesh High Court", HBHC: "Telangana High Court", CGHC: "Chhattisgarh High Court",
  WBHC: "Calcutta High Court", BHC: "Bombay High Court", BOMHC: "Bombay High Court", MHC: "Madras High Court",
  KHC: "Karnataka High Court", SC: "Supreme Court",
};
/** A court code spelled out; names already written in full pass through unchanged. */
// A court written in capitals ("COMMERCIAL DISPUTES COURT, HYDERABAD.") reads as Title Case; codes map to names.
const titleCase = (s: string) => s.toLowerCase().replace(/\b([a-z])/g, (c) => c.toUpperCase()).replace(/\.$/, "");
export const courtFullName = (name: string | null): string => {
  const t = name?.trim() ?? "";
  if (!t) return "";
  const known = COURT_FULL[t.toUpperCase()];
  if (known) return known;
  return t.length > 6 && t === t.toUpperCase() ? titleCase(t) : t;
};
