"""Prebuilt workflow library, ported from github.com/Letscode82/aegis
(``packages/workflow/src/library.ts``) — 10 pharma-GC governance ladders —
and mapped onto our flow-step schema:

  their HUMAN step            -> our "human_task"  (approver_role, sla_hours)
  their HUMAN @ gc/board rung  -> our "approval"    (delegates to the DoA ladder)
  their HUMAN @ signature_screen -> our "signature"
  their AGENT step             -> our "ai_task"     (agent, team,
                                   escalate_below_confidence, sla_hours)
  their metadataJson.skip_if   -> config.skip_when (field/op/value)

Selection ``criteria`` were added per ladder so the engine picks the right one
by request type/keyword. Seeding is idempotent (by name)."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.workflows import stages
from app.workflows.contract_library import CONTRACT_FLOWS
from app.workflows.models import Workflow


# (kind, name, screenKey, approverRole, slaHours, agentKey, minConfidence, skip_when)
def _h(name, screen, role, sla=None, skip=None):
    return ("HUMAN", name, screen, role, sla, None, None, skip)


def _a(name, role, agent, minconf, sla=None):
    return ("AGENT", name, "agent_review", role, sla, agent, minconf, None)


# Ported verbatim from library.ts (key, name, description, criteria, eval_order, steps)
_LIBRARY = [
    ("nda_fasttrack", "NDA Fast-Track",
     "Mutual/one-way NDAs. The NDA agent reviews against the standard template; only deviations need lawyer attention.",
     {"match_type": "nda"}, 10, [
         _h("Request & Upload", "nda_intake", "requester"),
         _a("AI Template Review", "attorney", "nda-agent", 0.75, 4),
         _h("Legal Sign-off", "legal_review", "attorney", 24),
         _h("E-Signature", "signature_screen", "gc", 48),
     ]),
    ("data_breach", "Data Privacy Incident (DPDP)",
     "Personal-data breach response. The 72-hour notification clock makes the first stages the tightest SLAs in the library.",
     {"match_type": "privacy incident"}, 15, [
         _h("Incident Logging", "breach_intake", "legal_ops", 4),
         _a("AI Severity & Notification Assessment", "legal_ops", "privacy-assessment-agent", 0.85, 4),
         _h("Containment & Legal Position", "legal_review", "attorney", 24),
         _h("Regulator / Data-Principal Notification", "notification_dispatch", "gc", 36),
     ]),
    ("vendor_onboarding", "Vendor / Counterparty Due Diligence",
     "Third-party onboarding: compliance runs sanctions/debarment checks in its screening tool and clears the vendor.",
     {"match_keyword": "vendor"}, 20, [
         _h("Vendor Details & Documents", "vendor_intake", "requester"),
         _h("Compliance Clearance", "compliance_review", "legal_ops", 72),
         _h("Contract Terms Approval", "legal_review", "attorney", 72),
     ]),
    ("patent_litigation", "Patent / ANDA Litigation (Para IV)",
     "Hatch-Waxman: the 45-day statutory window to sue after a Para IV notice makes early stages hard-SLA'd. Settlements require antitrust review before GC sign-off.",
     {"match_keyword": "litigation"}, 25, [
         _h("Matter Intake & Docketing", "litigation_intake", "paralegal", 24),
         _a("AI Case Summary & Deadline Extraction", "attorney", "litigation-agent", 0.7, 8),
         _h("IP Counsel Assessment", "ip_assessment", "attorney", 120),
         _h("Outside Counsel Engagement", "counsel_engagement", "attorney", 168,
            {"field": "handled_inhouse", "op": "eq", "value": True}),
         _h("Strategy & Budget Approval", "gc_approval", "gc", 120),
         _h("Settlement Antitrust Review", "antitrust_review", "attorney", 168,
            {"field": "settlement_proposed", "op": "eq", "value": False}),
         _h("GC / Board Sign-off", "board_signoff", "gc", 120),
     ]),
    ("legal_notice", "Legal Notice Response",
     "Statutory / demand notices with hard reply deadlines. The Notice agent extracts every deadline with its source cited; counsel finalizes.",
     {"match_keyword": "notice"}, 30, [
         _h("Notice Logging", "notice_intake", "legal_ops", 8),
         _a("AI Deadline & Claim Extraction", "attorney", "notice-mgmt-agent", 0.75, 4),
         _h("Response Drafting", "response_draft", "attorney", 72),
         _h("GC Approval & Dispatch", "gc_approval", "gc", 48),
     ]),
    ("regulatory_response", "Regulatory Action Response",
     "USFDA 483 / warning letters, NPPA-DPCO pricing notices, state drug-controller actions. Cross-functional with Quality/Regulatory Affairs.",
     {"match_keyword": "regulatory"}, 35, [
         _h("Action Logging & Classification", "regulatory_intake", "legal_ops", 8),
         _h("Cross-functional Assessment", "cfa_review", "legal_ops", 72),
         _h("Legal Position & Draft Response", "legal_review", "attorney", 120),
         _h("GC Approval", "gc_approval", "gc", 48),
         _h("Board / Disclosure Review", "board_signoff", "legal_ops", 48,
            {"field": "material", "op": "eq", "value": False}),
     ]),
    ("compliance_investigation", "Compliance Investigation",
     "Whistleblower / UCPMP / anti-bribery matters. Confidential track with mandatory closure report.",
     {"match_keyword": "investigation"}, 40, [
         _h("Complaint Triage", "investigation_intake", "legal_ops", 48),
         _h("Investigation Plan Approval", "investigation_plan", "gc", 72),
         _h("Fact-finding & Interviews", "investigation_work", "attorney", 336),
         _h("Findings & Recommendation", "findings_review", "legal_ops", 120),
         _h("GC / Audit Committee Closure", "board_signoff", "gc", 120),
     ]),
    ("employment_matter", "Employment / POSH Matter",
     "Disciplinary, separation and POSH-committee matters with statutory timelines.",
     {"match_keyword": "employment"}, 45, [
         _h("Matter Intake", "hr_intake", "requester", 48),
         _h("Legal Assessment", "legal_review", "attorney", 96),
         _h("Committee / HR Head Decision", "committee_review", "legal_ops", 168),
         _h("GC Sign-off", "gc_approval", "gc", 72),
     ]),
    ("board_approval", "Board / Secretarial Approval",
     "POAs, authorised-signatory changes, disclosures and resolutions.",
     {"match_keyword": "board"}, 50, [
         _h("Request & Draft Resolution", "secretarial_intake", "legal_ops", 72),
         _h("Legal Vetting", "legal_review", "attorney", 72),
         _h("CS / Board Approval", "board_signoff", "gc", 168),
     ]),
    # Filed from Ask Aegis after it has answered (type "Legal Question — General"):
    # a lawyer takes it from the AI's preliminary answer. No drafting step — a
    # question that fell through to the Contract Approval Ladder below got a
    # contract shell drafted for it.
    ("general_legal_question", "General Legal Question",
     "A legal question sent to Legal from Ask Aegis or the intake form: a lawyer reviews it and any preliminary answer, then replies.",
     {"match_keyword": "legal question — general"}, 90, [
         _h("Answer the question", "legal_review", "attorney", 48),
     ]),
    ("clm_contract_approval", "Contract Approval Ladder",
     "Commercial contracts: supply, distribution, licensing, services. Default for any contract.",
     {}, 100, [
         _h("Draft & Submit", "contract_draft", "requester"),
         _a("AI Risk Review", "attorney", "contract-review-agent", 0.8, 8),
         _h("Legal Review", "legal_review", "attorney", 48),
         _h("Finance Review", "finance_review", "finance", 48,
            {"field": "contract_value", "op": "lt", "value": 10000}),
         _h("GC Approval", "gc_approval", "gc", 72),
         _h("Counter-signature", "signature_screen", "gc", 72),
     ]),
]

# gc/board human rungs become real "approval" steps (delegate to the DoA engine).
_APPROVAL_SCREENS = {"gc_approval", "board_signoff"}
# The contract-producing intake steps become a real clm_draft so the agent
# actually drafts the document and the rest of the ladder acts on that contract
# (rather than a human "upload" that leaves the approval/signature steps no-ops).
_DRAFT_SCREENS = {"contract_draft", "nda_intake", "vendor_intake"}


# The library's role words → the default team (intake/teams.DEFAULT_TEAMS) a
# step names. Only used to write the library; a loaded workflow stores the
# org's real team id (seed_builtin_flows) and the engine never sees these words.
_ROLE_TEAM = {"attorney": "legal_counsel", "paralegal": "paralegals", "gc": "executive",
              "legal_ops": "compliance", "finance": "finance"}


def _who(role):
    """A step's team key, or the requester."""
    if role == "requester":
        return {"assign_by": "The requester"}
    return {"team": _ROLE_TEAM.get(role)}


