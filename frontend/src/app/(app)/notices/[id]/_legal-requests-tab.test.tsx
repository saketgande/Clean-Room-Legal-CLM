import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { LegalRequestsTab, MAX_FILES, validateAsk } from "./_legal-requests-tab";
import type { NoticeDetail } from "@/lib/types";

const notify = vi.fn();
const legalRequests = vi.fn();
const askLegal = vi.fn();
vi.mock("@/components/toast", () => ({ useToast: () => ({ notify }) }));
vi.mock("@/lib/endpoints", () => ({ noticesApi: { legalRequests: (...a: unknown[]) => legalRequests(...a), askLegal: (...a: unknown[]) => askLegal(...a) } }));

const notice = (status = "open") => ({ id: "n1", status }) as unknown as NoticeDetail;
const empty = { items: [], workflow_name: "Litigation Support", workflow_steps: ["Assign a lawyer", "Review"] };

beforeEach(() => { vi.clearAllMocks(); legalRequests.mockResolvedValue(empty); });

describe("validateAsk", () => {
  it("needs a pick; Something else needs a note; at most 5 files", () => {
    expect(validateAsk(null, "", 0)).toBe("Pick what you need.");
    expect(validateAsk("other", " ab ", 0)).toBe("Say what you need.");
    expect(validateAsk("other", "abc", 0)).toBeNull();
    expect(validateAsk("advice", "", MAX_FILES)).toBeNull();
    expect(validateAsk("advice", "", MAX_FILES + 1)).toContain("at most 5");
  });
});

describe("LegalRequestsTab", () => {
  it("shows the form inline and the workflow preview", async () => {
    render(<LegalRequestsTab notice={notice()} />);
    expect(screen.getByRole("button", { name: "Send to Legal" })).toBeTruthy();
    expect(await screen.findByText("Assign a lawyer")).toBeTruthy();
    expect(screen.getByText("None for this case yet.")).toBeTruthy();
  });

  it("blocks a send with no need and sends the picked need with base64 files", async () => {
    askLegal.mockResolvedValue({ ref: "REQ-7" });
    const { container } = render(<LegalRequestsTab notice={notice()} />);
    fireEvent.click(screen.getByRole("button", { name: "Send to Legal" }));
    expect(screen.getByRole("alert").textContent).toBe("Pick what you need.");
    expect(askLegal).not.toHaveBeenCalled();

    fireEvent.click(screen.getByLabelText(/Draft our reply/));
    fireEvent.change(container.querySelector('input[type="date"]')!, { target: { value: "2026-12-02" } });
    const file = new File(["hello"], "chat.txt", { type: "text/plain" });
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Send to Legal" }));
    await waitFor(() => expect(askLegal).toHaveBeenCalled());
    expect(askLegal).toHaveBeenCalledWith("n1", {
      need: "draft_reply", note: null, needed_by: "2026-12-02",
      attachments: [{ filename: "chat.txt", mime_type: "text/plain", content_b64: "aGVsbG8=" }],
    });
  });

  it("lists earlier requests", async () => {
    legalRequests.mockResolvedValue({ ...empty, items: [{ id: "r1", ref: "REQ-1", subject: "s", need: "advice", needed_by: null, status: "Open", stage: "x", step: "Assign a lawyer", owner: { id: "u", name: "Asha" }, submitted_at: "2026-12-01T10:00:00Z" }] });
    render(<LegalRequestsTab notice={notice()} />);
    expect(await screen.findByText("REQ-1")).toBeTruthy();
    expect(screen.getByText("Advice on what to do", { selector: "div" })).toBeTruthy();
  });

  it("takes no new request on a closed case", () => {
    render(<LegalRequestsTab notice={notice("closed")} />);
    expect(screen.queryByRole("button", { name: "Send to Legal" })).toBeNull();
  });
});
