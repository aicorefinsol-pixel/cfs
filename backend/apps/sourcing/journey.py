"""The guided journey of a lead (Dec 2026): ONE read model that tells an employee WHAT TO DO NEXT,
WHO is responsible, HOW MUCH TIME is left and WHAT HAPPENS NEXT, for each workflow
(INS_V2, RM_FIRST, OPS_REQUEST, Loan P4).

It adds no business rule and no clock. Every step is a view of something that already exists:
  * a step with an `sla_stage` shows the real LeadStageSla row
    (sla_services.describe: started_at, due_at, seconds_remaining, state, responsible, reason).
    Nothing is calculated or restarted here;
  * a step WITHOUT an `sla_stage` has no clock in sla_services.CATALOGUE. It is marked
    `sla_defined: False` (a configuration gap for review) and carries no countdown and no
    invented duration;
  * who may act comes from the existing abilities
    (workspace.abilities / lead_block / loan_flow.snapshot).
    The backend action endpoints stay the only authority.

No Warning/Critical percentage is produced. sla_services.describe() reports RUNNING / OVERDUE
from the stored due_at; for WORKING, WORKDAYS and SAMEDAY clocks the window includes time that
does not count (nights, Saturdays, holidays), so "share of the window left" would mislead.
Until a calendar-aware remaining-progress calculation exists and is verified, only the server's
own state is shown: ON_TRACK (still within due_at) or OVERDUE.
"""

from . import stages
from .models import OPEN_STATUSES, SlaStage, SourcingStatus

DEPARTMENT_NAMES = {
    "INS": "Insurance",
    "OPS": "Operations",
    "RM": "Relationship Management",
    "LOAN": "Loan",
}
"""ON_TRACK (still within the stored due_at) / OVERDUE for an open clock;
None for a finished or absent one."""
_CLOSED = {SourcingStatus.NOT_INTERESTED, SourcingStatus.FAILED, SourcingStatus.CANCELLED}


def level_of(sla: dict | None) -> str | None:
    """ON_TRACK (still within the stored due_at) / OVERDUE for an open clock;
    None for a finished or absent one."""
    if sla is None or sla["completed_at"]:
        return None
    return "OVERDUE" if sla["state"] == "OVERDUE" else "ON_TRACK"


def _emp(e):
    return None if e is None else {"id": e.pk, "full_name": e.full_name}


# A clock stopped on purpose (Not Interested, KYC skipped, restarted)
# is no longer an obligation
class _Ctx:
    def __init__(self, p, base, ab, slas):
        self.p, self.base, self.ab = p, base, ab
        self.by_stage: dict[str, dict] = {}
        for s in slas:  # later cycles win; every cycle stays on `lead.slas`
            self.by_stage[s["stage"]] = s
        # A clock stopped on purpose (Not Interested, KYC skipped, restarted)
        # is no longer an obligation.
        self.open = {
            k for k, s in self.by_stage.items() if not s["completed_at"] and not s.get("stopped_at")
        }
        self.payment = None
        self.quotations = []
        # Visual milestones: these internal stages share one milestone on screen.
        # Codes, transitions and history are untouched.
        self.proposals = []
        self.loan = None

    def has(self, stage) -> bool:
        return stage in self.open


# States a step can be forced into by authoritative backend data
# (a proposal's response, a conditional Loan step).

# Visual milestones: these internal stages share one milestone on screen.
# Codes, transitions and history are untouched.
GROUPS = {
    "CONTACT_PENDING": ("contact", "Contact"),
    "CONTACTED": ("contact", "Contact"),
    "DOCS_PENDING": ("documents", "Documents"),
    "DOCS_RECEIVED": ("documents", "Documents"),
}
# States a step can be forced into by authoritative backend data
# (a proposal's response, a conditional Loan step).
FORCED = ("done", "waiting", "available", "locked", "not_applicable", "not_triggered", "skipped")


def _step(
    key,
    title,
    dept,
    *,
    sla=None,
    action=None,
    able=None,
    current=None,
    instruction="",
    done_only=False,
    force=None,
    group=None,
):
    assert force is None or force in FORCED
    return {
        "key": key,
        "title": title,
        "dept": dept,
        "sla": sla,
        "action": action,
        "able": able,
        "current": current,
        "instruction": instruction,
        "done_only": done_only,
        "force": force,
        "group": group,
    }


