import { describe, expect, it } from "vitest";
import { legacyTarget, registerTarget, triageTarget } from "./_links";

const t = (q: string) => legacyTarget(new URLSearchParams(q));

describe("legacyTarget", () => {
  it("leaves the plain landing page alone", () => expect(t("")).toBeNull());
  it("sends every old waiting value and queue tab to its new step", () => {
    /** Guards old bookmarks landing on a deleted Home or triage queue. */
    expect(t("waiting=new_cases")).toBe("/notices/discovery");
    expect(t("waiting=to_check")).toBe("/notices/review");
    expect(t("waiting=mine")).toBe("/notices/desk");
    expect(t("tab=needs_review")).toBe("/notices/review");
    expect(t("tab=confirm_match")).toBe("/notices/review");
    expect(t("tab=possible_cases")).toBe("/notices/discovery");
    expect(t("tab=mine")).toBe("/notices/desk");
  });
  it("sends closed to history and other filters to Confirmed cases, keeping raised_by and entity", () => {
    expect(t("tab=closed")).toBe("/notices/cases?state=history");
    expect(t("tab=closed&raised_by=us&x=1")).toBe("/notices/cases?state=history&raised_by=us");
    expect(t("unacknowledged=true")).toBe("/notices/cases");
    expect(t("tab=open&legal_entity_id=e1&status=open")).toBe("/notices/cases?legal_entity_id=e1");
  });
});

describe("registerTarget / triageTarget", () => {
  it("maps the register to Confirmed cases and view=closed to history", () => {
    expect(registerTarget(new URLSearchParams(""))).toBe("/notices/cases");
    expect(registerTarget(new URLSearchParams("view=closed&raised_by=them"))).toBe("/notices/cases?state=history&raised_by=them");
  });
  it("sends possible_cases to discovery and every other queue to review", () => {
    expect(triageTarget("possible_cases")).toBe("/notices/discovery");
    expect(triageTarget("needs_review")).toBe("/notices/review");
    expect(triageTarget(null)).toBe("/notices/review");
  });
});
