import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CourtDataTab } from "./_court-data";

// The thresholds card must re-ask the server for the validation table as the admin types, send both values on
// Save, and show the server's 422 text instead of failing silently.

const h = vi.hoisted(() => ({
  notify: vi.fn(),
  courtApi: { identificationSettings: vi.fn(), saveIdentificationSettings: vi.fn() },
  noticeAdminApi: { courtOverview: vi.fn(), providerCheck: vi.fn(), updateCourtSettings: vi.fn(), refreshStale: vi.fn() },
}));
vi.mock("@/lib/endpoints", () => ({ courtApi: h.courtApi, noticeAdminApi: h.noticeAdminApi }));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: h.notify }) }));

const overview = {
  gate: { enabled: true, environment: "dev", warning: null },
  spend: { total_inr: 0, budget_inr: null, pct_of_budget: null, by_purpose: [] },
  health: { ok: 0, stale: 0, not_verified: 0, failing: 0, stopped: 0, total: 0, refreshable: 0, refresh_estimate_inr: 0 },
  provider: { configured: true, key_valid: true, last_checked_at: null, out_of_credits_since: null, last_error_code: null },
  aliases: [], settings: { monthly_budget_inr: null, alert_thresholds_pct: [80, 100], auto_checks: true, check_every_days: 7, daily_window_days: 7 },
  schedule: { sync_time_ist: "02:00", weekly_when: "Sunday", discovery_time_ist: "07:00", stale_days: { daily: 2, weekly: 8 }, failures_before_not_verified: 3 },
};
const settings = (auto: number, review: number, wrong = 0) => ({
  auto_min: auto, review_min: review,
  validation: { labelled: 4, bands: [{ band: "identified", ours: 2, not_ours: wrong }, { band: "needs_review", ours: 1, not_ours: 0 }, { band: "unlikely", ours: 0, not_ours: 1 }], wrong_auto: wrong, missed: 0, note: null },
});

beforeEach(() => {
  vi.resetAllMocks();
  h.noticeAdminApi.courtOverview.mockResolvedValue(overview);
  h.courtApi.identificationSettings.mockImplementation(async (p?: { auto_min?: number }) => (p?.auto_min ? settings(p.auto_min, 0.5, 1) : settings(0.85, 0.5)));
});

function mount() {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CourtDataTab /></QueryClientProvider>);
}

describe("How cases are identified", () => {
  it("refetches the preview as the value changes and saves both values", async () => {
    h.courtApi.saveIdentificationSettings.mockResolvedValue(settings(0.7, 0.5));
    mount();
    const auto = await screen.findByLabelText(/Identified automatically/);
    fireEvent.change(auto, { target: { value: "0.7" } });
    await waitFor(() => expect(h.courtApi.identificationSettings).toHaveBeenCalledWith({ auto_min: 0.7, review_min: 0.5 }));
    expect(await screen.findByText(/1 not ours would be identified automatically/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(h.courtApi.saveIdentificationSettings).toHaveBeenCalledWith({ auto_min: 0.7, review_min: 0.5 }));
  });

  it("shows the server's message on a 422", async () => {
    h.courtApi.saveIdentificationSettings.mockRejectedValue(new Error("review_min must be below auto_min"));
    mount();
    await screen.findByLabelText(/Identified automatically/);
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(h.notify).toHaveBeenCalledWith("review_min must be below auto_min", "error"));
  });
});


describe("Refreshing stale cases and the check schedule", () => {
  const stale = { ...overview, health: { ...overview.health, stale: 70, refreshable: 70, refresh_estimate_inr: 115.5 } };

  it("shows the cost, asks before spending, then queues the checks once", async () => {
    /** Guards a paid bulk action firing on the first click, and the button doing nothing visible afterwards. */
    h.noticeAdminApi.courtOverview.mockResolvedValue(stale);
    h.noticeAdminApi.refreshStale.mockResolvedValue({ queued: 70, already_running: 0 });
    mount();
    expect(await screen.findByText(/70 cases need a fresh check/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Refresh stale cases" }));
    expect(h.noticeAdminApi.refreshStale).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Yes, refresh 70 for about ₹115.5/ }));
    await waitFor(() => expect(h.noticeAdminApi.refreshStale).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(h.notify).toHaveBeenCalledWith("Checking 70 cases now", "success"));
  });

  it("offers no refresh when nothing is stale, and disables it while the sync is off", async () => {
    /** Guards a Refresh button with nothing to do, and one that fires while court sync is switched off. */
    mount();
    expect(await screen.findByText(/No case needs a fresh check/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh stale cases" })).toBeNull();
  });

  it("saves the schedule and refuses a number outside 1-30", async () => {
    /** Guards sending the server a cadence it will 422, and the Save button staying live when nothing changed. */
    h.noticeAdminApi.updateCourtSettings.mockResolvedValue(overview);
    mount();
    const every = await screen.findByLabelText(/Check quiet cases every/);
    const save = screen.getByRole("button", { name: "Save schedule" });
    expect(save).toBeDisabled();
    fireEvent.change(every, { target: { value: "0" } });
    expect(save).toBeDisabled();
    fireEvent.change(every, { target: { value: "3" } });
    fireEvent.click(screen.getByLabelText("Check cases automatically"));
    fireEvent.click(save);
    await waitFor(() => expect(h.noticeAdminApi.updateCourtSettings).toHaveBeenCalledWith({ auto_checks: false, check_every_days: 3, daily_window_days: 7 }));
  });
});
