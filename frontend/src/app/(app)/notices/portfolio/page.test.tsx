import { beforeEach, describe, expect, it, vi } from "vitest";
import { cloneElement, type ReactElement, type ReactNode } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const api = vi.hoisted(() => ({ summary: vi.fn(), portfolio: vi.fn(), week: vi.fn(), report: vi.fn(), xlsx: vi.fn() }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: {
    summary: api.summary, portfolio: api.portfolio, week: api.week, quarterlyReport: api.report, downloadQuarterlyXlsx: api.xlsx,
    categories: vi.fn().mockResolvedValue([]),
  },
  partiesApi: { entities: vi.fn().mockResolvedValue([]) },
}));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("next/link", () => ({ default: (p: { href: string; children: ReactNode }) => <a href={p.href}>{p.children}</a> }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/notices/portfolio",
  useSearchParams: () => new URLSearchParams("quarter=2026-Q3"),
}));
// jsdom has no layout, so recharts' ResponsiveContainer would draw nothing: give it a fixed size.
vi.mock("recharts", async (orig) => {
  const R = await orig<typeof import("recharts")>();
  return { ...R, ResponsiveContainer: ({ children }: { children: ReactElement<{ width: number; height: number }> }) => cloneElement(children, { width: 600, height: 300 }) };
});
import PortfolioPage from "./page";
import { ChartTip } from "./_charts";
import ReportPage from "./report/page";

const wrap = (n: ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{n}</QueryClientProvider>);
const portfolio = {
  period: "90d", matrix: [{ department: "Tax", high: 2, medium: 0, low: 1, none: 0 }, { department: null, high: 0, medium: 0, low: 0, none: 3 }],
  by_entity: [], by_court: [], high_risk: [], decisions: [],
  trend: [{ quarter: "2026-Q3", new: 5, decided: 2, in_favour: 1, against: 0, partly: 0, neutral: 0, not_recorded: 1 }],
  quality: [{ key: "no_owner", count: 4 }],
};
const unsetMatrix = [{ department: null, high: 0, medium: 0, low: 0, none: 8 }];
const week = {
  diary: [], metrics: {
    status: { hearing_scheduled: 3, awaiting_update: 2, no_date: 1, stale: 1, decided_to_close: 1, pre_court: 0, closed: 0 },
    side: { us: 5, them: 3 }, department: [{ key: null, label: "Not set", count: 8 }], risk: [{ key: null, label: "Not set", count: 8 }],
    period: { new: 4, heard: 3, rulings: 2, decided: 1 },
  },
};
beforeEach(() => {
  vi.clearAllMocks(); api.week.mockResolvedValue(week);
  // Reduced motion: recharts draws its final frame at once and the count-ups settle immediately.
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("reduce"), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }));
});

describe("Portfolio", () => {
  /** Guards the matrix counts losing their drill-down: each non-zero cell must open All cases filtered to it, and quality links to Fix. */
  it("shows the risk map with links when something is rated, and the data-quality percent", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: true }, tabs: {} });
    api.portfolio.mockResolvedValue(portfolio);
    wrap(<PortfolioPage />);
    const cell = (await screen.findAllByText("2")).map((e) => e.closest("a")).find((a) => a?.getAttribute("href")?.includes("department=Tax"));
    expect(cell?.getAttribute("href")).toBe("/notices/cases?department=Tax&risk=high");
    expect(screen.getAllByText("3").map((e) => e.closest("a")?.getAttribute("href"))).toContain("/notices/cases?department=none&risk=none");
    expect(screen.getByText("Owner").closest("a")?.getAttribute("href")).toBe("/notices/fix");
    expect(screen.getByText("50%")).toBeTruthy(); // 1 - 4/8 open cases
  });

  /** Guards a useless 100% "Not set" bar and an all-empty heat table when nothing is rated yet. */
  it("hides the risk map and shows the set-them callout when risk and department are unset", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: true }, tabs: {} });
    api.portfolio.mockResolvedValue({ ...portfolio, matrix: unsetMatrix });
    wrap(<PortfolioPage />);
    expect(await screen.findByText(/aren't set on 8 cases/)).toBeTruthy();
    expect(screen.queryByText("Risk map")).toBeNull();
    expect(screen.getByText("Set them now").closest("a")?.getAttribute("href")).toBe("/notices/fix");
  });

  /** Guards the status bar going dead: each segment must open All cases on that court status. */
  it("links the status legend and lists the quarter figures", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: true }, tabs: {} });
    api.portfolio.mockResolvedValue(portfolio);
    wrap(<PortfolioPage />);
    expect((await screen.findByTitle("Hearing scheduled: 3")).closest("a")?.getAttribute("href")).toBe("/notices/cases?court_status=hearing_scheduled");
    const table = screen.getByRole("table", { name: /by quarter/ });
    expect(within(table).getByText("2026-Q3").closest("tr")?.textContent).toContain("52");
    expect(api.week).toHaveBeenCalledWith({ scope: "all", period: "90d" });
  });

  /** Guards the donut centre disagreeing with the hero: it must show the open total (5 us + 3 them). */
  it("shows the open total in the middle of the status donut", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: true }, tabs: {} });
    api.portfolio.mockResolvedValue(portfolio);
    wrap(<PortfolioPage />);
    expect((await screen.findByTestId("donut-total")).textContent).toBe("8");
    expect(screen.getByRole("img", { name: /Open cases by court status, 8 in total/ })).toBeTruthy();
  });

  /** Guards the tooltip showing bare numbers: each figure must carry its series name. */
  it("the chart tooltip labels each series with the quarter", () => {
    render(<ChartTip active label="2026-Q3" payload={[{ name: "New", value: 5, color: "x", dataKey: "New" }, { name: "Decided", value: 2, color: "y", dataKey: "Decided" }]} />);
    expect(screen.getByText("2026-Q3")).toBeTruthy();
    expect(screen.getByText("New").parentElement?.textContent).toContain("5");
    expect(screen.getByText("Decided").parentElement?.textContent).toContain("2");
    // Hidden when nothing is hovered.
    expect(render(<ChartTip active={false} />).container.textContent).toBe("");
  });

  /** Guards leaking firm-wide numbers to a viewer who cannot see all cases. */
  it("shows an empty state and never asks for the portfolio or week when the viewer cannot see all", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: false }, tabs: {} });
    wrap(<PortfolioPage />);
    expect(await screen.findByText(/for the legal team leads/)).toBeTruthy();
    expect(api.portfolio).not.toHaveBeenCalled();
    expect(api.week).not.toHaveBeenCalled();
  });
});

describe("Quarterly report page", () => {
  const report = { quarter: "2026-Q3", start: "2026-07-01", end: "2026-09-30", matrix: [], by_court: [], by_entity: [], new: 1, decided: 2, rulings: {}, high_risk: [], decisions: [] };
  /** Guards the PDF path: there is no PDF library, so the button must call the browser print. */
  it("prints with window.print and downloads the Excel for the chosen quarter", async () => {
    api.summary.mockResolvedValue({ viewer: { can_see_all: true }, tabs: {} });
    api.report.mockResolvedValue(report);
    api.xlsx.mockResolvedValue(undefined);
    const print = vi.fn();
    vi.stubGlobal("print", print);
    wrap(<ReportPage />);
    fireEvent.click(await screen.findByText("Print / Save as PDF"));
    expect(print).toHaveBeenCalled();
    fireEvent.click(screen.getByText("Download Excel"));
    expect(api.xlsx).toHaveBeenCalledWith("2026-Q3");
    expect(api.report).toHaveBeenCalledWith("2026-Q3");
  });
});