def _to_steps(raw):
    out = []
    for (kind, name, screen, role, sla, agent, minconf, skip) in raw:
        if screen == "signature_screen":
            t, cfg = "signature", {**_who(role), "sla_hours": sla}
        elif screen in _DRAFT_SCREENS:
            t, cfg = "clm_draft", {"mode": "template"}
        elif kind == "AGENT":
            t, cfg = "ai_task", {"agent": agent, "sla_hours": sla, **_who(role),
                                 "escalate_below_confidence": minconf}
        elif screen in _APPROVAL_SCREENS:
            t, cfg = "approval", {**_who(role), "sla_hours": sla}
        else:
            t, cfg = "human_task", {**_who(role), "sla_hours": sla}
        if skip:
            cfg["skip_when"] = skip
        cfg = {k: v for k, v in cfg.items() if v is not None}
        step = {"id": str(uuid.uuid4()), "type": t, "name": name, "config": cfg}
        if screen.endswith("_intake") and t != "clm_draft":
            step["stage"] = "intake"  # logging / docketing the matter as it arrives
        out.append(step)
    return out


BUILTIN_FLOWS = [
    {"name": name, "description": desc, "eval_order": order, "criteria": crit, "steps": stages.infer(_to_steps(raw))}
    for (_key, name, desc, crit, order, raw) in _LIBRARY
]


