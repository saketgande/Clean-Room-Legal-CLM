"use client";

/** Admin → Notices → Notice routing: who owns a notice (rules, first specific match wins) and the category list. */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Plus } from "lucide-react";
import { SecHead } from "./_admin-kit";
import {
  Badge, Button, Card, CardBody, CardHeader, CardTitle, CenterSpinner, ErrorState, Field, Input, Modal,
  Select, Table, TD, TH, THead, TR,
} from "@/components/ui";
import { useToast } from "@/components/toast";
import { intakeApi, noticeAdminApi, noticesApi, partiesApi } from "@/lib/endpoints";
import { COURT_LEVEL_LABEL, PRIORITY_TONE } from "@/app/(app)/notices/shared";
import type { CourtLevel, ID, NoticeCategory, NoticePriority, NoticeRoutingRule, NoticeRoutingRuleCreate } from "@/lib/types";

const PRIORITIES: NoticePriority[] = ["Critical", "High", "Medium", "Low"];
const UNITS = { minutes: 1, hours: 60, days: 1440 } as const;
type Unit = keyof typeof UNITS;

export const ackText = (min: number) =>
  min % 1440 === 0 ? `${min / 1440} day${min === 1440 ? "" : "s"}` : min % 60 === 0 ? `${min / 60} hour${min === 60 ? "" : "s"}` : `${min} minutes`;

export function conditionsText(r: NoticeRoutingRule): string {
  const parts = [
    r.category && `category is ${r.category.name}`,
    r.legal_entity && `entity is ${r.legal_entity.name}`,
    r.court_level && `court is ${COURT_LEVEL_LABEL[r.court_level]}`,
    r.match_priority && `priority is ${r.match_priority}`,
  ].filter(Boolean);
  return parts.length ? parts.join(" and ") : "Any notice";
}

function move<T extends { id: ID }>(list: T[], i: number, d: -1 | 1): ID[] {
  const ids = list.map((x) => x.id);
  [ids[i], ids[i + d]] = [ids[i + d], ids[i]];
  return ids;
}

export function NoticeRoutingTab() {
  return (
    <div className="space-y-6">
      <SecHead title="Notice routing" desc="Decide who owns each notice and how fast they must acknowledge it." />
      <RulesCard />
      <CategoriesCard />
      <DeptViewersCard />
    </div>
  );
}

