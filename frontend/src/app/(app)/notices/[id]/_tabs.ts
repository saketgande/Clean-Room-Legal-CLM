export const TABS = ["summary", "papers", "court", "activity", "legal"] as const;
export type TabId = (typeof TABS)[number];

// Links in notifications, the desk preview and old bookmarks still carry the previous tab names.
const LEGACY: Record<string, TabId> = { overview: "summary", document: "papers", requests: "legal" };

/** `?tab=` to a tab; anything unknown lands on the summary. */
export function resolveTab(asked: string | null): TabId {
  if (asked && (TABS as readonly string[]).includes(asked)) return asked as TabId;
  return (asked && LEGACY[asked]) || "summary";
}

/** `?tab=…[&edit=1][&doc=…]` for the case file; check mode only exists on Papers. */
export function caseUrl(id: string, tab: TabId, opts: { edit?: boolean; doc?: string } = {}): string {
  return `/notices/${id}?tab=${tab}${opts.edit && tab === "papers" ? "&edit=1" : ""}${opts.doc && tab === "papers" ? `&doc=${encodeURIComponent(opts.doc)}` : ""}`;
}