# --- the four workflows ------------------------------------------------------------------------


def _insurance(c: _Ctx):
    S = SlaStage
    pending = any(q["decision"] == "PENDING" for q in c.quotations)
    paid = bool(c.payment and c.payment.get("status") == "PAID")
    return [
        _step(
            "received",
            "Lead received",
            "INS",
            done_only=True,
            instruction="The lead reached the Insurance queue.",
        ),
        _step(
            "contact",
            "Contact the client",
            "INS",
            sla=S.INS_FIRST_TOUCH,
            action="log_call",
            able=c.base["can_work"],
            current=c.has(S.INS_FIRST_TOUCH),
            instruction="Call the client and log the call. The quotation clock starts when you do.",
        ),
        _step(
            "quotation",
            "Prepare the quotation",
            "INS",
            sla=S.INS_QUOTATION,
            action="ins_quotation",
            able=c.ab["can_prepare_quotation"],
            current=c.has(S.INS_QUOTATION),
            instruction=(
                "Prepare and record the quotation "
                "(a revision opens a fresh clock; the old one stays on record)."
            ),
        ),
        _step(
            "decision",
            "Record the client's decision",
            "INS",
            action="ins_decision",
            able=c.ab["can_decide_quotation"],
            current=pending and not c.has(S.INS_QUOTATION),
            instruction="Record whether the client accepted, wants a revision or declined.",
        ),
        _step(
            "payment_link",
            "Share the payment link",
            "INS",
            sla=S.INS_PAYMENT_LINK,
            action="ins_payment_link",
            able=c.ab["can_share_payment_link"],
            current=c.has(S.INS_PAYMENT_LINK),
            instruction="Share the payment link with the client and record it.",
        ),
        _step(
            "payment",
            "Confirm the payment",
            "INS",
            sla=S.INS_PAYMENT_CONFIRM,
            action="ins_payment",
            able=c.ab["can_confirm_payment"],
            current=c.has(S.INS_PAYMENT_CONFIRM),
            instruction="Record whether the client paid, with the payment reference.",
        ),
        _step(
            "policy",
            "Issue the policy and complete",
            "INS",
            action="evidence",
            able=c.base["can_submit_evidence"],
            current=paid and c.p.status in OPEN_STATUSES,
            instruction=(
                "Record the issued policy and its evidence. "
                "The client and policy are created from it."
            ),
        ),
    ]


