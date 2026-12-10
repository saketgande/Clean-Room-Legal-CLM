"use client";

// The one shared sidebar for the whole app (the mockup rail). Every route renders
// this via AppShell — no more per-screen sidebars. Self-contained indigo theme
// (scoped `.aerail`, dark-mode via the app's `.dark` class). Nav is complete so
// nothing is unreachable; items gate on the same permissions as before.

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { menuApi, noticesApi } from "@/lib/endpoints";
import { buildRailSections, MONITORING, onPath } from "@/lib/rail-sections";
import { NoticesRailLinks, noticesPages } from "@/components/notices-rail";

const svg = (p: string) => <svg className="ic" viewBox="0 0 24 24" dangerouslySetInnerHTML={{ __html: p }} />;

function isActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  if (href === "/workflow-builder") return pathname.startsWith("/workflow-builder");
  // "My trademarks" is /trademarks, the prefix of every sibling Trademark Suite
  // route (/trademarks/dashboard, /intake, ...) — exact match keeps it from lighting up with them.
  if (href === "/trademarks") return pathname === "/trademarks";
  return onPath(pathname, href);
}

const chev = <svg className="chev" viewBox="0 0 24 24" aria-hidden><path d="m9 6 6 6-6 6" /></svg>;

export function AegisRail({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  // Collapsed = icons only. Remembered per browser; the mobile drawer (onNavigate) is never collapsed.
  const [collapsedPref, setCollapsedPref] = useState(false);
  useEffect(() => {
    try { setCollapsedPref(localStorage.getItem("aegis.rail.collapsed") === "1"); } catch { /* storage blocked: stay expanded */ }
  }, []);
  const collapsed = collapsedPref && !onNavigate;
  function toggleRail() {
    setCollapsedPref((c) => {
      const next = !c;
      try { localStorage.setItem("aegis.rail.collapsed", next ? "1" : "0"); } catch { /* ignore */ }
      return next;
    });
  }
  const { data } = useQuery({
    queryKey: ["menu-tree"],
    queryFn: () => menuApi.tree(),
    staleTime: 60_000,
  });

  const sections = useMemo(() => buildRailSections(data?.nodes ?? []), [data]);
  const hasNotices = sections.some((x) => x.notices);
  const summary = useQuery({ queryKey: ["notices", "summary"], queryFn: noticesApi.summary, staleTime: 60_000, enabled: hasNotices });
  // The summary has no department-viewer flag, so a department view with anything in it is the signal (same cache key as the page).
  const dept = useQuery({ queryKey: ["notices", "department"], queryFn: noticesApi.department, retry: false, enabled: hasNotices });
  const sm = summary.data;
  const pages = noticesPages({
    all: !!sm?.viewer.can_see_all,
    dept: !!dept.data && (dept.data.cases.length > 0 || dept.data.actions.length > 0),
    counts: { mine: sm?.tabs.mine, open: sm?.tabs.open, fix: sm?.tabs.to_check, found: sm?.tabs.possible_cases, review: sm?.tabs.review },
  });

  // Each section folds on its own and the sidebar remembers how it was left; the section you are in is always opened.
  const [open, setOpen] = useState<Record<string, boolean>>({});
  useEffect(() => {
    try { setOpen(JSON.parse(localStorage.getItem("aegis.rail.open") ?? "{}")); } catch { /* storage blocked: start folded */ }
  }, []);
  function toggle(id: string) {
    setOpen((o) => {
      const next = { ...o, [id]: !o[id] };
      try { localStorage.setItem("aegis.rail.open", JSON.stringify(next)); } catch { /* ignore */ }
      return next;
    });
  }
  const here = sections.find((x) => (x.notices ? pathname === "/notices" || pathname.startsWith("/notices/") : x.items.some((i) => isActive(pathname, i.href))))?.id;
  useEffect(() => { if (here) setOpen((o) => (o[here] ? o : { ...o, [here]: true })); }, [here]);
  const inMonitoring = MONITORING.some((h) => onPath(pathname, h));
  useEffect(() => { if (inMonitoring) setOpen((o) => (o.monitoring ? o : { ...o, monitoring: true })); }, [inMonitoring]);

  const link = (href: string, label: string, icon: string | null, key: string) => (
    <Link key={key} href={href} onClick={onNavigate} title={collapsed ? label : undefined} aria-label={label} className={isActive(pathname, href) ? "on" : ""}>{svg(icon ?? "")}<span>{label}</span></Link>
  );

  return (
    <aside className={`aerail${collapsed ? " collapsed" : ""}`} data-collapsed={collapsed}>
      <style dangerouslySetInnerHTML={{ __html: RAIL_CSS }} />
      <div className="brand">
        <div className="mark" aria-hidden>⚖</div><b>Aegis</b>
        {!onNavigate && (
          <button type="button" className="tgl" onClick={toggleRail} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed} title={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
            <svg className="ic" viewBox="0 0 24 24" dangerouslySetInnerHTML={{ __html: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16"/>' }} />
          </button>
        )}
      </div>
      <nav className="nav">
        {sections.map((sec) => {
          // The icons-only rail shows everything, since its headings are just dividers and cannot be opened.
          const isOpen = collapsed || !!open[sec.id];
          if (!sec.label) return <div key={sec.id}>{sec.items.map((i) => link(i.href, i.label, i.icon, i.key))}</div>;
          const rolled = sec.notices ? (pages.monitoring.find((p) => p.alert)?.count ?? 0) : 0;
          return (
            <div key={sec.id}>
              <button type="button" className={`sec${here === sec.id ? " cur" : ""}`} aria-expanded={!!open[sec.id]} onClick={() => toggle(sec.id)}>
                <span>{sec.label}</span>
                {!open[sec.id] && !!rolled && <em className="red">{rolled}</em>}
                {chev}
              </button>
              {isOpen && (sec.notices
                ? <NoticesRailLinks pages={pages} pathname={pathname} onNavigate={onNavigate} svg={(p) => svg(p)} monitoringOpen={!!open.monitoring} showMonitoring={collapsed} onToggleMonitoring={() => toggle("monitoring")} />
                : sec.items.map((i) => link(i.href, i.label, i.icon, i.key)))}
            </div>
          );
        })}
      </nav>
    </aside>
  );
}

const RAIL_CSS = `
.aerail{--accent-ink:#fff;--sans:var(--font-sans);--ease:cubic-bezier(.22,.8,.2,1);width:244px;flex:none;background:var(--surface);border-right:1px solid var(--border);display:flex;flex-direction:column;min-height:0;height:100%;font:400 13px/1.5 var(--sans);color:var(--ink);transition:width .28s var(--ease);overflow:visible}
.aerail.collapsed{width:68px}
.dark .aerail{--accent-ink:#0c0f16;--accent-soft:#1f2740}
.aerail .ic{width:18px;height:18px;flex:none;stroke:currentColor;stroke-width:1.7;fill:none;stroke-linecap:round;stroke-linejoin:round}
.aerail .brand{display:flex;align-items:center;gap:10px;height:56px;padding:0 14px 0 16px;flex:none;position:relative}
.aerail .brand .mark{width:32px;height:32px;border-radius:10px;background:var(--accent);color:var(--accent-ink);display:grid;place-items:center;font-weight:700;flex:none}
.aerail .brand b{font-size:16px;letter-spacing:-.02em;white-space:nowrap;transition:opacity .18s,transform .28s var(--ease)}
.aerail .tgl{margin-left:auto;width:30px;height:30px;border-radius:8px;display:grid;place-items:center;color:var(--ink-3);border:0;background:none;cursor:pointer;transition:background .15s,color .15s}
.aerail .tgl:hover{background:var(--surface-2);color:var(--ink)}
.aerail .tgl:focus-visible,.aerail .nav a:focus-visible,.aerail.collapsed .brand{padding:0;justify-content:center;flex-direction:column;height:auto;padding:12px 0 6px;gap:8px}
.aerail.collapsed .brand b{display:none}
.aerail.collapsed .tgl{margin:0}
.aerail .nav{padding:4px 10px 8px;display:flex;flex-direction:column;gap:2px;overflow-y:auto;overflow-x:hidden;flex:1;min-height:0}
.aerail .nav .sec{display:flex;align-items:center;gap:8px;width:100%;height:30px;margin-top:10px;padding:0 10px 0 8px;border:0;background:none;cursor:pointer;font:700 10.5px/1 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--ink-3);white-space:nowrap;text-align:left;transition:color .15s}
.aerail .nav .sec span{flex:1}
.aerail .nav .sec:hover{color:var(--ink)}
.aerail .nav .sec.cur{color:var(--accent)}
.aerail .chev{width:12px;height:12px;flex:none;stroke:currentColor;stroke-width:2.2;fill:none;stroke-linecap:round;stroke-linejoin:round;transition:transform .2s var(--ease)}
.aerail .nav [aria-expanded="true"] .chev{transform:rotate(90deg)}
.aerail .nav .mini{display:flex;align-items:center;gap:8px;width:100%;height:28px;margin-top:4px;padding:0 10px;border:0;background:none;cursor:pointer;font:700 10.5px/1 var(--sans);letter-spacing:.09em;text-transform:uppercase;color:var(--ink-3);text-align:left}
.aerail .nav .mini span{flex:1}
.aerail .nav .mini:hover{color:var(--ink)}
.aerail .nav em{font-style:normal}
.aerail .nav em.cnt{font-size:11px;font-weight:500;color:var(--ink-3)}
.aerail .nav a.on em.cnt{color:var(--accent)}
.aerail .nav em.red{min-width:18px;padding:0 5px;border-radius:9px;background:#c80014;color:#fff;font-size:10.5px;font-weight:700;text-align:center;line-height:18px;letter-spacing:0}
.aerail .nav a span{flex:1}
.aerail.collapsed .nav .sec,.aerail.collapsed .nav .mini{height:1px;margin:8px 10px;padding:0;background:var(--border);pointer-events:none}
.aerail.collapsed .nav .sec span,.aerail.collapsed .nav .mini span,.aerail.collapsed .nav .chev,.aerail.collapsed .nav em.cnt{display:none}
.aerail.collapsed .nav em.red{position:absolute;top:2px;right:6px;min-width:14px;line-height:14px;font-size:9px;padding:0 3px}
.aerail .nav a{position:relative;display:flex;align-items:center;gap:12px;height:36px;padding:0 10px;border-radius:10px;color:var(--ink-2);font-weight:500;text-decoration:none;cursor:pointer;font-size:13.5px;white-space:nowrap;transition:background .15s,color .15s}
.aerail .nav a span{overflow:hidden;text-overflow:ellipsis;transition:opacity .18s}
.aerail.collapsed .nav a{justify-content:center;padding:0}
.aerail.collapsed .nav a span{opacity:0;width:0}
.aerail .nav a:hover{background:var(--surface-2);color:var(--ink)}
.aerail .nav a.on{background:var(--accent-soft);color:var(--accent);font-weight:600}
.aerail .nav a.on::before{content:'';position:absolute;left:-10px;top:8px;bottom:8px;width:3px;border-radius:0 3px 3px 0;background:var(--accent)}
@keyframes aemenu{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
`;
