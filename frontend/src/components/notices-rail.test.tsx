import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { NoticesRailLinks, noticesPages } from "./notices-rail";

const draw = (all: boolean, dept: boolean, pathname = "/notices/cases", monitoringOpen = false, onToggle = () => {}) =>
  render(<NoticesRailLinks pages={noticesPages({ all, dept, counts: { open: 82, review: 4 } })} pathname={pathname} svg={() => null}
    monitoringOpen={monitoringOpen} showMonitoring={false} onToggleMonitoring={onToggle} />);

describe("Notices pages in the sidebar", () => {
  it("shows every page to a viewer who sees all cases, with counts and the review badge", () => {
    /** Guards the Notices pages becoming unreachable now there is no bottom toolbar, and the counts going missing. */
    draw(true, false, "/notices/cases", true);
    expect(screen.getByText("Fix list").closest("a")?.getAttribute("href")).toBe("/notices/fix");
    expect(screen.getByText("Portfolio").closest("a")?.getAttribute("href")).toBe("/notices/portfolio");
    expect(screen.getByText("All cases").closest("a")?.getAttribute("aria-current")).toBe("page");
    expect(screen.getByText("82")).toBeTruthy();
    expect(screen.getByText("Review queue").closest("a")?.textContent).toContain("4");
    expect(screen.getByText("Entities").closest("a")?.getAttribute("href")).toBe("/notices/entities");
  });

  it("keeps Monitoring folded until asked, but still shows the review count on its heading", () => {
    /** Guards urgent review work hiding inside a folded section, and the toggle doing nothing. */
    let toggled = 0;
    draw(true, false, "/notices/desk", false, () => { toggled++; });
    expect(screen.queryByText("Entities")).toBeNull();
    expect(screen.getByText("Monitoring").closest("button")?.textContent).toContain("4");
    fireEvent.click(screen.getByText("Monitoring"));
    expect(toggled).toBe(1);
  });

  it("hides Fix list, Portfolio and Monitoring from a viewer who cannot see all, and shows My department only to a department viewer", () => {
    /** Guards a restricted user being offered pages the server refuses them. */
    draw(false, false, "/notices/desk");
    for (const t of ["Fix list", "Portfolio", "Monitoring", "My department"]) expect(screen.queryByText(t)).toBeNull();
    expect(screen.getByText("All cases")).toBeTruthy();
    draw(false, true, "/notices/desk");
    expect(screen.getByText("My department").closest("a")?.getAttribute("href")).toBe("/notices/department");
  });
});
