import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { useSyncExternalStore } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

// A tiny URL store so router.replace really changes what useSearchParams returns, as in the app.
const url = vi.hoisted(() => {
  let search = "";
  const subs = new Set<() => void>();
  return {
    get: () => search,
    set: (s: string) => { search = s; subs.forEach((f) => f()); },
    sub: (f: () => void) => { subs.add(f); return () => { subs.delete(f); }; },
  };
});
const api = vi.hoisted(() => ({ cases: vi.fn(), bulk: vi.fn(), week: vi.fn(), summary: vi.fn() }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: {
    cases: api.cases, bulk: api.bulk, week: api.week, summary: api.summary,
    categories: vi.fn().mockResolvedValue([]), portfolio: vi.fn().mockResolvedValue({ by_court: [{ key: "DCDRC", label: "DCDRC", count: 3 }] }), departments: vi.fn().mockResolvedValue(["Legal", "Tax"]),
    assignees: vi.fn().mockResolvedValue({ users: [{ id: "u1", name: "Nagraj R", teams: [] }], teams: [] }),
  },
  partiesApi: { entities: vi.fn().mockResolvedValue([{ id: "e1", name: "Amazon Seller Services" }]) },
}));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("next/link", () => ({ default: (p: { href: string; children: ReactNode }) => <a href={p.href}>{p.children}</a> }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: (to: string) => act(() => url.set(to.split("?")[1] ?? "")) }),
  usePathname: () => "/notices/cases",
  useSearchParams: () => new URLSearchParams(useSyncExternalStore(url.sub, url.get, url.get)),
}));
vi.mock("../desk/_parts", async (orig) => ({
  ...(await orig<typeof import("../desk/_parts")>()),
  DeskPreview: ({ id }: { id: string }) => <div>preview {id}</div>,
}));
import NoticeCasesPage from "./page";
import { parseParams, toQuery } from "./_params";

const row = (o = {}) => ({
  id: "n1", ref: "N-1", title: "Kapil v. Amazon", source: "discovery", raised_by: "them",
  legal_entity: { id: "e1", name: "Amazon Seller Services" }, case_number: "CC 880/2026", court_name: "DCDRC",
  next_hearing_date: null, case_status: "Pending",
  confirmation: { by: "auto", person: null, score: 0.96, at: "2026-12-01T10:00:00Z" },
  workflow: { step_name: "Prepare reply", step_index: 6, steps_total: 9, who: "Nagraj R", blocked: null },
  paper: { state: "awaiting", date: null }, orders: 3, orders_downloaded: 1, status: "open", closure_reason: null,
  court_status: "hearing_scheduled", court_data_stale: false, stage: "Evidence", last_move: null, decided_on: null,
  department: "Legal", risk: "high", our_counsel: null, owner: null, last_outcome: "adjourned", outcomes_due: 0, to_review: 0, ...o,
});
const list = (items = [row()]) => ({ items, total: items.length, page: 1, page_size: 50, counts: { active: 31, history: 14 } });
const week = {
  today: "2026-12-02", scope: "all", period: "all", diary: [], diary_total: 0, outcomes_due: [], outcomes_due_total: 0, recent: [], recent_total: 0,
  metrics: { status: { stale: 4 }, department: [], risk: [], side: { us: 1, them: 2 }, period: {} },
  court_data: { sync_on: true, last_checked_at: null, stale_cases: 0 },
};

function show() {
  render(<QueryClientProvider client={new QueryClient()}><NoticeCasesPage /></QueryClientProvider>);
}
beforeEach(() => {
  vi.clearAllMocks(); url.set("");
  api.cases.mockResolvedValue(list());
  api.week.mockResolvedValue(week);
  api.summary.mockResolvedValue({ viewer: { can_see_all: true, can_create: false }, tabs: {} });
});

