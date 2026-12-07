"use client";

/* Case details card (A5.4): risk, department, our counsel, business contact. Editable only when the server
   lists `edit` in allowed_actions; each field saves on its own through the notice patch. */

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { noticesApi } from "@/lib/endpoints";
import { Input, Select } from "@/components/ui";
import { useToast } from "@/components/toast";
import type { NoticeDetail, NoticePatch, NoticeRisk } from "@/lib/types";
import { canDo } from "../shared";
import { RISK_LABEL } from "./_case-file";

const dash = (v: string | null | undefined) => v || "Not set";

// Settings-panel rows: small label above, value (or an outlined 32px control) below.
const LIST = "flex flex-col gap-2 text-[13px]";
const ROW = "flex flex-col gap-1";
const SOFT = "h-8 w-full cursor-pointer rounded-lg border border-slate-300 bg-slate-100 px-2.5 text-[13px] font-medium text-slate-900 transition-colors hover:border-slate-400";

export function CaseBasics({ notice: n, onChange }: { notice: NoticeDetail; onChange: (n: NoticeDetail) => void }) {
  return canDo(n.allowed_actions, "edit") ? <Editors notice={n} onChange={onChange} /> : (
    <dl className={LIST}>
      {([["Risk", n.risk ? RISK_LABEL[n.risk] : null], ["Department", n.department], ["Our counsel", n.our_counsel],
        ["Business contact", n.business_contact?.name]] as const).map(([k, v]) => (
        <div key={k} className={ROW}><dt className="text-[12px] text-slate-500">{k}</dt><dd className="font-medium text-slate-900">{dash(v)}</dd></div>
      ))}
    </dl>
  );
}

function Editors({ notice: n, onChange }: { notice: NoticeDetail; onChange: (n: NoticeDetail) => void }) {
  const { notify } = useToast();
  const { data: departments } = useQuery({ queryKey: ["notice-departments"], queryFn: () => noticesApi.departments() });
  const { data: people } = useQuery({ queryKey: ["notice-assignees"], queryFn: () => noticesApi.assignees() });
  const [counsel, setCounsel] = useState(n.our_counsel ?? "");

  const save = async (patch: NoticePatch) => {
    try { onChange(await noticesApi.update(n.id, patch)); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not save", "error"); }
  };
  const label = "text-[12px] text-slate-500";
  // A department already on the case stays selectable even if the list no longer has it.
  const depts = departments ?? [];
  const deptList = n.department && !depts.includes(n.department) ? [n.department, ...depts] : depts;

  return (
    <div className={LIST}>
      <label className={ROW}><span className={label}>Risk</span>
        <Select className={SOFT} aria-label="Risk" value={n.risk ?? ""} onChange={(e) => save({ risk: (e.target.value || null) as NoticeRisk | null })}>
          <option value="">Not set</option>
          {(Object.keys(RISK_LABEL) as NoticeRisk[]).map((r) => <option key={r} value={r}>{RISK_LABEL[r]}</option>)}
        </Select>
      </label>
      <label className={ROW}><span className={label}>Department</span>
        <Select className={SOFT} aria-label="Department" value={n.department ?? ""} onChange={(e) => save({ department: e.target.value || null })}>
          <option value="">Not set</option>
          {deptList.map((d) => <option key={d} value={d}>{d}</option>)}
        </Select>
      </label>
      {n.department_source === "ai" && n.department && <p className="-mt-1 text-[11px] text-slate-500">Suggested by Aegis</p>}
      <label className={ROW}><span className={label}>Our counsel</span>
        <Input className={`${SOFT} cursor-text`} aria-label="Our counsel" list="counsel-suggestions" maxLength={300} value={counsel} placeholder="Not set" onChange={(e) => setCounsel(e.target.value)}
          onBlur={() => { if (counsel.trim() !== (n.our_counsel ?? "")) void save({ our_counsel: counsel.trim() || null }); }} />
        <datalist id="counsel-suggestions">{n.counsel_suggestions.map((c) => <option key={c} value={c} />)}</datalist>
      </label>
      <label className={ROW}><span className={label}>Business contact</span>
        <Select className={SOFT} aria-label="Business contact" value={n.business_contact?.id ?? ""}
          onChange={(e) => save({ business_contact_user_id: e.target.value || null })}>
          <option value="">Not set</option>
          {(people?.users ?? []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
        </Select>
      </label>
    </div>
  );
}
