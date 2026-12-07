"use client";

// The Notices pages inside the sidebar's Notices section. Fix list, Portfolio and Monitoring show only to viewers who
// see every notice; My department only to a department viewer. The page needs no toolbar of its own.

import Link from "next/link";
import { MONITORING, onPath } from "@/lib/rail-sections";

type Page = { label: string; href: string; icon: string; count?: number | null; alert?: boolean };
const I = {
  week: '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  cases: '<path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
  fix: '<path d="m4 7 2 2 3-3M4 17l2 2 3-3M12 8h8M12 18h8"/>',
  pie: '<path d="M21 12A9 9 0 1 1 12 3v9z"/><path d="M15 3.5A9 9 0 0 1 20.5 9H15z"/>',
  dept: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6 6 0 0 0-4-5.6"/>',
  ent: '<path d="M4 21V5l8-2v18M12 9h8v12M7.5 8h1M7.5 12h1M7.5 16h1"/>',
  found: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  review: '<path d="M9 11l2 2 4-4M5 4h14v16H5z"/>',
};

export function noticesPages(o: { all: boolean; dept: boolean; counts?: { mine?: number | null; open?: number | null; fix?: number | null; found?: number | null; review?: number | null } }) {
  const c = o.counts ?? {};
  const main: Page[] = [
    { label: "My week", href: "/notices/desk", icon: I.week, count: c.mine },
    { label: "All cases", href: "/notices/cases", icon: I.cases, count: c.open },
    ...(o.all ? [{ label: "Fix list", href: "/notices/fix", icon: I.fix, count: c.fix }, { label: "Portfolio", href: "/notices/portfolio", icon: I.pie }] : []),
    ...(o.dept ? [{ label: "My department", href: "/notices/department", icon: I.dept }] : []),
  ];
  const monitoring: Page[] = o.all
    ? [
        { label: "Entities", href: "/notices/entities", icon: I.ent },
        { label: "Found cases", href: "/notices/discovery", icon: I.found, count: c.found },
        { label: "Review queue", href: "/notices/review", icon: I.review, count: c.review, alert: true },
      ]
    : [];
  return { main, monitoring };
}

export function NoticesRailLinks({ pages, pathname, onNavigate, svg, monitoringOpen, onToggleMonitoring, showMonitoring }: {
  pages: ReturnType<typeof noticesPages>; pathname: string; onNavigate?: () => void; svg: (path: string) => React.ReactNode;
  monitoringOpen: boolean; onToggleMonitoring: () => void; showMonitoring: boolean;
}) {
  const link = (p: Page) => {
    const on = onPath(pathname, p.href);
    return (
      <Link key={p.href} href={p.href} onClick={onNavigate} title={p.label} aria-label={p.label} aria-current={on ? "page" : undefined} className={on ? "on" : ""}>
        {svg(p.icon)}<span>{p.label}</span>
        {!!p.count && <em className={p.alert ? "red" : "cnt"}>{p.count}</em>}
      </Link>
    );
  };
  const reviewing = pages.monitoring.find((p) => p.alert)?.count;
  return (
    <>
      {pages.main.map(link)}
      {pages.monitoring.length > 0 && (
        <>
          <button type="button" className="mini" aria-expanded={monitoringOpen || showMonitoring} onClick={onToggleMonitoring}>
            <span>Monitoring</span>
            {!monitoringOpen && !!reviewing && <em className="red">{reviewing}</em>}
            <svg className="chev" viewBox="0 0 24 24" aria-hidden><path d="m9 6 6 6-6 6" /></svg>
          </button>
          {(monitoringOpen || showMonitoring) && pages.monitoring.map(link)}
        </>
      )}
    </>
  );
}

export { MONITORING };
