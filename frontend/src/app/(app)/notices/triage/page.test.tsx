import { describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";

const m = vi.hoisted(() => ({ replace: vi.fn(), qs: "" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: m.replace }),
  useSearchParams: () => new URLSearchParams(m.qs),
}));
import TriagePage from "./page";

describe("triage redirect", () => {
  /** Guards a bookmarked triage link dead-ending now that the page is gone. */
  it.each([
    ["", "/notices/review"],
    ["queue=needs_review", "/notices/review"],
    ["queue=confirm_match", "/notices/review"],
    ["queue=possible_cases", "/notices/discovery"],
  ])("sends ?%s to %s", async (qs, to) => {
    m.replace.mockClear(); m.qs = qs;
    render(<TriagePage />);
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith(to));
  });
});
