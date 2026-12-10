import { describe, expect, it } from "vitest";
import { reviewKeyAction } from "./_keys";

const press = (key: string, target: Partial<HTMLElement> = { tagName: "BODY" }, busy = false) =>
  reviewKeyAction({ key, target: target as unknown as EventTarget }, busy);

describe("reviewKeyAction", () => {
  it("maps the four keys", () => {
    expect(press("c")).toBe("confirm");
    expect(press("N")).toBe("reject");
    expect(press("j")).toBe("next");
    expect(press("k")).toBe("prev");
    expect(press("x")).toBeNull();
  });
  it("ignores typing in a field so 'n' in the reason box does not reject the case", () => {
    expect(press("n", { tagName: "INPUT" })).toBeNull();
    expect(press("c", { tagName: "TEXTAREA" })).toBeNull();
    expect(press("j", { tagName: "DIV", isContentEditable: true })).toBeNull();
  });
  it("ignores keys while a decision is saving, so a held key cannot decide twice", () => {
    expect(press("c", { tagName: "BODY" }, true)).toBeNull();
  });
  it("leaves browser shortcuts alone", () => {
    expect(reviewKeyAction({ key: "c", metaKey: true, target: null }, false)).toBeNull();
  });
});
