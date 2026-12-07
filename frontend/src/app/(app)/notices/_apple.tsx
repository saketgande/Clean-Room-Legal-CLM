"use client";

/* Apple-style building blocks for Notices: a segmented control and tab bar whose highlight slides to the chosen item,
   a number that counts up, and a large-title page header. Pure CSS transitions plus one measure per change; the
   motion stops for anyone who prefers reduced motion (the stylesheet turns transitions off). */

import Link from "next/link";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";

type Item<T extends string> = { id: T; label: ReactNode; count?: number | null; href?: string };

/** Moves one highlight under whichever child is `[data-active="true"]`, so a change glides instead of jumping. */
function useSlide(active: string, key = "") {
  const box = useRef<HTMLDivElement>(null);
  const [rect, setRect] = useState<{ x: number; w: number } | null>(null);
  useLayoutEffect(() => {
    const el = box.current?.querySelector<HTMLElement>('[data-active="true"]');
    if (el) setRect({ x: el.offsetLeft, w: el.offsetWidth });
  }, [active, key]);
  useEffect(() => {
    const on = () => {
      const el = box.current?.querySelector<HTMLElement>('[data-active="true"]');
      if (el) setRect({ x: el.offsetLeft, w: el.offsetWidth });
    };
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return { box, rect };
}

/** iOS-style segmented control: a grey track, a white thumb that slides. Buttons (state) or links (`href`). */
export function Segmented<T extends string>({ items, value, onChange, label, size = "sm" }: {
  items: Item<T>[]; value: T; onChange?: (id: T) => void; label: string; size?: "sm" | "md";
}) {
  const { box, rect } = useSlide(value, items.map((o) => `${o.id}${o.count ?? ""}`).join());
  const pad = size === "sm" ? "px-3 py-1 text-[12px]" : "px-4 py-1.5 text-[13px]";
  return (
    <div ref={box} role="group" aria-label={label}
      className="relative inline-flex rounded-[9px] bg-slate-200/70 p-[3px] dark:bg-slate-200">
      {rect && (
        <span aria-hidden className="absolute bottom-[3px] top-[3px] rounded-[7px] bg-slate-100 shadow-[0_1px_3px_rgb(0_0_0/0.18),0_0_0_0.5px_rgb(0_0_0/0.04)] transition-[left,width] duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)]"
          style={{ left: rect.x, width: rect.w }} />
      )}
      {items.map((o) => {
        const active = o.id === value;
        const cls = `relative z-10 whitespace-nowrap rounded-[7px] font-medium transition-colors duration-200 ${pad} ${active ? "text-slate-900" : "text-slate-600 hover:text-slate-900"}`;
        const inner = <>{o.label}{o.count != null && <span className="ml-1.5 tabular-nums text-slate-500">{o.count}</span>}</>;
        return o.href ? (
          <Link key={o.id} href={o.href} data-active={active} aria-current={active ? "page" : undefined} className={cls}>{inner}</Link>
        ) : (
          <button key={o.id} type="button" data-active={active} aria-pressed={active} onClick={() => onChange?.(o.id)} className={cls}>{inner}</button>
        );
      })}
    </div>
  );
}

/** Tab bar with a thin accent line that slides under the active tab (App Store / Settings feel). */
export function SlidingTabs<T extends string>({ items, value, onChange, label }: {
  items: Item<T>[]; value: T; onChange?: (id: T) => void; label: string;
}) {
  const { box, rect } = useSlide(value, items.map((o) => `${o.id}${o.count ?? ""}`).join());
  return (
    <div ref={box} role="tablist" aria-label={label} className="relative flex gap-1 overflow-x-auto border-b border-slate-200">
      {items.map((o) => {
        const active = o.id === value;
        const cls = `relative whitespace-nowrap px-3.5 py-2.5 text-[13px] font-medium transition-colors duration-200 ${active ? "text-slate-900" : "text-slate-500 hover:text-slate-800"}`;
        const inner = <>{o.label}{o.count != null && o.count > 0 && <span className="ml-1.5 rounded-full bg-slate-200/70 px-1.5 py-px text-[11px] font-semibold tabular-nums text-slate-600">{o.count}</span>}</>;
        return o.href ? (
          <Link key={o.id} href={o.href} role="tab" aria-selected={active} aria-current={active ? "page" : undefined} data-active={active} className={cls}>{inner}</Link>
        ) : (
          <button key={o.id} type="button" role="tab" aria-selected={active} data-active={active} onClick={() => onChange?.(o.id)} className={cls}>{inner}</button>
        );
      })}
      {rect && (
        <span aria-hidden className="absolute bottom-0 h-[2px] rounded-full bg-brand-600 transition-[left,width] duration-300 ease-[cubic-bezier(0.2,0.8,0.2,1)]"
          style={{ left: rect.x + 12, width: Math.max(rect.w - 24, 8) }} />
      )}
    </div>
  );
}

/** Counts up to `n` the first time it appears (and whenever `n` changes). */
export function CountUp({ n, className }: { n: number; className?: string }) {
  const [shown, setShown] = useState(0);
  useEffect(() => {
    // No matchMedia (tests, old engines) or reduced motion: show the number at once.
    if (typeof window === "undefined" || !window.matchMedia || window.matchMedia("(prefers-reduced-motion: reduce)").matches) { setShown(n); return; }
    let raf = 0; const t0 = performance.now(); const dur = 700;
    const tick = (t: number) => {
      const p = Math.min((t - t0) / dur, 1);
      setShown(Math.round(n * (1 - Math.pow(1 - p, 3))));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [n]);
  return <span className={className} style={{ fontVariantNumeric: "tabular-nums" }}>{shown}</span>;
}

/** Large-title header: a small label above, a title, one quiet line under it, actions on the right. Kept compact. */
export function LargeTitle({ eyebrow, title, subtitle, actions }: {
  eyebrow?: ReactNode; title: ReactNode; subtitle?: ReactNode; actions?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <div className="min-w-0">
        {eyebrow && <div className="text-[11px] font-semibold uppercase tracking-[0.08em] text-slate-500">{eyebrow}</div>}
        <h1 className="text-[22px] font-bold leading-tight tracking-[-0.025em] text-slate-900">{title}</h1>
        {subtitle && <p className="mt-0.5 max-w-[70ch] truncate text-[12.5px] text-slate-500">{subtitle}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

/** A glass bar for anything that should float over scrolling content. */
export const glass = "bg-slate-100/75 backdrop-blur-xl backdrop-saturate-150 supports-[not(backdrop-filter:blur(1px))]:bg-slate-100";

export type TileTone = "brand" | "info" | "success" | "warning" | "danger" | "us" | "slate";
const TILE: Record<TileTone, string> = {
  brand: "bg-brand-100 text-brand-700", info: "bg-info-subtle text-info", success: "bg-success-subtle text-success",
  warning: "bg-warning-subtle text-warning", danger: "bg-danger-subtle text-danger", us: "bg-us-subtle text-us",
  slate: "bg-slate-200/70 text-slate-600",
};
/** A plain tinted rounded square with a tone-coloured glyph (no gradient). */
export function IconTile({ tone = "brand", children, size = 28, radius = 8 }: { tone?: TileTone; children: ReactNode; size?: number; radius?: number }) {
  return (
    <span aria-hidden className={`inline-grid shrink-0 place-items-center [&_svg]:h-[55%] [&_svg]:w-[55%] ${TILE[tone]}`}
      style={{ width: size, height: size, borderRadius: radius }}>
      {children}
    </span>
  );
}