describe("All cases page", () => {
  /** Guards the list losing the status, owner or hearing; a null hearing must read Unavailable, never blank. */
  it("shows the case, its status label, who has it and the hearing; null hearing reads Unavailable", async () => {
    show();
    expect(await screen.findByText("Kapil v. Amazon")).toBeTruthy();
    expect(screen.getByText("Hearing scheduled", { selector: "td *, td" })).toBeTruthy();
    expect(screen.getByText("Nagraj R")).toBeTruthy();
    expect(screen.getByText("Unavailable")).toBeTruthy();
    // The side panel opens only for a clicked row, so the table keeps the full width for bulk reading.
    expect(screen.queryByText("preview n1")).toBeNull();
    fireEvent.click(screen.getByText("Kapil v. Amazon").closest("tr")!);
    expect(screen.getByText("preview n1")).toBeTruthy();
  });

  /** Guards the filters being held in component state: a link or reload would lose them. */
  it("round-trips filters through the URL and sends them to the server", async () => {
    url.set("state=history&court_status=stale&department=none&no_owner=1&sort=risk&desc=1");
    show();
    await waitFor(() => expect(api.cases).toHaveBeenCalledWith(expect.objectContaining({
      state: "history", court_status: "stale", department: "none", no_owner: true, sort: "risk", desc: true, page_size: 50,
    })));
    const p = parseParams(new URLSearchParams("state=history&court_status=stale&no_owner=1&page=3"));
    expect(new URLSearchParams(toQuery(p)).toString()).toBe(new URLSearchParams("state=history&court_status=stale&no_owner=1&page=3").toString());
  });

  /** Guards a removed chip staying in the URL, so the filter keeps applying while looking gone. */
  it("removing a chip clears its param and refetches without it", async () => {
    url.set("court_status=stale&no_owner=1");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Remove filter Needs an owner" }));
    expect(url.get()).toBe("court_status=stale");
    await waitFor(() => expect(api.cases).toHaveBeenLastCalledWith(expect.not.objectContaining({ no_owner: true })));
  });

  /** Guards the Decided and Who-filed controls no longer reaching the server. */
  it("sends state=history and the filters when the person switches", async () => {
    show();
    await screen.findByText("Kapil v. Amazon");
    fireEvent.click(screen.getByRole("button", { name: "Decided" }));
    await waitFor(() => expect(api.cases).toHaveBeenLastCalledWith(expect.objectContaining({ state: "history", page: 1 })));
    fireEvent.click(screen.getByRole("button", { name: "Filed against us" }));
    await waitFor(() => expect(api.cases).toHaveBeenLastCalledWith(expect.objectContaining({ state: "history", raised_by: "them" })));
  });

  /** Guards the long block reason repeating on every row: only a short badge shows, the reason is its tooltip. */
  it("shows Unassigned and a short Blocked badge with the reason in its title", async () => {
    api.cases.mockResolvedValue(list([row({ workflow: { step_name: "Assign", step_index: 3, steps_total: 9, who: null, blocked: "No routing rule" } })]));
    show();
    expect(await screen.findByText("Unassigned")).toBeTruthy();
    expect(screen.getByText("Blocked").getAttribute("title")).toBe("No routing rule");
    expect(screen.queryByText(/No routing rule/)).toBeNull();
  });

  /** Guards the rail navigating away: a count must filter this table in place. */
  it("a rail count filters in place instead of leaving the page", async () => {
    show();
    await screen.findByText("Kapil v. Amazon");
    fireEvent.click((await screen.findAllByText("Stale")).find((e) => e.closest('[aria-label="Quick views"]') === null)!);
    expect(url.get()).toContain("court_status=stale");
    await waitFor(() => expect(api.cases).toHaveBeenLastCalledWith(expect.objectContaining({ court_status: "stale" })));
  });

  /** Guards the bulk bar sending the wrong action or ids, and hiding which cases were not changed and why. */
  it("bulk set-risk sends a BulkRequest and shows 'n done, m not changed'", async () => {
    api.cases.mockResolvedValue(list([row(), row({ id: "n2", title: "Second case" })]));
    api.bulk.mockResolvedValue({ done: ["n1"], failed: [{ notice_id: "n2", reason: "no access" }] });
    show();
    await screen.findByText("Kapil v. Amazon");
    fireEvent.click(screen.getByLabelText("Select all on this page"));
    fireEvent.click(screen.getByRole("button", { name: "Set risk" }));
    fireEvent.change(screen.getByLabelText("Risk"), { target: { value: "low" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(api.bulk).toHaveBeenCalledWith({ notice_ids: ["n1", "n2"], action: "set_risk", risk: "low" }));
    const bar = await screen.findByText(/1 done, 1 not changed/);
    expect(bar.textContent).toContain("Second case (no access)");
    // The selection clears after the run.
    await waitFor(() => expect(screen.queryByText("2 selected")).toBeNull());
  });

  /** Guards a pill that looks set but never reaches the URL (and so never the server). */
  it("each filter dropdown writes its param to the URL, and Any clears it", async () => {
    show();
    await screen.findByText("Kapil v. Amazon");
    await screen.findByRole("option", { name: "DCDRC" });
    await screen.findByRole("option", { name: "Tax" });
    const cases: [string, string, string][] = [
      ["Status", "stale", "court_status=stale"], ["Risk", "none", "risk=none"], ["Department", "none", "department=none"],
      ["Court", "DCDRC", "court=DCDRC"], ["Entity", "e1", "legal_entity_id=e1"], ["Case age", "5plus", "age=5plus"],
    ];
    for (const [label, value, qs] of cases) {
      fireEvent.change(screen.getByLabelText(`${label} filter`), { target: { value } });
      expect(url.get()).toBe(qs);
      fireEvent.change(screen.getByLabelText(`${label} filter`), { target: { value: "" } });
      expect(url.get()).toBe("");
    }
  });

  /** Guards the Side segmented control not reaching the URL, and "All sides" not clearing it. */
  it("the Side control writes raised_by and All sides clears it", async () => {
    show();
    await screen.findByText("Kapil v. Amazon");
    fireEvent.click(screen.getByRole("button", { name: "Filed by us" }));
    expect(url.get()).toBe("raised_by=us");
    fireEvent.click(screen.getByRole("button", { name: "All sides" }));
    expect(url.get()).toBe("");
  });

  /** Guards a "Decided within" pill showing on open cases, where it would filter nothing. */
  it("Decided within appears only in Decided mode", async () => {
    show();
    await screen.findByText("Kapil v. Amazon");
    expect(screen.queryByLabelText("Decided within filter")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Decided" }));
    fireEvent.change(await screen.findByLabelText("Decided within filter"), { target: { value: "90d" } });
    expect(url.get()).toBe("state=history&period=90d");
  });

  /** Guards presets that add to the old filters instead of replacing them, and an active tab that lies. */
  it("a quick view sets its params, drops the others and shows as active", async () => {
    url.set("no_owner=1&age=lt1");
    show();
    await screen.findByText("Kapil v. Amazon");
    fireEvent.click(screen.getByRole("button", { name: "Stale" }));
    expect(url.get()).toBe("court_status=stale");
    expect(screen.getByRole("button", { name: "Stale" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "All open" }).getAttribute("aria-pressed")).toBe("false");
  });

  /** Guards Clear all dropping the Active/Decided choice, which would silently swap the list. */
  it("Clear all removes every filter but keeps state", async () => {
    url.set("state=history&court_status=stale&no_owner=1&q=kapil");
    show();
    fireEvent.click(await screen.findByRole("button", { name: /Clear all/ }));
    expect(url.get()).toBe("state=history");
    expect(screen.queryByRole("button", { name: /Clear all/ })).toBeNull();
  });

  /** Guards the court list leaking to people who cannot see every case. */
  it("hides the Court filter for users who cannot see all cases", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: false, can_create: false }, tabs: {} });
    show();
    await screen.findByText("Kapil v. Amazon");
    expect(screen.queryByLabelText("Court filter")).toBeNull();
    expect(screen.getByLabelText("Risk filter")).toBeTruthy();
  });

  /** Guards the numbered pager not driving the `page` param: a number, next and Go to page must each fetch that page. */
  it("numbered pagination and Go to page set the page param", async () => {
    api.cases.mockImplementation(async (q: { page?: number }) => ({ ...list(), total: 220, page: q.page ?? 1 }));
    show();
    await screen.findByText("Kapil v. Amazon");
    expect(screen.getByText("Showing 1–50 of 220")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Page 1" }).getAttribute("aria-current")).toBe("page");
    fireEvent.click(screen.getByRole("button", { name: "Page 2" }));
    expect(url.get()).toBe("page=2");
    await waitFor(() => expect(api.cases).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 })));
    fireEvent.click(await screen.findByRole("button", { name: "Next page" }));
    expect(url.get()).toBe("page=3");
    fireEvent.change(await screen.findByLabelText("Go to page"), { target: { value: "99" } });
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    // Out of range is clamped to the last page (220 cases / 50 = 5 pages).
    expect(url.get()).toBe("page=5");
  });

  /** Guards the floating bulk bar showing with nothing ticked, or staying after the selection is cleared. */
  it("shows the floating bulk bar only while rows are ticked", async () => {
    show();
    await screen.findByText("Kapil v. Amazon");
    expect(screen.queryByRole("toolbar", { name: "Bulk actions" })).toBeNull();
    fireEvent.click(screen.getByLabelText("Select Kapil v. Amazon"));
    expect(screen.getByRole("toolbar", { name: "Bulk actions" }).textContent).toContain("1 selected");
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(screen.queryByRole("toolbar", { name: "Bulk actions" })).toBeNull();
  });

  /** Guards the statistics toggle: it must hide the strip and remember the choice on this device. */
  it("the statistics switch hides the strip and is remembered", async () => {
    localStorage.removeItem("notices.cases.stats");
    show();
    await screen.findByText("Kapil v. Amazon");
    expect(screen.getByRole("region", { name: "Statistics" })).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Show statistics" }));
    expect(screen.queryByRole("region", { name: "Statistics" })).toBeNull();
    expect(localStorage.getItem("notices.cases.stats")).toBe("0");
  });
});
