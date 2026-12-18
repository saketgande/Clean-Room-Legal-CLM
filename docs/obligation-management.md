# Obligation management in Aegis — how it works today

_Written 2026-12-16 from the code on branch `drl-saket-v2` (much of it uncommitted)._

An **obligation** is a duty a signed contract puts on someone: pay an invoice within 30 days, give notice
90 days before expiry, keep information confidential for three years. Aegis finds these duties when a
contract becomes Active, works out their due dates, reminds people before they fall due, and checks every
day that no Active contract was left unread.

The rule behind the design: **the AI reads the words, code counts the dates.** The model never returns a
date. It says what the clause says ("30 days after invoice received"), and code counts the date from a date
the contract actually holds and shows how it counted. When it cannot count a date, it says why, in plain
words, rather than guessing.

---

## 1. The life of an obligation, end to end

```
Contract reaches ACTIVE (signed)
        │
        ▼
obligation_extraction job (Celery, AI skill)
   AI returns: duty, who owes it, timing as worded, recurrence, quote
        │
        ▼
apply_extracted_obligations  ── code counts each due date from the contract's anchor dates
        │                       (effective / expiry / signature date, or an event a person logs)
        ▼
Obligation rows  +  one email reminder each (7 days before due)
        │
        ├── Obligations page: list, calendar, tiles, confirm / edit / complete
        ├── Contract page: Active stage row (read? found? failed? Retry)
        ├── Ask Aegis: list_obligations, my_work, extract_obligations tools
        │
        ▼
Daily jobs (UTC)
   07:58  audit: was every Active contract really read?  (tells owners/admins)
   08:00  statuses → open / due_soon / overdue, then send due reminders
```

---

## 2. When obligations are read

| Trigger | Where in code | Notes |
|---|---|---|
| A contract enters **Active** (signing completes) | `contracts/lifecycle.py::_on_enter_active` | Queues `obligation_extraction` (and `renewal_extraction`) only if the contract has no obligations yet. |
| A new version is made authoritative on an Active contract | `contract_files/service.py` (`ACTIVATION_AI_JOB_TYPES`) | One job per version; idempotency key `obligation_extraction:{version}:{snapshot}`. |
| A person presses **Retry** / **Re-read** on the contract's Active stage row | `POST /obligations/extract` → `ObligationsService.trigger_extraction` | |
| Ask Aegis `extract_obligations` tool | `ai/tool_runtime.py` → same `ObligationsService.extraction_job` | Same decision as Retry, so the two cannot differ. |
| Daily audit (07:58 UTC) finds an Active contract **never** read | `obligations/extraction_sweep.py` | Only when `OBLIGATION_AUDIT_START_JOBS` is on — **off by default**. |

`extraction_job` refuses (409) when the version has no readable text, was already read successfully, or a
read was cancelled moments ago and may still be running. If a read is already queued/running it returns
that one instead of starting a second. A failed, lost or dead job is restarted rather than duplicated.

**Nothing re-runs a failed read automatically.** A person presses Retry (hidden when the failure says a
retry would fail the same way).

---

## 3. What the AI extracts

Skill `obligation_extraction` (`ai/registry.py`, v2.0.0, prompt 2.1.0, 16k output tokens, flag
`feature.ai.obligation_extraction`, citations required). Output schema `ObligationExtractionOutput`
(`ai/schemas.py`), one entry per duty:

| Field | Meaning |
|---|---|
| `obligation_type` | Short kind: payment, notice, reporting… |
| `description` | The duty in plain language |
| `responsible_party` | Who must do it, as the contract names them |
| `timing` | **How the contract words the timing** (below) — never a date the model worked out |
| `recurrence` | none · monthly · quarterly · semi_annually · annually · per_event |
| `recurrence_note`, `source_clause_type`, `confidence` (high/medium/low) | |
| `citations` | The exact quote that proves the duty |

`timing` (`ObligationTiming`):

