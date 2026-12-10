"use client";

import { Card, CardBody, CardHeader, CardTitle } from "@/components/ui";
import { fmtDateTime } from "@/lib/utils";
import type { NoticeEvent } from "@/lib/types";

/** `limit` + `onSeeAll` make it the compact "Recent activity" card on the Overview tab. */
export function Timeline({ events, title = "Timeline", limit, onSeeAll }: {
  events: NoticeEvent[]; title?: string; limit?: number; onSeeAll?: () => void;
}) {
  const sorted = [...events].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, limit);
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {onSeeAll && events.length > (limit ?? 0) && (
          <button type="button" className="text-[12px] text-brand-700 underline" onClick={onSeeAll}>See all</button>
        )}
      </CardHeader>
      <CardBody>
        {sorted.length === 0 ? <p className="text-[13px] text-slate-500">Nothing yet.</p> : (
          <ol className="space-y-3">
            {sorted.map((e) => (
              <li key={e.id} className="text-[13px]">
                <p className="text-slate-900">{e.body}</p>
                <p className="text-[12px] text-slate-500">{e.actor?.name ?? "System"} · {fmtDateTime(e.created_at)}</p>
              </li>
            ))}
          </ol>
        )}
      </CardBody>
    </Card>
  );
}
