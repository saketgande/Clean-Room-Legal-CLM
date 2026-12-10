"use client";

/* "What Aegis read": the facts with confidence and the page they came from (view mode), and the same card as a
   form (check mode, ?edit=1) where problem fields are marked. The due date shown is counted by the server only (FR-015). */

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { noticesApi, partiesApi } from "@/lib/endpoints";
import { Badge, Button, Card, CardHeader, CardTitle, Field, Input, MessageBar, Select, Textarea } from "@/components/ui";
import { useToast } from "@/components/toast";
import { cn } from "@/lib/utils";
import type {
  AiSuggestion, CourtLevel, DeadlinePreview, NoticeCheckKey, NoticeDeadlineFacts, NoticeDetail, NoticePriority,
  NoticeRaisedBy, NoticeReviewSubmit,
} from "@/lib/types";
import { COURT_LEVEL_LABEL, RAISED_BY_LABEL, RECEIVED_VIA_LABEL, REVIEW_STATE_LABEL, REVIEW_STATE_TONE, canDo, fmtDate } from "../shared";

const EMPTY_FACTS: NoticeDeadlineFacts = {
  stated: false, explicit_date: null, period_count: null, period_unit: null, clear_days: false,
  runs_from: null, runs_from_text: null, quote: null,
};
const PRIORITIES: NoticePriority[] = ["Critical", "High", "Medium", "Low"];
const COURT_SRC = "Court record (via eCourtsIndia)";
const nul = (s: string) => (s.trim() === "" ? null : s.trim());
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const CONF_TONE = { high: "text-success", medium: "text-warning", low: "text-danger" } as const;

/** "High · page 2" (page is a button when the viewer can jump to it). */
function Conf({ s, onPage }: { s?: AiSuggestion<unknown> | { confidence: string; page: number | null }; onPage?: (p: number) => void }) {
  if (!s) return null;
  return (
    <span className="flex shrink-0 items-center gap-1 text-[11px]">
      <span className={CONF_TONE[s.confidence as keyof typeof CONF_TONE] ?? "text-slate-500"}>{cap(s.confidence)}</span>
      {s.page != null && (onPage
        ? <button type="button" className="text-brand-700 underline" onClick={() => onPage(s.page!)}>page {s.page}</button>
        : <span className="text-slate-500">page {s.page}</span>)}
    </span>
  );
}

export function ReadingPanel({ notice: n, edit, onEdit, onPage, onChange, onNotOurs }: {
  notice: NoticeDetail; edit: boolean; onEdit: (on: boolean) => void; onPage: (p: number) => void;
  onChange: (n: NoticeDetail) => void; onNotOurs?: () => void;
}) {
  return (
    <Card className="overflow-hidden border-l-4 border-l-brand-600">
      {edit
        ? <CheckMode notice={n} onPage={onPage} onCancel={() => onEdit(false)} onNotOurs={onNotOurs}
            onSaved={(x, done) => { onChange(x); if (done) onEdit(false); }} />
        : <ViewMode notice={n} onPage={onPage} onEdit={() => onEdit(true)} />}
    </Card>
  );
}

function Head({ children }: { children?: ReactNode }) {
  return (
    <CardHeader>
      <div className="flex items-center gap-2"><Sparkles className="h-4 w-4 text-brand-600" aria-hidden /><CardTitle>What Aegis read</CardTitle></div>
      {children}
    </CardHeader>
  );
}

