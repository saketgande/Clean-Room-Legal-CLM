import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { OwnershipPanel } from "./_ownership-panel";
import { AttachButton } from "./_document-tab";
import { vi } from "vitest";
import type { NoticeDetail } from "@/lib/types";

vi.mock("@/components/toast", () => ({ useToast: () => ({ notify: vi.fn() }) }));
vi.mock("@/lib/endpoints", () => ({ noticesApi: { attach: vi.fn() } }));

const n = (over: Record<string, unknown>) => ({
  owner: null, team: null, waiting_minutes: 120, allowed_actions: [],
  ack: { acknowledged_at: null, limit_minutes: 60 }, routing: { via: null, rule: null }, ...over,
}) as unknown as NoticeDetail;

describe("OwnershipPanel", () => {
  it("says No owner yet, not Not acknowledged, for an unassigned notice", () => {
    render(<OwnershipPanel notice={n({})} onReassign={() => {}} />);
    expect(screen.getByText("No owner yet")).toBeTruthy();
    expect(screen.queryByText(/Not acknowledged/)).toBeNull();
  });
  it("still shows Not acknowledged once someone owns it", () => {
    render(<OwnershipPanel notice={n({ owner: { id: "u", name: "Asha Rao" } })} onReassign={() => {}} />);
    expect(screen.getByText(/Not acknowledged/)).toBeTruthy();
  });
});

describe("AttachButton", () => {
  it("is drawn only when attach_document is allowed", () => {
    const { unmount } = render(<AttachButton notice={n({})} onChange={() => {}} label="Attach the notice document" />);
    expect(screen.queryByText("Attach the notice document")).toBeNull();
    unmount();
    render(<AttachButton notice={n({ allowed_actions: ["attach_document"] })} onChange={() => {}} label="Attach the notice document" />);
    expect(screen.getByText("Attach the notice document")).toBeTruthy();
  });
});
