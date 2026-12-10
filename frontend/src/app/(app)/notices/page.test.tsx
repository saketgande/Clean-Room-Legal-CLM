import { describe, expect, it, vi } from "vitest";
import { render, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const m = vi.hoisted(() => ({ replace: vi.fn(), qs: "", summary: vi.fn(), entities: vi.fn(), cases: vi.fn(), department: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: m.replace }),
  useSearchParams: () => new URLSearchParams(m.qs),
}));
vi.mock("@/lib/endpoints", () => ({ noticesApi: { summary: () => m.summary(), entities: () => m.entities(), cases: () => m.cases(), department: () => m.department() } }));
import Page from "./page";
import { beforeEach } from "vitest";
beforeEach(() => { m.cases.mockResolvedValue({ total: 3 }); m.department.mockResolvedValue({ cases: [], actions: [] }); });

const go = (qs = "") => {
  m.replace.mockClear(); m.entities.mockClear(); m.qs = qs;
  render(<QueryClientProvider client={new QueryClient()}><Page /></QueryClientProvider>);
};

describe("notices landing", () => {
  /** Guards the landing page sending a first-time admin to an empty workflow list, or a restricted user to Entities. */
  it("opens Entities when nothing is monitored yet", async () => {
    m.summary.mockResolvedValue({ viewer: { can_see_all: true } });
    m.entities.mockResolvedValue({ entities: [{ monitored: false }] });
    go();
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith("/notices/entities"));
  });
  it("opens My desk once an entity is monitored", async () => {
    m.summary.mockResolvedValue({ viewer: { can_see_all: true } });
    m.entities.mockResolvedValue({ entities: [{ monitored: true }] });
    go();
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith("/notices/desk"));
  });
  it("opens My desk for a viewer who cannot see all", async () => {
    m.summary.mockResolvedValue({ viewer: { can_see_all: false } });
    go();
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith("/notices/desk"));
    expect(m.entities).not.toHaveBeenCalled();
  });
  it("opens Portfolio for a can-see-all viewer who owns no open case", async () => {
    m.summary.mockResolvedValue({ viewer: { can_see_all: true } });
    m.entities.mockResolvedValue({ entities: [{ monitored: true }] });
    m.cases.mockResolvedValue({ total: 0 });
    go();
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith("/notices/portfolio"));
  });
  it("opens My department for a department viewer who owns none", async () => {
    m.summary.mockResolvedValue({ viewer: { can_see_all: false } });
    m.cases.mockResolvedValue({ total: 0 });
    m.department.mockResolvedValue({ cases: [{ id: "c" }], actions: [] });
    go();
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith("/notices/department"));
  });
  it("sends an old link on without asking the server", async () => {
    go("tab=possible_cases");
    await waitFor(() => expect(m.replace).toHaveBeenCalledWith("/notices/discovery"));
  });
});
