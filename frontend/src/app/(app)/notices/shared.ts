/* Shared by the register, the notice page and the admin screens, so a status
   colour or a wording can't drift between views. Dates are counted by the
   server only (POST /notices/deadline-preview); nothing here counts a deadline. */

import type {
  CourtMatchMethod, CourtMatchState, CourtSyncState, NamedRef, NoticeAction, NoticeCheckKey,
  NoticeClosureReason, NoticeDeadlineKind, NoticeDeadlineSummary, NoticeReceivedVia, NoticeReviewState,
  NoticeStatus, NoticeTab, NoticePriority, CourtLevel, NoticeRaisedBy, NoticeRow, NoticeDetail,
  CaseIdentificationClass, IdentifiedCase,
} from "@/lib/types";

export type Tone = "slate" | "blue" | "green" | "amber" | "red" | "violet";

export const STATUS_LABEL: Record<NoticeStatus, string> = {
  draft: "Draft", open: "Open", acknowledged: "Acknowledged", responded: "Responded",
  escalated: "Escalated", closed: "Closed",
};
export const STATUS_TONE: Record<NoticeStatus, Tone> = {
  draft: "slate", open: "blue", acknowledged: "violet", responded: "green", escalated: "red", closed: "slate",
};

export const CLOSURE_LABEL: Record<NoticeClosureReason, string> = {
  closed: "Closed", not_ours: "Not ours", moved_to_intake: "Moved to intake", decided: "Decided in court",
};

export const PRIORITY_TONE: Record<NoticePriority, Tone> = { Critical: "red", High: "amber", Medium: "blue", Low: "slate" };

export const TAB_LABEL: Record<NoticeTab, string> = {
  open: "Open", needs_review: "Needs review", confirm_match: "Confirm match", closed: "Closed", all: "All",
  mine: "My cases", to_check: "To check",
};

export const REVIEW_STATE_LABEL: Record<NoticeReviewState, string> = {
  reading: "Reading", matching: "Matching", needs_review: "Needs review", passed: "Checks passed",
  reviewed: "Reviewed", not_applicable: "Not applicable",
};
export const REVIEW_STATE_TONE: Record<NoticeReviewState, Tone> = {
  reading: "slate", matching: "slate", needs_review: "amber", passed: "green", reviewed: "green", not_applicable: "slate",
};

export const CHECK_LABEL: Record<NoticeCheckKey, string> = {
  reading: "Document read", entity: "Legal entity", category: "Category", deadline: "Deadline", court_case: "Court case",
};

export const RECEIVED_VIA_LABEL: Record<NoticeReceivedVia, string> = {
  courier: "Courier", process_server: "Process server", post: "Post", email: "Email", hand: "By hand", other: "Other",
};

export const COURT_LEVEL_LABEL: Record<CourtLevel, string> = {
  SC: "Supreme Court", HC: "High Court", DC: "District Court", TRIBUNAL: "Tribunal",
};

export const DEADLINE_KIND_LABEL: Record<NoticeDeadlineKind, string> = {
  notice: "Notice deadline", hearing: "Hearing", order: "Court order", person: "Set by a person",
};

export const SYNC_LABEL: Record<CourtSyncState, string> = {
  not_verified: "Not verified", ok: "Up to date", stale: "Out of date", failing: "Failing",
};
export const SYNC_TONE: Record<CourtSyncState, Tone> = {
  not_verified: "slate", ok: "green", stale: "amber", failing: "red",
};

export const MATCH_STATE_LABEL: Record<CourtMatchState, string> = {
  none: "No case", queued: "Looking for the case", waiting_refresh: "Waiting for the court record",
  linked: "Linked", needs_confirmation: "Confirm the match", left_unlinked: "Left unlinked",
  unavailable: "Court data unavailable",
};
export const MATCH_STATE_TONE: Record<CourtMatchState, Tone> = {
  none: "slate", queued: "slate", waiting_refresh: "slate", linked: "green",
  needs_confirmation: "amber", left_unlinked: "slate", unavailable: "slate",
};

/** How a case came to be linked (FR-055). `by` only matters for a person's confirmation. */
export function matchMethodText(method: CourtMatchMethod, by?: NamedRef | null): string {
  switch (method) {
    case "cnr_verified": return "CNR verified";
    case "case_number_match": return "Case number match";
    case "single_name_match": return "Single name match";
    case "confirmed_by_person": return by ? `Confirmed by ${by.name}` : "Confirmed by a person";
    case "auto_identified": return "Identified automatically";
  }
}

