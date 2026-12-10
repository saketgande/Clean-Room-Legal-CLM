import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const m = vi.hoisted(() => ({
  replace: vi.fn(), search: "", week: vi.fn(), cases: vi.fn(), summary: vi.fn(), recordOutcome: vi.fn(), reviewUpdates: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: m.replace }), usePathname: () => "/notices/desk",
  useSearchParams: () => new URLSearchParams(m.search),
}));
vi.mock("../_header", () => ({ NoticesHeader: () => <div />, StaleBar: () => null }));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("./_parts", () => ({ DeskPreview: ({ id }: { id: string }) => <div>preview {id}</div> }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: {
    summary: () => m.summary(), cases: (p: unknown) => m.cases(p), week: (p: unknown) => m.week(p),
    recordOutcome: (...a: unknown[]) => m.recordOutcome(...a), reviewUpdates: (...a: unknown[]) => m.reviewUpdates(...a),
  },
}));
import Page from "./page";

const diary = (id: string, date: string, o: Record<string, unknown> = {}) => ({
  notice_id: id, title: `Case ${id}`, date, kind: "hearing", hearing_id: `h${id}`, deadline_label: null, overdue: false,
  court_name: "BHC", case_number: "WP 1/2026", stage: null, purpose: "Arguments", owner: { id: "u", name: "Rohit K" },
  risk: "high", department: null, raised_by: "them", our_counsel: null, last_outcome: null, court_status: "hearing_scheduled", court_data_stale: false, ...o,
});
const due = (o: Record<string, unknown> = {}) => ({
  notice_id: "d1", hearing_id: "hd1", title: "Case due", hearing_date: "2026-11-30", court_name: "Delhi HC", purpose: null,
  owner: null, suggested_next_date: "2027-01-15", court_business: "Adjourned to 15 Jan", can_record: true, ...o,
});
const upd = (id: string, o: Record<string, unknown> = {}) => ({
  id, notice_id: `n${id}`, title: `Ruling ${id}`, kind: "order", field: "status", old_value: "Pending", new_value: "Disposed",
  at: "2026-12-01T10:00:00Z", source: "change", can_review: true, reviewed_at: null, reviewed_by: null, review_note: null, ...o,
});
const week = (o: Record<string, unknown> = {}) => ({
  today: "2026-12-02", scope: "mine", period: "90d",
  diary: [diary("tom", "2026-12-03"), diary("ov", "2026-11-28", { kind: "deadline", overdue: true, deadline_label: "Reply due", court_data_stale: true }), diary("tod", "2026-12-02")],
  diary_total: 3, outcomes_due: [due()], outcomes_due_total: 1, recent: [upd("1"), upd("2", { can_review: false }), upd("3", { source: "record" })], recent_total: 3,
  metrics: {
    status: { hearing_scheduled: 5, awaiting_update: 2, no_date: 1, stale: 4, decided_to_close: 3, pre_court: 0, closed: 7 },
    department: [{ key: "Tax", label: "Tax", count: 2 }, { key: null, label: "Not set", count: 9 }],
    risk: [{ key: "high", label: "High", count: 1 }, { key: null, label: "Not set", count: 8 }],
    side: { us: 3, them: 6 }, period: { new: 1, heard: 2, rulings: 3, decided: 4 },
  },
  actions: [], actions_total: 0,
  court_data: { sync_on: true, last_checked_at: null, stale_cases: 2 }, ...o,
});

const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><Page /></QueryClientProvider>);

beforeEach(() => {
  m.search = ""; m.replace.mockClear(); m.week.mockReset(); m.cases.mockReset(); m.cases.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 100, counts: { active: 0, history: 0 } }); m.recordOutcome.mockReset(); m.reviewUpdates.mockReset();
  m.summary.mockResolvedValue({ court_stale: 0, viewer: { is_admin: true, can_see_all: true } });
  m.week.mockResolvedValue(week());
  m.recordOutcome.mockResolvedValue({});
  m.reviewUpdates.mockResolvedValue({});
});

