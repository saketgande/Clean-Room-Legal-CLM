import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { buildHistory, CaseHistory } from "./_case-history";
import type { CourtPanel, HearingList, NoticeDetail } from "@/lib/types";

const reviewUpdates = vi.fn();
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({ noticesApi: { reviewUpdates: (...a: unknown[]) => reviewUpdates(...a) }, courtApi: {} }));

const wrap = (n: NoticeDetail) => <QueryClientProvider client={new QueryClient()}><CaseHistory notice={n} panel={panel} hearings={hearings} onChange={vi.fn()} onPapers={vi.fn()} /></QueryClientProvider>;
const upd = (can_review: boolean) => ({ id: "c1", title: "Status changed", at: "2026-10-01T00:00:00Z", source: "change", reviewed_at: null, can_review });
const notice = (can_review = true) => ({ id: "n1", court_updates: [upd(can_review)] }) as unknown as NoticeDetail;
const panel = {
  case: { filing_year: 2025, last_success_at: null },
  values: { parties: { value: [{ name: "Dr Reddys", role: "petitioner" }] } },
  orders: [
    { id: "o1", kind: "interim", order_date: "2026-09-14", description: null, has_file: true },
    { id: "o2", kind: "interim", order_date: "2025-09-02", description: null, has_file: false },
  ],
} as unknown as CourtPanel;
const hearings = {
  upcoming: [{ id: "h2", hearing_date: "2026-12-11", purpose: "FRESH MATTERS" }],
  past: [{ id: "h1", hearing_date: "2026-04-16", outcome: "adjourned", next_date: "2026-09-14", purpose: null }],
} as unknown as HearingList;

describe("buildHistory", () => {
  it("puts the upcoming hearing first, then newest first, and the filing last", () => {
    const rows = buildHistory(notice(), panel, hearings);
    expect(rows.map((r) => r.key)).toEqual(["upcoming-h2-2026-12-11", "update-c1-2026-10-01T00:00:00Z", "order-o1-2026-09-14", "hearing-h1-2026-04-16", "order-o2-2025-09-02", "filed"]);
  });
});

describe("CaseHistory", () => {
  it("offers Review only when the viewer can review, and marks that one update reviewed", async () => {
    reviewUpdates.mockResolvedValue({ id: "n1" });
    const { unmount } = render(wrap(notice(false)));
    expect(screen.queryByRole("button", { name: "Review" })).toBeNull();
    unmount();
    render(wrap(notice(true)));
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    await waitFor(() => expect(reviewUpdates).toHaveBeenCalledWith("n1", { change_ids: ["c1"], note: null }));
  });
  it("says Open for a downloaded order and Download for one not yet on file", () => {
    render(wrap(notice(false)));
    expect(screen.getAllByText("Open").length).toBe(1);
    expect(screen.getAllByText("Download").length).toBe(1);
    expect(screen.getByText("Upcoming")).toBeTruthy();
    expect(screen.getByText("Case filed")).toBeTruthy();
  });
});