def _rm_first(c: _Ctx):
    """One step per sellable product, driven by the product's own proposal
    (never by 'any proposal exists'):
    not proposed -> Propose (current while nothing awaits an answer);
    PENDING -> record the answer (current);
    CALLBACK -> waiting (the answer can still be recorded);
    INTERESTED -> done, Operations request opened;
    NOT_INTERESTED -> done. A product already proposed is never offered again
    (the backend also refuses it)."""
    from .rm_flow import SELLABLE

    S = SlaStage
    names = {"SIP": "SIP", "LUMPSUM": "Lumpsum"}
    contact_open = c.has(S.RM_FIRST_CONTACT)
    is_open = c.p.status in OPEN_STATUSES
    by_product = {x["product"]: x for x in c.proposals}
    awaiting = any(x["response"] == "PENDING" for x in c.proposals)
    own = str(c.p.product)
    order = ([own] if own in [str(x) for x in SELLABLE] else []) + [
        str(x) for x in SELLABLE if str(x) != own
    ]
    specs = [
        _step(
            "received",
            "Lead received by the RM",
            "RM",
            done_only=True,
            instruction="The lead was assigned to you for client qualification.",
        ),
        _step(
            "contact",
            "Contact the client",
            "RM",
            sla=S.RM_FIRST_CONTACT,
            action="log_call",
            able=c.base["can_work"],
            current=contact_open,
            instruction="Call the client and log the call.",
        ),
    ]
    ready_for_product = is_open and not contact_open and not by_product
    pp = getattr(c.p, "selected_product", "") or ""
    specs.append(
        _step(
            "goal_planning",
            "Goal Planning (optional)",
            "RM",
            sla=S.RM_PRODUCT_SELECTION,
            action="rm_goal_planning",
            able=c.ab.get("can_goal_plan", False),
            current=False,
            force=("done" if getattr(c.p, "goal_planning_at", None) else "available")
            if ready_for_product or getattr(c.p, "goal_planning_at", None)
            else "locked",
            instruction=(
                "Save Goal Planning on this stage. It restarts the stage clock "
                "and keeps the lead here: choose a product to move on."
            ),
        )
    )
    specs.append(
        _step(
            "select_product",
            "Select the product",
            "RM",
            action="rm_select_product",
            able=c.ab.get("can_select_product", False),
            current=bool(ready_for_product and getattr(c.p, "goal_planning_at", None) and not pp),
            force=("done" if pp else ("available" if ready_for_product else "locked")),
            instruction=(
                "Choose SIP, Lumpsum, Loan or Insurance. "
                "The next stage stays blocked until a product is selected."
            ),
        )
    )
    requests = []
    for prod in order:
        name, pr = names.get(prod, prod), by_product.get(prod)
        if pr is None:
            ready = is_open and not contact_open
            cur = ready and not awaiting
            specs.append(
                _step(
                    f"product_{prod}",
                    f"Propose {name}",
                    "RM",
                    action="rm_propose",
                    able=c.ab["can_propose"],
                    current=cur,
                    force=None if cur else ("available" if ready else "locked"),
                    instruction=(
                        f"Propose {name} to the client if it suits them. "
                        "A product already proposed is not offered again."
                    ),
                )
            )
        elif pr["response"] == "PENDING":
            specs.append(
                _step(
                    f"product_{prod}",
                    f"{name}: record the client's response",
                    "RM",
                    action=f"rm_respond_{prod}",
                    able=c.ab["can_respond"],
                    current=not contact_open and is_open,
                    instruction=(
                        "Record interested, call back (with a follow-up time) or not interested."
                    ),
                )
            )
        elif pr["response"] == "CALLBACK":
            specs.append(
                _step(
                    f"product_{prod}",
                    f"{name}: client asked for a call back",
                    "RM",
                    action=f"rm_respond_{prod}",
                    able=c.ab["can_respond"],
                    current=False,
                    force="waiting",
                    instruction=(
                        "A follow-up is scheduled. "
                        "Record the client's answer when you speak to them."
                    ),
                )
            )
        elif pr["response"] == "INTERESTED":
            req = pr.get("request")
            if req:
                requests.append(req["lead_no"])
            specs.append(
                _step(
                    f"product_{prod}",
                    f"{name}: client interested",
                    "RM",
                    current=False,
                    force="done",
                    instruction=f"Operations request {req['lead_no']} is open."
                    if req
                    else "The client is interested.",
                )
            )
        else:
            specs.append(
                _step(
                    f"product_{prod}",
                    f"{name}: client not interested",
                    "RM",
                    current=False,
                    force="done",
                    instruction=pr.get("objection")
                    or "The client is not interested in this product.",
                )
            )
    specs.append(
        _step(
            "handover",
            "Operations request created",
            "OPS",
            current=False,
            force="done" if requests else "locked",
            instruction=(
                f"Operations is working {', '.join(requests)}; follow it from the lead."
                if requests
                else (
                    "When the client is interested, the system opens the linked Operations request."
                )
            ),
        )
    )
    return specs


def _ops(c: _Ctx):
    S = SlaStage
    return [
        _step(
            "received",
            "Request received",
            "OPS",
            done_only=True,
            instruction="The RM recorded the client's interest; Operations received this request.",
        ),
        _step(
            "kyc",
            "KYC status",
            "OPS",
            action="ops_kyc",
            able=c.ab.get("can_record_kyc", False),
            current=c.has(S.OPS_DOC_COLLECTION) and not getattr(c.p, "kyc_status", ""),
            force="done" if getattr(c.p, "kyc_status", "") else None,
            instruction=(
                "Is the client's KYC already done? "
                "YES skips document collection; NO makes it mandatory."
            ),
        ),
        _step(
            "documents",
            "Collect the required documents",
            "OPS",
            sla=S.OPS_DOC_COLLECTION,
            action="ops_documents",
            able=c.ab["can_complete_documents"],
            current=c.has(S.OPS_DOC_COLLECTION) and getattr(c.p, "kyc_status", "") == "NO",
            force="skipped"
            if getattr(c.p, "kyc_status", "") == "YES"
            else ("locked" if not getattr(c.p, "kyc_status", "") else None),
            instruction="Collect the documents (or use Collect From RM), then mark them collected.",
        ),
        _step(
            "onboard",
            "Complete client onboarding",
            "OPS",
            action="ops_onboard",
            able=c.ab["can_onboard"],
            current=c.p.stage in ("DOCS_COLLECTED", "KYC_DONE") and c.p.status in OPEN_STATUSES,
            instruction="Complete the client's onboarding.",
        ),
        _step(
            "purchase_link",
            "Share the purchase link",
            "OPS",
            sla=S.OPS_PURCHASE_LINK,
            action="ops_purchase_link",
            able=c.ab["can_share_purchase_link"],
            current=c.has(S.OPS_PURCHASE_LINK),
            instruction="Share the purchase link with the client and record it.",
        ),
        _step(
            "outcome",
            "Record the purchase outcome",
            "OPS",
            sla=S.OPS_PURCHASE_OUTCOME,
            action="ops_outcome",
            able=c.ab["can_record_outcome"],
            current=c.has(S.OPS_PURCHASE_OUTCOME),
            instruction="Record whether the purchase succeeded, with the evidence.",
        ),
    ]


