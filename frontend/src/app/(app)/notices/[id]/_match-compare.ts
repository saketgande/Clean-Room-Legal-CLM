/* What the notice says vs what the court record says, one row per detail.
   "Cannot tell" whenever either side is blank: a missing value is not a mismatch. */

import type { CourtCandidate, CourtPartyRole, NoticeDetail } from "@/lib/types";
import { COURT_LEVEL_LABEL, fmtDate } from "../shared";

export type Verdict = "same" | "differs" | "unknown";
export interface CompareRow { label: string; notice: string | null; record: string | null; verdict: Verdict }

const NOISE = new Set(["m", "s", "ms", "pvt", "private", "ltd", "limited", "the", "and", "of", "co", "company"]);
const words = (s: string) => s.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w && !NOISE.has(w));
const flat = (s: string) => s.toUpperCase().replace(/[^A-Z0-9]/g, "");

/** One name contained in the other counts as the same (the record usually spells it longer). */
function sameName(a: string, b: string): boolean {
  const x = new Set(words(a)), y = new Set(words(b));
  if (!x.size || !y.size) return false;
  const [small, big] = x.size <= y.size ? [x, y] : [y, x];
  return [...small].every((w) => big.has(w));
}

const verdict = (a: string | null, b: string | null, eq: (a: string, b: string) => boolean): Verdict =>
  !a?.trim() || !b?.trim() ? "unknown" : eq(a, b) ? "same" : "differs";

const SIDE_A: CourtPartyRole[] = ["petitioner", "complainant", "applicant", "appellant"];
const SIDE_B: CourtPartyRole[] = ["respondent", "accused"];
const names = (ps: { name: string; role: CourtPartyRole }[], roles: CourtPartyRole[]) =>
  ps.filter((p) => roles.includes(p.role)).map((p) => p.name).join("; ") || null;

export function compareCase(n: NoticeDetail, c: CourtCandidate): CompareRow[] {
  const ref = n.court_reference;
  const row = (label: string, notice: string | null, record: string | null, eq: (a: string, b: string) => boolean): CompareRow =>
    ({ label, notice, record, verdict: verdict(notice, record, eq) });
  const cnr = c.provider_case_id && /^[A-Z0-9]{16}$/.test(c.provider_case_id) ? c.provider_case_id : null;
  const anyMatch = (a: string, b: string) => b.split("; ").some((x) => sameName(a, x)) || a.split("; ").some((x) => sameName(x, b));
  return [
    row("Case number", ref.case_number, c.case_number, (a, b) => flat(a) === flat(b)),
    row("CNR", ref.printed_cnr, cnr, (a, b) => flat(a) === flat(b)),
    row("Court", ref.court_name,
      c.court_name ? c.court_name + (c.court_level ? ` · ${COURT_LEVEL_LABEL[c.court_level]}` : "") : null,
      (a, b) => sameName(a, b) || sameName(b, a)),
    row("Plaintiff / petitioner", names(n.parties, SIDE_A), names(c.parties, SIDE_A), anyMatch),
    row("Defendant / respondent", names(n.parties, SIDE_B), names(c.parties, SIDE_B), anyMatch),
    row("Filed", ref.case_year ? String(ref.case_year) : null,
      c.filing_date ? fmtDate(c.filing_date) : c.filing_year ? String(c.filing_year) : null,
      (a, b) => b.includes(a)),
  ];
}
