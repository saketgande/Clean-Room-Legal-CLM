/* Where old /notices links go (Desk redesign, A4). */

const KEEP = ["raised_by", "legal_entity_id"] as const;
const FILTERS = [
  "q", "legal_entity_id", "category_id", "team_id", "owner_user_id", "status", "priority", "raised_by",
  "court_level", "court", "case_number", "received_from", "received_to", "deadline_from", "deadline_to",
  "unacknowledged", "unassigned", "court_stale", "page", "sort",
];

const WORKFLOWS_MINE = "/notices/desk";

function casesUrl(sp: URLSearchParams, state?: "history"): string {
  const q = new URLSearchParams();
  if (state) q.set("state", state);
  for (const k of KEEP) { const v = sp.get(k); if (v) q.set(k, v); }
  const s = q.toString();
  return `/notices/cases${s ? `?${s}` : ""}`;
}

/** The new URL for an old-style /notices query, or null when it is the plain landing page. */
export function legacyTarget(sp: URLSearchParams): string | null {
  const waiting = sp.get("waiting");
  if (waiting === "new_cases") return "/notices/discovery";
  if (waiting === "to_check") return "/notices/review";
  if (waiting === "mine") return WORKFLOWS_MINE;
  const tab = sp.get("tab");
  if (tab === "needs_review" || tab === "confirm_match") return "/notices/review";
  if (tab === "possible_cases") return "/notices/discovery";
  if (tab === "mine") return WORKFLOWS_MINE;
  if (tab === "closed") return casesUrl(sp, "history");
  if (tab || FILTERS.some((k) => sp.has(k))) return casesUrl(sp);
  return null;
}

/** /notices/register is now All cases; `view=closed` is the history list. */
export const registerTarget = (sp: URLSearchParams) => casesUrl(sp, sp.get("view") === "closed" ? "history" : undefined);

/** Old triage queues: found cases go to Case discovery, everything else to Human review. */
export const triageTarget = (queue: string | null) => (queue === "possible_cases" ? "/notices/discovery" : "/notices/review");
