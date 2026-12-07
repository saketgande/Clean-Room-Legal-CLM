import type { NoticeDetail, NoticeRow } from "@/lib/types";
import { describe, expect, it } from "vitest";
import {
  RAISED_BY_CLASS, RAISED_BY_LABEL, STATUS_LABEL, STATUS_TONE, caseSentence, canDo, daysLabel, matchMethodText, nextDeadlineLabel, waitingText,
  UNAVAILABLE, dateOrUnavailable, ourSide, caseNote,
} from "./shared";

describe("match method wording (FR-055)", () => {
  it("names how the case was linked", () => {
    /** Guards a linked case showing without the reason it was trusted. */
    expect(matchMethodText("cnr_verified")).toBe("CNR verified");
    expect(matchMethodText("case_number_match")).toBe("Case number match");
    expect(matchMethodText("single_name_match")).toBe("Single name match");
    expect(matchMethodText("confirmed_by_person", { id: "u1", name: "Priya Shah" })).toBe("Confirmed by Priya Shah");
  });
});

describe("deadline wording (FR-060)", () => {
  it("says days left, today and overdue", () => {
    /** Guards an overdue deadline reading as a positive count. */
    expect(daysLabel(3)).toBe("3 days left");
    expect(daysLabel(1)).toBe("1 day left");
    expect(daysLabel(0)).toBe("Due today");
    expect(daysLabel(-2)).toBe("2 days overdue");
  });

  it("shows where the date came from and flags an unconfirmed one", () => {
    /** Guards a counted-but-unconfirmed date looking like a settled one. */
    const d = { id: "d", kind: "notice" as const, due_date: "2026-12-01", source_label: "Notice wording", needs_confirmation: true, days_to_due: 4 };
    expect(nextDeadlineLabel(d)).toBe("4 days left · Notice wording (unconfirmed)");
    expect(nextDeadlineLabel(null)).toBe("No deadline");
  });
});

describe("statuses (FR-045)", () => {
  it("every status has a label and a tone, including acknowledged", () => {
    /** Guards the new acknowledged status rendering as undefined in the register. */
    expect(STATUS_LABEL.acknowledged).toBe("Acknowledged");
    for (const s of Object.keys(STATUS_LABEL) as (keyof typeof STATUS_LABEL)[]) expect(STATUS_TONE[s]).toBeTruthy();
  });

  it("formats the unacknowledged wait", () => {
    /** Guards minutes being shown raw for a notice waiting days. */
    expect(waitingText(null)).toBeNull();
    expect(waitingText(45)).toBe("45 min");
    expect(waitingText(180)).toBe("3 h");
    expect(waitingText(60 * 72)).toBe("3 d");
  });
});

describe("allowed actions (FR-099)", () => {
  it("only offers what the server allowed", () => {
    /** Guards the UI deciding action validity itself instead of reading allowed_actions. */
    expect(canDo(["close"], "close")).toBe(true);
    expect(canDo(["close"], "delete")).toBe(false);
    expect(canDo(undefined, "close")).toBe(false);
  });
});

describe("raised-by chip and case sentence", () => {
  /** Guards the old direction wording coming back: the chip follows who raised it, not which way the paper went. */
  it("labels both sides and keeps a class for each", () => {
    expect(RAISED_BY_LABEL).toEqual({ us: "Filed by us", them: "Filed against us" });
    expect(RAISED_BY_CLASS.us).not.toBe(RAISED_BY_CLASS.them);
  });
  const base = {
    raised_by: "them", legal_entity: { id: "e", name: "Amazon" }, counterparty_name: "Kapil", court: null,
  } as unknown as NoticeRow;
  const withCourt = { court_reference: { court_name: "Delhi HC", case_number: "CS 12/2026" } } as Partial<NoticeDetail>;
  it("words a court case in both directions", () => {
    expect(caseSentence({ ...base, ...withCourt })).toBe("Kapil filed this against Amazon in Delhi HC · CS 12/2026");
    expect(caseSentence({ ...base, raised_by: "us", ...withCourt })).toBe("Amazon filed this against Kapil in Delhi HC · CS 12/2026");
  });
  it("words a letter in both directions", () => {
    expect(caseSentence(base)).toBe("Kapil sent this to Amazon");
    expect(caseSentence({ ...base, raised_by: "us" })).toBe("Amazon sent this to Kapil");
  });
  it("drops what is missing instead of printing a placeholder", () => {
    expect(caseSentence({ ...base, counterparty_name: null })).toBe("This was sent to Amazon");
    expect(caseSentence({ ...base, legal_entity: null, ...withCourt })).toBe("Kapil filed this in Delhi HC · CS 12/2026");
    expect(caseSentence({ ...base, court_reference: { court_name: null, case_number: "CS 1" } } as never)).toBe("Kapil filed this against Amazon · CS 1");
  });
});

describe("Unavailable, our side and case notes (A3.12)", () => {
  /** Guards a missing court date turning into a dash or a guessed value, and a case row saying the wrong next thing. */
  it("reads a missing date as Unavailable", () => {
    expect(dateOrUnavailable(null)).toBe(UNAVAILABLE);
    expect(dateOrUnavailable("2026-12-10")).not.toBe(UNAVAILABLE);
  });
  it("words our side", () => {
    expect(ourSide({ identification: "identified", our_role: "respondent" })).toBe("We are the respondent");
    expect(ourSide({ identification: "needs_review", our_role: "respondent" })).toBe("We are the respondent");
    expect(ourSide({ identification: "unlikely", our_role: "respondent" })).toBe("Named as respondent");
    expect(ourSide({ identification: "identified", our_role: null })).toBe("Our side is not stated");
  });
  const c = (o: object) => ({ status: "pending", identification: "identified", decided_in_court: false, workflow_started: false, uncertainties: [], ...o }) as Parameters<typeof caseNote>[0];
  it("picks the note by state", () => {
    expect(caseNote(c({ status: "confirmed", workflow_started: true }))).toBe("Workflow started");
    expect(caseNote(c({ status: "confirmed", decided_in_court: true }))).toBe("History, no workflow");
    expect(caseNote(c({}))).toBe("Starting workflow…");
    expect(caseNote(c({ identification: "needs_review", uncertainties: ["Short name"] }))).toBe("Short name");
    expect(caseNote(c({ status: "rejected" }))).toBe("Not ours");
  });
});
