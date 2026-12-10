import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ReadingPanel } from "./_reading-panel";
import { noticesApi } from "@/lib/endpoints";
import type { NoticeDetail } from "@/lib/types";

vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: {
    categories: vi.fn().mockResolvedValue([]), previewDeadline: vi.fn(), review: vi.fn(),
  },
  partiesApi: { entities: vi.fn().mockResolvedValue([{ id: "e1", name: "Amazon Seller Services" }]) },
}));

const sug = (value: unknown, page: number | null = null) => ({ value, confidence: "high", page });
const notice = (over: Record<string, unknown> = {}, checks: { key: string; passed: boolean; detail: string }[] = []) => ({
  id: "n1", subject: "S", summary: "Sum", counterparty_name: "Kapil", category: null, legal_entity: { id: "e1", name: "Amazon Seller Services" },
  notice_date: null, received_on: null, served_on: null, priority: null, deadline_facts: null, failed_checks: [],
  raised_by: "them", raised_by_source: "auto", raised_by_reason: "Our company is the opposite party.",
  allowed_actions: ["review", "edit"], received_via: null, court: null,
  reading: { status: "done", counterparty_name: sug("Kapil", 2), addressed_to: sug("Amazon Seller Services Private Limited", 1),
    category_key: sug(null), court_name: sug(null), case_number: sug(null), printed_cnr: sug(null), urgency: sug(null),
    notice_date: sug(null), received_or_served_date: sug(null), summary: sug("Sum"), deadline: { facts: null, confidence: "high", page: 1 } },
  court_reference: { court_name: null, court_level: null, case_number: null, case_type: null, case_year: null, printed_cnr: null },
  review: { state: "needs_review", checks, reason: null, reviewed_by: null, reviewed_at: null },
  ...over,
}) as unknown as NoticeDetail;

const show = (n: NoticeDetail, edit: boolean, onPage = vi.fn(), onChange = vi.fn(), onEdit = vi.fn()) => render(
  <QueryClientProvider client={new QueryClient()}>
    <ReadingPanel notice={n} edit={edit} onEdit={onEdit} onPage={onPage} onChange={onChange} />
  </QueryClientProvider>,
);

beforeEach(() => vi.clearAllMocks());

describe("ReadingPanel", () => {
  it("view mode: a page reference opens the document at that page, and who raised it is shown with its reason", () => {
    const onPage = vi.fn();
    show(notice(), false, onPage);
    expect(screen.getByText("Filed against us")).toBeTruthy();
    expect(screen.getByText("Our company is the opposite party.")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "page 2" })[0]);
    expect(onPage).toHaveBeenCalledWith(2);
  });

  it("check mode: marks the failed field with its message and counts what is left", () => {
    show(notice({}, [{ key: "entity", passed: false, detail: "Matches two entities." }, { key: "category", passed: true, detail: "" }]), true);
    expect(screen.getByText(/Matches two entities/)).toBeTruthy();
    expect(screen.getByText("1 thing still needs you")).toBeTruthy();
  });

  it("check mode: Confirm sends confirm: true; an untouched switch sends no raised_by, a flipped one does", async () => {
    vi.mocked(noticesApi.review).mockResolvedValue(notice());
    const { unmount } = show(notice(), true);
    fireEvent.click(screen.getByText("Confirm and send to team"));
    await waitFor(() => expect(noticesApi.review).toHaveBeenCalled());
    const first = vi.mocked(noticesApi.review).mock.calls[0][1];
    expect(first.confirm).toBe(true);
    expect("raised_by" in first).toBe(false);
    unmount();
    show(notice(), true);
    fireEvent.click(screen.getByRole("radio", { name: "Filed by us" }));
    fireEvent.click(screen.getByText("Save"));
    await waitFor(() => expect(vi.mocked(noticesApi.review).mock.calls.length).toBe(2));
    expect(vi.mocked(noticesApi.review).mock.calls[1][1].raised_by).toBe("us");
  });

  it("no longer offers an alias; it links to Entities", async () => {
    show(notice(), true);
    await screen.findByText("Edit names on Entities");
    expect(screen.queryByText(/Also add/)).toBeNull();
  });
});