PRODUCT_DEPT = {"INSURANCE": "INS", "LOAN": "LOAN", "SIP": "OPS", "LUMPSUM": "OPS"}
ACTIONS = frozenset(
    {
        "log_call",
        "stage",
        "evidence",
        "assign",
        "ins_quotation",
        "ins_decision",
        "ins_payment_link",
        "ins_payment",
        "rm_propose",
        "rm_respond_SIP",
        "rm_respond_LUMPSUM",
        "ops_documents",
        "ops_kyc",
        "ops_onboard",
        "rm_goal_planning",
        "rm_select_product",
        "ops_purchase_link",
        "ops_outcome",
        "loan_checklist",
        "loan_chase",
        "loan_inform_rm",
        "loan_rm_documents",
        "loan_complete",
    }
)


def _stage_steps(c: _Ctx, codes: list[str], *, enabled: bool):
    """Steps for the product's EXISTING manual stages
    (STANDARD leads and Loan P6): the next stage to reach is the current
    step, moved through the existing stage action; the final step is the
    evidence. No SLA is attached (none exists)."""
    p = c.p
    dept = PRODUCT_DEPT.get(p.product, "OPS")
    cur_i = stages.index(p.product, p.stage)
    manual = set(stages.manual_codes(p.product)) - {stages.LATERAL}
    todo = [x for x in codes if x in manual and stages.index(p.product, x) > cur_i]
    nxt = todo[0] if (enabled and todo) else None
    out = [
        _step(
            f"stage_{x}",
            stages.label(p.product, x),
            dept,
            action="stage",
            able=c.base["can_work"],
            current=(x == nxt),
            group=GROUPS.get(x),
            instruction=f"Move the lead to {stages.label(p.product, x)} once this has happened.",
        )
        for x in codes
        if x in manual
    ]
    out.append(
        _step(
            "evidence",
            "Submit the evidence and complete",
            dept,
            action="evidence",
            able=c.base["can_submit_evidence"],
            current=enabled
            and nxt is None
            and p.stage not in ("EVIDENCE_SUBMITTED", "VERIFIED")
            and p.status in OPEN_STATUSES,
            instruction=(
                "Submit the evidence for the completed business. "
                "The lead is verified after the evidence is accepted."
            ),
        )
    )
    return out


def _standard(c: _Ctx):
    p = c.p
    assigned = p.processing_employee_id is not None
    codes = [code for code, _label, _kind in stages.flow(p.product) if code != stages.LATERAL]
    head = [
        _step(
            "received",
            "Lead received",
            PRODUCT_DEPT.get(p.product, "OPS"),
            done_only=True,
            instruction="The lead was submitted.",
        )
    ]
    can_assign = bool(c.base.get("can_claim") or c.base.get("can_assign"))
    head.append(
        _step(
            "assign",
            "Assign a processor",
            PRODUCT_DEPT.get(p.product, "OPS"),
            action="assign",
            able=can_assign,
            current=(not assigned) and p.status in OPEN_STATUSES,
            instruction="Claim the lead or assign it to an employee.",
        )
    )
    return head + _stage_steps(c, codes, enabled=assigned)


