import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CourtPanel } from "./_court-panel";
import { courtApi } from "@/lib/endpoints";
import type { CourtPanel as Panel, CourtValue, NoticeDetail } from "@/lib/types";

vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({ courtApi: { panel: vi.fn(), run: vi.fn(), refresh: vi.fn(), link: vi.fn(), search: vi.fn() } }));

const val = <T,>(value: T | null, over: Partial<CourtValue<T>> = {}): CourtValue<T> => ({
  value, label: "court_record", label_text: "Court record (via eCourtsIndia)", available: value != null,
  provider_updated_at: null, checked_at: null, entered_by: null, entered_at: null, ...over,
});

const panel = (over: Partial<Panel> = {}): Panel => ({
  our_party: null, notice_id: "n1", gate: { enabled: true, mode: "live" },
  match: { state: "linked", method: "cnr_verified", linked_by: null, linked_at: null, reason: null },
  case: { id: "c1", provider_case_id: "DLHC010012342024", court_name: "Delhi High Court", court_level: "HC", sync_state: "ok",
    last_success_at: new Date().toISOString(), last_checked_at: null, provider_updated_at: null } as Panel["case"],
  values: {
    status: val("Pending"), stage: val<string>(null), next_hearing_date: val("2026-12-20"), last_hearing_date: val<string>(null),
    decision_date: val<string>(null), disposal_type: val<string>(null), judges: val<string[]>(null), court_number: val<string>(null),
    parties: val([{ name: "Acme Ltd", role: "petitioner" }]) as Panel["values"]["parties"], advocates: val<string[]>(null),
    service_details: null,
  },
  hearings: [], orders: [], recent_changes: [], manual_facts: [], last_run: null,
  official_portal_url: "https://ecourts.gov.in", refresh: { allowed: true, remaining_this_hour: 5, next_allowed_at: null }, candidates: [],
  ...over,
});

const show = async (p: Panel) => {
  vi.mocked(courtApi.panel).mockResolvedValue(p);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CourtPanel notice={{ id: "n1", allowed_actions: ["refresh_court"], legal_entity: null, deadlines: [] } as unknown as NoticeDetail} />
    </QueryClientProvider>,
  );
  await screen.findByText("Hearings and orders");
};

