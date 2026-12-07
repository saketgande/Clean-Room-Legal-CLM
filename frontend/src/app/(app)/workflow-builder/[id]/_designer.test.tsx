import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { WorkflowDesigner } from "./_designer";
import { stepProblems, triggerDaysProblem } from "./_notice-config";
import type { Workflow } from "@/lib/types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({
  intakeApi: { teams: async () => [], forms: async () => [] },
  usersApi: { list: async () => [] },
  noticesApi: { categories: async () => [], departments: async () => ["Finance", "HR"] },
  workflowsApi: { listFlows: async () => [], createFlow: vi.fn(), updateFlow: vi.fn() },
}));

const flow = (criteria: Record<string, unknown>, steps: Workflow["steps"]): Workflow => ({
  id: "f1", name: "Hearing flow", description: null, enabled: false, is_builtin: false, eval_order: 100, version: 1,
  criteria: { used_for: [{ form: "notice", agreement_type: "them" }], conditions: [], ...criteria }, steps,
} as Workflow);

const task = { id: "s1", type: "human_task", name: "Brief counsel", config: { paper_only: true }, stage: "review" } as Workflow["steps"][number];
const approval = { id: "s2", type: "approval", name: "Approve it", config: {}, stage: "approval" } as Workflow["steps"][number];
const system = { id: "s3", type: "ai_task", name: "Read it", config: { notice_step: "ai_read" }, stage: "intake" } as Workflow["steps"][number];

function open(f: Workflow) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><WorkflowDesigner flow={f} isNew={false} /></QueryClientProvider>);
}
const pick = (name: string) => fireEvent.click(screen.getByText(name));

describe("notice workflow When", () => {
  it("writes the chosen trigger to criteria, so the server routes the event to this workflow", async () => {
    open(flow({ trigger: "opened" }, [task]));
    const sel = (await screen.findByLabelText("When")) as HTMLSelectElement;
    expect(Array.from(sel.options).map((o) => o.text)).toContain("a settlement offer is recorded");
    fireEvent.change(sel, { target: { value: "ruling_against" } });
    expect(sel.value).toBe("ruling_against");
    expect(screen.getByText(/starts when a ruling goes against us/)).toBeTruthy();
  });

  it("offers days-before only for hearing_upcoming, defaulting to 7", async () => {
    open(flow({ trigger: "opened" }, [task]));
    const sel = await screen.findByLabelText("When");
    expect(screen.queryByLabelText("Days before the hearing")).toBeNull();
    fireEvent.change(sel, { target: { value: "hearing_upcoming" } });
    expect((screen.getByLabelText("Days before the hearing") as HTMLInputElement).value).toBe("7");
    fireEvent.change(screen.getByLabelText("Days before the hearing"), { target: { value: "45" } });
    expect(screen.getByText(/1 to 30/).getAttribute("role")).toBe("alert");
  });

  it("warns inline, not in a popup, when the trigger moves away from opened with system steps present", async () => {
    open(flow({ trigger: "opened" }, [system, task]));
    fireEvent.change(await screen.findByLabelText("When"), { target: { value: "hearing_upcoming" } });
    expect(screen.getByRole("alert").textContent).toContain("“Read it”");
  });
});

describe("notice step settings", () => {
  it("hides paper_only and system-step choices for non-opened triggers", async () => {
    open(flow({ trigger: "hearing_upcoming", trigger_days: 7 }, [task]));
    await screen.findByLabelText("When");
    pick("Brief counsel");
    expect(screen.queryByText(/Only when there is a paper notice/)).toBeNull();
    const kind = screen.getAllByRole("combobox").find((c) => (c as HTMLSelectElement).value === "human_task") as HTMLSelectElement;
    expect(Array.from(kind.options).map((o) => o.value)).not.toContain("ai_task");
  });

  it("offers paper_only and system steps when a case is opened", async () => {
    open(flow({ trigger: "opened" }, [task]));
    await screen.findByLabelText("When");
    pick("Brief counsel");
    expect(screen.getByText(/Only when there is a paper notice/)).toBeTruthy();
    const kind = screen.getAllByRole("combobox").find((c) => (c as HTMLSelectElement).value === "human_task") as HTMLSelectElement;
    expect(Array.from(kind.options).map((o) => o.value)).toContain("ai_task");
  });

  it("saves the risks an approval is limited to and says an unrated case always needs it", async () => {
    open(flow({ trigger: "ruling_against" }, [approval]));
    await screen.findByLabelText("When");
    pick("Approve it");
    expect(screen.getByText("Cases with no risk set always need approval.")).toBeTruthy();
    const high = screen.getByLabelText("high") as HTMLInputElement;
    fireEvent.click(high);
    await waitFor(() => expect((screen.getByLabelText("high") as HTMLInputElement).checked).toBe(true));
    expect((screen.getByLabelText("low") as HTMLInputElement).checked).toBe(false);
  });

  it("offers the business contact as an assignee", async () => {
    open(flow({ trigger: "opened" }, [task]));
    await screen.findByLabelText("When");
    pick("Brief counsel");
    fireEvent.click(screen.getByText("Assignment"));
    expect(screen.getByRole("option", { name: "The business contact" })).toBeTruthy();
  });

  it("flags a single decision choice, which the server would refuse", async () => {
    open(flow({ trigger: "ruling_against" }, [{ ...task, config: {} }]));
    await screen.findByLabelText("When");
    pick("Brief counsel");
    fireEvent.click(screen.getByText("Add a choice"));
    fireEvent.change(screen.getByLabelText("Choice 1"), { target: { value: "Appeal" } });
    fireEvent.click(screen.getAllByRole("button", { name: /\d+ to fix/ })[0]);
    expect(await screen.findByText(/give 2 to 6 decision choices/)).toBeTruthy();
  });
});

describe("notice config rules (A5.12)", () => {
  it("treats 1 choice as invalid and 0 or 2 as fine", () => {
    expect(stepProblems("T", "human_task", { options: ["a"] }, "opened")).toHaveLength(1);
    expect(stepProblems("T", "human_task", { options: ["a", "b"] }, "opened")).toHaveLength(0);
    expect(stepProblems("T", "human_task", {}, "opened")).toHaveLength(0);
  });
  it("rejects out-of-range due days, paper_only off opened, and days outside 1-30", () => {
    expect(stepProblems("T", "human_task", { due_days: 400 }, "opened")).toHaveLength(1);
    expect(stepProblems("T", "human_task", { due_days: -60 }, "opened")).toHaveLength(0);
    expect(stepProblems("T", "human_task", { paper_only: true }, "ruling_against")).toHaveLength(1);
    expect(triggerDaysProblem("hearing_upcoming", "0")).not.toBeNull();
    expect(triggerDaysProblem("opened", "0")).toBeNull();
  });
});