# Master Services Agreement — the full lifecycle from the workflow-designer
# reference (screen-06): a draft, sequential legal review, a conditional parallel
# Quality + Privacy review, counterparty negotiation, then a conditional finance
# approval of the negotiated terms, signature, and automated activation.
# (Negotiation is part of Review, so it comes before any approval.) Uses the richer step schema
# (outcomes / instructions / parallel / cond) directly rather than the _h/_a
# tuple helpers, which predate those fields.
def _msa(type_, name, team, assign_by, sla, outcomes, instructions, parallel=False, cond=None):
    cfg = {"sla_hours": sla, "outcomes": outcomes, "instructions": instructions}
    if team:
        cfg["team"] = team
    if assign_by:
        cfg["assign_by"] = assign_by
    step = {"id": str(uuid.uuid4()), "type": type_, "name": name,
            "config": {k: v for k, v in cfg.items() if v is not None}}
    if parallel:
        step["parallel"] = True
    if cond:
        step["cond"] = cond
    return step


_LOADED = "Auto — least-loaded in team"
_HEAD = "Auto — team head"
_SPECIFIC = "Specific person"
_ANY = "Any one member"
_MSA_STEPS = [
    _msa("clm_draft", "Prepare draft", "legal_counsel", _LOADED, 24, ["complete"], "Draft from the MSA template."),
    _msa("human_task", "Legal review", "legal_counsel", _LOADED, 48, ["approve", "request_changes", "need_info", "escalate"], "Review scope, liability and IP against the playbook."),
    _msa("human_task", "Quality review", "compliance", _HEAD, 48, ["approve", "request_changes"], "Confirm GxP obligations.", cond={"field": "gxp", "op": "eq", "value": "true"}),
    _msa("human_task", "Privacy review", "compliance", _HEAD, 48, ["approve", "request_changes"], "Check data-processing terms.", parallel=True, cond={"field": "personal_data", "op": "eq", "value": "true"}),
    _msa("counterparty", "Counterparty negotiation", None, _SPECIFIC, 120, ["approve", "request_changes"], "Exchange redlines with the counterparty until both sides agree."),
    _msa("approval", "Finance approval", "finance", _ANY, 24, ["approve", "reject", "escalate"], "Approve the contract value.", cond={"field": "contract_value", "op": "gte", "value": 10000}),
    _msa("signature", "Internal signature", "legal_counsel", _SPECIFIC, 24, ["sign", "decline"], "Sign the executed agreement."),
    _msa("ai_task", stages.ACTIVATE_STEP_NAME, None, _LOADED, 0, [], stages.ACTIVATE_STEP_TEXT),
]

