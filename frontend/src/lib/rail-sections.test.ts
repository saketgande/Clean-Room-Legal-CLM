import { describe, expect, it } from "vitest";
import type { MenuNode } from "@/lib/types";
import { buildRailSections } from "./rail-sections";

const link = (path: string, label = path): MenuNode => ({
  id: path, parent_id: null, label, icon: null, menu_type: "screen_link", sequence_order: 0, screen_id: path, screen_code: path,
  route_path: path, action_level: null, children: [],
});
const group = (label: string, children: MenuNode[]): MenuNode => ({ ...link("g-" + label), menu_type: "group", label, route_path: null, children });

describe("buildRailSections", () => {
  it("files each screen under its area whatever group the server put it in", () => {
    /** Guards the regrouping: Delegations (a Workspace screen on the server) must land in Admin, SLA in Lifecycle. */
    const s = buildRailSections([
      group("Workspace", [link("/intake"), link("/contracts", "Contracts"), link("/delegations"), link("/trademarks"), link("/trademarks/calendar")]),
      group("Lifecycle", [link("/sla"), link("/notices"), link("/approvals")]),
      group("Admin", [link("/jobs")]),
    ]);
    const ids = (id: string) => s.find((x) => x.id === id)?.items.map((i) => i.href);
    expect(ids("pinned")).toEqual(["/intake", "/contracts"]);
    expect(s.find((x) => x.id === "pinned")?.items[1].label).toBe("All contracts");
    expect(ids("lifecycle")).toEqual(["/approvals", "/sla"]);
    expect(ids("trademarks")).toEqual(["/trademarks", "/trademarks/calendar"]);
    expect(ids("admin")).toEqual(["/jobs", "/delegations"]);
    expect(s.find((x) => x.id === "notices")?.notices).toBe(true);
  });

  it("drops empty sections and never loses a screen it does not know", () => {
    /** Guards a new screen vanishing from the menu, and a role with no Admin screens seeing an empty Admin heading. */
    const s = buildRailSections([group("Workspace", [link("/my-work"), link("/brand-new")]), link("/notifications")]);
    expect(s.map((x) => x.id)).toEqual(["pinned", "more"]);
    expect(s[1].items.map((i) => i.href)).toEqual(["/brand-new"]);
  });

  it("gives a user without the Notices screen no Notices section", () => {
    /** Guards offering Notices to someone the server refused it. */
    expect(buildRailSections([link("/contracts")]).some((x) => x.id === "notices")).toBe(false);
  });
});