/** Server-computed per state and viewer (FR-099): the UI only ever asks this. */
export const canDo = (allowed: NoticeAction[] | undefined, action: NoticeAction): boolean =>
  !!allowed?.includes(action);

const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

/** "3 days left" / "10 days overdue" — the phrase a lawyer scans for (FR-060). */
export function daysLabel(days: number): string {
  if (days < 0) return `${plural(-days, "day")} overdue`;
  if (days === 0) return "Due today";
  return `${plural(days, "day")} left`;
}

export const deadlineTone = (days: number): Tone => (days < 0 ? "red" : days <= 3 ? "amber" : "green");

/** The register's deadline cell: the earliest active deadline, with where it came from. */
export function nextDeadlineLabel(d: NoticeDeadlineSummary | null): string {
  if (!d) return "No deadline";
  return `${daysLabel(d.days_to_due)} · ${d.source_label}${d.needs_confirmation ? " (unconfirmed)" : ""}`;
}

/** Time an owner has had a notice unacknowledged, e.g. "3 h" / "2 d". */
export function waitingText(minutes: number | null): string | null {
  if (minutes == null) return null;
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 60 * 48) return `${Math.floor(minutes / 60)} h`;
  return `${Math.floor(minutes / 1440)} d`;
}

export const fmtDate = (iso: string | null) =>
  iso
    ? new Date(iso + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })
    : "—";

export const RAISED_BY_LABEL: Record<NoticeRaisedBy, string> = { us: "Filed by us", them: "Filed against us" };
export const RAISED_BY_CLASS: Record<NoticeRaisedBy, string> = {
  them: "bg-brand-50 text-brand-700", us: "bg-us-subtle text-us",
};

/** The one sentence under the case title: who did what to whom, and where. Missing parts are dropped. */
export function caseSentence(n: NoticeRow & Partial<NoticeDetail>): string {
  const entity = n.legal_entity?.name ?? null;
  const other = n.counterparty_name ?? null;
  const caseNo = n.court_reference?.case_number ?? null;
  const court = n.court_reference?.court_name ?? null;
  const inCourt = !!(n.court || caseNo || court);
  const us = n.raised_by === "us";
  const [who, whom] = us ? [entity, other] : [other, entity];
  if (!inCourt) {
    if (who && whom) return `${who} sent this to ${whom}`;
    return who ? `${who} sent this` : whom ? `This was sent to ${whom}` : "";
  }
  const head = who && whom ? `${who} filed this against ${whom}` : who ? `${who} filed this` : whom ? `This was filed against ${whom}` : "Filed in court";
  return [court ? `${head} in ${court}` : head, caseNo].filter(Boolean).join(" · ");
}

export const UNAVAILABLE = "Unavailable";
/** A date the court record did not give is "Unavailable", never a guess or a dash. */
export const dateOrUnavailable = (iso: string | null | undefined) => (iso ? fmtDate(iso) : UNAVAILABLE);

export const IDENTIFICATION_LABEL: Record<CaseIdentificationClass, string> = {
  identified: "Identified", needs_review: "Needs review", unlikely: "Unlikely",
};
export const IDENTIFICATION_CLASS: Record<CaseIdentificationClass, string> = {
  identified: "bg-success-subtle text-success", needs_review: "bg-warning-subtle text-warning",
  unlikely: "bg-slate-50 text-slate-600",
};

type Found = Pick<IdentifiedCase, "identification" | "our_role">;
export function ourSide(c: Found): string {
  if (!c.our_role) return "Our side is not stated";
  return c.identification === "unlikely" ? "Named as respondent" : "We are the respondent";
}

/** The short note under the identification class; null when there is nothing to add. */
export function caseNote(c: Pick<IdentifiedCase, "status" | "identification" | "decided_in_court" | "workflow_started" | "uncertainties">): string | null {
  if (c.status === "rejected") return "Not ours";
  if (c.status === "confirmed") {
    if (c.decided_in_court) return "History, no workflow";
    return c.workflow_started ? "Workflow started" : null;
  }
  if (c.identification === "identified") return "Starting workflow…";
  if (c.identification === "needs_review") return c.uncertainties[0] ?? null;
  return null;
}
