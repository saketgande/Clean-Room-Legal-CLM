import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import NoticeDetailPage from "./page";
import type { NoticeNowAction } from "@/lib/types";

const h = vi.hoisted(() => ({ search: "", replace: vi.fn(), action: null as ((a: NoticeNowAction) => void) | null }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: h.replace }), useSearchParams: () => new URLSearchParams(h.search) }));
vi.mock("@/lib/auth", () => ({ useAuth: () => ({ user: { id: "u" } }) }));
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({
  courtApi: { panel: vi.fn().mockResolvedValue(null) },
  noticesApi: { get: vi.fn().mockResolvedValue({ id: "n1", ref: "NOT-1", events: [], legal_requests: 0, allowed_actions: [], raised_by: "them" }) },
}));
vi.mock("./_action-bar", () => ({ ActionBar: ({ onAskLegal }: { onAskLegal: () => void }) => <button onClick={onAskLegal}>Ask Legal</button> }));
vi.mock("./_action-modals", () => ({ ActionModal: () => null }));
vi.mock("./_summary-tab", () => ({ SummaryTab: () => <div>summary tab</div> }));
vi.mock("./_intake-bar", () => ({ IntakeBar: ({ onAction }: { onAction: (a: NoticeNowAction) => void }) => { h.action = onAction; return null; } }));
vi.mock("./_court-panel", () => ({ CourtPanel: () => <div>court tab</div> }));
vi.mock("./_papers-tab", () => ({ PapersTab: ({ edit }: { edit: boolean }) => <div>papers tab {edit ? "check" : "view"}</div> }));
vi.mock("./_header", () => ({ NoticeHeader: ({ actions, intake }: { actions: React.ReactNode; intake: React.ReactNode }) => <div>{actions}{intake}</div> }));
vi.mock("./_legal-requests-tab", () => ({ LegalRequestsTab: () => <div>requests tab</div> }));
vi.mock("./_timeline", () => ({ Timeline: () => <div>activity tab</div> }));

// A promise React can read synchronously, so `use(params)` does not suspend the test.
const params = Object.assign(Promise.resolve({ id: "n1" }), { status: "fulfilled", value: { id: "n1" } });

const show = async (search: string) => {
  h.search = search;
  render(<QueryClientProvider client={new QueryClient()}><NoticeDetailPage params={params} /></QueryClientProvider>);
  await screen.findByText("Ask Legal");
};

beforeEach(() => h.replace.mockClear());

describe("case page", () => {
  it("opens the summary by default", async () => {
    await show("");
    expect(screen.getByText("summary tab")).toBeTruthy();
  });
  it("?tab=document (old name) opens Papers", async () => {
    await show("tab=document");
    expect(screen.getByText("papers tab view")).toBeTruthy();
  });
  it("?edit=1 is check mode on Papers", async () => {
    await show("tab=papers&edit=1");
    expect(screen.getByText("papers tab check")).toBeTruthy();
  });
  it("?tab=court shows the court record", async () => {
    await show("tab=court");
    expect(screen.getByText("court tab")).toBeTruthy();
  });
  it("replaces the URL when the server returns a different case file (merged paper notice)", async () => {
    const { noticesApi } = await import("@/lib/endpoints");
    vi.mocked(noticesApi.get).mockResolvedValueOnce({ id: "case9", ref: "NOT-9", events: [], legal_requests: 0, allowed_actions: [], raised_by: "them" } as never);
    await show("tab=court");
    expect(h.replace).toHaveBeenCalledWith("/notices/case9?tab=court");
  });
  it("Ask Legal goes to the Legal help tab; the tracker's review and open_court actions navigate", async () => {
    await show("");
    fireEvent.click(screen.getByText("Ask Legal"));
    expect(h.replace).toHaveBeenLastCalledWith("/notices/n1?tab=legal");
    h.action!("review");
    expect(h.replace).toHaveBeenLastCalledWith("/notices/n1?tab=papers&edit=1");
    h.action!("open_court");
    expect(h.replace).toHaveBeenLastCalledWith("/notices/n1?tab=court");
  });
  it("draws the tabs as role=tab with aria-selected on the open one", async () => {
    await show("tab=court");
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Overview", "Papers", "Court record", "Activity", "Legal help"]);
    expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual(["false", "false", "true", "false", "false"]);
    fireEvent.click(screen.getByRole("tab", { name: "Papers" }));
    expect(h.replace).toHaveBeenLastCalledWith("/notices/n1?tab=papers");
  });
  it("?tab=requests (old name) opens Legal help", async () => {
    await show("tab=requests");
    expect(screen.getByText("requests tab")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Legal help" }).getAttribute("aria-selected")).toBe("true");
  });
});