# NDA Fast-Track is the NDA workflow for the urgent case: our template, needed
# within 7 days. Needed later (or no date) goes to "NDA — standard" / "— one-way".
# The other library workflows serve email and chat requests (no agreement type).
for _spec in BUILTIN_FLOWS:
    if _spec["name"] == "NDA Fast-Track":
        _spec["used_for"] = [{"form": "new_agreement", "agreement_type": "NDA"}]
        _spec["conditions"] = [{"field": "paper", "op": "is", "value": "Our template"},
                               {"field": "needed_by", "op": "within_days", "value": 7}]

# Legal questions (the intake form, Ask Aegis) always get the General Legal
# Question workflow — pinned by request type, not guessed. Litigation-classified
# questions are the exception; see workflows.service._used_for_rank.
for _spec in BUILTIN_FLOWS:
    if _spec["name"] == "General Legal Question":
        _spec["used_for"] = [{"type_label": "Legal Question — General"}]

# "Ask Legal" on a notice files a request of this type; pinned like the General Legal
# Question flow, and (see workflows.service._used_for_rank) not yielded to litigation.
BUILTIN_FLOWS.append({
    "name": "Litigation Support",
    "description": "A lawyer helps with a legal notice: advice, a drafted reply or counsel briefed, then back to the notice owner.",
    "eval_order": 88,
    "criteria": {},
    "used_for": [{"type_label": "Litigation Support"}],
    "steps": stages.infer([
        _msa("human_task", "Assign a lawyer", "legal_counsel", _HEAD, 8, ["complete"], "Pick the lawyer who will handle this notice."),
        _msa("human_task", "Prepare the answer", "legal_counsel", _LOADED, 48, ["complete"],
             "Advise, draft the reply or brief counsel, as the request asks. The notice text, what Aegis read, the court record and the deadlines are in this request."),
        _msa("human_task", "Review", "legal_counsel", _HEAD, 24, ["approve", "request_changes"], "Check the answer before it goes back."),
        {"id": str(uuid.uuid4()), "type": "notify", "name": "Back to the case",
         "config": {"message": "The answer goes back to the notice owner."}},
    ]),
})


# Notice workflows (spec 018 A2.3): a notice pins a copy of these steps and its tracker works out each step
# from the notice's own facts. A "system step" is an ai_task whose config.notice_step names what completes it.
def _sys(key, name):
    return {"id": str(uuid.uuid4()), "type": "ai_task", "name": name, "config": {"notice_step": key}}


def _notice_task(type_, name, sla, text):
    assign = _HEAD if type_ == "approval" else "The notice owner"
    # paper_only: with no paper notice (a court-found case) there is nothing to do, so the tracker skips it
    return {"id": str(uuid.uuid4()), "type": type_, "name": name,
            "config": {"assign_by": assign, "sla_hours": sla, "instructions": text, "paper_only": True}}


