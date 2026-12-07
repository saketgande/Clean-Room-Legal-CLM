import { describe, expect, it } from "vitest";
import { caseUrl, resolveTab } from "./_tabs";

describe("resolveTab", () => {
  it("maps the old tab names so existing links keep opening the right section", () => {
    expect(resolveTab("overview")).toBe("summary");
    expect(resolveTab("document")).toBe("papers");
    expect(resolveTab("requests")).toBe("legal");
  });
  it("keeps new names and falls back to the summary for anything else", () => {
    expect(resolveTab("court")).toBe("court");
    expect(resolveTab("activity")).toBe("activity");
    expect(resolveTab("nonsense")).toBe("summary");
    expect(resolveTab(null)).toBe("summary");
  });
});

describe("caseUrl", () => {
  it("adds edit and doc only on Papers, where they mean something", () => {
    expect(caseUrl("n1", "papers", { edit: true })).toBe("/notices/n1?tab=papers&edit=1");
    expect(caseUrl("n1", "papers", { doc: "o:1" })).toBe("/notices/n1?tab=papers&doc=o%3A1");
    expect(caseUrl("n1", "court", { edit: true, doc: "x" })).toBe("/notices/n1?tab=court");
  });
});
