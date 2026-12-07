import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CaseBasics } from "./_case-basics";
import { HearingsCard } from "./_hearings-card";
import type { CourtUpdate, HearingList, NoticeDetail } from "@/lib/types";

const notify = vi.fn();
const api = vi.hoisted(() => ({
  departments: vi.fn(), assignees: vi.fn(), update: vi.fn(), hearings: vi.fn(), addHearing: vi.fn(), recordOutcome: vi.fn(), reviewUpdates: vi.fn(),
}));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify }) }));
vi.mock("@/lib/endpoints", () => ({ noticesApi: api }));

const notice = (over: Record<string, unknown> = {}) => ({
  id: "n1", allowed_actions: [], risk: null, department: null, department_source: null, our_counsel: null,
  counsel_suggestions: ["A. Rao"], business_contact: null, court_updates: [], ...over,
}) as unknown as NoticeDetail;
const wrap = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);
const hearing = (over: Record<string, unknown> = {}) => ({
  id: "h1", hearing_date: "2026-11-20", source: "court", purpose: "Arguments", outcome: null, result: null, next_date: null, note: null,
  recorded_by: null, recorded_at: null, outcome_due: true, ...over,
});
const list = (over: Partial<HearingList> = {}): HearingList => ({ upcoming: [], past: [hearing()], record_history: [], can_record: true, can_add: true, ...over }) as HearingList;

beforeEach(() => {
  vi.clearAllMocks();
  api.departments.mockResolvedValue(["Legal", "Finance"]); api.assignees.mockResolvedValue({ users: [{ id: "u1", name: "Asha" }], teams: [] });
});

describe("case basics", () => {
  it("shows editors only when the server allows edit, so a viewer never gets a control that would 403", async () => {
    const { unmount } = wrap(<CaseBasics notice={notice({ risk: "high" })} onChange={vi.fn()} />);
    expect(screen.queryByLabelText("Risk")).toBeNull();
    expect(screen.getByText("High")).toBeTruthy();
    unmount();
    wrap(<CaseBasics notice={notice({ allowed_actions: ["edit"] })} onChange={vi.fn()} />);
    expect(screen.getByLabelText("Risk")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("option", { name: "Finance" })).toBeTruthy());
  });
  it("says Suggested by Aegis only under an AI department, and saves a risk change through the patch", async () => {
    api.update.mockResolvedValue(notice());
    const onChange = vi.fn();
    wrap(<CaseBasics notice={notice({ allowed_actions: ["edit"], department: "Legal", department_source: "ai" })} onChange={onChange} />);
    expect(screen.getByText("Suggested by Aegis")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Risk"), { target: { value: "low" } });
    await waitFor(() => expect(api.update).toHaveBeenCalledWith("n1", { risk: "low" }));
    expect(onChange).toHaveBeenCalled();
  });
  it("does not claim Aegis suggested a department a person set", () => {
    wrap(<CaseBasics notice={notice({ allowed_actions: ["edit"], department: "Legal", department_source: "user" })} onChange={vi.fn()} />);
    expect(screen.queryByText("Suggested by Aegis")).toBeNull();
  });
});

describe("hearings card", () => {
  it("needs a result for decided and refuses a next date on or before the hearing", async () => {
    api.hearings.mockResolvedValue(list());
    wrap(<HearingsCard notice={notice()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Record outcome" }));
    fireEvent.change(screen.getByLabelText("Outcome"), { target: { value: "decided" } });
    fireEvent.click(screen.getByRole("button", { name: "Save outcome" }));
    expect(notify).toHaveBeenLastCalledWith(expect.stringMatching(/result is needed/), "error");
    fireEvent.change(screen.getByLabelText("Result"), { target: { value: "against" } });
    fireEvent.change(screen.getByLabelText("Next date"), { target: { value: "2026-11-20" } });
    fireEvent.click(screen.getByRole("button", { name: "Save outcome" }));
    expect(notify).toHaveBeenLastCalledWith(expect.stringMatching(/after the hearing date/), "error");
    expect(api.recordOutcome).not.toHaveBeenCalled();
    api.recordOutcome.mockResolvedValue(list({ past: [] }));
    fireEvent.change(screen.getByLabelText("Next date"), { target: { value: "2026-12-20" } });
    fireEvent.click(screen.getByRole("button", { name: "Save outcome" }));
    await waitFor(() => expect(api.recordOutcome).toHaveBeenCalledWith("n1", "h1", { outcome: "decided", result: "against", next_date: "2026-12-20", note: null }));
  });
  it("hides Record outcome and Add hearing when the server says the viewer cannot", async () => {
    api.hearings.mockResolvedValue(list({ can_record: false, can_add: false }));
    wrap(<HearingsCard notice={notice()} />);
    expect(await screen.findByText("Outcome due")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Record outcome" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add hearing" })).toBeNull();
  });
  it("posts the date and purpose of a new hearing", async () => {
    api.hearings.mockResolvedValue(list({ past: [] }));
    api.addHearing.mockResolvedValue(list({ past: [] }));
    wrap(<HearingsCard notice={notice()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add hearing" }));
    fireEvent.change(screen.getByLabelText("Hearing date"), { target: { value: "2026-12-30" } });
    fireEvent.change(screen.getByLabelText("Purpose"), { target: { value: "Evidence" } });
    fireEvent.click(screen.getByRole("button", { name: "Save hearing" }));
    await waitFor(() => expect(api.addHearing).toHaveBeenCalledWith("n1", { hearing_date: "2026-12-30", purpose: "Evidence" }));
  });
  it("keeps the court record's older hearings collapsed until asked", async () => {
    api.hearings.mockResolvedValue(list({ past: [], record_history: [{ date: "2020-01-02", purpose: "Notice", judge: "J. Rao" }] }));
    wrap(<HearingsCard notice={notice()} />);
    const toggle = await screen.findByRole("button", { name: /Earlier hearings from the court record/ });
    expect(screen.queryByText(/J\. Rao/)).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByText(/J\. Rao/)).toBeTruthy();
  });
});
