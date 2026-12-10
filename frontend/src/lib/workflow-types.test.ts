import { describe, expect, it } from "vitest";
import type { NoticeCategory, Workflow } from "@/lib/types";
import { NOTICE_STEP_LABEL, NOTICE_TYPES, isNoticeFlow, questionsFor, typeKey, typeOptions } from "./workflow-types";

const flow = (used_for: object[]) => ({ criteria: { used_for } }) as unknown as Workflow;
const cat = (key: string, name: string, active = true) => ({ key, name, active }) as NoticeCategory;

describe("notice workflow types", () => {
  it("lists the two notice types after the agreement forms, keyed so typeKey finds them", () => {
    const keys = typeOptions([]).map((t) => t.key);
    expect(keys).toEqual(NOTICE_TYPES.map((t) => t.key));
    expect(typeKey(flow([{ form: "notice", agreement_type: "them" }]))).toBe("notice::them");
    expect(typeKey(flow([{ form: "notice", agreement_type: null }]))).toBe("notice::");
  });

  it("tells a notice workflow from a request workflow, so the request picker can hide it", () => {
    expect(isNoticeFlow(flow([{ form: "notice", agreement_type: "us" }]))).toBe(true);
    expect(isNoticeFlow(flow([{ form: "new_agreement", agreement_type: "NDA" }]))).toBe(false);
    expect(isNoticeFlow(null)).toBe(false);
  });

  it("offers only the category as a condition, from active categories, labelled by name", () => {
    const qs = questionsFor([], "notice", "them", [cat("tax", "Tax"), cat("old", "Old", false)]);
    expect(qs).toEqual([{ field: "category", label: "Notice category", amount: false, options: ["tax"], optionLabels: { tax: "Tax" } }]);
    expect(questionsFor([], "notice", null)).toEqual([]);
  });

  it("names every notice step a system step can wait for", () => {
    expect(Object.keys(NOTICE_STEP_LABEL)).toHaveLength(10);
  });
});