describe("my week", () => {
  /** Guards the band drifting from the data (hearings only, waiting = outcomes + actions, orders only, stale). */
  it("shows the numbers band", async () => {
    mount();
    await screen.findByText("Case ov");
    expect([...document.querySelectorAll("[data-band]")].map((e) => e.textContent)).toEqual(["2", "1", "3", "4"]);
    expect(screen.getByText("Stale cases")).toBeTruthy();
  });

  /** Guards an overdue deadline hiding below today's hearings, and the date block losing its parts. */
  it("lists one row per day with overdue first", async () => {
    mount();
    await screen.findByText("Case ov");
    const rows = [...document.querySelectorAll("[data-group]")];
    expect(rows.map((r) => r.getAttribute("data-group"))).toEqual(["overdue", "2026-12-02", "2026-12-03"]);
    expect(rows[0]!.textContent).toContain("Overdue");
    expect(rows[1]!.textContent).toContain("Wed");
    expect(rows[1]!.textContent).toContain("Dec");
    expect(screen.getByText("Wednesday, 2 December")).toBeTruthy();
    expect(screen.getByText("Deadline · Reply due")).toBeTruthy();
  });

  /** Guards which side the case is on being lost or inverted. */
  it("marks Against us and Filed by us", async () => {
    m.week.mockResolvedValue(week({ diary: [diary("a", "2026-12-03"), diary("b", "2026-12-03", { raised_by: "us" })] }));
    mount();
    await screen.findByText("Case a");
    expect(screen.getByText("Against us")).toBeTruthy();
    expect(screen.getByText("Filed by us")).toBeTruthy();
  });

  /** Guards court codes reaching the page ("BHC") and the owner/counsel line. */
  it("spells out the court and shows owner and counsel", async () => {
    m.week.mockResolvedValue(week({ diary: [diary("a", "2026-12-03", { our_counsel: "Asha Rao" }), diary("b", "2026-12-03", { court_name: "Principal District Court, Coimbatore" })] }));
    mount();
    await screen.findByText("Case a");
    expect(screen.getByText(/^Bombay High Court · WP 1\/2026 · Listed for: Arguments$/)).toBeTruthy();
    expect(screen.getByText("Owner: Rohit K · counsel Asha Rao")).toBeTruthy();
    expect(screen.getByText("Owner: Rohit K · counsel not set")).toBeTruthy();
    expect(screen.getByText(/^Principal District Court, Coimbatore/)).toBeTruthy();
  });

  /** Guards the status chip repeating "Hearing scheduled" on every row. */
  it("shows a status chip only when the case is not simply scheduled", async () => {
    mount();
    await screen.findByText("Case ov");
    expect(screen.queryByText("Hearing scheduled")).toBeNull();
    m.week.mockResolvedValue(week({ diary: [diary("s", "2026-12-03", { court_status: "awaiting_update" })] }));
    mount();
    expect(await screen.findByText("Waiting for court")).toBeTruthy();
  });

  it("says so when there is nothing in 14 days", async () => {
    m.week.mockResolvedValue(week({ diary: [] }));
    mount();
    expect(await screen.findByText("No hearings or deadlines in the next 14 days.")).toBeTruthy();
  });

  /** Guards a green "nothing waiting" card appearing while work waits, or an empty block when none does. */
  it("shows Nothing waiting on you only when there are no outcomes and no actions", async () => {
    const { unmount } = mount();
    await screen.findByText("Case due");
    expect(screen.queryByText("Nothing waiting on you")).toBeNull();
    unmount();
    m.week.mockResolvedValue(week({ outcomes_due: [], outcomes_due_total: 0 }));
    mount();
    expect(await screen.findByText("Nothing waiting on you")).toBeTruthy();
    expect(screen.queryByText("Outcomes to record")).toBeNull();
  });

  /** Guards court changes reading as database text. */
  it("words court updates as sentences", async () => {
    m.week.mockResolvedValue(week({ recent: [
      upd("1", { kind: "order", new_value: "DAILY ORDER" }), upd("2", { kind: "status", new_value: "Disposed" }),
      upd("3", { kind: "stage", new_value: "ADMISSION" }),
    ] }));
    mount();
    expect(await screen.findByText("Daily order")).toBeTruthy();
    expect(screen.getByText("Status changed to Disposed")).toBeTruthy();
    expect(screen.getByText("Stage changed to Admission")).toBeTruthy();
  });

  /** Guards a ruling being saved with no result, and the court's next date being lost from the form. */
  it("pre-fills the next date and requires a result for decided", async () => {
    mount();
    fireEvent.click(await screen.findByText("Record"));
    const form = screen.getByRole("form", { name: "Record outcome" });
    expect(within(form).getByText("Adjourned to 15 Jan")).toBeTruthy();
    expect((within(form).getByLabelText("Next date") as HTMLInputElement).value).toBe("2027-01-15");
    expect(within(form).queryByLabelText("Result")).toBeNull();
    fireEvent.change(within(form).getByLabelText("Outcome"), { target: { value: "decided" } });
    const save = within(form).getByText("Save outcome") as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(within(form).getByLabelText("Result"), { target: { value: "in_favour" } });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(m.recordOutcome).toHaveBeenCalledWith("d1", "hd1",
      expect.objectContaining({ outcome: "decided", result: "in_favour", next_date: "2027-01-15" })));
  });

  /** Guards Record showing for a person who may not record. */
  it("hides Record when the viewer cannot record", async () => {
    m.week.mockResolvedValue(week({ outcomes_due: [due({ can_record: false })] }));
    mount();
    await screen.findByText("Case due");
    expect(screen.queryByText("Record")).toBeNull();
  });

  /** Guards Review on rulings the viewer cannot review, and the 3-row cut hiding the rest forever. */
  it("shows Review only when can_review and expands with See all", async () => {
    m.week.mockResolvedValue(week({ recent: [upd("1"), upd("2", { can_review: false }), upd("3", { source: "record" }), upd("4"), upd("5")] }));
    mount();
    await screen.findByText("From the court · 5 new orders");
    expect(screen.getAllByText("Review")).toHaveLength(1);
    expect(screen.queryByText("Ruling 4", { exact: false })).toBeNull();
    fireEvent.click(screen.getByText("See all 5 orders"));
    expect(screen.getAllByText("Review")).toHaveLength(3);
    expect(screen.queryByText("See all 5 orders")).toBeNull();
    fireEvent.click(screen.getAllByText("Review")[0]!);
    await waitFor(() => expect(m.reviewUpdates).toHaveBeenCalledWith("n1", { change_ids: ["1"] }));
  });

  /** Guards the open-cases bar legend and link. */
  it("shows the open cases legend", async () => {
    mount();
    await screen.findByText("Case ov");
    expect(screen.getByText("15 open cases")).toBeTruthy();
    expect(document.querySelector("[data-legend]")!.textContent).toBe("5 scheduled · 2 waiting · 1 no date · 4 stale · 3 decided");
    expect(screen.getByText("15 open cases").closest("a")!.getAttribute("href")).toBe("/notices/portfolio");
  });

  /** Guards scope living only in component state, so a reload or shared link loses it. */
  it("reads scope from the URL and writes changes back", async () => {
    m.search = "scope=team&period=30d";
    mount();
    await screen.findByText("Case ov");
    expect(m.week).toHaveBeenCalledWith({ scope: "team", period: "30d" });
    fireEvent.click(within(screen.getByRole("group", { name: "Scope" })).getByText("All cases"));
    expect(m.replace).toHaveBeenCalledWith("/notices/desk?scope=all&period=30d");
  });

  /** Guards a case click not opening the side panel. */
  it("opens the case preview when a row is clicked", async () => {
    mount();
    fireEvent.click((await screen.findByText("Case tom")).closest("[data-row]")!);
    expect(screen.getByText("preview tom")).toBeTruthy();
  });

  /** Guards "ADMISSION · ADMISSION": stage and purpose are often the same words. */
  it("shows stage and purpose once when they are the same", async () => {
    m.week.mockResolvedValue(week({ diary: [diary("same", "2026-12-03", { stage: "Admission", purpose: "ADMISSION " }), diary("diff", "2026-12-03", { stage: "Admission", purpose: "Arguments" })] }));
    mount();
    await screen.findByText("Case same");
    expect(screen.getByText(/Listed for: Admission$/)).toBeTruthy();
    expect(screen.getByText(/Listed for: Arguments · Admission$/)).toBeTruthy();
  });

  it("lists actions due with the overdue ones in the danger tone", async () => {
    m.week.mockResolvedValue(week({ actions_total: 2, actions: [
      { notice_id: "n9", title: "Case Nine", run_id: "r1", step_id: "s1", step_name: "Choose strategy", kind: "decision", due_at: "2026-11-30T00:00:00Z", overdue: true, trigger: "ruling_against", can_act: true },
      { notice_id: "n8", title: "Case Eight", run_id: null, step_id: "s2", step_name: "Sign off", kind: "approval", due_at: "2026-12-10T00:00:00Z", overdue: false, trigger: "opened", can_act: false },
    ] }));
    mount();
    expect((await screen.findByText("Choose strategy"))).toBeTruthy();
    expect(screen.getByRole("link", { name: "Case Nine" }).getAttribute("href")).toBe("/notices/n9?tab=summary#actions");
    expect(screen.getByText(/^Overdue ·/).className).toContain("text-danger");
    expect(screen.getByText(/^Due /).className).not.toContain("text-danger");
  });

  const crow = (id: string, o: Record<string, unknown> = {}) => ({
    id, title: `Other ${id}`, court_name: "BHC", case_number: "WP 9/2026", next_hearing_date: null, last_move: "2026-10-01", court_status: "awaiting_update",
    court_data_stale: false, risk: null, ...o,
  });
  const list = (items: unknown[], total = items.length) => ({ items, total, page: 1, page_size: 100, counts: { active: total, history: 0 } });

  /** Guards the page again showing only the dated cases: a case with no hearing in the diary must still be listed, one already in the diary must not repeat. */
  it("lists cases that are not in the diary, with the real count in the title", async () => {
    m.cases.mockResolvedValue(list([crow("a"), crow("b", { court_status: "stale" }), crow("tom", { title: "Case tom" })]));
    mount();
    await screen.findByText("Other a");
    expect(screen.getByText("Other b")).toBeTruthy();
    expect(screen.getAllByText("Case tom")).toHaveLength(1);
    expect(screen.getByText("Your other cases · 2")).toBeTruthy();
    expect(document.querySelectorAll("[data-other]")).toHaveLength(2);
  });

  /** Guards an other-case row not opening the side panel the diary rows open. */
  it("opens the preview when an other case is clicked", async () => {
    m.cases.mockResolvedValue(list([crow("a")]));
    mount();
    fireEvent.click((await screen.findByText("Other a")).closest("[data-row]")!);
    expect(screen.getByText("preview a")).toBeTruthy();
  });

  /** Guards "Mine" asking for every open case instead of the viewer's own. */
  it("asks for the viewer's own cases under Mine and the team's under My team", async () => {
    mount();
    await waitFor(() => expect(m.cases).toHaveBeenCalledWith(expect.objectContaining({ mine: true, state: "active" })));
    fireEvent.click(within(screen.getByRole("group", { name: "Scope" })).getByText("My team"));
    m.search = "scope=team";
    mount();
    await waitFor(() => expect(m.cases).toHaveBeenCalledWith(expect.objectContaining({ team: true })));
  });

  /** Guards an empty "other cases" card showing when every case is already in the diary. */
  it("hides the card when every case is in the diary", async () => {
    m.cases.mockResolvedValue(list([crow("tom")]));
    mount();
    await screen.findByText("Case tom");
    await waitFor(() => expect(m.cases).toHaveBeenCalled());
    expect(screen.queryByText(/Your other cases/)).toBeNull();
  });
});