def _loan(c: _Ctx):
    from . import loan_flow

    S = SlaStage
    la = (c.loan or {}).get("abilities", {})
    complete = bool((c.loan or {}).get("file_complete_at"))
    has_rm = bool((c.loan or {}).get("referring_rm"))

    def cond(stage):
        """P4.4 / P4.5 exist only for a Loan with a referring RM and only if
        client silence triggers them. A stage that has a real SLA row is
        shown from that row (current / done); otherwise the backend state
        decides what to show."""
        if c.by_stage.get(stage) is not None:
            return None
        if not has_rm:
            return "not_applicable"
        return "skipped" if complete else "not_triggered"

    return [
        _step(
            "received",
            "Loan lead received",
            "LOAN",
            done_only=True,
            instruction="The lead reached the Loan Manager (P4.1).",
        ),
        _step(
            "checklist",
            "Contact the client and send the checklist",
            "LOAN",
            sla=S.LOAN_P4_2,
            action="loan_checklist",
            able=la.get("send_checklist", False),
            current=c.has(S.LOAN_P4_2),
            instruction=(
                "Contact the client and send the document checklist "
                "to the client and the RM (P4.2)."
            ),
        ),
        _step(
            "chase",
            "Collect documents / chase the client",
            "LOAN",
            sla=S.LOAN_P4_3,
            action="loan_chase",
            able=la.get("record_chase", False),
            current=c.has(S.LOAN_P4_3),
            instruction="Chase the outstanding documents and record each attempt (P4.3).",
        ),
        _step(
            "inform_rm",
            "Inform the RM after client silence",
            "LOAN",
            sla=S.LOAN_P4_4,
            action="loan_inform_rm",
            able=la.get("inform_rm", False),
            current=c.has(S.LOAN_P4_4),
            force=cond(S.LOAN_P4_4),
            instruction=(
                "Only if the client stays silent: tell the referring RM the same day (P4.4)."
            ),
        ),
        _step(
            "rm_documents",
            "RM collects the documents",
            "RM",
            sla=S.LOAN_P4_5,
            action="loan_rm_documents",
            able=la.get("rm_record_documents", False),
            current=c.has(S.LOAN_P4_5),
            force=cond(S.LOAN_P4_5),
            instruction=(
                "After the RM has been told, the referring RM collects "
                "the documents and records them (P4.5)."
            ),
        ),
        _step(
            "file_complete",
            "Confirm the file is complete",
            "LOAN",
            sla=S.LOAN_P4_6,
            action="loan_complete",
            able=la.get("confirm_complete", False),
            current=c.has(S.LOAN_P4_6),
            instruction="Confirm the file is complete and inform the RM (P4.6).",
        ),
    ] + _stage_steps(c, list(loan_flow.P6_STAGES), enabled=complete)


def _build_steps(c: _Ctx):
    p = c.p
    if p.workflow == "INS_V2":
        return "insurance", _insurance(c)
    if p.workflow == "RM_FIRST":
        return "rm_first", _rm_first(c)
    if p.workflow == "OPS_REQUEST":
        return "operations", _ops(c)
    if p.product == "LOAN" and c.loan is not None:
        return "loan", _loan(c)
    if p.workflow == "STANDARD":
        return "standard", _standard(c)
    return None, []


# --- assembly ----------------------------------------------------------------------------------


def _owner(c: _Ctx, spec, sla):
    """Who answers for this step now: the stage's own accountable person
    (sla.responsible), else the lead's holder."""
    p = c.p
    if sla is not None and sla["responsible"]:
        return sla["responsible"]
    if spec["dept"] == "RM" and p.assigned_rm_id:
        return _emp(p.assigned_rm)
    if spec["dept"] == "OPS" and p.workflow == "RM_FIRST":
        return None  # Operations queue: whoever claims the request
    return _emp(p.processing_employee)


