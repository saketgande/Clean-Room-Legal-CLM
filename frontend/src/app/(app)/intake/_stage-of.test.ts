import { describe, expect, it } from "vitest";
import { dueOf, stageOf } from "./_legal-intake";
import type { IntakeRequest } from "@/lib/types";

const req = (workflow: { label: string; stage: string; done: boolean; active: boolean }[], status = "open", contract_stage: string | null = null) =>
  ({ workflow, status, stage: "x", contract_stage }) as unknown as IntakeRequest;
const allDone = [{ label: "Activate", stage: "active", done: true, active: false }];

describe("stageOf", () => {
  it("is the stage of the step running now", () => {
    expect(stageOf(req([{ label: "a", stage: "drafting", done: true, active: false }, { label: "b", stage: "review", done: false, active: true }]))).toBe("review");
  });
  it("is Intake while no workflow has been chosen, so the Stage filter finds new requests", () => {
    expect(stageOf(req([]))).toBe("intake");
  });
  it("is Active once every step is finished on an open request, not the stage of the last step it happened to do", () => {
    expect(stageOf(req([{ label: "a", stage: "review", done: true, active: false }]))).toBe("active");
  });
  it("is Active for a signed request: signing closes the request, but its contract is in force", () => {
    // Guards the Legal Intake list filing every signed request under Closed.
    expect(stageOf(req(allDone, "closed", "active"))).toBe("active");
  });
  it("is Closed for a finished request whose contract is not Active (expired, or none this viewer may see)", () => {
    expect(stageOf(req(allDone, "closed", "closed"))).toBe("closed");
    expect(stageOf(req(allDone, "closed", null))).toBe("closed");
  });
});

describe("dueOf", () => {
  const filed = "2026-11-01T00:00:00Z"; // due 24h later, long before today
  const base = { sla_hours: 24, workflow: [] };
  it("counts an open request against today", () => {
    const d = dueOf({ ...base, status: "open", closed_at: null } as unknown as IntakeRequest, filed);
    expect(d?.late).toBe(true);
    expect(d?.left).toMatch(/overdue$/);
  });
  it("never shows a finished request as overdue: its clock stopped when it closed", () => {
    // Guards the Due column reading "38d overdue" on a signed NDA.
    const late = dueOf({ ...base, status: "closed", closed_at: "2026-11-05T00:00:00Z" } as unknown as IntakeRequest, filed);
    expect(late).toMatchObject({ late: false, left: "Done · 3d late" });
    const onTime = dueOf({ ...base, status: "closed", closed_at: "2026-11-01T12:00:00Z" } as unknown as IntakeRequest, filed);
    expect(onTime).toMatchObject({ late: false, left: "Done on time" });
  });
});
