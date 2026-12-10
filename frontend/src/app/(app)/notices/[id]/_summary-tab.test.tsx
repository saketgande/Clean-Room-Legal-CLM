import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SummaryTab } from "./_summary-tab";
import type { NoticeDetail } from "@/lib/types";

vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: { hearings: vi.fn().mockResolvedValue({ upcoming: [], past: [], record_history: [], can_record: false, can_add: true }) },
  courtApi: { panel: vi.fn().mockResolvedValue({
    our_party: "Amazon Seller Services", hearings: [], case: { last_success_at: null, filing_year: 2025 },
    values: { judges: { value: null }, parties: { available: true, value: [{ name: "Kapil Anand", role: "complainant" }, { name: "Amazon Seller Services", role: "respondent" }] } },
    orders: [{ id: "o1", kind: "interim", order_date: "2026-11-29", description: null, has_file: true, retrieved_at: null },
      { id: "o2", kind: "interim", order_date: null, description: null, has_file: false, retrieved_at: null }],
  }) },
}));
vi.mock("./_deadlines-panel", () => ({ DeadlinesPanel: () => <div>deadlines</div> }));
vi.mock("./_ownership-panel", () => ({ OwnershipPanel: () => <div>owner</div> }));
vi.mock("./_case-basics", () => ({ CaseBasics: () => <div>basics</div> }));
vi.mock("./_reading-panel", () => ({ ReadingPanel: () => <div>reading</div> }));

const notice = (over: Partial<NoticeDetail> = {}) => ({
  id: "n1", documents: [], legal_requests: 0, allowed_actions: [], key_dates: [], court_updates: [], runs: [], ...over,
}) as unknown as NoticeDetail;
const show = (n: NoticeDetail) =>
  render(<QueryClientProvider client={new QueryClient()}><SummaryTab notice={n} onChange={vi.fn()} onAction={vi.fn()} onPapers={vi.fn()} onLegal={vi.fn()} /></QueryClientProvider>);

describe("SummaryTab", () => {
  it("shows parties with (us), the papers summary and, with no hearing, the empty next-hearing card", async () => {
    show(notice());
    expect(await screen.findByText("Amazon Seller Services (us)")).toBeTruthy();
    expect(screen.getByText(/2 court orders, 1 downloaded/)).toBeTruthy();
    expect(await screen.findByText("No hearing date from the court yet")).toBeTruthy();
    await waitFor(() => screen.getByRole("button", { name: "Add hearing" }));
  });
  it("counts the days to the next hearing", async () => {
    const d = new Date(); d.setDate(d.getDate() + 9);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    show(notice({ next_hearing: { hearing_date: iso, purpose: null } } as never));
    expect(await screen.findByText("Next hearing in 9 days")).toBeTruthy();
  });
  it("hides the Actions card when there are no runs, and keeps the reading under a disclosure", () => {
    show(notice());
    expect(screen.queryByText("Actions and decisions")).toBeNull();
    expect(screen.getByText("What Aegis read from the papers")).toBeTruthy();
    fireEvent.click(screen.getByText("What Aegis read from the papers"));
  });
});
