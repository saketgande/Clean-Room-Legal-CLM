import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const api = vi.hoisted(() => ({ cases: vi.fn(), fix: vi.fn(), summary: vi.fn() }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: {
    cases: api.cases, fix: api.fix, summary: api.summary, categories: vi.fn().mockResolvedValue([]),
    departments: vi.fn().mockResolvedValue([]), assignees: vi.fn().mockResolvedValue({ users: [], teams: [] }),
  },
  partiesApi: { entities: vi.fn().mockResolvedValue([]) },
}));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("next/link", () => ({ default: (p: { href: string; children: ReactNode }) => <a href={p.href}>{p.children}</a> }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/notices/fix", useSearchParams: () => new URLSearchParams(""),
}));
import FixListPage from "./page";

const sections = [
  { key: "no_owner", count: 2 }, { key: "no_risk", count: 0 }, { key: "found_to_review", count: 3 },
];
function show() { render(<QueryClientProvider client={new QueryClient()}><FixListPage /></QueryClientProvider>); }
beforeEach(() => {
  vi.clearAllMocks();
  api.cases.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 50, counts: { active: 0, history: 0 } });
  api.fix.mockResolvedValue({ sections });
});

describe("Fix list page", () => {
  /** Guards the list drowning the real gaps in empty tables: a zero section must be one quiet line. */
  it("collapses zero-count sections and opens a section's filtered table only on request", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: true }, tabs: {} });
    show();
    expect(await screen.findByText("No risk: all clear")).toBeTruthy();
    expect(screen.getByRole("region", { name: "No owner" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "No risk" })).toBeNull();
    // Collapsed by default: no table (and no fetch) until "Show cases" is pressed.
    expect(api.cases).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Show cases" }));
    expect(await screen.findByText("Nothing left to fix")).toBeTruthy();
    expect(api.cases).toHaveBeenCalledWith(expect.objectContaining({ no_owner: true }));
    expect(screen.getByRole("link", { name: /review queue/ }).getAttribute("href")).toBe("/notices/review");
  });

  /** Guards the expand glide: the button must flip aria-expanded and the body must collapse (0fr) without unmounting. */
  it("expands and collapses a section's table with the grid-rows glide", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: true }, tabs: {} });
    show();
    const open = await screen.findByRole("button", { name: "Show cases" });
    const rows = () => open.closest("section")!.querySelector('[class*="grid-rows"]')!;
    expect(open.getAttribute("aria-expanded")).toBe("false");
    expect(rows().className).toContain("grid-rows-[0fr]");
    fireEvent.click(open);
    expect(screen.getByRole("button", { name: "Hide cases" }).getAttribute("aria-expanded")).toBe("true");
    expect(rows().className).toContain("grid-rows-[1fr]");
    fireEvent.click(screen.getByRole("button", { name: "Hide cases" }));
    expect(rows().className).toContain("grid-rows-[0fr]");
    expect(await screen.findByText("Nothing left to fix")).toBeTruthy();
  });

  /** Guards a non-lead reading org-wide gaps, or hitting the lead-only endpoint. */
  it("shows the empty state, and never calls the endpoint, when the viewer cannot see all", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: false }, tabs: {} });
    show();
    expect(await screen.findByText(/for the legal team leads/)).toBeTruthy();
    expect(api.fix).not.toHaveBeenCalled();
  });
});
