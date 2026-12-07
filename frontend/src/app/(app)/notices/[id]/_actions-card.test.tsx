import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ActionsCard } from "./_actions-card";
import type { NoticeDetail, NoticeRun, RunStep } from "@/lib/types";

const notify = vi.fn();
const completeStep = vi.fn();
const settlementOffer = vi.fn();
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify }) }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: { completeStep: (...a: unknown[]) => completeStep(...a), settlementOffer: (...a: unknown[]) => settlementOffer(...a) },
}));

const step = (id: string, state: RunStep["state"], o: Partial<RunStep> = {}): RunStep => ({
  id, name: `Step ${id}`, kind: "task", notice_step: null, state, who: "Asha", done_at: null, due_at: null, note: null, options: null, choice: null, ...o,
});
const run = (o: Partial<NoticeRun> = {}, cur: Partial<RunStep> = {}, can_act = true): NoticeRun => ({
  id: "r1", trigger: "ruling_against", workflow_name: "Ruling", anchor_date: null, label: "Ruling of 2 Dec", status: "open",
  steps: [step("a", "done"), step("b", "now", cur)],
  now: { step_id: "b", action: "complete_step", can_act, needed: null, pending: null, blocked: null }, ...o,
});
const notice = (runs: NoticeRun[]) => ({ id: "n1", runs }) as unknown as NoticeDetail;
const draw = (runs: NoticeRun[], extra: { offering?: boolean } = {}) =>
  render(<ActionsCard notice={notice(runs)} onChange={vi.fn()} {...extra} />);

beforeEach(() => vi.clearAllMocks());

describe("ActionsCard", () => {
  it("refuses a decision without a choice, then sends run_id and choice", async () => {
    completeStep.mockResolvedValue({});
    draw([run({}, { options: ["appeal", "accept"] })]);
    fireEvent.click(screen.getByRole("button", { name: "Record decision" }));
    expect(completeStep).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText("appeal"));
    fireEvent.click(screen.getByRole("button", { name: "Record decision" }));
    await waitFor(() => expect(completeStep).toHaveBeenCalledWith("n1", "b", { decision: "done", note: null, run_id: "r1", choice: "appeal" }));
  });

  it("approves, and needs a note to send back", async () => {
    completeStep.mockResolvedValue({});
    draw([run({}, { kind: "approval" })]);
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(completeStep).toHaveBeenCalledWith("n1", "b", { decision: "approve", note: null, run_id: "r1" }));
    fireEvent.click(screen.getByRole("button", { name: "Send back" }));
    fireEvent.click(screen.getByRole("button", { name: "Send back" }));
    expect(completeStep).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText("Why are you sending it back?"), { target: { value: "Missing annexure" } });
    fireEvent.click(screen.getByRole("button", { name: "Send back" }));
    await waitFor(() => expect(completeStep).toHaveBeenLastCalledWith("n1", "b", { decision: "reject", note: "Missing annexure", run_id: "r1" }));
  });

  it("draws no buttons when the viewer cannot act", () => {
    draw([run({}, { options: ["a", "b"] }, false)]);
    expect(screen.getByText("Step b")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Record decision" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark done" })).toBeNull();
  });

  it("keeps done runs collapsed under Earlier and shows the choice when opened", () => {
    const done = run({ id: "r0", label: "Order of 1 Nov", status: "done", now: null, steps: [step("x", "done", { name: "Decide", choice: "appeal", who: "Asha", done_at: "2026-11-02T10:00:00Z" })] });
    draw([run(), done]);
    expect(screen.queryByText("appeal")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Earlier (1)" }));
    expect(screen.getByText("appeal")).toBeTruthy();
    expect(screen.getByText("Order of 1 Nov")).toBeTruthy();
  });

  it("posts the settlement offer date and note", async () => {
    settlementOffer.mockResolvedValue({ id: "n1", runs: [] });
    draw([], { offering: true });
    fireEvent.change(screen.getByLabelText("Offer received on"), { target: { value: "2026-12-02" } });
    fireEvent.change(screen.getByLabelText("Note"), { target: { value: "By email" } });
    fireEvent.click(screen.getByRole("button", { name: "Record offer" }));
    await waitFor(() => expect(settlementOffer).toHaveBeenCalledWith("n1", { received_on: "2026-12-02", note: "By email" }));
  });

  it("renders nothing for a case with no runs", () => {
    const { container } = draw([]);
    expect(container.firstChild).toBeNull();
  });
});