function RulesCard() {
  const qc = useQueryClient();
  const { notify } = useToast();
  const [editing, setEditing] = useState<NoticeRoutingRule | "new" | null>(null);
  const { data, isLoading, error } = useQuery({ queryKey: ["notice-rules"], queryFn: noticeAdminApi.rules });
  const refresh = () => qc.invalidateQueries({ queryKey: ["notice-rules"] });

  async function reorder(i: number, d: -1 | 1) {
    try { await noticeAdminApi.reorderRules(move(data ?? [], i, d)); refresh(); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not reorder", "error"); }
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Routing rules</CardTitle>
          <p className="text-[12px] text-slate-500">The most specific rule that matches wins. The next team member in turn owns the notice; the team lead is backup.</p>
        </div>
        <Button size="sm" onClick={() => setEditing("new")}><Plus className="h-3.5 w-3.5" />Add rule</Button>
      </CardHeader>
      <CardBody>
        {isLoading ? <CenterSpinner /> : error ? <ErrorState error={error} /> : (data ?? []).length === 0 ? (
          <p className="text-[13px] text-slate-500">No rules yet. Add one so new notices get an owner.</p>
        ) : (
          <Table>
            <THead><TR><TH>When the notice is</TH><TH>Route to team</TH><TH>Acknowledge within</TH><TH>Priority</TH><TH>State</TH><TH></TH></TR></THead>
            <tbody>{(data ?? []).map((r, i) => (
              <TR key={r.id}>
                <TD>{conditionsText(r)}</TD>
                <TD>{r.team.name}</TD>
                <TD>{ackText(r.ack_limit_minutes)}</TD>
                <TD><Badge tone={PRIORITY_TONE[r.priority]}>{r.priority}</Badge></TD>
                <TD><Badge tone={r.active ? "green" : "slate"}>{r.active ? "Active" : "Off"}</Badge></TD>
                <TD className="text-right whitespace-nowrap">
                  <Button variant="ghost" size="sm" aria-label={`Move rule ${i + 1} up`} disabled={i === 0} onClick={() => reorder(i, -1)}><ArrowUp className="h-3.5 w-3.5" /></Button>
                  <Button variant="ghost" size="sm" aria-label={`Move rule ${i + 1} down`} disabled={i === (data ?? []).length - 1} onClick={() => reorder(i, 1)}><ArrowDown className="h-3.5 w-3.5" /></Button>
                  <Button variant="ghost" size="sm" onClick={() => setEditing(r)}>Edit</Button>
                </TD>
              </TR>
            ))}</tbody>
          </Table>
        )}
      </CardBody>
      {editing && <RuleModal rule={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => { refresh(); setEditing(null); }} />}
    </Card>
  );
}

export function RuleModal({ rule, onClose, onSaved }: { rule: NoticeRoutingRule | null; onClose: () => void; onSaved: () => void }) {
  const { notify } = useToast();
  const cats = useQuery({ queryKey: ["notice-categories-admin"], queryFn: () => noticesApi.categories() });
  const teams = useQuery({ queryKey: ["intake-teams"], queryFn: intakeApi.teams });
  const entities = useQuery({ queryKey: ["party-register", "entity", ""], queryFn: () => partiesApi.entities("", false) });
  const ack = rule?.ack_limit_minutes ?? 1440;
  const unit: Unit = ack % 1440 === 0 ? "days" : ack % 60 === 0 ? "hours" : "minutes";
  const [v, setV] = useState({
    category: rule?.category?.id ?? "", entity: rule?.legal_entity?.id ?? "", court: rule?.court_level ?? "",
    mp: rule?.match_priority ?? "", team: rule?.team.id ?? "", amount: String(ack / UNITS[unit]), unit,
    priority: (rule?.priority ?? "Medium") as NoticePriority, active: rule?.active ?? true,
  });
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV((s) => ({ ...s, [k]: e.target.value }));
  const amount = Number(v.amount);
  const bad = !v.team || !(amount > 0);

  async function save() {
    setBusy(true);
    try {
      const body: NoticeRoutingRuleCreate = {
        name: rule?.name ?? "Rule",
        category_id: v.category || null, legal_entity_id: v.entity || null,
        court_level: (v.court || null) as CourtLevel | null, match_priority: (v.mp || null) as NoticePriority | null,
        team_id: v.team, ack_limit_minutes: Math.round(amount * UNITS[v.unit as Unit]), priority: v.priority, active: v.active,
      };
      if (rule) await noticeAdminApi.updateRule(rule.id, body); else await noticeAdminApi.createRule(body);
      notify("Rule saved", "success");
      onSaved();
    } catch (e) { notify(e instanceof Error ? e.message : "Save failed", "error"); }
    finally { setBusy(false); }
  }

  return (
    <Modal open onClose={onClose} title={rule ? "Edit rule" : "Add rule"} size="lg">
      <div className="space-y-3">
        <p className="text-[12px] text-slate-500">Leave a condition on Any to ignore it.</p>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Category"><Select value={v.category} onChange={set("category")}><option value="">Any</option>{(cats.data ?? []).filter((c) => c.active).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
          <Field label="Legal entity"><Select value={v.entity} onChange={set("entity")}><option value="">Any</option>{(entities.data ?? []).map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</Select></Field>
          <Field label="Court level"><Select value={v.court} onChange={set("court")}><option value="">Any</option>{Object.entries(COURT_LEVEL_LABEL).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>
          <Field label="Notice priority"><Select value={v.mp} onChange={set("mp")}><option value="">Any</option>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</Select></Field>
        </div>
        <Field label="Route to team"><Select value={v.team} onChange={set("team")}><option value="">Choose a team</option>{(teams.data ?? []).filter((t) => t.active).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</Select></Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Acknowledge within"><Input type="number" min={1} value={v.amount} onChange={set("amount")} /></Field>
          <Field label="Unit"><Select value={v.unit} onChange={set("unit")}>{Object.keys(UNITS).map((u) => <option key={u}>{u}</option>)}</Select></Field>
          <Field label="Priority"><Select value={v.priority} onChange={set("priority")}>{PRIORITIES.map((p) => <option key={p}>{p}</option>)}</Select></Field>
        </div>
        <label className="flex items-center gap-2 text-[13px]"><input type="checkbox" checked={v.active} onChange={(e) => setV((s) => ({ ...s, active: e.target.checked }))} />Active</label>
        <div className="flex justify-end gap-2 pt-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button onClick={save} loading={busy} disabled={bad}>Save</Button>
        </div>
      </div>
    </Modal>
  );
}

function CategoriesCard() {
  const qc = useQueryClient();
  const { notify } = useToast();
  const [name, setName] = useState("");
  const [renaming, setRenaming] = useState<{ id: ID; name: string } | null>(null);
  const { data, isLoading, error } = useQuery({ queryKey: ["notice-categories-admin"], queryFn: () => noticesApi.categories() });
  const refresh = () => qc.invalidateQueries({ queryKey: ["notice-categories-admin"] });
  const run = async (fn: () => Promise<unknown>) => {
    try { await fn(); refresh(); } catch (e) { notify(e instanceof Error ? e.message : "Update failed", "error"); }
  };
  const list: NoticeCategory[] = data ?? [];

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Categories</CardTitle>
          <p className="text-[12px] text-slate-500">Deactivated categories stay on notices that already use them but can't be picked for new ones.</p>
        </div>
      </CardHeader>
      <CardBody className="space-y-3">
        {isLoading ? <CenterSpinner /> : error ? <ErrorState error={error} /> : (
          <Table>
            <THead><TR><TH>Category</TH><TH>State</TH><TH></TH></TR></THead>
            <tbody>{list.map((c, i) => (
              <TR key={c.id}>
                <TD>{renaming?.id === c.id
                  ? <Input aria-label="Category name" value={renaming.name} onChange={(e) => setRenaming({ id: c.id, name: e.target.value })} />
                  : c.name}</TD>
                <TD><Badge tone={c.active ? "green" : "slate"}>{c.active ? "Active" : "Deactivated"}</Badge></TD>
                <TD className="text-right whitespace-nowrap">
                  <Button variant="ghost" size="sm" aria-label={`Move ${c.name} up`} disabled={i === 0} onClick={() => run(() => noticeAdminApi.reorderCategories(move(list, i, -1)))}><ArrowUp className="h-3.5 w-3.5" /></Button>
                  <Button variant="ghost" size="sm" aria-label={`Move ${c.name} down`} disabled={i === list.length - 1} onClick={() => run(() => noticeAdminApi.reorderCategories(move(list, i, 1)))}><ArrowDown className="h-3.5 w-3.5" /></Button>
                  {renaming?.id === c.id ? (
                    <Button size="sm" disabled={!renaming.name.trim()} onClick={() => run(async () => { await noticeAdminApi.updateCategory(c.id, { name: renaming.name.trim() }); setRenaming(null); })}>Save name</Button>
                  ) : <Button variant="ghost" size="sm" onClick={() => setRenaming({ id: c.id, name: c.name })}>Rename</Button>}
                  <Button variant="ghost" size="sm" onClick={() => run(() => noticeAdminApi.updateCategory(c.id, { active: !c.active }))}>{c.active ? "Deactivate" : "Restore"}</Button>
                </TD>
              </TR>
            ))}</tbody>
          </Table>
        )}
        <form className="flex items-end gap-2" onSubmit={(e) => {
          e.preventDefault();
          const n = name.trim();
          if (!n) return;
          // ponytail: key derived from the name; the server owns uniqueness and returns 409 on a clash.
          run(async () => { await noticeAdminApi.createCategory({ key: n.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, ""), name: n }); setName(""); });
        }}>
          <Field label="New category" className="flex-1"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Button type="submit" size="sm" disabled={!name.trim()}><Plus className="h-3.5 w-3.5" />Add category</Button>
        </form>
      </CardBody>
    </Card>
  );
}

function DeptViewersCard() {
  const qc = useQueryClient();
  const { notify } = useToast();
  const [v, setV] = useState({ user: "", dept: "" });
  const [err, setErr] = useState<string | null>(null);
  const viewers = useQuery({ queryKey: ["notice-dept-viewers"], queryFn: noticesApi.deptViewers });
  const people = useQuery({ queryKey: ["notice-assignees"], queryFn: noticesApi.assignees });
  const depts = useQuery({ queryKey: ["notice-departments"], queryFn: noticesApi.departments });
  const refresh = () => qc.invalidateQueries({ queryKey: ["notice-dept-viewers"] });

  async function add() {
    setErr(null);
    try { await noticesApi.addDeptViewer({ user_id: v.user, department: v.dept }); setV({ user: "", dept: "" }); refresh(); }
    catch (e) {
      const msg = e instanceof Error ? e.message : "Could not add";
      // 409 = this user already views this department; say so next to the form, not in a toast.
      setErr(/409|already|exist|duplicate/i.test(msg) ? "That person already views this department." : msg);
    }
  }
  async function remove(id: ID) {
    try { await noticesApi.removeDeptViewer(id); refresh(); }
    catch (e) { notify(e instanceof Error ? e.message : "Could not remove", "error"); }
  }
  const list = viewers.data ?? [];

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>Department viewers</CardTitle>
          <p className="text-[12px] text-slate-500">People who can see, read-only, every open case of a department. They also need the notice:assigned permission.</p>
        </div>
      </CardHeader>
      <CardBody className="space-y-3">
        {viewers.isLoading ? <CenterSpinner /> : viewers.error ? <ErrorState error={viewers.error} /> : list.length === 0 ? (
          <p className="text-[13px] text-slate-500">No department viewers yet.</p>
        ) : (
          <Table>
            <THead><TR><TH>User</TH><TH>Department</TH><TH></TH></TR></THead>
            <tbody>{list.map((d) => (
              <TR key={d.id}>
                <TD>{d.user.name}</TD><TD>{d.department}</TD>
                <TD className="text-right"><Button variant="ghost" size="sm" aria-label={`Remove ${d.user.name} from ${d.department}`} onClick={() => remove(d.id)}>Remove</Button></TD>
              </TR>
            ))}</tbody>
          </Table>
        )}
        <div className="flex items-end gap-2">
          <Field label="User" className="flex-1"><Select value={v.user} onChange={(e) => setV((s) => ({ ...s, user: e.target.value }))}><option value="">Choose a user</option>{(people.data?.users ?? []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</Select></Field>
          <Field label="Department" className="flex-1"><Select value={v.dept} onChange={(e) => setV((s) => ({ ...s, dept: e.target.value }))}><option value="">Choose a department</option>{(depts.data ?? []).map((d) => <option key={d} value={d}>{d}</option>)}</Select></Field>
          <Button size="sm" disabled={!v.user || !v.dept} onClick={add}><Plus className="h-3.5 w-3.5" />Add viewer</Button>
        </div>
        {err && <p role="alert" className="text-[12px] text-danger">{err}</p>}
      </CardBody>
    </Card>
  );
}
