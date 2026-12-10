import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const api = vi.hoisted(() => ({
  summary: vi.fn(), entities: vi.fn(), searchEntity: vi.fn(), replace: vi.fn(), push: vi.fn(),
  resolve: vi.fn(), createEntity: vi.fn(), suggest: vi.fn(), save: vi.fn(), entityParam: { v: "" },
}));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: {
    summary: api.summary, entities: api.entities, searchEntity: api.searchEntity,
    categories: vi.fn().mockResolvedValue([]),
    searchNames: { resolve: api.resolve, createEntity: api.createEntity, suggest: api.suggest, save: api.save },
  },
  partiesApi: { entities: vi.fn().mockResolvedValue([]) },
}));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: api.push, replace: api.replace }),
  usePathname: () => "/notices/entities",
  useSearchParams: () => new URLSearchParams(api.entityParam.v),
}));
vi.mock("next/link", () => ({ default: (p: { href: string; children: ReactNode }) => <a href={p.href}>{p.children}</a> }));
import NoticeEntitiesPage from "./page";

const viewer = (o = {}) => ({ can_see_all: true, can_create: true, can_update: true, is_admin: false, ...o });
const mk = (id: string, name: string, aliases: string[]) => ({
  id, name, aliases, updated_at: "", added_by: null, monitored: true, cases: 4, to_review: 2, confirmed: 1,
  pages_per_name: 1.5, last_run: null, cost_30d_inr: 0,
});
const acme = mk("e1", "Acme Pvt Ltd", ["Acme Private Limited"]);
const beta = mk("e2", "Beta Ltd", []);
const overview = (search = { on: true, schedule: "Every day", reason: null as string | null, price_per_search_inr: 0.6 }) =>
  ({ search, entities: [acme, beta] });

const show = () => render(<QueryClientProvider client={new QueryClient()}><NoticeEntitiesPage /></QueryClientProvider>);

beforeEach(() => {
  vi.clearAllMocks();
  api.entityParam.v = "";
  api.summary.mockResolvedValue({ viewer: viewer(), tabs: {} });
  api.entities.mockResolvedValue(overview());
  api.save.mockResolvedValue({ entity: acme, added: [], removed: [] });
  api.searchEntity.mockResolvedValue({ started: true, reason: null, run: null });
});

describe("Notice entities page", () => {
  it("sends viewers who cannot see every notice to Active workflows", async () => {
    api.summary.mockResolvedValue({ viewer: viewer({ can_see_all: false }), tabs: {} });
    show();
    await waitFor(() => expect(api.replace).toHaveBeenCalledWith("/notices/workflows"));
    expect(api.entities).not.toHaveBeenCalled();
  });

  it("lists entities with counts and preselects ?entity=", async () => {
    api.entityParam.v = "entity=e2";
    show();
    expect(await screen.findByText("1 names · 4 cases · 2 to review", { exact: false })).toBeTruthy();
    expect(screen.getAllByText("Beta Ltd").length).toBeGreaterThan(1);
  });

  it("estimates searches x price, then saves, searches and goes to discovery", async () => {
    api.suggest.mockResolvedValue({
      entity_id: "e1", ai_available: true, ai_message: null,
      suggestions: [
        { name: "ACME", source: "ai", kind: "abbreviation", note: null, preselected: true },
        { name: "Acme", source: "rule", kind: "too_broad", note: "too broad", preselected: false },
      ],
    });
    show();
    // legal name + 1 confirmed = 2 names -> ceil(3) = 3 searches -> ceil(1.8) = 2
    expect(await screen.findByText(/Estimated 3 searches, about ₹2/)).toBeTruthy();
    fireEvent.click(screen.getByText("Find more names"));
    expect(await screen.findByText(/Estimated 5 searches, about ₹3/)).toBeTruthy();
    expect(screen.getByText("Too broad")).toBeTruthy();
    fireEvent.click(screen.getByText("Confirm names and search courts"));
    await waitFor(() => expect(api.save).toHaveBeenCalledWith("e1", ["Acme Private Limited", "ACME"]));
    await waitFor(() => expect(api.push).toHaveBeenCalledWith("/notices/discovery?entity=e1"));
    expect(api.save.mock.invocationCallOrder[0]).toBeLessThan(api.searchEntity.mock.invocationCallOrder[0]);
  });

  it("disables the search and shows the reason when court search is off", async () => {
    api.entities.mockResolvedValue(overview({ on: false, schedule: "", reason: "Court data is switched off.", price_per_search_inr: 0.6 }));
    show();
    expect(await screen.findByText("Court data is switched off.")).toBeTruthy();
    expect((screen.getByText("Confirm names and search courts") as HTMLButtonElement).disabled).toBe(true);
  });

  it("adds a new entity only after the lookup finds none", async () => {
    api.resolve.mockResolvedValue({ entity: null, normalized: "gamma" });
    api.createEntity.mockResolvedValue({ id: "e3", name: "Gamma", aliases: [], updated_at: "" });
    show();
    fireEvent.change(await screen.findByLabelText("Add a company or person to monitor"), { target: { value: "Gamma" } });
    fireEvent.click(screen.getByText("Find names"));
    fireEvent.click(await screen.findByText("Add it as a new legal entity"));
    await waitFor(() => expect(api.createEntity).toHaveBeenCalledWith("Gamma"));
  });
});
