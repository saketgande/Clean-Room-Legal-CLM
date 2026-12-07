/* All cases filters <-> URL. The URL is the only state, so a link, a chip and the rail all say the same thing. */

import type { CaseListParams, CourtStatus, NoticePeriod } from "@/lib/types";

export const STR_KEYS = ["legal_entity_id", "raised_by", "court_status", "department", "risk", "court", "age", "q"] as const;
export const BOOL_KEYS = ["mine", "team", "waiting_on_me", "blocked", "no_owner", "no_counsel", "outcome_missing", "to_review"] as const;
export const PAGE_SIZE = 50;
export const SORTS = ["hearing", "last_move", "title", "filed", "decided", "risk"] as const;

export const COURT_STATUS_LABEL: Record<CourtStatus, string> = {
  hearing_scheduled: "Hearing scheduled", awaiting_update: "Waiting for court update", no_date: "No date, active",
  stale: "Stale", decided_to_close: "Decided — to close", pre_court: "Notice stage", closed: "Closed / Decided",
};
const BOOL_LABEL: Record<(typeof BOOL_KEYS)[number], string> = {
  mine: "Mine", team: "My team", waiting_on_me: "Waiting on me", blocked: "Only blocked", no_owner: "Needs an owner",
  no_counsel: "No counsel", outcome_missing: "Outcome missing", to_review: "To review",
};
const AGE_LABEL: Record<string, string> = { lt1: "Under 1 year", "1to2": "1–2 years", "2to5": "2–5 years", "5plus": "5+ years", unknown: "Age unknown" };

export function parseParams(sp: URLSearchParams): CaseListParams {
  const p: Record<string, unknown> = { state: sp.get("state") === "history" ? "history" : "active" };
  for (const k of STR_KEYS) { const v = sp.get(k); if (v) p[k] = v; }
  for (const k of BOOL_KEYS) if (sp.get(k) === "1") p[k] = true;
  const period = sp.get("period"); if (period) p.period = period as NoticePeriod;
  const sort = sp.get("sort"); if (sort && (SORTS as readonly string[]).includes(sort)) p.sort = sort;
  if (sp.get("desc") === "1") p.desc = true;
  const page = Number(sp.get("page")); if (page > 1) p.page = Math.floor(page);
  return p as CaseListParams;
}

/** Defaults are left out so the plain page keeps a plain URL. */
export function toQuery(p: CaseListParams): string {
  const o = new URLSearchParams();
  if (p.state === "history") o.set("state", "history");
  for (const k of STR_KEYS) if (p[k]) o.set(k, String(p[k]));
  for (const k of BOOL_KEYS) if (p[k]) o.set(k, "1");
  if (p.period && p.period !== "all") o.set("period", p.period);
  if (p.sort && p.sort !== "hearing") o.set("sort", p.sort);
  if (p.desc) o.set("desc", "1");
  if (p.page && p.page > 1) o.set("page", String(p.page));
  return o.toString();
}

/** Removable chips for every active filter (state, period, sort and page have their own controls). */
export function chips(p: CaseListParams, entityName: (id: string) => string): { key: keyof CaseListParams; label: string }[] {
  const out: { key: keyof CaseListParams; label: string }[] = [];
  if (p.legal_entity_id) out.push({ key: "legal_entity_id", label: `Entity: ${entityName(p.legal_entity_id)}` });
  if (p.raised_by) out.push({ key: "raised_by", label: p.raised_by === "us" ? "Filed by us" : "Filed against us" });
  if (p.court_status) out.push({ key: "court_status", label: `Status: ${COURT_STATUS_LABEL[p.court_status] ?? p.court_status}` });
  if (p.department) out.push({ key: "department", label: p.department === "none" ? "No department" : `Department: ${p.department}` });
  if (p.risk) out.push({ key: "risk", label: p.risk === "none" ? "No risk set" : `Risk: ${p.risk}` });
  if (p.court) out.push({ key: "court", label: `Court: ${p.court}` });
  if (p.age) out.push({ key: "age", label: AGE_LABEL[p.age] ?? p.age });
  for (const k of BOOL_KEYS) if (p[k]) out.push({ key: k, label: BOOL_LABEL[k] });
  if (p.q) out.push({ key: "q", label: `Search: ${p.q}` });
  return out;
}
export const QUICK = ["waiting_on_me", "team", "no_owner", "blocked"] as const;
export const quickLabel = (k: (typeof QUICK)[number]) => BOOL_LABEL[k];

export const AGE_OPTIONS = [["lt1", "Under 1 year"], ["1to2", "1–2 years"], ["2to5", "2–5 years"], ["5plus", "Over 5 years"], ["unknown", "Unknown"]] as const;
export const PERIOD_OPTIONS = [["30d", "30 days"], ["90d", "90 days"], ["1y", "1 year"], ["all", "All"]] as const;
/** Toggle chips under the filter row, in the order a lawyer reaches for them. */
export const ATTENTION = ["waiting_on_me", "mine", "team", "no_owner", "blocked", "outcome_missing", "to_review", "no_counsel"] as const;
export const attentionLabel = (k: (typeof ATTENTION)[number]) => (k === "to_review" ? "Court changes to review" : BOOL_LABEL[k]);

/** One-click views: each sets only params that exist, and replaces every other filter. */
export const VIEWS: { id: string; label: string; set: Partial<CaseListParams> }[] = [
  { id: "open", label: "All open", set: {} },
  { id: "hearing", label: "Hearing scheduled", set: { court_status: "hearing_scheduled" } },
  { id: "stale", label: "Stale", set: { court_status: "stale" } },
  { id: "close", label: "Decided — to close", set: { court_status: "decided_to_close" } },
  { id: "owner", label: "Needs an owner", set: { no_owner: true } },
  { id: "high", label: "High risk", set: { risk: "high" } },
];
/** Only the filters decide whether a view is active; sort, page and period do not. */
const filterQuery = (p: CaseListParams) => toQuery({ ...p, state: "active", sort: undefined, desc: undefined, page: undefined, period: undefined });
export const activeView = (p: CaseListParams) => VIEWS.find((v) => filterQuery({ state: "active", ...v.set }) === filterQuery(p))?.id;
export const hasFilters = (p: CaseListParams) => filterQuery(p) !== "";
/** Everything a filter can set, cleared; state and sort stay. */
export const CLEARED: Partial<CaseListParams> = Object.fromEntries([...STR_KEYS, ...BOOL_KEYS, "period"].map((k) => [k, undefined]));