def _event_task(type_, name, text, **cfg):
    """A task or approval for an event (not paper-bound); `cfg` adds due_days / sla_hours / options / when_risk."""
    assign = _HEAD if type_ == "approval" else "The notice owner"
    return {"id": str(uuid.uuid4()), "type": type_, "name": name,
            "config": {"assign_by": assign, "instructions": text, **cfg}}


def _decision(name, sla, text, options):
    step = _notice_task("human_task", name, sla, text)
    step["config"]["options"] = options
    return step


_NOTICE_OPENING = [("received", "Received"), ("ai_read", "AI reads"), ("check_details", "Check details"),
                   ("assign", "Assign"), ("acknowledge", "Acknowledge")]
BUILTIN_FLOWS.append({
    "name": "Notice — filed against us",
    "description": "A notice or case filed against us: read, checked, assigned and acknowledged, then the reply is "
                   "decided, approved by the team head and filed. Hearings follow in the case file once the court has it.",
    "eval_order": 60, "criteria": {"trigger": "opened"}, "used_for": [{"form": "notice", "agreement_type": "them"}],
    "steps": stages.infer([
        *[_sys(k, n) for k, n in _NOTICE_OPENING], _sys("paper_notice", "Paper notice"),
        _decision("Decide response", 48, "Decide how to respond, then draft the reply with the notice, the court record and the deadlines in front of you.",
                  ["Reply", "Settle", "No reply"]),
        _notice_task("approval", "Approve response", 24, "Check the reply before it goes out."),
        _sys("response_recorded", "File / send reply"),
        # A new case against us (D7): counsel is engaged within about 3 days (72 h after the step before), and a
        # high-risk case has its strategy approved. Not paper_only (D7): a case found in the court record gets them too.
        _event_task("human_task", "Engage counsel", "Engage counsel for this case and note who was engaged.", sla_hours=72),
        _event_task("approval", "Approve strategy", "Approve the strategy for a high-risk case.", when_risk=["high"]),
    ]),
})
BUILTIN_FLOWS.append({
    "name": "Notice — filed by us",
    "description": "A notice or case we start: recorded and checked, the notice prepared, approved by the team "
                   "head and sent, then their reply.",
    "eval_order": 61, "criteria": {"trigger": "opened"}, "used_for": [{"form": "notice", "agreement_type": "us"}],
    "steps": stages.infer([
        _sys("received", "Recorded"), *[_sys(k, n) for k, n in _NOTICE_OPENING[1:]],
        _notice_task("human_task", "Prepare notice", 48, "Prepare the notice we are sending."),
        _notice_task("approval", "Approve notice", 24, "Check the notice before it is sent."),
        _sys("notice_sent", "Send notice"), _sys("response_recorded", "Their reply"),
    ]),
})


def _event_flow(name, description, order, trigger, steps, **criteria):
    BUILTIN_FLOWS.append({
        "name": name, "description": description, "eval_order": order,
        "criteria": {"trigger": trigger, **criteria}, "used_for": [{"form": "notice", "agreement_type": None}],
        "steps": stages.infer(steps)})


# Notice workflows that start on an event in the case (A5.14). Due days are starting points the admin edits;
# Aegis does not work out limitation periods.
_event_flow("Hearing coming up", "A week before a hearing: the lawyer briefs counsel and gets the papers ready.", 62,
            "hearing_upcoming", [_event_task("human_task", "Brief counsel and ready the papers",
                                             "Brief counsel and have the papers ready for the hearing.", due_days=-3)],
            trigger_days=7)
_event_flow("Order gives a direction", "The court's order states a deadline: confirm it and act on the order.", 63,
            "order_direction", [_event_task("human_task", "Confirm the deadline and act on the order",
                                            "Check the deadline the order gives and do what it asks.", due_days=0)])