def build(
    user,
    p,
    base_abilities,
    lead_abilities,
    slas,
    *,
    payment=None,
    quotations=(),
    proposals=(),
    loan=None,
):
    """The journey of one lead, or None for a lead without a product workflow
    (the generic stage list applies)."""
    from apps.org.models import Department

    c = _Ctx(p, base_abilities, lead_abilities, slas)
    c.payment, c.quotations, c.proposals, c.loan = payment, list(quotations), list(proposals), loan
    kind, specs = _build_steps(c)
    if not specs:
        return None
    names = {
        **DEPARTMENT_NAMES,
        **dict(Department.objects.filter(code__in=DEPARTMENT_NAMES).values_list("code", "name")),
    }
    completed = p.status == SourcingStatus.COMPLETED
    closed = p.status in _CLOSED
    current_idx = [
        i
        for i, s in enumerate(specs)
        if s["current"] and not s["done_only"] and not completed and not closed
    ]
    first_cur = current_idx[0] if current_idx else None
    steps = []
    for i, s in enumerate(specs):
        sla = c.by_stage.get(s["sla"]) if s["sla"] else None
        is_current = i in current_idx
        force = s["force"]
        if completed:
            state = (
                "skipped"
                if force in ("available", "locked", "not_triggered")
                else force
                if force in ("not_applicable", "skipped")
                else "done"
            )
        elif closed:
            state = (
                force
                if force in ("done", "not_applicable", "skipped")
                else (
                    "done"
                    if (sla and sla["completed_at"]) or s["done_only"] and i == 0
                    else "stopped"
                )
            )
        elif is_current:
            state = "current"
        elif force:
            state = force
        elif first_cur is not None:
            state = (
                "done"
                if i < first_cur
                or (sla is not None and sla["completed_at"] and i not in current_idx)
                else "locked"
            )
        else:
            state = (
                "done" if (sla is not None and sla["completed_at"]) or s["done_only"] else "locked"
            )
        steps.append(
            {
                "key": s["key"],
                "title": s["title"],
                "instruction": s["instruction"],
                "action": s["action"],
                "department": {"code": s["dept"], "name": names.get(s["dept"], s["dept"])},
                "state": state,
                "responsible": _owner(c, s, sla)
                if state in ("current", "locked", "waiting", "available", "not_triggered")
                or sla is not None
                else None,
                "queue": bool(is_current and sla is not None and not sla["responsible"]),
                "sla_stage": s["sla"],
                "sla_defined": s["sla"] is not None or s["done_only"],
                "sla": sla if state in ("current", "done") else None,
                "level": level_of(sla) if state == "current" else None,
                "group": ({"key": s["group"][0], "label": s["group"][1]} if s["group"] else None),
                "can_act": bool(s["able"]) and state in ("current", "waiting", "available"),
            }
        )
    primary = None
    if current_idx:
        pick = next((i for i in current_idx if steps[i]["can_act"]), first_cur)
        primary = steps[pick]["key"]
    elif not completed and not closed:
        # Nothing is due right now: point at a step that is only waiting
        # (a client call back) so the RM sees what is pending.
        wait = next((x for x in steps if x["state"] == "waiting"), None)
        primary = wait["key"] if wait else None
    nxt = None
    if primary is not None:
        idx = next(i for i, s in enumerate(steps) if s["key"] == primary)
        if idx + 1 < len(steps):
            n = steps[idx + 1]
            nxt = {
                "title": n["title"],
                "department": n["department"],
                "responsible": n["responsible"],
            }
    return {
        "kind": kind,
        "steps": steps,
        "current": primary,
        "next": nxt,
        "finished": completed,
        "closed": closed,
        "stage": {"code": p.stage, "label": stages.label(p.product, p.stage)},
    }


def sla_gaps() -> list[dict]:
    """Actionable steps that have NO clock in sla_services.CATALOGUE
    (for the audit report; nothing is invented)."""
    gaps = []
    for name, build_specs in (
        ("insurance", _insurance),
        ("rm_first", _rm_first),
        ("operations", _ops),
        ("loan", _loan),
        ("standard", _standard),
    ):

        class _P:  # a neutral context, only the step list is wanted
            status, stage, workflow, product, processing_employee_id = (
                "ASSIGNED",
                "ASSIGNED",
                "STANDARD",
                "LOAN",
                1,
            )

        stub = _Ctx(
            _P(),
            {
                "can_work": False,
                "can_submit_evidence": False,
                "can_claim": False,
                "can_assign": False,
            },
            {
                k: False
                for k in (
                    "can_prepare_quotation",
                    "can_decide_quotation",
                    "can_share_payment_link",
                    "can_confirm_payment",
                    "can_propose",
                    "can_respond",
                    "can_complete_documents",
                    "can_onboard",
                    "can_share_purchase_link",
                    "can_record_outcome",
                )
            },
            [],
        )
        for s in build_specs(stub):
            if s["action"] and not s["sla"]:
                gaps.append({"workflow": name, "step": s["key"], "title": s["title"]})
    return gaps
