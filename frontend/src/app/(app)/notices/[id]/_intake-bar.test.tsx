import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { IntakeBar } from "./_intake-bar";
import type { NoticeDetail, NoticeNowAction, NoticeWorkflowStep, NoticeWorkflowView } from "@/lib/types";

const notify = vi.fn();
const completeStep = vi.fn();
const seedFlows = vi.fn();
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify }) }));
vi.mock("@/lib/endpoints", () => ({ noticesApi: { completeStep: (...a: unknown[]) => completeStep(...a) }, workflowsApi: { seedFlows: () => seedFlows() } }));

const step = (id: string, name: string, state: NoticeWorkflowStep["state"], over: Partial<NoticeWorkflowStep> = {}): NoticeWorkflowStep => ({
  id, name, kind: "system", notice_step: null, state, who: null, done_at: null, due_at: null, note: null, ...over,
});
const view = (action: NoticeNowAction | null, can_act: boolean): NoticeWorkflowView => ({
  workflow_id: "w1", workflow_name: "Notice", in_court: false,
  steps: [step("a", "Received", "done"), step("b", "Acknowledge", "now", { who: "Nagraj R" }), step("c", "Prepare reply", "next"), step("d", "Hearings", "skipped", { note: "No court case linked" })],
  now: { step_id: "b", action, can_act, needed: "confirms they have the case.", pending: null, blocked: null },
});
const n = (workflow: NoticeWorkflowView) => ({ id: "n1", raised_by: "them", court_status: "hearing_scheduled", workflow }) as unknown as NoticeDetail;
const draw = (w: NoticeWorkflowView, isAdmin = false, onAction = vi.fn()) =>
  render(<IntakeBar notice={n(w)} isAdmin={isAdmin} onChange={vi.fn()} onAction={onAction} />);

beforeEach(() => vi.clearAllMocks());

describe("IntakeBar", () => {
  it("shows the step count, one segment per step and the next sentence", () => {
    draw(view("acknowledge", true));
    const bar = screen.getByRole("status", { name: "Now" });
    expect(bar.textContent).toContain("Intake · step 2 of 4");
    expect(bar.textContent).toContain("Next: Nagraj R confirms they have the case.");
    expect(screen.getAllByRole("listitem").map((i) => i.getAttribute("data-state"))).toEqual(["done", "now", "next", "skipped"]);
  });

  it("draws the action button only when the server says the viewer can act", () => {
    const onAction = vi.fn();
    const { unmount } = draw(view("acknowledge", false), false, onAction);
    expect(screen.queryByRole("button", { name: "Acknowledge" })).toBeNull();
    unmount();
    draw(view("acknowledge", true), false, onAction);
    fireEvent.click(screen.getByRole("button", { name: "Acknowledge" }));
    expect(onAction).toHaveBeenCalledWith("acknowledge");
  });

  it("completes a task through completeStep", async () => {
    completeStep.mockResolvedValue({});
    draw(view("complete_step", true));
    fireEvent.click(screen.getByRole("button", { name: "Mark done" }));
    await waitFor(() => expect(completeStep).toHaveBeenCalledWith("n1", "b", { decision: "done", note: null }));
  });

  it("approves, and refuses a send-back without a reason", async () => {
    completeStep.mockResolvedValue({});
    draw(view("approve_step", true));
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(completeStep).toHaveBeenCalledWith("n1", "b", { decision: "approve", note: null }));
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    fireEvent.click(screen.getByRole("button", { name: "Send back" }));
    expect(completeStep).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByLabelText("Why are you sending it back?"), { target: { value: "Wrong court" } });
    fireEvent.click(screen.getByRole("button", { name: "Send back" }));
    await waitFor(() => expect(completeStep).toHaveBeenLastCalledWith("n1", "b", { decision: "reject", note: "Wrong court" }));
  });

  it("shows a blocked reason", () => {
    const w = view("acknowledge", true);
    w.now = { ...w.now!, blocked: "Not acknowledged in time." };
    draw(w);
    expect(screen.getByText(/Blocked: Not acknowledged in time\./)).toBeTruthy();
  });

  it("reads 'Intake done' with the court status once the case is in court", () => {
    draw({ ...view(null, false), in_court: true, now: null });
    expect(screen.getByText("Intake done · Hearing scheduled")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Workflow steps" })).toBeNull();
  });

  it("offers Add starter workflows to admins only when no workflow exists", async () => {
    const empty: NoticeWorkflowView = { workflow_id: null, workflow_name: null, steps: [], now: null, in_court: false };
    const { unmount } = draw(empty, false);
    expect(screen.queryByRole("button", { name: "Add starter workflows" })).toBeNull();
    unmount();
    seedFlows.mockResolvedValue({ added: 3, flows: [] });
    draw(empty, true);
    fireEvent.click(screen.getByRole("button", { name: "Add starter workflows" }));
    await waitFor(() => expect(seedFlows).toHaveBeenCalled());
  });
});