_event_flow("Ruling against us", "A ruling went against us (or partly): decide whether to appeal, and have it approved.",
            64, "ruling_against", [
                _event_task("human_task", "Decide: appeal or accept",
                            "Decide how to answer the ruling. Check the limitation period for that court before the "
                            "time to appeal runs out.", options=["Appeal", "Accept", "Seek review"], due_days=20),
                _event_task("approval", "Approve the decision", "Approve the decision on the ruling.",
                            when_risk=["high", "medium"])])
_event_flow("Settlement offer", "A settlement offer arrived: assess it and have the answer approved.", 65,
            "settlement_offer", [
                _event_task("human_task", "Assess the offer", "Weigh the offer and record what we do with it.",
                            options=["Accept", "Reject", "Counter"], due_days=7),
                _event_task("approval", "Approve", "Approve the answer to the offer.")])

BUILTIN_FLOWS.append({
    "name": "Master Services Agreement",
    "description": "Full MSA lifecycle — draft, legal review, a conditional parallel Quality + Privacy review, counterparty negotiation, Finance approval of the agreed terms, signature, and automated activation.",
    "eval_order": 12,
    "criteria": {"match_type": "msa"},
    "used_for": [{"form": "new_agreement", "agreement_type": "Services (MSA)"}],
    "conditions": [{"field": "value", "op": "under", "value": 5000000.0, "currency": "INR"}],
    "steps": stages.infer(_MSA_STEPS),
})

# One or more workflows for every agreement type on the request forms.
BUILTIN_FLOWS.extend(CONTRACT_FLOWS)


# Trademark clearance & filing - the 8-step RACI (requisition, searches, TM Legal
# review, decision, escalation, filing preparation, filing). Selected by the
# marker the trademark wizard sets on the request's answers (never by free text),
# so no other request can be matched; eval_order 5 only decides between flows that
# carry that marker. Team keys (lte, tm_legal, tm_head) resolve to Intake Teams.
_REQUESTER = "The requester"
_TM_ESCALATED = {"field": "tm_escalate", "op": "eq", "value": True}
_TM_NOT_REJECTED = {"field": "tm_decision", "op": "ne", "value": "reject"}


def _tm_review_step():
    step = _msa(
        "human_task", "TM Legal review", "tm_legal", _LOADED, 72, ["approve", "request_changes"],
        "Validate the search report and risk mapping, or send the case back to the LTE with comments.",
    )
    step["config"]["return_to"] = 1  # back to "Detailed search & risk mapping"
    return step


_TM_STEPS = [
    _msa("human_task", "Requisition & preliminary search", None, _REQUESTER, 48, ["complete"],
         "Confirm the requisition and run the preliminary similarity search from the case's Searches tab."),
    _msa("human_task", "Detailed search & risk mapping", "lte", _HEAD, 120, ["complete"],
         "Run the detailed search, rate the overall risk on it and export the Excel report. Attach any Registry, "
         "Mike Legal or WIPO report to the request's documents."),
    _tm_review_step(),
    _msa("human_task", "Final decision", "tm_legal", _LOADED, 48, ["complete"],
         "Record Proceed, Conditional or Reject on the Decision tab, then complete this step. Tick Escalate to "
         "send the case to the TM Head / GC."),
    _msa("human_task", "Escalation (TM Head / GC)", "tm_head", _HEAD, 72, ["complete"],
         "Review the escalated case and record the final decision - confirm or override - on the Decision tab.",
         cond=_TM_ESCALATED),
    _msa("human_task", "Filing preparation", "lte", _HEAD, 120, ["complete"],
         "Prepare the filing documents, class details and specifications and attach them to the request.",
         cond=_TM_NOT_REJECTED),
    _msa("human_task", "Filing & docketing", "lte", _HEAD, 168, ["complete"],
         "Record the application number, form (TM-A), portal reference, docket number and filing date on the "
         "Filing tab, then complete this step.",
         cond=_TM_NOT_REJECTED),
]

# Where each step sits in the lifecycle view (steps must follow the lifecycle order).
for _step, _stage in zip(_TM_STEPS, ("intake", "review", "review", "approval", "approval", "active", "active")):
    _step["stage"] = _stage