function ViewMode({ notice: n, onPage, onEdit }: { notice: NoticeDetail; onPage: (p: number) => void; onEdit: () => void }) {
  const r = n.reading?.status === "done" ? n.reading : null;
  const checkedBy = n.review.state === "reviewed" && n.review.reviewed_by ? `Checked by ${n.review.reviewed_by.name}` : null;
  const failed = new Set<NoticeCheckKey>(n.failed_checks);
  const ref = n.court_reference;
  // The court's number often already ends in the year ("4057/2019"): don't print it twice.
  const year = ref.case_year && !String(ref.case_number ?? "").includes(String(ref.case_year)) ? ref.case_year : null;
  const caseNo = [ref.case_type, ref.case_number, year].filter(Boolean).join(" ") || null;
  const linked = !!n.court;
  const src = (s?: AiSuggestion<unknown>) => checkedBy ?? (r && s?.value != null ? "Read by Aegis" : "Entered by hand");

  const facts: { l: string; v: string | null; s: string; ai?: AiSuggestion<unknown>; check?: NoticeCheckKey }[] = [
    { l: "Served on", v: n.legal_entity?.name ?? null, s: src(r?.addressed_to), ai: r?.addressed_to, check: "entity" },
    { l: "From", v: n.counterparty_name, s: src(r?.counterparty_name), ai: r?.counterparty_name },
    { l: "Category", v: n.category?.name ?? null, s: src(r?.category_key), ai: r?.category_key, check: "category" },
    { l: "Priority", v: n.priority, s: n.priority_set_by === "rule" ? "Set by routing rule" : n.priority_set_by === "person" ? "Set by a person" : src(r?.urgency), ai: r?.urgency },
    { l: "Notice date", v: n.notice_date ? fmtDate(n.notice_date) : null, s: src(r?.notice_date), ai: r?.notice_date },
    { l: "Received", v: n.received_on ? fmtDate(n.received_on) : null, s: n.received_via ? `Received by ${RECEIVED_VIA_LABEL[n.received_via]}` : "Entered by hand" },
    { l: "Served", v: n.served_on ? fmtDate(n.served_on) : null, s: src(r?.received_or_served_date), ai: r?.received_or_served_date },
    { l: "Court", v: ref.court_name, s: linked ? COURT_SRC : src(r?.court_name), ai: r?.court_name, check: "court_case" },
    { l: "Case number", v: caseNo, s: linked ? COURT_SRC : src(r?.case_number), ai: r?.case_number, check: "court_case" },
    { l: "CNR", v: n.court?.provider_case_id ?? ref.printed_cnr, s: linked ? COURT_SRC : src(r?.printed_cnr), ai: r?.printed_cnr, check: "court_case" },
  ];
  const failedChecks = n.review.checks.filter((c) => !c.passed);

  return (
    <>
      <Head>
        <div className="flex items-center gap-2">
          <Badge tone={REVIEW_STATE_TONE[n.review.state]}>{checkedBy ?? REVIEW_STATE_LABEL[n.review.state]}</Badge>
          {canDo(n.allowed_actions, "review") && <Button size="sm" variant="outline" onClick={onEdit}>Edit</Button>}
        </div>
      </Head>
      {n.reading?.status === "failed" && (
        <p className="border-b border-slate-200 px-4 py-2 text-[13px] text-danger">Aegis could not read the document{n.reading.failure_reason ? `: ${n.reading.failure_reason}` : "."}</p>
      )}
      <div className="border-b border-slate-200 bg-brand-50 px-4 py-3">
        <div className="text-[12px] text-slate-500">Who raised it</div>
        <div className="text-[13px] font-semibold text-slate-900">{RAISED_BY_LABEL[n.raised_by]}</div>
        {n.raised_by_reason && <div className="text-[11px] text-slate-500">{n.raised_by_reason}</div>}
      </div>
      <dl>
        {facts.map((f) => (
          <div key={f.l} className={cn("border-b border-slate-200 px-4 py-2.5", !f.v && f.check && failed.has(f.check) && "bg-danger-subtle")}>
            <div className="flex items-center justify-between gap-2">
              <dt className="text-[12px] text-slate-500">{f.l}</dt>
              {f.v && f.ai && <Conf s={f.ai} onPage={onPage} />}
            </div>
            <dd className={cn("break-words text-[13px] font-medium", f.v ? "text-slate-900" : f.check && failed.has(f.check) ? "text-danger" : "text-slate-400")}>
              {f.v ?? (f.check && failed.has(f.check) ? "Missing" : "—")}
            </dd>
            {f.v && <dd className="text-[11px] text-slate-500">{f.s}</dd>}
          </div>
        ))}
      </dl>
      {failedChecks.length > 0 && (
        <ul className="space-y-0.5 border-b border-slate-200 px-4 py-2 text-[12px] text-danger">
          {failedChecks.map((c) => <li key={c.key}>{c.detail}</li>)}
        </ul>
      )}
      {n.summary && (
        <div className="px-4 py-3">
          <div className="text-[12px] text-slate-500">Summary</div>
          <p className="mt-1 text-[13px] text-slate-800">{n.summary}</p>
          <p className="mt-1 text-[11px] text-slate-500">{src(r?.summary)}</p>
        </div>
      )}
    </>
  );
}

