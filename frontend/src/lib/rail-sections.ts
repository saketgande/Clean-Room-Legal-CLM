// How the sidebar groups the screens a person may open. Access still comes from the menu tree (the server prunes what
// a role cannot see); this file only decides WHERE each visible screen sits. A screen that is not named here lands in
// "More" so a new screen can never become unreachable.
import type { MenuNode } from "@/lib/types";

export type RailItem = { key: string; label: string; href: string; icon: string | null };
export type RailSection = { id: string; label: string | null; items: RailItem[]; notices?: boolean };

const PINNED = ["/", "/my-work", "/intake", "/contracts"];
const LIFECYCLE = ["/approvals", "/signatures", "/obligations", "/renewals", "/sla"];
const KNOWLEDGE = ["/brain", "/tabular-reviews", "/playbooks", "/templates", "/prompts"];
const ADMIN = ["/workflow-builder", "/admin", "/org-structure", "/screen-access", "/ai-usage", "/jobs", "/delegations"];
const LABELS: Record<string, string> = { "/contracts": "All contracts" };

function screens(nodes: MenuNode[], out: MenuNode[] = []): MenuNode[] {
  for (const n of nodes) {
    if (n.menu_type === "group") screens(n.children, out);
    // Notifications live in the top bar (bell), not the sidebar.
    else if (n.route_path && n.route_path !== "/notifications") out.push(n);
  }
  return out;
}

export function buildRailSections(nodes: MenuNode[]): RailSection[] {
  const all = screens(nodes);
  const byPath = new Map<string, MenuNode>();
  for (const n of all) if (!byPath.has(n.route_path!)) byPath.set(n.route_path!, n);
  const used = new Set<string>();
  const pick = (paths: string[]): RailItem[] =>
    paths.flatMap((p) => {
      const n = byPath.get(p);
      if (!n) return [];
      used.add(p);
      return [{ key: n.id, label: LABELS[p] ?? n.label, href: p, icon: n.icon }];
    });
  const trademarks = all.filter((n) => n.route_path!.startsWith("/trademarks")).map((n) => n.route_path!);

  const sections: RailSection[] = [
    { id: "pinned", label: null, items: pick(PINNED) },
    { id: "lifecycle", label: "Lifecycle", items: pick(LIFECYCLE) },
  ];
  if (byPath.has("/notices")) { used.add("/notices"); sections.push({ id: "notices", label: "Notices", items: [], notices: true }); }
  sections.push(
    { id: "trademarks", label: "Trademarks", items: pick(trademarks) },
    { id: "knowledge", label: "AI & knowledge", items: pick(KNOWLEDGE) },
    { id: "admin", label: "Admin", items: pick(ADMIN) },
    { id: "more", label: "More", items: pick(all.map((n) => n.route_path!).filter((p) => !used.has(p))) },
  );
  return sections.filter((s) => s.items.length > 0 || s.notices);
}

export const MONITORING = ["/notices/entities", "/notices/discovery", "/notices/review"];
export const onPath = (path: string, href: string) => (href === "/" ? path === "/" : path === href || path.startsWith(href + "/"));
