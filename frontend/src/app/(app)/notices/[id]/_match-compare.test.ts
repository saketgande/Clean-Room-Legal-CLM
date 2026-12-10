import { describe, expect, it } from "vitest";
import type { CourtCandidate, NoticeDetail } from "@/lib/types";
import { compareCase } from "./_match-compare";

const notice = {
  court_reference: { court_name: "City Civil Court, Hyderabad", court_level: null, case_number: "CS 412/2026",
    case_type: null, case_year: 2026, printed_cnr: null },
  parties: [{ name: "Orbit Supplies", role: "petitioner" }],
} as unknown as NoticeDetail;
const cand = {
  provider_case_id: "TSHY020041202026", court_name: "City Civil Court, Hyderabad", court_level: null,
  case_number: "CS/412/2026", filing_date: "2026-10-12", filing_year: 2026,
  parties: [{ name: "M/s Orbit Supplies Pvt Ltd", role: "petitioner" }, { name: "Dr Reddys", role: "respondent" }],
} as unknown as CourtCandidate;

describe("compareCase", () => {
  it("a blank side is 'unknown', never 'differs'; spelled-out names still match", () => {
    const v = Object.fromEntries(compareCase(notice, cand).map((r) => [r.label, r.verdict]));
    expect(v["Case number"]).toBe("same");
    expect(v["CNR"]).toBe("unknown");
    expect(v["Plaintiff / petitioner"]).toBe("same");
    expect(v["Defendant / respondent"]).toBe("unknown");
    expect(v["Filed"]).toBe("same");
  });
  it("different case numbers differ", () => {
    const r = compareCase(notice, { ...cand, case_number: "CS 418/2026" });
    expect(r[0].verdict).toBe("differs");
  });
});
