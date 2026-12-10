import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PapersTab } from "./_papers-tab";
import { courtApi } from "@/lib/endpoints";
import type { CourtOrder, CourtPanel, NoticeDetail } from "@/lib/types";

const notify = vi.fn();
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify }) }));
vi.mock("@/lib/endpoints", () => ({
  noticesApi: { documentBlob: vi.fn().mockResolvedValue(new Blob(["x"], { type: "application/pdf" })), attach: vi.fn() },
  courtApi: { panel: vi.fn(), fetchOrderDocument: vi.fn(), orderBlob: vi.fn().mockResolvedValue(new Blob(["x"], { type: "application/pdf" })) },
}));
vi.mock("./_reading-panel", () => ({ ReadingPanel: () => null }));

const order = (over: Partial<CourtOrder> = {}): CourtOrder => ({
  id: "o1", kind: "interim", order_date: "2026-11-29", description: "Notice issued", text_state: "pending", deadline_state: "pending", has_file: false, retrieved_at: null, ...over,
});
const notice = (docs: unknown[] = []) => ({ id: "n1", documents: docs, allowed_actions: ["attach_document"], received_via: null, received_on: null, legal_requests: 0 }) as unknown as NoticeDetail;

const onSelect = vi.fn();
const show = (orders: CourtOrder[], docs: unknown[] = [], selected: string | null = null) => {
  vi.mocked(courtApi.panel).mockResolvedValue({ orders } as unknown as CourtPanel);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PapersTab notice={notice(docs)} edit={false} selected={selected} onSelect={onSelect} onEdit={vi.fn()} onChange={vi.fn()} onAction={vi.fn()} />
    </QueryClientProvider>,
  );
};

beforeEach(() => { vi.clearAllMocks(); URL.createObjectURL = vi.fn(() => "blob:x"); URL.revokeObjectURL = vi.fn(); });

describe("court orders as documents", () => {
  it("lists orders without a paper notice, marking undownloaded ones", async () => {
    show([order()]);
    expect(await screen.findByText("Not downloaded")).toBeTruthy();
    expect(screen.getByText("Documents")).toBeTruthy();
    expect(screen.getByText("Attach the notice when it arrives.")).toBeTruthy();
  });

  it("confirms, downloads once, then shows the order", async () => {
    vi.mocked(courtApi.fetchOrderDocument).mockResolvedValue(order({ has_file: true }));
    show([order()]);
    fireEvent.click(await screen.findByText(/Notice issued/));
    fireEvent.click(await screen.findByRole("button", { name: "Download" }));
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith("o:o1"));
    expect(courtApi.fetchOrderDocument).toHaveBeenCalledTimes(1);
  });

  it("opens an already downloaded order without confirm or POST", async () => {
    show([order({ has_file: true })]);
    fireEvent.click(await screen.findByText(/Notice issued/));
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith("o:o1"));
    expect(courtApi.fetchOrderDocument).not.toHaveBeenCalled();
  });

  it("toasts the server's message when the download is refused", async () => {
    vi.mocked(courtApi.fetchOrderDocument).mockRejectedValue(new Error("Court data is switched off"));
    show([order()]);
    fireEvent.click(await screen.findByText(/Notice issued/));
    fireEvent.click(await screen.findByRole("button", { name: "Download" }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith("Court data is switched off", "error"));
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("shows the selected order's PDF in the viewer", async () => {
    show([order({ has_file: true })], [], "o:o1");
    await waitFor(() => expect(courtApi.orderBlob).toHaveBeenCalledWith("n1", "o1"));
    expect(screen.getByText("Court order")).toBeTruthy();
  });

  it("keeps a paper document as the main document and lists orders in the strip beside it", async () => {
    show([order()], [{ id: "d1", role: "original", filename: "notice.pdf", mime_type: "application/pdf", size_bytes: 2048, sha256: "abcdef1234567890", text_status: "ok", extraction_method: null, extraction_quality: null }]);
    expect(await screen.findByText("Original document")).toBeTruthy();
    expect(await screen.findByText("Not downloaded")).toBeTruthy();
    expect(screen.queryByText("Attach the notice when it arrives.")).toBeNull();
  });
});
