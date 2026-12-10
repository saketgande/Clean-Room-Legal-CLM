import type { ReactNode } from "react";
import { PanelSection } from "./_card";

/** A section of the case file's right-hand settings panel: title, optional action, chevron, then the body. */
export function MiniCard({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return <PanelSection title={title} action={action}>{children}</PanelSection>;
}
