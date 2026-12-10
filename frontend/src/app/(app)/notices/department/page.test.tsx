import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/endpoints", () => ({ noticesApi: { department: () => Promise.resolve({
  cases: [{ id: "n1", title: "Tax appeal", status: "active", court_status: "hearing_scheduled", court_data_stale: false, risk: "high", next_hearing_date: null, last_outcome: "adjourned", owner: { id: "u", name: "Ravi" } }],
  actions: [],
}) } }));
vi.mock("../_header", () => ({ NoticesHeader: () => null }));
import Page from "./page";

describe("My department", () => {
  /** Guards the page growing edit controls, or links that skip the case's actions section. */
  it("lists cases read-only with links to the actions section and a one-line empty state", async () => {
    render(<QueryClientProvider client={new QueryClient()}><Page /></QueryClientProvider>);
    expect((await screen.findByText("Tax appeal")).closest("a")?.getAttribute("href")).toBe("/notices/n1?tab=summary#actions");
    expect(screen.getByText("Ravi")).toBeTruthy();
    expect(screen.getByText("Nothing is asked of you right now.")).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });
});
