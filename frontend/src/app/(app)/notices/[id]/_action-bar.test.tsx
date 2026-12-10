import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { ActionBar } from "./_action-bar";
import type { NoticeAction } from "@/lib/types";

const bar = (allowed: NoticeAction[], onPick = vi.fn()) =>
  render(<ActionBar allowed={allowed} onPick={onPick} onAcknowledge={() => {}} />);

describe("ActionBar", () => {
  it("puts every allowed action except Ask Legal and Draft reply in the one More menu", () => {
    bar(["escalate", "not_ours", "record_response"]);
    expect(screen.queryByText("Record response")).toBeNull();     // hidden until the menu opens
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.getByRole("menu")).toBeTruthy();
    for (const l of ["Record response", "Escalate", "Not ours"]) expect(screen.getByRole("menuitem", { name: l })).toBeTruthy();
    for (const l of ["Reassign", "Close notice", "Mark sent", "Acknowledge"]) expect(screen.queryByRole("menuitem", { name: l })).toBeNull();
    expect(screen.queryByText("Draft reply")).toBeNull();
  });

  it("closes on Escape and picks an action from the menu", () => {
    const pick = vi.fn();
    bar(["reassign"], pick);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Reassign" }));
    expect(pick).toHaveBeenCalledWith("reassign");
  });

  it("shows nothing for a viewer with no actions", () => {
    bar([]);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("offers legal hold only when allowed, and says release when already on hold", () => {
    const hold = vi.fn();
    const { unmount } = render(<ActionBar allowed={["escalate"]} onPick={() => {}} onAcknowledge={() => {}} onLegalHold={hold} />);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.queryByRole("menuitem", { name: /legal hold/i })).toBeNull();
    unmount();
    render(<ActionBar allowed={["legal_hold"]} legalHold onPick={() => {}} onAcknowledge={() => {}} onLegalHold={hold} />);
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Release legal hold" }));
    expect(hold).toHaveBeenCalled();
  });

  it("draws Ask Legal only when the page offers it", () => {
    const ask = vi.fn();
    const { rerender } = render(<ActionBar allowed={[]} onPick={vi.fn()} onAcknowledge={() => {}} onAskLegal={ask} />);
    fireEvent.click(screen.getByText("Ask Legal"));
    expect(ask).toHaveBeenCalled();
    rerender(<ActionBar allowed={[]} onPick={vi.fn()} onAcknowledge={() => {}} />);
    expect(screen.queryByText("Ask Legal")).toBeNull();
  });
});