- `kind` — `deadline` (a time limit), `ongoing` (a continuing duty), `condition` (depends on an event)
- `period_number` + `period_unit` — e.g. 30 + days / business_days / weeks / months / years (max 3650)
- `direction` — after / before the anchor
- `anchor` — effective_date, expiration_date, signature_date, termination, notice_received,
  invoice_received, request_received, disclosure, other; plus `anchor_text` (the contract's own words)
- `stated_in_text` — false when the period comes from law, not this contract
- `clear_days`, `explicit_date` (a date the clause writes out)

The answer also carries `extraction_notes` (why the list is empty, or a sign the text was partial).

---

## 4. Saving the result — `apply_extracted_obligations` (`obligations/service.py`)

- **Re-reading replaces, but never undoes a person's work.** Earlier AI obligations that are still open
  are soft-deleted and replaced, **except** ones a person edited, confirmed, or that are under legal hold
  ("kept"). A new item quoting the same clause as a kept row is skipped.
- **Guard against a bad re-read:** if the new reading finds fewer than half as many obligations as it would
  replace (or none), the job fails with a plain reason and the old rows stay.
- Each new row: owner = the contract's owner, `metadata_json.source = "ai_extraction"`, the citation, the
  model's confidence, and a **deadline block** (next section).
- A reminder is created for each dated row; audit log + timeline event "Obligations extracted (N)".

---

## 5. How due dates are counted — `obligation_deadline`

Code takes the AI's timing facts and the contract's **anchor dates** (`core/deadlines.py::contract_anchors`):

- **effective_date / expiration_date** from the contract record. If the request form and the contract text
  disagree and no person set it, neither is trusted: the anchor has no value and the page shows both.
  An expiry that only the AI metadata read produced is not trusted either.
- **signature_date** from the latest completed e-signature.
- **Event anchors** (termination, invoice received, notice received…) have no date on the contract: a
  person enters when it happened, then code counts from it.

The rules, in order:

1. Not a `deadline` or `ongoing` duty (i.e. a condition) → no date.
2. A date written out in the clause counts only if its day and year are actually in the quote.
3. Period not stated by this contract → "period not stated in the contract - needs a person".
4. The number isn't in the quoted clause → "period not found in the quoted clause - needs a person".
5. Anchor date missing or disputed → says which and why.
6. Event anchor with no date entered → "starts when … - enter the date".
7. Otherwise count it (business days, clear days, months that end short all handled) and store the
   **formula**, e.g. `due 14 Mar 2027 = effective date 12 Feb 2027 + 30 days`.

An **ongoing** duty only ever gets an `ends_on` date, never a `due` date, so it can never become overdue.

The block lives in `metadata_json.deadline`: `facts, due, ends_on, formula, reason, anchor, anchor_date,
confirmed_by, confirmed_at, needs_reconfirm, recomputed, set_by`.

### When the contract's dates change

Editing the effective/expiry date, completing a signature, a change request writing back to the parent, or a
metadata re-read all call `recompute_contract_deadlines`, which re-counts every open obligation (and renewal):

- a date a **person typed** is left alone;
- a **confirmed** date is never overwritten — it is flagged `needs_reconfirm` with the new count shown beside
  it ("Accept new date");
- an unconfirmed computed date simply moves, and its reminder moves with it.

---

## 6. Date state — "does this need a date?" (`obligations/dates.py`)

Worked out on read, never stored:

| State | Meaning | Alarm? |
|---|---|---|
| `dated` | Has a due date (counted, confirmed, or typed) | — |
| `waiting_event` | Counts from an event nobody has logged yet | No |
| `no_fixed_date` | Ongoing duty, "if X happens" duty, or a person cleared the date | No |
| `needs_person` | Code could not count it and a person must | **Yes** |
| `not_read` | Extracted before dates were counted; timing unknown | **Yes** |

**"Needs a date" = needs_person + not_read**, open obligations only. The list, the tiles, the filter and the
assistant all use the same function, so they cannot disagree.

---

## 7. Statuses, completion and repeats

Statuses: `open`, `due_soon` (due within 7 days), `overdue`, `completed`, `cancelled`.

- The daily 08:00 job (and the admin's **Run reminders** button) recompute open/due_soon/overdue for
  obligations with a date on **live** contracts only — a closed, archived or deleted contract's duties are
  no longer tracked, so they stop going overdue and stop emailing.
- **Complete** (`POST /obligations/{id}/complete`): marks it done. If it repeats on a fixed cadence
  (monthly, quarterly, semi-annually, annually) the next occurrence is created automatically, linked to the
  previous one, counted from the series' **first** due date (so 31 Jan monthly gives 28 Feb, 31 Mar, 30 Apr,
  not a drift to the 28th). A cancelled obligation cannot be completed. "Per event" duties do not auto-repeat.

---

## 8. Reminders (`set_reminder`, `send_due_reminders`)

- Each dated, open obligation has exactly **one unsent reminder**, on `max(due − 7 days, today)`. It is
  rebuilt whenever the date changes and removed when the obligation is closed, deleted or loses its date.
- Daily at 08:00 UTC (`send-obligation-reminders`) — or an admin's **Run reminders** button — emails every
  due reminder via Resend.
- **Who gets it:** the obligation's owner if active and still able to open the contract, else the contract
  owner on the same terms, else nobody (left unsent, retried next run).
- **What it says:** obligation type and date only — never the contract wording (it may hold personal data).
  An unconfirmed computed date is labelled "(calculated - not yet confirmed)".
- A reminder is marked sent only after the email is accepted; row locks mean the nightly job and the
  button never send twice.

---

## 9. Did the contract actually get read? (`obligations/extraction_audit.py`)

`extraction_state(db, contract)` reads only `job_run` for the contract's **current** version:

| State | Meaning |
|---|---|
| `done` | Read, obligations exist |
| `none_found` | Read, nothing found — a valid answer, shown with the model's own note |
| `running` | Queued recently or running within its lease |
| `failed` | Tried and never succeeded; a job queued >2 h (lost) or running past its lease (dead) counts |
| `never` | No read for this version and no obligations |
| `stale` | Obligations exist, but from an older version |
| `no_text` | No readable text (a blank scan) — nothing to pay to read |

The reason shown is the job's own plain `failure.reason`, never the raw error (which can contain contract text).

The contract page's **Active** stage row (`workflows/lifecycle_rows.py`) is built from this: "N obligations ·
next due …", "No obligations found", "Extracting obligations", "could not be read" + Retry, "from an earlier
copy" + Re-read.

### The daily audit (07:58 UTC, `extraction_sweep.py`)

- **First run is a baseline:** it records today's existing problems, tells admins once, and does nothing else.
  Those stay visible on the page but are never pushed.
- `never` → may start one read, but only if `OBLIGATION_AUDIT_START_JOBS` is on (default **off**), at most
  6 a day, never past half the day's AI budget, and not while its own last 3 reads in 48 h all failed.
- `failed` (settled for an hour), `no_text`, `stale`, or a none-found read of poor-quality text → the
  owner is notified **once** per contract version (max 10 new notices per person per run); admins get one
  daily digest when something happened.
- It never re-runs a failed job and never replaces a stale contract's obligations. Notices only go to
  people who can open the contract.

---

## 10. The Obligations page (`frontend/src/app/(app)/obligations/`)

- **Tiles:** Open, Due soon, Overdue, **Needs a date**, Completed, Cancelled — from `GET /obligations/summary`,
  over exactly the same set as the list. Clicking a tile filters.
- **Views:** *By request* (obligations grouped under the intake request / contract they came from, with a
  progress bar) and *Calendar* (by due date).
- **Filters:** search (duty, contract, party), status, date state, request.
- **Each obligation shows:** what the contract says (the quote), responsible party, internal owner, timing,
  **how it was counted** (the formula), date status ("confirmed", "calculated - not yet confirmed", "set by
  a person", the reason it has none), what it counts from (incl. a form-vs-text conflict), category, source
  clause, extraction confidence.
- **Actions** (needs edit rights): **Confirm** a computed date, **Accept new date** after an anchor moved,
  **enter the event date** for a duty waiting on an event, **Edit** (party, owner, type, status, date,
  recurrence), **Complete**. Edits carry `expected_updated_at`; if someone else changed it meanwhile the save
  is refused (409) instead of overwriting them.
- Admins have **Run reminders**.

Date wording lives in `deadline.ts` (pure, tested); the alarm decision is the server's `date_state`.

---

## 11. Ask Aegis (`obligations/assistant.py`, `ai/tool_runtime.py`)

- `list_obligations` — reads the same visible set as the page. Each row carries `date_state` and a
  `date_note`; the result adds counts by date state, `unread_contracts` (Active contracts not read, failed,
  stale, no text, or being read), and one `summary` sentence telling the model that **no date ≠ not due** and
  **not read ≠ no obligations**.
- `my_work` — adds an attention item per contract with obligations needing a date and per contract not read.
- `update_obligation` (complete / set due date) — requires the user's confirmation.
- `extract_obligations` — same decision as Retry; refusals come back as `not_started` with a sentence, an
  in-flight read as `already_running`, otherwise `queued`.

---

## 12. Who can do what

- Reading: permission `obligation:read` plus access to the contract (owner/creator, admin, pending approver,
  or a grant; ethical walls apply).
- Changing (edit, confirm, complete, retry): permission `obligation:update` **and** edit rights on the contract.
  Migration `0077_obligation_edit_roles` gave `obligation:update` to `member` and `legal_reviewer`
  (previously admin only), so the person who owns a contract can tick its duties off.
- Run reminders: `admin_panel:access`.
- Reassigning an owner: must be an active user in the org who can open the contract.

Every change writes an audit row (`obligation.updated`, `obligation.completed`,
`obligation.extraction_requested`, `contract.obligations_extracted`, `obligation.reminders_run`) and, where
users see history, a timeline event.

---

## 13. API

| Method | Path | Purpose |
|---|---|---|
| GET | `/obligations` | List (filters: `contract_id`, `status_filter`, `due_within_days`, `date_state`; paged ≤200) |
| GET | `/obligations/summary` | Tile counts by status and date state |
| GET | `/obligations/{id}` | One obligation |
| PATCH | `/obligations/{id}` | Edit / set date / enter event date (`anchor_date`) / `confirm` |
| POST | `/obligations/{id}/complete` | Complete (+ next occurrence if recurring) |
| POST | `/obligations/extract?contract_id=` | Retry / start a read (202) |
| POST | `/obligations/run-reminders` | Admin: recompute statuses and send due reminders now |

Data: tables `obligation` and `obligation_reminder` (`obligations/models.py`).

---

## 14. Known limits (deliberate, marked `ponytail:` in code)

- A first read that wrongly returns an empty list looks the same as a contract with no duties
  (`none_found`); only the model's note and the golden test set can catch it.
- The "fewer than half" re-read guard is a guess; may need to become a setting.
- Date-state filtering and the summary are computed in Python over every visible row — fine to tens of
  thousands of obligations.
- Number words in clauses are recognised up to 99 ("one hundred and twenty" needs its "(120)").
- Reminders are email only, one per obligation (7 days before); no escalation after overdue.
- Reminders that can't be sent (no valid recipient) stay at the front of the queue.
- The daily audit's auto-start of reads is off by default; turning it on spends real AI money.
- The obligation answer keys for measuring extraction quality are still drafts awaiting a lawyer's
  confirmation (`backend/eval/obligations/`), so there is no confirmed accuracy baseline yet.
