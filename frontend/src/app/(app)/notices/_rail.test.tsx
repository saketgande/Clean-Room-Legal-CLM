import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { NoticesRail } from "./_rail";

const metrics = {
  status: { hearing_scheduled: 5, awaiting_update: 2, no_date: 1, stale: 4, decided_to_close: 3, pre_court: 0, closed: 7 },
  department: [], risk: [], side: { us: 3, them: 6 }, period: { new: 0, heard: 0, rulings: 0, decided: 0 },
};
const court = { sync_on: true, last_checked_at: null, stale_cases: 0 };

describe("NoticesRail", () => {
  /** Guards All cases navigating away (losing its page and chips) when the rail should only set a filter in place. */
  it("with onFilter, a count is a button that reports its params and is not a link", () => {
    const onFilter = vi.fn();
    render(<NoticesRail metrics={metrics} courtData={court} period="1y" onPeriod={vi.fn()} onFilter={onFilter} />);
    const stale = screen.getByText("Stale").closest("button")!;
    expect(stale.closest("a")).toBeNull();
    fireEvent.click(stale);
    expect(onFilter).toHaveBeenCalledWith({ court_status: "stale" });
  });

  /** Guards the My week rail losing its links when no onFilter is given. */
  it("without onFilter, counts stay links carrying the period", () => {
    render(<NoticesRail metrics={metrics} courtData={court} period="1y" onPeriod={vi.fn()} />);
    expect(screen.getByText("Stale").closest("a")!.getAttribute("href")).toBe("/notices/cases?court_status=stale&period=1y");
  });
});
