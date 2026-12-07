export type ReviewKey = "confirm" | "reject" | "next" | "prev" | null;

/**
 * Which review action a key press means. Guards: typing "n" in the reason box must not reject the
 * case, and a key pressed while a decision is saving must not decide twice.
 */
export function reviewKeyAction(
  e: { key: string; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean; target: EventTarget | null },
  busy: boolean,
): ReviewKey {
  if (busy || e.ctrlKey || e.metaKey || e.altKey) return null;
  const t = e.target as HTMLElement | null;
  if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) return null;
  switch (e.key.toLowerCase()) {
    case "c": return "confirm";
    case "n": return "reject";
    case "j": return "next";
    case "k": return "prev";
    default: return null;
  }
}
