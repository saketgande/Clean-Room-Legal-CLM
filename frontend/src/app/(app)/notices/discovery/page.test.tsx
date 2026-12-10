import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const api = vi.hoisted(() => ({ summary: vi.fn(), entities: vi.fn(), discovery: vi.fn(), searchEntity: vi.fn(), push: vi.fn() }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: { summary: api.summary, entities: api.entities, searchEntity: api.searchEntity, categories: vi.fn().mockResolvedValue([]) },
  courtApi: { discovery: api.discovery },
  partiesApi: { entities: vi.fn().mockResolvedValue([]) },
}));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: api.push, replace: vi.fn() }),
  usePathname: () => "/notices/discovery",
  useSearchParams: () => new URLSearchParams(""),
}));
vi.mock("next/link", () => ({ default: (p: { href: string; children: ReactNode }) => <a href={p.href}>{p.children}</a> }));
import DiscoveryPage from "./page";

const run = (o = {}) => ({
  id: "r1", legal_entity_id: "e1", status: "succeeded", all_years: true, started_at: "2026-12-01T05:00:00Z", finished_at: "2026-12-01T05:12:00Z",
  names: [{ name: "Acme", pages: 2, results: 5, state: "done", note: null }], searches: 2, cost_inr: 4, results: 5, distinct: 3,
  duplicates_merged: 2, new_cases: 3, already_on_file: 0, identified: 1, needs_review: 1, unlikely: 1, failure_reason: null, ...o,
});
const entity = (r = run()) => ({
  id: "e1", name: "Acme", aliases: ["Acme Ltd"], updated_at: "", added_by: null, monitored: true, cases: 3, to_review: 1, confirmed: 0,
  pages_per_name: 2, last_run: r, cost_30d_inr: 0,
});
const kase = (o = {}) => ({
  id: "c1", legal_entity: null, provider_case_id: "P1", title: "A v. Acme", case_number: "CC 1/2026", case_type: null, court_name: "Jaipur",
  court_level: "DC", parties: [], matched_party: "Acme", matched_aliases: ["Acme"], our_role: "respondent", case_status: "Pending",
  decided_in_court: false, filing_date: null, registration_date: null, next_hearing_date: null, decision_date: null, retrieved_at: "",
  score: 0.96, identification: "identified", evidence: [], uncertainties: [], missing: [], ai_leaning: null, ai_explanation: null,
  status: "pending", decided_by: null, decided_by_user: null, decided_at: null, decision_reason: null, notice_id: null, workflow_started: false,
  created_at: "", ...o,
});
const counts = { total: 3, identified: 1, needs_review: 1, unlikely: 1 };

function show() {
  render(<QueryClientProvider client={new QueryClient()}><DiscoveryPage /></QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  api.summary.mockResolvedValue({ viewer: { can_see_all: true, can_create: false, can_update: true, is_admin: false }, tabs: {} });
  api.entities.mockResolvedValue({ search: { on: true, schedule: "", reason: null, price_per_search_inr: 2 }, entities: [entity()] });
  api.discovery.mockResolvedValue({ run: run(), counts, thresholds: { auto_min: 0.85, review_min: 0.5 }, items: [kase()], total: 1, page: 1, page_size: 200 });
  api.searchEntity.mockResolvedValue({ started: true, reason: null, run: run({ status: "queued" }) });
});

describe("Found cases page", () => {
  it("shows the run summary and Unavailable for dates the record lacks", async () => {
    show();
    expect(await screen.findByText(/5 results · 3 distinct cases after 2 duplicates were merged/)).toBeTruthy();
    expect((await screen.findAllByText("Unavailable")).length).toBeGreaterThanOrEqual(2); // filed + next hearing
    expect(screen.getByText("Identified · 0.96")).toBeTruthy();
  });

  it("shows live progress while running", async () => {
    api.entities.mockResolvedValue({ search: { on: true, schedule: "", reason: null, price_per_search_inr: 2 }, entities: [entity(run({
      status: "running", names: [{ name: "A", pages: 2, results: 1, state: "pending", note: null }, { name: "B", pages: 0, results: 0, state: "pending", note: null }],
    }))] });
    show();
    expect(await screen.findByText(/name 1 of 2 · page 3/)).toBeTruthy();
  });

  it("sends identification and decision filters", async () => {
    show();
    await screen.findByText("A v. Acme");
    fireEvent.click(screen.getByRole("button", { name: /Needs review/ }));
    await waitFor(() => expect(api.discovery).toHaveBeenLastCalledWith(expect.objectContaining({ identification: "needs_review", decision: "decided" })));
    fireEvent.click(screen.getByRole("button", { name: "Pending only" }));
    await waitFor(() => expect(api.discovery).toHaveBeenLastCalledWith(expect.objectContaining({ decision: "pending" })));
  });

  it("links a row to the review page", async () => {
    show();
    const link = await screen.findByText("A v. Acme");
    expect(link.closest("a")?.getAttribute("href")).toBe("/notices/review?candidate=c1");
  });

  it("asks with the estimate before searching again", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Search again" }));
    expect(await screen.findByText(/Estimated 4 searches, about ₹8\.00/)).toBeTruthy();
    expect(api.searchEntity).not.toHaveBeenCalled();
    fireEvent.click(screen.getAllByRole("button", { name: "Search again" }).pop()!);
    await waitFor(() => expect(api.searchEntity).toHaveBeenCalledWith("e1"));
  });
});
