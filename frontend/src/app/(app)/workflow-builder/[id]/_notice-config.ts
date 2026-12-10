// What a notice workflow adds to the designer (plan A5.12): when it starts, and the
// task / approval settings that depend on it. The server's 422 is authoritative;
// these mirror its rules so the person sees them before saving.

export type NoticeTrigger = "opened" | "hearing_upcoming" | "order_direction" | "ruling_against" | "settlement_offer";

export const TRIGGER_LABEL: Record<NoticeTrigger, string> = {
  opened: "a case is opened",
  hearing_upcoming: "a hearing is coming up",
  order_direction: "an order gives a direction",
  ruling_against: "a ruling goes against us",
  settlement_offer: "a settlement offer is recorded",
};
export const TRIGGERS = Object.keys(TRIGGER_LABEL) as NoticeTrigger[];

/** The date a step's "due" counts from, for each trigger. */
export const ANCHOR_LABEL: Record<NoticeTrigger, string> = {
  opened: "the day the case is opened",
  hearing_upcoming: "the hearing date",
  order_direction: "the order's deadline",
  ruling_against: "the ruling date",
  settlement_offer: "the offer date",
};

export const RISKS = ["high", "medium", "low"] as const;
export const DEFAULT_TRIGGER_DAYS = 7;
export const MAX_CHOICES = 6;

export const triggerOf = (criteria: object | undefined): NoticeTrigger => {
  const t = (criteria as { trigger?: string } | undefined)?.trigger;
  return TRIGGERS.includes(t as NoticeTrigger) ? (t as NoticeTrigger) : "opened";
};

export function dueText(days: unknown, trigger: NoticeTrigger): string {
  if (typeof days !== "number" || !Number.isFinite(days)) return "Blank: uses the time allowed (SLA) after the step before.";
  const n = Math.abs(days);
  const when = days === 0 ? "On" : `${n} day${n === 1 ? "" : "s"} ${days < 0 ? "before" : "after"}`;
  return `${when} ${ANCHOR_LABEL[trigger]}.`;
}

/** Problems with one task / approval, in plain words. */
export function stepProblems(name: string, type: string, config: Record<string, unknown>, trigger: NoticeTrigger): string[] {
  const out: string[] = [];
  const who = `“${name}”`;
  const opts = config.options;
  if (Array.isArray(opts) && opts.length) {
    const strs = opts.map((o) => String(o).trim());
    if (type !== "human_task") out.push(`${who}: only a task can have decision choices.`);
    else if (strs.length < 2 || strs.length > MAX_CHOICES) out.push(`${who}: give 2 to ${MAX_CHOICES} decision choices, or none.`);
    else if (strs.some((s) => !s || s.length > 40)) out.push(`${who}: each decision choice needs 1 to 40 characters.`);
  }
  const risk = config.when_risk;
  if (Array.isArray(risk) && risk.some((r) => !RISKS.includes(r as (typeof RISKS)[number]))) out.push(`${who}: “Only for risk” may only be high, medium or low.`);
  const due = config.due_days;
  if (due != null && (typeof due !== "number" || !Number.isInteger(due) || due < -60 || due > 365)) out.push(`${who}: due must be a whole number of days from -60 to 365.`);
  if (config.paper_only && trigger !== "opened") out.push(`${who}: “only when there is a paper notice” applies only when a case is opened.`);
  return out;
}

export const triggerDaysProblem = (trigger: NoticeTrigger, days: string): string | null => {
  if (trigger !== "hearing_upcoming") return null;
  const n = Number(days);
  return Number.isInteger(n) && n >= 1 && n <= 30 ? null : "Days before the hearing must be a whole number from 1 to 30.";
};
