import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NoticeHeader } from "./_header";
import type { CourtPanel, NoticeDetail } from "@/lib/types";

const update = vi.fn();
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({ noticesApi: { update: (...a: unknown[]) => update(...a) } }));

const n = (over: Record<string, unknown>) => ({
  raised_by: "us", status: "open", ref: "NOT-1", subject: "Dr Reddys v. Seikomax", priority: "Medium", legal_hold: false, court_status: "hearing_scheduled",
  court: { court_name: "DLHC", case_type: "IP", case_number: "198/2025", next_hearing_date: null },
  court_reference: { court_name: null, case_number: null, case_type: null }, owner: { id: "u", name: "Local Admin" },
  next_hearing: { hearing_date: "2026-12-11" }, our_counsel: null, counsel_suggestions: [], allowed_actions: ["edit"], ...over,
}) as unknown as NoticeDetail;
const panel = { case: { filing_year: 2025 }, values: { judges: { value: ["Anup Bhambhani"] } } } as unknown as CourtPanel;

beforeEach(() => update.mockReset());

describe("NoticeHeader facts strip", () => {
  it("spells the court out and shows case, filed, judge, owner and the chips", () => {
    render(<NoticeHeader notice={n({})} panel={panel} />);
    expect(screen.getByText("Delhi High Court")).toBeTruthy();
    expect(screen.getByText("IP 198/2025")).toBeTruthy();
    expect(screen.getByText("2025")).toBeTruthy();
    expect(screen.getByText("Anup Bhambhani")).toBeTruthy();
    expect(screen.getByText("Local Admin")).toBeTruthy();
    expect(screen.getByText("Filed by us")).toBeTruthy();
    expect(screen.getByText("Priority medium")).toBeTruthy();
  });
  it("shows a dash where the court record has no judge, and a Legal hold chip only when on", () => {
    const { rerender } = render(<NoticeHeader notice={n({ legal_hold: true })} />);
    expect(screen.getByText("Legal hold")).toBeTruthy();
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
    rerender(<NoticeHeader notice={n({})} />);
    expect(screen.queryByText("Legal hold")).toBeNull();
  });
  it("offers the suggested counsel with a confirm that saves it as our_counsel", async () => {
    const onChange = vi.fn();
    update.mockResolvedValue({ id: "n" });
    render(<NoticeHeader notice={n({ counsel_suggestions: ["Ranjan Narula"] })} onChange={onChange} />);
    expect(screen.getByText(/Ranjan Narula/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "· confirm" }));
    await waitFor(() => expect(update).toHaveBeenCalledWith(undefined, { our_counsel: "Ranjan Narula" }));
    expect(onChange).toHaveBeenCalled();
  });
  it("hides confirm without edit, and says Not set with no counsel or suggestion", () => {
    const { unmount } = render(<NoticeHeader notice={n({ counsel_suggestions: ["Ranjan Narula"], allowed_actions: [] })} onChange={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "· confirm" })).toBeNull();
    unmount();
    render(<NoticeHeader notice={n({})} />);
    expect(screen.getByText("Not set")).toBeTruthy();
  });
});