BUILTIN_FLOWS.append({
    "name": "Trademark Clearance & Filing",
    "description": "Trademark requisition through clearance and filing: preliminary and detailed search, TM Legal "
                   "review, final decision, escalation to the TM Head / GC, filing preparation and filing.",
    "eval_order": 5,
    "criteria": {"field": "tm_clearance", "op": "eq", "value": True},
    "steps": stages.infer(_TM_STEPS),
})


# Response to an examination report or an opposition, opened each time the LTE logs one on a filed mark
# (see TrademarkClearanceService.open_response). LTE Lead accountable, TM Legal SPOC coordinating; the
# TM Head and the Business are told by notification, so they have no step. Chosen by its own marker,
# like the clearance flow, so it can run any number of times for one mark. "Team head" is the engine's
# stand-in for a lead / single point of contact: the team's earliest active member.
_TM_RESPONSE_STEPS = [
    _msa("human_task", "Decide response approach", "lte", _HEAD, 48, ["complete"],
         "As LTE Lead, decide whether the response goes through external counsel or in-house, and confirm the "
         "date it is due."),
    _msa("human_task", "Coordinate the response", "tm_legal", _HEAD, 120, ["complete"],
         "As TM Legal SPOC, coordinate the response with external counsel or in-house and attach what is needed."),
    _msa("human_task", "Record and file the response", "lte", _HEAD, 72, ["complete"],
         "Attach the filed response and the office's acknowledgement, add the filing reference on the case's "
         "Filing tab, then complete this step."),
]
for _step, _stage in zip(_TM_RESPONSE_STEPS, ("review", "review", "active")):
    _step["stage"] = _stage

BUILTIN_FLOWS.append({
    "name": "Trademark Examination / Opposition Response",
    "description": "Response to an examination report or an opposition on a filed trademark: the LTE Lead decides "
                   "the approach, the TM Legal SPOC coordinates it, and the response is recorded and filed.",
    "eval_order": 6,
    "criteria": {"field": "tm_response", "op": "eq", "value": True},
    "steps": stages.infer(_TM_RESPONSE_STEPS),
})


def seed_builtin_flows(db: Session, *, org_id: str, actor_id: str | None = None) -> int:
    """Idempotent: create any builtin flow (by name) that this org is missing."""
    from app.intake.models import IntakeTeam
    from app.intake.teams import ensure_default_teams

    have = set(db.scalars(select(Workflow.name).where(Workflow.org_id == org_id, Workflow.is_builtin.is_(True))).all())
    if all(spec["name"] in have for spec in BUILTIN_FLOWS):
        return 0
    # Steps name a default team by key; store this org's real team id instead.
    ensure_default_teams(db, org_id=org_id, actor_user_id=actor_id)
    team_ids = {t.key: t.id for t in db.scalars(select(IntakeTeam).where(IntakeTeam.org_id == org_id)).all()}
    added = 0
    for spec in BUILTIN_FLOWS:
        if spec["name"] in have:
            continue
        steps = []
        for st in spec["steps"]:
            cfg = dict(st.get("config") or {})
            key = cfg.pop("team", None)
            if key and team_ids.get(key):
                cfg["team_id"] = team_ids[key]
            steps.append({**st, "id": str(uuid.uuid4()), "config": cfg})
        criteria = dict(spec["criteria"])
        if spec.get("used_for"):
            criteria["used_for"] = [dict(u) for u in spec["used_for"]]
            criteria["conditions"] = [dict(c) for c in spec.get("conditions", [])]
        db.add(Workflow(
            id=str(uuid.uuid4()), org_id=org_id, created_by_user_id=actor_id,
            name=spec["name"], description=spec["description"], enabled=True, is_builtin=True,
            eval_order=spec["eval_order"], version=1, criteria=criteria, steps=steps,
        ))
        added += 1
    if added:
        db.commit()
    return added