describe("CourtPanel", () => {
  it("puts the case summary first and marks our side among the parties", async () => {
    await show(panel({ our_party: "Acme Ltd" }));
    await screen.findByText("Pending");
    expect(screen.getByText("Next hearing")).toBeTruthy();
    expect(screen.getByText("Us")).toBeTruthy();
    expect(screen.getByText(/Court record \(via eCourtsIndia\) · checked/)).toBeTruthy();
    expect(screen.queryByText("Service status")).toBeNull();
  });

  it("merges hearings and orders into one list, with the deadline read from an order", async () => {
    const p = panel({
      hearings: [{ date: "2026-12-20", purpose: "Written reply", judge: null }],
      orders: [{ id: "o1", kind: "interim", order_date: "2026-11-29", description: "Notice issued", text_state: "fetched", deadline_state: "read", has_file: false, retrieved_at: null }],
    });
    vi.mocked(courtApi.panel).mockResolvedValue(p);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CourtPanel notice={{ id: "n1", allowed_actions: [], legal_entity: null,
          deadlines: [{ id: "d1", court_order_id: "o1", state: "active", kind: "order", due_date: "2026-12-04" }] } as unknown as NoticeDetail} />
      </QueryClientProvider>,
    );
    expect((await screen.findAllByText(/Written reply/)).length).toBeGreaterThan(0);
    expect(screen.getByText(/Interim order · Notice issued/)).toBeTruthy();
    expect(screen.getByText(/added as/)).toBeTruthy();
    expect(screen.queryByText("Hearings")).toBeNull();
  });

  it("compares a candidate inside the tab when the match needs confirming, and links it", async () => {
    const cand = { id: "cand1", status: "pending", provider_case_id: "DLHC010012342024", court_name: "Delhi High Court", court_level: null,
      case_number: "CS 5/2024", case_type: null, filing_year: 2024, filing_date: null, parties: [], matched_party: "Acme Ltd", similar_name: false };
    vi.mocked(courtApi.link).mockResolvedValue(panel());
    vi.mocked(courtApi.panel).mockResolvedValue(panel({ case: null, match: { state: "needs_confirmation", method: null, linked_by: null, linked_at: null, reason: null }, candidates: [cand] as never }));
    render(
      <QueryClientProvider client={new QueryClient()}>
        <CourtPanel notice={{ id: "n1", allowed_actions: ["link_case"], legal_entity: null, deadlines: [],
          court_reference: { case_number: "CS 5/2024", court_name: null, printed_cnr: null, case_year: null }, parties: [] } as unknown as NoticeDetail} />
      </QueryClientProvider>,
    );
    await screen.findByText("Is this the right case?");
    expect(screen.getByText("Same")).toBeTruthy();
    screen.getByText("Link this case").click();
    await waitFor(() => expect(courtApi.link).toHaveBeenCalledWith("n1", "cand1"));
  });

  it("collapses fields the record lacks into one line instead of one row each", async () => {
    await show(panel());
    const line = await screen.findByText(/Not in the court record yet:/);
    expect(line.textContent).toContain("Last hearing");
    expect(line.textContent).toContain("Advocates");
    expect(line.textContent).not.toContain("Status");
    expect(screen.queryByText("not available from source")).toBeNull();
  });

  it("disables Refresh now with the time it is available again", async () => {
    await show(panel({ refresh: { allowed: false, remaining_this_hour: 0, next_allowed_at: new Date().toISOString() } }));
    await waitFor(() => expect((screen.getByText("Refresh now").closest("button") as HTMLButtonElement).disabled).toBe(true));
    expect(screen.getByText(/Available again at/)).toBeTruthy();
  });

  it("shows the switched-off bar when the gate is closed", async () => {
    await show(panel({ gate: { enabled: false, mode: "off" } }));
    expect(screen.getByText(/Court data is switched off/)).toBeTruthy();
  });

  it("lists hearings newest first and collapses beyond six", async () => {
    const hearings = Array.from({ length: 7 }, (_, i) => ({ date: `2026-0${i + 1}-10`, purpose: `Purpose ${i + 1}`, judge: null }));
    await show(panel({ hearings }));
    await screen.findByText(/Purpose 7/);
    expect(screen.getByText(/Purpose 7/)).toBeTruthy();
    expect(screen.queryByText(/Purpose 1$/)).toBeNull(); // oldest of seven is hidden
    screen.getByText("Show all").click();
    await screen.findByText(/Purpose 1$/);
  });

  it("polls a run that was already in progress on load and shows its outcome", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const base = { trigger: "manual", result: null, error_code: null, error_message: null, requested_by: null,
      queued_at: "2026-11-30T09:00:00Z", started_at: null, finished_at: null, cost_inr: 0, fields_changed: [] } as const;
    vi.mocked(courtApi.run).mockResolvedValue({ id: "r1", status: "done", ...base, result: "unchanged" } as never);
    await show(panel({ last_run: { id: "r1", status: "refreshing", ...base } as never }));
    await vi.advanceTimersByTimeAsync(3100);
    await screen.findByText("No changes");
    vi.useRealTimers();
  });

  it("treats placeholders as missing: folds them into the missing line and drops the dash court name", async () => {
    const p = panel();
    p.values.court_number = val("0");
    p.values.disposal_type = val("—");
    (p.case as { court_name: string | null; court_level: string }).court_name = "—";
    (p.case as { court_level: string }).court_level = "TRIBUNAL";
    await show(p);
    const line = await screen.findByText(/Not in the court record yet:/);
    expect(line.textContent).toContain("Disposal");
    expect(screen.queryByText(/^Court 0/)).toBeNull();
  });
});
