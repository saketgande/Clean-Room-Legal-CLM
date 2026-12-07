import { describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";

const m = vi.hoisted(() => ({ replace: vi.fn(), qs: "scope=mine&blocked_only=true" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: m.replace }),
  useSearchParams: () => new URLSearchParams(m.qs),
}));
import Page from "./page";

describe("old workflows board", () => {
  /** Guards old links and notifications landing on a dead page instead of My desk, or losing their query string. */
  it("redirects to My desk and keeps the query string", async () => {
    render(<Page />);
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith("/notices/desk?scope=mine&blocked_only=true"));
  });
});
