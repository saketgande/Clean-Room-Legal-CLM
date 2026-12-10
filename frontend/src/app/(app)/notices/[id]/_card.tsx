"use client";

/* The case file's one card shell: white-ish surface, hairline border, 12px radius, no gradient, no shadow. `Card` has a
   collapsible header (title left, chevron right, hairline under); `PanelSection` is the same header without its own box,
   for the settings-style "Case details" panel on the right. The body is always mounted and opens by animating its grid row. */

import { useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

const EASE = "duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)]";

function Header({ title, count, action, open, onToggle }: {
  title: string; count?: number; action?: ReactNode; open: boolean; onToggle: () => void;
}) {
  return (
    <div className={`flex items-center gap-2 px-4 ${open ? "border-b border-slate-200" : ""}`}>
      <button type="button" aria-expanded={open} aria-label={open ? `Collapse ${title}` : `Expand ${title}`} onClick={onToggle}
        className="flex min-h-[44px] min-w-0 flex-1 items-center gap-2 text-left">
        <h2 className="text-[13px] font-semibold text-slate-900">{title}</h2>
        {count !== undefined && <span className="rounded-md bg-slate-200/70 px-1.5 py-px text-[11px] font-medium tabular-nums text-slate-600">{count}</span>}
      </button>
      {action}
      <button type="button" tabIndex={-1} aria-hidden onClick={onToggle} className="grid h-6 w-6 shrink-0 place-items-center rounded-md text-slate-500 hover:bg-slate-200/60">
        <ChevronDown strokeWidth={1.75} className={`h-4 w-4 transition-transform ${EASE} ${open ? "" : "-rotate-90"}`} />
      </button>
    </div>
  );
}

function Body({ open, children }: { open: boolean; children: ReactNode }) {
  return (
    <div className={`grid transition-[grid-template-rows] ${EASE} ${open ? "grid-rows-[1fr]" : "grid-rows-[0fr]"}`}>
      <div className="min-h-0 overflow-hidden" inert={!open}>{children}</div>
    </div>
  );
}

export function Card({ title, count, action, defaultOpen = true, flush = false, label, children }: {
  title: string; count?: number; action?: ReactNode; defaultOpen?: boolean;
  /** No padding around the body: for lists and tables that draw their own rows. */
  flush?: boolean; label?: string; children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section aria-label={label ?? title} className="overflow-hidden rounded-xl border border-slate-200 bg-slate-100 text-[13px] text-slate-900">
      <Header title={title} count={count} action={action} open={open} onToggle={() => setOpen((o) => !o)} />
      <Body open={open}><div className={flush ? "" : "p-4"}>{children}</div></Body>
    </section>
  );
}

export function PanelSection({ title, action, defaultOpen = true, children }: {
  title: string; action?: ReactNode; defaultOpen?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section aria-label={title} className="border-t border-slate-200 text-[13px] text-slate-900 first:border-t-0">
      <Header title={title} action={action} open={open} onToggle={() => setOpen((o) => !o)} />
      <Body open={open}><div className="p-4">{children}</div></Body>
    </section>
  );
}

/** Small label above, value below: one row of the settings panel. */
export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1 py-1.5">
      <dt className="text-[12px] text-slate-500">{label}</dt>
      <dd className="text-[13px] font-medium text-slate-900">{children}</dd>
    </div>
  );
}