function FieldRow({ label, s, msg, onPage, children, extra }: {
  label: string; s?: AiSuggestion<unknown> | { confidence: string; page: number | null }; msg?: string | null;
  onPage: (p: number) => void; children: ReactNode; extra?: ReactNode;
}) {
  return (
    <div className={cn("border-b border-slate-200 px-4 py-3", msg && "bg-warning-subtle")}>
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="text-[12px] font-medium text-slate-700">{label}</span>
        <Conf s={s} onPage={onPage} />
      </div>
      {children}
      {msg && <p className="mt-1 text-[12px] text-danger">{msg}{extra}</p>}
    </div>
  );
}

function CheckMode({ notice, onSaved, onCancel, onPage, onNotOurs }: {
  notice: NoticeDetail; onSaved: (n: NoticeDetail, done: boolean) => void; onCancel: () => void;
  onPage: (p: number) => void; onNotOurs?: () => void;
}) {
  const { notify } = useToast();
  const cr = notice.court_reference;
  const r = notice.reading?.status === "done" ? notice.reading : null;
  const [v, setV] = useState({
    subject: notice.subject ?? "", summary: notice.summary ?? "", counterparty: notice.counterparty_name ?? "",
    categoryId: notice.category?.id ?? "", entityId: notice.legal_entity?.id ?? "",
    noticeDate: notice.notice_date ?? "", receivedOn: notice.received_on ?? "", servedOn: notice.served_on ?? "",
    courtName: cr.court_name ?? "", courtLevel: (cr.court_level ?? "") as CourtLevel | "",
    caseNumber: cr.case_number ?? "", caseType: cr.case_type ?? "", caseYear: cr.case_year?.toString() ?? "",
    cnr: cr.printed_cnr ?? "", priority: (notice.priority ?? "") as NoticePriority | "",
  });
  const [raisedBy, setRaisedBy] = useState<NoticeRaisedBy>(notice.raised_by);
  const [facts, setFacts] = useState<NoticeDeadlineFacts>(notice.deadline_facts ?? r?.deadline.facts ?? EMPTY_FACTS);
  const [preview, setPreview] = useState<DeadlinePreview | null>(null);
  const [saving, setSaving] = useState(false);
  const set = <K extends keyof typeof v>(k: K, val: (typeof v)[K]) => setV((p) => ({ ...p, [k]: val }));
  const setF = (p: Partial<NoticeDeadlineFacts>) => setFacts((f) => ({ ...f, ...p }));

  const cats = useQuery({ queryKey: ["notice-categories"], queryFn: noticesApi.categories });
  const ents = useQuery({ queryKey: ["legal-entities", ""], queryFn: () => partiesApi.entities() });
  const canEdit = canDo(notice.allowed_actions, "edit");
  // Debounced: the server counts the date, we only show what it says.
  useEffect(() => {
    if (!facts.stated) { setPreview(null); return; }
    const t = setTimeout(() => {
      noticesApi.previewDeadline({
        deadline_facts: facts, notice_date: nul(v.noticeDate), received_on: nul(v.receivedOn), served_on: nul(v.servedOn),
      }).then(setPreview).catch(() => setPreview(null));
    }, 400);
    return () => clearTimeout(t);
  }, [facts, v.noticeDate, v.receivedOn, v.servedOn]);

  const save = async (confirm: boolean) => {
    const payload: NoticeReviewSubmit = {
      category_id: nul(v.categoryId), legal_entity_id: nul(v.entityId), subject: nul(v.subject), summary: nul(v.summary),
      counterparty_name: nul(v.counterparty), notice_date: nul(v.noticeDate), received_on: nul(v.receivedOn),
      served_on: nul(v.servedOn), court_name: nul(v.courtName), court_level: v.courtLevel || null,
      case_number: nul(v.caseNumber), case_type: nul(v.caseType), case_year: v.caseYear ? Number(v.caseYear) : null,
      printed_cnr: nul(v.cnr), deadline_facts: facts, priority: v.priority || null, confirm,
      // Only a real change: an untouched switch leaves the choice with Aegis.
      ...(raisedBy !== notice.raised_by ? { raised_by: raisedBy } : {}),
    };
    setSaving(true);
    try {
      const saved = await noticesApi.review(notice.id, payload);
      notify(confirm ? "Confirmed and sent to the team" : "Saved", "success");
      onSaved(saved, confirm);
    } catch (e) {
      notify(e instanceof Error ? e.message : "Could not save", "error");
    } finally { setSaving(false); }
  };

  // Each failed check's message sits under its field (FR-011); a passing or n/a check shows nothing.
  const bad = (k: NoticeCheckKey) => notice.review.checks.find((c) => c.key === k && !c.passed && c.detail)?.detail ?? null;
  const failedCount = notice.review.checks.filter((c) => !c.passed && c.detail).length;
  const text = (k: keyof typeof v, label: string, type = "text") => (
    <Field label={label}><Input type={type} value={v[k]} onChange={(e) => set(k, e.target.value as never)} /></Field>
  );
  const dateKey = ({ notice_date: "noticeDate", receipt: "receivedOn", service: "servedOn" } as const)[
    facts.runs_from as "notice_date" | "receipt" | "service"
  ] as "noticeDate" | "receivedOn" | "servedOn" | undefined;

  return (
    <>
      <Head><Badge tone="amber">{failedCount > 0 ? `${failedCount} to check` : "Checking"}</Badge></Head>

      <div className="border-b border-slate-200 px-4 py-3">
        <div className="mb-1.5 text-[12px] font-medium text-slate-700">Who raised it</div>
        <div role="radiogroup" aria-label="Who raised it" className="inline-flex rounded-lg border border-slate-200 p-0.5">
          {(["them", "us"] as const).map((k) => (
            <button key={k} type="button" role="radio" aria-checked={raisedBy === k} onClick={() => setRaisedBy(k)}
              className={cn("rounded-md px-3 py-1 text-[13px] font-medium", raisedBy === k ? "bg-brand-600 text-white" : "text-slate-600 hover:bg-slate-50")}>
              {RAISED_BY_LABEL[k]}
            </button>
          ))}
        </div>
        <p className="mt-1.5 text-[11px] text-slate-500">
          {notice.raised_by_source === "person" ? "Set by a person." : notice.raised_by_reason ?? "Aegis picked this."} Change it if that is wrong.
        </p>
      </div>

      <FieldRow msg={bad("entity")} onPage={onPage} label="Against which of our companies" s={r?.addressed_to}>
        <Select aria-label="Our company" value={v.entityId} onChange={(e) => set("entityId", e.target.value)}>
          <option value="">Choose one</option>
          {(ents.data ?? []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </Select>
        <Link href={`/notices/entities${v.entityId ? `?entity=${v.entityId}` : ""}`} className="mt-1 inline-block text-[12px] text-brand-600 underline">Edit names on Entities</Link>
      </FieldRow>
      <FieldRow onPage={onPage} label="From (counterparty)" s={r?.counterparty_name}>
        <Input aria-label="From" value={v.counterparty} onChange={(e) => set("counterparty", e.target.value)} />
      </FieldRow>
      <FieldRow msg={bad("category")} onPage={onPage} label="Category" s={r?.category_key}>
        <Select aria-label="Category" value={v.categoryId} onChange={(e) => set("categoryId", e.target.value)}>
          <option value="">—</option>
          {(cats.data ?? []).filter((c) => c.active || c.id === v.categoryId).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </Select>
      </FieldRow>
      <FieldRow onPage={onPage} label="Priority" s={r?.urgency}>
        <Select aria-label="Priority" value={v.priority} onChange={(e) => set("priority", e.target.value as NoticePriority | "")}>
          <option value="">Decided by the routing rule</option>
          {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
        </Select>
      </FieldRow>

      <FieldRow msg={bad("deadline")} onPage={onPage} label="Deadline" s={r?.deadline}>
        <label className="flex items-center gap-2 text-[13px] text-slate-900">
          <input type="checkbox" checked={facts.stated} onChange={(e) => setF({ stated: e.target.checked })} />
          The notice states a deadline
        </label>
        {facts.stated && (
          <div className="mt-2 space-y-2">
            <div className="flex flex-wrap items-center gap-2 text-[13px] text-slate-700">
              <span>Reply within</span>
              <Input className="w-16" type="number" min={0} aria-label="Number" value={facts.period_count ?? ""}
                onChange={(e) => setF({ period_count: e.target.value === "" ? null : Number(e.target.value) })} />
              <Select className="w-auto" aria-label="Unit" value={facts.period_unit ?? ""}
                onChange={(e) => setF({ period_unit: (e.target.value || null) as NoticeDeadlineFacts["period_unit"] })}>
                <option value="">—</option><option value="days">days</option><option value="business_days">business days</option>
                <option value="weeks">weeks</option><option value="months">months</option>
              </Select>
              <span>from</span>
              <Select className="w-auto" aria-label="Counted from" value={facts.runs_from ?? ""}
                onChange={(e) => setF({ runs_from: (e.target.value || null) as NoticeDeadlineFacts["runs_from"] })}>
                <option value="">—</option><option value="notice_date">notice date</option><option value="receipt">receipt</option>
                <option value="service">service</option><option value="order_date">order date</option><option value="other">other</option>
              </Select>
              {dateKey && (<>
                <span>on</span>
                <Input className="w-36" type="date" aria-label="Date it counts from" value={v[dateKey]} onChange={(e) => set(dateKey, e.target.value)} />
              </>)}
              <span>or by</span>
              <Input className="w-36" type="date" aria-label="Fixed date" value={facts.explicit_date ?? ""} onChange={(e) => setF({ explicit_date: nul(e.target.value) })} />
              <label className="flex items-center gap-1.5">
                <input type="checkbox" checked={facts.clear_days} onChange={(e) => setF({ clear_days: e.target.checked })} /> Clear days
              </label>
            </div>
            {facts.quote && <p className="text-[12px] italic text-slate-500">&ldquo;{facts.quote}&rdquo;</p>}
            {preview && (preview.due
              ? <MessageBar intent="info">Counted due date: <strong>{preview.due}</strong>{preview.formula ? ` — ${preview.formula}` : ""}</MessageBar>
              : <MessageBar intent="warning">{preview.reason ?? "A person needs to set this date."}</MessageBar>)}
          </div>
        )}
      </FieldRow>

      <FieldRow msg={bad("court_case")} onPage={onPage} label="Court and case" s={r?.case_number}>
        <div className="grid gap-3 sm:grid-cols-2">
          {text("courtName", "Court")}
          <Field label="Court level">
            <Select value={v.courtLevel} onChange={(e) => set("courtLevel", e.target.value as CourtLevel | "")}>
              <option value="">—</option>
              {(Object.keys(COURT_LEVEL_LABEL) as CourtLevel[]).map((l) => <option key={l} value={l}>{COURT_LEVEL_LABEL[l]}</option>)}
            </Select>
          </Field>
          {text("caseType", "Case type")}{text("caseNumber", "Case number")}
          {text("caseYear", "Case year", "number")}{text("cnr", "CNR")}
        </div>
      </FieldRow>

      <details className="border-b border-slate-200 px-4 py-3">
        <summary className="cursor-pointer text-[13px] font-medium text-brand-600">Dates, subject and summary</summary>
        <div className="mt-3 space-y-3">
          <div className="grid gap-3 sm:grid-cols-3">
            {text("noticeDate", "Notice date", "date")}{text("receivedOn", "Received on", "date")}{text("servedOn", "Served on", "date")}
          </div>
          {text("subject", "Subject")}
          <Field label="Summary"><Textarea rows={3} value={v.summary} onChange={(e) => set("summary", e.target.value)} /></Field>
        </div>
      </details>

      <div className="flex flex-wrap items-center gap-2 bg-slate-50 px-4 py-3">
        <span className="grow text-[12px] text-slate-500">
          {failedCount > 0 ? `${failedCount} thing${failedCount === 1 ? "" : "s"} still need${failedCount === 1 ? "s" : ""} you` : "Every check passes"}
        </span>
        {onNotOurs && <Button variant="ghost" onClick={onNotOurs} disabled={saving}>Not ours</Button>}
        <Button variant="outline" onClick={onCancel} disabled={saving}>Cancel</Button>
        <Button variant="outline" onClick={() => save(false)} loading={saving}>Save</Button>
        <Button onClick={() => save(true)} loading={saving}>Confirm and send to team</Button>
      </div>
    </>
  );
}
