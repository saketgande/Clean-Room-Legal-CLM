import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const api = vi.hoisted(() => ({
  summary: vi.fn(), discovery: vi.fn(), discoveryCase: vi.fn(), confirmCase: vi.fn(), rejectCase: vi.fn(),
  list: vi.fn(), replace: vi.fn(), notify: vi.fn(), search: "",
}));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: { summary: api.summary, list: api.list, categories: vi.fn().mockResolvedValue([]) },
  courtApi: { discovery: api.discovery, discoveryCase: api.discoveryCase, confirmCase: api.confirmCase, rejectCase: api.rejectCase },
  partiesApi: { entities: vi.fn().mockResolvedValue([]) },
}));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: api.notify }) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: api.replace }),
  usePathname: () => "/notices/review",
  useSearchParams: () => new URLSearchParams(api.search),
}));
vi.mock("next/link", () => ({ default: (p: { href: string; children: ReactNode }) => <a href={p.href}>{p.children}</a> }));
import NoticesReviewPage from "./page";

const mk = (id: string, o = {}) => ({
  id, legal_entity: { id: "e", name: "Amazon Seller" }, provider_case_id: "CNR" + id, title: "Case " + id,
  case_number: "CC 1", case_type: null, court_name: "District Court", court_level: null,
  parties: [{ name: "M/s Amazon", role: "respondent" }], matched_party: "M/s Amazon", matched_aliases: [], our_role: "respondent",
  case_status: "Pending", decided_in_court: false, filing_date: "2026-11-28", registration_date: null,
  next_hearing_date: null, decision_date: null, retrieved_at: "2026-12-01T05:00:00Z", score: 0.71, identification: "needs_review",
  evidence: [{ signal: "exact_name", detail: "Respondent is named in full.", weight: 0.4 }, { signal: "name_with_extra_words", detail: "Extra words in the name.", weight: -0.1 }],
  uncertainties: ["No address given."], missing: ["Advocate not on record."], ai_leaning: "ours", ai_explanation: "Probably ours.",
  status: "pending", decided_by: null, decided_by_user: null, decided_at: null, decision_reason: null, notice_id: null,
  workflow_started: false, created_at: "", ...o,
});
const queue = (...ids: string[]) => ({
  run: null, counts: {}, thresholds: { auto_min: 0.85, review_min: 0.5 }, items: ids.map((i) => mk(i)), total: ids.length, page: 1, page_size: 200,
});

function show() {
  render(<QueryClientProvider client={new QueryClient()}><NoticesReviewPage /></QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  // Most tests decide one case; the table view (no ?candidate=) has its own test below.
  api.search = "candidate=a";
  api.summary.mockResolvedValue({ viewer: { can_see_all: true, can_create: false }, tabs: { review: 2 } });
  api.discovery.mockResolvedValue(queue("a", "b"));
  api.list.mockResolvedValue({ items: [{ id: "n1", ref: "NOT-1", subject: "Summons" }], total: 1, page: 1, page_size: 20 });
  api.confirmCase.mockResolvedValue({});
  api.rejectCase.mockResolvedValue({});
});

describe("Human review page", () => {
  /** Guards the queue hiding its size: with no case open, every waiting case is one table row, highest score first. */
  it("lists the whole queue as a table and opens a case from it", async () => {
    api.search = "";
    api.discovery.mockResolvedValue({ ...queue("a", "b"), items: [mk("a", { score: 0.6 }), mk("b", { score: 0.8 })] });
    show();
    expect(await screen.findByText("Case b")).toBeTruthy();
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("Case b");
    expect(screen.queryByText("Case 1 of 2 to review")).toBeNull();
    fireEvent.click(screen.getByText("Case a"));
    expect(api.replace).toHaveBeenCalledWith("/notices/review?candidate=a");
  });

  it("splits evidence into why-ours, unsure, missing and shows the AI reading", async () => {
    show();
    expect(await screen.findByText("Case 1 of 2 to review")).toBeTruthy();
    expect(screen.getByText("Respondent is named in full.")).toBeTruthy();
    expect(screen.getByText("Extra words in the name.")).toBeTruthy();
    expect(screen.getByText("No address given.")).toBeTruthy();
    expect(screen.getByText("Advocate not on record.")).toBeTruthy();
    expect(screen.getByText("Probably ours.")).toBeTruthy();
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
  });

  it("confirms with the reason and moves to the next case", async () => {
    show();
    await screen.findByText("Case 1 of 2 to review");
    fireEvent.change(screen.getByLabelText("Reason (optional)"), { target: { value: "Same CIN" } });
    fireEvent.click(screen.getByText("Confirm, it is ours"));
    await waitFor(() => expect(api.confirmCase).toHaveBeenCalledWith("a", { reason: "Same CIN" }));
    await waitFor(() => expect(api.replace).toHaveBeenCalledWith("/notices/review?candidate=b"));
  });

  it("rejects without a reason", async () => {
    show();
    await screen.findByText("Case 1 of 2 to review");
    fireEvent.click(screen.getByText("Not ours"));
    await waitFor(() => expect(api.rejectCase).toHaveBeenCalledWith("a", { reason: null }));
  });

  it("shows the 409 message and stays put", async () => {
    api.confirmCase.mockRejectedValue(new Error("Already decided."));
    show();
    await screen.findByText("Case 1 of 2 to review");
    fireEvent.click(screen.getByText("Confirm, it is ours"));
    await waitFor(() => expect(api.notify).toHaveBeenCalledWith("Already decided.", "error"));
    expect(api.replace).not.toHaveBeenCalled();
  });

  it("opens ?candidate= outside the queue and links paper matches to the court tab", async () => {
    api.search = "candidate=z";
    api.discoveryCase.mockResolvedValue(mk("z", { status: "confirmed", title: "Old one" }));
    show();
    expect(await screen.findByText("Old one")).toBeTruthy();
    expect(screen.queryByText("Confirm, it is ours")).toBeNull();
    const link = (await screen.findByText("Summons")).closest("a");
    expect(link?.getAttribute("href")).toBe("/notices/n1?tab=court");
  });
});
