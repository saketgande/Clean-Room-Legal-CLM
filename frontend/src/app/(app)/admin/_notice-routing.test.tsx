import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { NoticeRoutingTab } from "./_notice-routing";
import { CourtDataTab } from "./_court-data";

// The rule form must post exactly the frozen create payload (minutes, not the unit typed), and a
// production court switch that is off must be said loudly rather than left as an empty panel.

const h = vi.hoisted(() => ({
  notify: vi.fn(),
  noticeAdminApi: { rules: vi.fn(), createRule: vi.fn(), updateRule: vi.fn(), reorderRules: vi.fn(), createCategory: vi.fn(), updateCategory: vi.fn(), reorderCategories: vi.fn(), courtOverview: vi.fn(), updateCourtSettings: vi.fn(), providerCheck: vi.fn() },
  noticesApi: { categories: vi.fn(), deptViewers: vi.fn(), assignees: vi.fn(), departments: vi.fn(), addDeptViewer: vi.fn(), removeDeptViewer: vi.fn() },
  intakeApi: { teams: vi.fn() },
  partiesApi: { entities: vi.fn() },
}));
vi.mock("@/lib/endpoints", () => h);
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: h.notify }) }));

const mount = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);

beforeEach(() => {
  vi.resetAllMocks();
  h.noticeAdminApi.rules.mockResolvedValue([]);
  h.noticeAdminApi.createRule.mockResolvedValue({});
  h.noticesApi.categories.mockResolvedValue([{ id: "c1", key: "gst", name: "GST", description: null, active: true, sort_order: 1 }]);
  h.intakeApi.teams.mockResolvedValue([{ id: "t1", name: "Litigation", active: true }]);
  h.partiesApi.entities.mockResolvedValue([{ id: "e1", name: "Acme India" }]);
  h.noticesApi.deptViewers.mockResolvedValue([{ id: "dv1", user: { id: "u9", name: "Asha" }, department: "Tax" }]);
  h.noticesApi.assignees.mockResolvedValue({ users: [{ id: "u1", name: "Ravi", teams: [] }], teams: [] });
  h.noticesApi.departments.mockResolvedValue(["Tax", "HR"]);
});

describe("notice routing rule form", () => {
  it("posts the frozen payload with the limit in minutes", async () => {
    mount(<NoticeRoutingTab />);
    fireEvent.click(await screen.findByRole("button", { name: /Add rule/ }));
    const d = within(screen.getByRole("dialog"));
    const save = d.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await waitFor(() => expect(d.getByRole("option", { name: "GST" })).toBeInTheDocument());
    fireEvent.change(d.getByLabelText("Category"), { target: { value: "c1" } });
    fireEvent.change(d.getByLabelText("Route to team"), { target: { value: "t1" } });
    fireEvent.change(d.getByLabelText("Acknowledge within"), { target: { value: "4" } });
    fireEvent.change(d.getByLabelText("Unit"), { target: { value: "hours" } });
    fireEvent.change(d.getByLabelText("Priority"), { target: { value: "High" } });
    fireEvent.click(save);
    await waitFor(() => expect(h.noticeAdminApi.createRule).toHaveBeenCalledWith(expect.objectContaining({
      category_id: "c1", legal_entity_id: null, court_level: null, match_priority: null,
      team_id: "t1", ack_limit_minutes: 240, priority: "High", active: true,
    })));
  });
});

describe("court data tab", () => {
  it("warns when production sync is off", async () => {
    h.noticeAdminApi.courtOverview.mockResolvedValue({
      gate: { enabled: false, mode: "off", environment: "production", warning: null },
      provider: { configured: false, key_valid: null, blocked: null, last_checked_at: null, last_error_code: null, out_of_credits_since: null },
      spend: { month: "2026-11", total_inr: 0, budget_inr: null, pct_of_budget: null, by_purpose: [], thresholds_pct: [], alerts_sent_pct: [] },
      health: { ok: 0, stale: 0, not_verified: 0, failing: 0, stopped: 0, total: 0, refreshable: 0, refresh_estimate_inr: 0 },
      aliases: [], settings: { monthly_budget_inr: null, alert_thresholds_pct: [80, 100], auto_checks: true, check_every_days: 7, daily_window_days: 7 },
      schedule: { sync_time_ist: "06:30", discovery_time_ist: "07:00", poll_every_minutes: 5, daily_when: [], weekly_when: "on Sundays", final_checks_days: [], stale_days: { daily: 3, weekly: 10 }, failures_before_not_verified: 3, refresh_wait_minutes: 10 },
    });
    mount(<CourtDataTab />);
    expect(await screen.findByText(/Court sync is off in production/)).toBeInTheDocument();
  });
});

describe("department viewers", () => {
  /** Guards add posting the wrong pair, remove hitting the wrong row, and a duplicate 409 vanishing silently. */
  it("lists, adds, shows a duplicate inline, and removes", async () => {
    h.noticesApi.addDeptViewer.mockRejectedValueOnce(new Error("409 already a viewer"));
    mount(<NoticeRoutingTab />);
    expect(await screen.findByText("Asha")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("option", { name: "Ravi" })).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText("User"), { target: { value: "u1" } });
    fireEvent.change(screen.getByLabelText("Department"), { target: { value: "HR" } });
    fireEvent.click(screen.getByRole("button", { name: /Add viewer/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already views this department");
    expect(h.noticesApi.addDeptViewer).toHaveBeenCalledWith({ user_id: "u1", department: "HR" });
    fireEvent.click(screen.getByRole("button", { name: "Remove Asha from Tax" }));
    await waitFor(() => expect(h.noticesApi.removeDeptViewer).toHaveBeenCalledWith("dv1"));
  });
});
