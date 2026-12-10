"use client";

import { useEffect, useRef, useState } from "react";
import { MessageCircle, Ellipsis } from "lucide-react";
import { Button } from "@/components/ui";
import type { NoticeAction } from "@/lib/types";
import { canDo } from "../shared";
import type { ActionKind } from "./_action-modals";

const MORE: { action: ActionKind | "acknowledge" | "legal_hold" | "record_settlement_offer"; label: string }[] = [
  { action: "record_response", label: "Record response" }, { action: "acknowledge", label: "Acknowledge" }, { action: "reassign", label: "Reassign" },
  { action: "escalate", label: "Escalate" }, { action: "move_to_intake", label: "Move to Legal Intake" },
  { action: "mark_sent", label: "Mark sent" }, { action: "not_ours", label: "Not ours" },
  { action: "close", label: "Close notice" },
  { action: "record_settlement_offer", label: "Record settlement offer" },
  { action: "legal_hold", label: "Place on legal hold" },
];

/** Ask Legal, Draft reply and one More menu holding every other action; only what the server lists in `allowed_actions` is drawn (FR-099). */
export function ActionBar({ allowed, onPick, onAcknowledge, legalHold = false, onLegalHold, onAskLegal, onSettlementOffer }: {
  allowed: NoticeAction[] | undefined; onPick: (k: ActionKind) => void; onAcknowledge: () => void;
  legalHold?: boolean; onLegalHold?: () => void; onAskLegal?: () => void; onSettlementOffer?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const items = MORE.filter((m) => canDo(allowed, m.action) && (m.action !== "legal_hold" || onLegalHold) && (m.action !== "record_settlement_offer" || onSettlementOffer))
    .map((m) => (m.action === "legal_hold" && legalHold ? { ...m, label: "Release legal hold" } : m));

  useEffect(() => {
    if (!open) return;
    const down = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", down); document.removeEventListener("keydown", key); };
  }, [open]);

  return (
    <div className="flex flex-wrap items-center gap-2">
      {canDo(allowed, "draft_reply") && <Button size="lg" variant="outline" onClick={() => onPick("draft_reply")}>Draft reply</Button>}
      {onAskLegal && <Button size="lg" variant="secondary" onClick={onAskLegal}><MessageCircle className="h-3.5 w-3.5" strokeWidth={2} /> Ask Legal</Button>}
      {items.length > 0 && (
        <div className="relative" ref={ref}>
          <button type="button" aria-label="More" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-300 bg-slate-100 text-slate-700 transition-colors hover:border-slate-400 hover:bg-slate-50">
            <Ellipsis className="h-4 w-4" strokeWidth={2} aria-hidden />
          </button>
          {open && (
            // Scales in from the top-right corner, where the button sits.
            <div role="menu" className="absolute right-0 z-20 mt-2 w-56 origin-top-right animate-[na-pop_0.22s_cubic-bezier(0.2,0.8,0.2,1)] rounded-xl border border-slate-200 bg-slate-100 p-1.5 shadow-card">
              {items.map((m) => (
                <button key={m.action} role="menuitem" type="button"
                  className="block w-full rounded-lg px-3 py-2 text-left text-[13px] text-slate-800 transition-colors hover:bg-brand-600 hover:text-white focus-visible:bg-brand-600 focus-visible:text-white focus-visible:outline-none"
                  onClick={() => { setOpen(false); if (m.action === "acknowledge") onAcknowledge(); else if (m.action === "legal_hold") onLegalHold?.(); else if (m.action === "record_settlement_offer") onSettlementOffer?.(); else onPick(m.action); }}>
                  {m.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
