"""RM pipeline (Dec 2026): ONE parent per customer/lead, many product proposals under it.

The parent is the existing crm.Opportunity (extended, never replaced):
  * an Interested DM lead becomes one Opportunity (lead linked, product category PIPELINE);
  * an existing RM-owned Client opens one (client linked);
  * after the lead is converted the SAME opportunity also carries the client (the lead link stays).

Product proposals (crm.OpportunityProposal, unique per parent + product) record the product, the
expected amount and the client's answer. An INTERESTED answer opens the EXISTING downstream
workflow (Operations request, Insurance V2, Loan P4); nothing here is ever verified business.
Calls are NOT written by this module: a call goes to the canonical store (leads.LeadCall for a
lead, crm.RmActivity for a client), so R06 / R08 / R15 see it exactly once.
Every write is audited and appended to crm.OpportunityEvent."""

from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.errors import FieldValidationError
from apps.core.timeutils import to_ist
from apps.leads.models import ClosureStatus, Lead, LeadCall, LeadClosureRequest, LeadStage

from . import perms
from .models import (
    Opportunity,
    OpportunityEvent,
    OpportunityProposal,
    OpportunityStage,
    OpportunityStageChange,
    PipelineProduct,
    ProductCategory,
    ProposalResponse,
    RmActivity,
)
from .services import CrmNotAllowed, CrmNotFound, CrmStateError, _employee, own_client

# A pipeline parent carries the neutral seeded category OTHER (kpi bucket NONE): the products are
# proposed under it, so no new category is seeded or exposed to transaction / opportunity forms.
PIPELINE_CATEGORY = "OTHER"
ORIGIN_DM_LEAD, ORIGIN_CLIENT = "DM_LEAD", "CLIENT"
LIVE_STAGES = (OpportunityStage.OPEN, OpportunityStage.NOT_INTERESTED_PENDING)
# The only terminal outcomes each lifecycle offers (the UI and the API both read this).
OUTCOMES = {ORIGIN_DM_LEAD: ("CONVERT", "NOT_INTERESTED"), ORIGIN_CLIENT: ("WON", "LOST")}
MAX_NOTE = 2000


def _need_work(actor):
    if not actor.has_perm(perms.WORK_OWN_ACTIVITIES):
        raise CrmNotAllowed()


def _event(opp, kind, actor, *, proposal=None, note="", **detail):
    return OpportunityEvent.objects.create(
        opportunity=opp,
        proposal=proposal,
        kind=kind,
        actor=actor,
        note=(note or "")[:500],
        detail={k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in detail.items()},
    )


def _amount(raw, field="expected_amount"):
    if raw in (None, ""):
        return None
    try:
        v = Decimal(str(raw))
    except InvalidOperation:
        raise FieldValidationError(fields={field: ["Enter a number."]}) from None
    if v < 0:
        raise FieldValidationError(fields={field: ["It cannot be negative."]})
    return v


def _own_opportunity(actor, opportunity_id, *, lock=True) -> Opportunity:
    emp = _employee(actor)
    qs = Opportunity.objects.select_related("client", "lead", "product_category")
    if lock:
        qs = qs.select_for_update(of=("self",))
    opp = qs.filter(pk=opportunity_id, rm=emp).first()
    if opp is None:
        raise CrmNotFound()
    return opp


def _open_only(opp):
    if opp.stage != OpportunityStage.OPEN:
        raise CrmStateError("This pipeline item is closed.")


def pipeline_category() -> ProductCategory:
    cat = ProductCategory.objects.filter(code=PIPELINE_CATEGORY).first()
    if cat is None:
        raise CrmStateError(
            "The neutral product category OTHER is missing; ask Admin to restore it."
        )
    return cat


# --- Interested / Not Interested ------------------------------------------------------------


@transaction.atomic
def mark_interested(*, actor, lead_id: int, note: str = ""):
    """The RM handling a DM lead marks it Interested. Creates (or returns) ONE pipeline parent.
    The lead is NOT converted; its source, campaign, creator, assignment and calls are untouched."""
    _need_work(actor)
    emp = _employee(actor)
    lead = (
        Lead.objects.select_for_update()
        .filter(pk=lead_id, assigned_rm=emp, stage=LeadStage.ASSIGNED)
        .first()
    )
    if lead is None:
        raise CrmNotFound()
    if LeadClosureRequest.objects.filter(lead=lead, status=ClosureStatus.PENDING).exists():
        raise CrmStateError("A Not Interested request is pending for this lead.")
    existing = (
        Opportunity.objects.filter(
            lead=lead, pipeline_origin=ORIGIN_DM_LEAD, stage=OpportunityStage.OPEN
        )
        .order_by("id")
        .first()
    )
    if existing is not None:
        return existing, False
    now = timezone.now()
    try:
        with transaction.atomic():
            opp = Opportunity.objects.create(
                rm=emp,
                lead=lead,
                product_category=pipeline_category(),
                pipeline_origin=ORIGIN_DM_LEAD,
                interested_at=now,
                notes=(note or "").strip()[:MAX_NOTE],
                created_by=actor,
            )
    except IntegrityError:  # the one-live-parent-per-lead index: a concurrent request won the race
        existing = (
            Opportunity.objects.filter(
                lead=lead, pipeline_origin=ORIGIN_DM_LEAD, stage__in=LIVE_STAGES
            )
            .order_by("id")
            .first()
        )
        if existing is None:
            raise
        return existing, False
    OpportunityStageChange.objects.create(
        opportunity=opp, new_stage=OpportunityStage.OPEN, actor=actor
    )
    _event(opp, "INTERESTED", actor, note=note, lead=lead.pk)
    from apps.leads import services as lead_services

    lead_services._event(
        lead,
        "INTERESTED",
        actor,
        reason=(note or "").strip()[:500],
        changes={"opportunity": opp.pk},
    )
    audit.record(
        action="crm.pipeline_interested",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        new={"lead": lead.pk},
    )
    return opp, True


@transaction.atomic
def open_for_client(*, actor, client_id: int, notes: str = "", potential_value=None):
    """One pipeline parent for an existing RM-owned client (products are proposed under it).
    An open parent already carrying the client is returned instead of a second one."""
    _need_work(actor)
    emp = _employee(actor)
    client = own_client(actor, client_id, lock=True)
    existing = (
        Opportunity.objects.filter(
            client=client, rm=emp, stage=OpportunityStage.OPEN, pipeline_origin=ORIGIN_CLIENT
        )
        .order_by("id")
        .first()
    )
    if existing is not None:
        return existing, False
    opp = Opportunity.objects.create(
        rm=emp,
        client=client,
        product_category=pipeline_category(),
        pipeline_origin=ORIGIN_CLIENT,
        potential_value=_amount(potential_value, "potential_value"),
        notes=(notes or "").strip()[:MAX_NOTE],
        created_by=actor,
    )
    OpportunityStageChange.objects.create(
        opportunity=opp, new_stage=OpportunityStage.OPEN, actor=actor
    )
    _event(opp, "OPENED", actor, client=client.client_code)
    audit.record(
        action="crm.pipeline_opened",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        new={"client": client.client_code},
    )
    return opp, True


def _is_lead_item(opp) -> bool:
    return opp.pipeline_origin == ORIGIN_DM_LEAD


def _move(opp, new_stage, actor, reason, *, closed=False):
    """One lifecycle transition of a DM-lead parent: stage, closed_at, version, the append-only
    stage change and the audit record, in the caller's transaction."""
    old = opp.stage
    opp.stage = new_stage
    opp.closed_at = timezone.now() if closed else None
    if closed:
        opp.close_reason = (reason or "")[:2000]
    opp.version += 1
    opp.save(update_fields=["stage", "closed_at", "close_reason", "version"])
    OpportunityStageChange.objects.create(
        opportunity=opp,
        old_stage=old,
        new_stage=new_stage,
        reason=(reason or "")[:2000],
        actor=actor,
    )
    audit.record(
        action=f"crm.pipeline_{new_stage.lower()}",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        old={"stage": old},
        new={"stage": new_stage},
    )


@transaction.atomic
def not_interested(
    *,
    actor,
    opportunity_id: int,
    reason: str,
    evidence_kind: str = "",
    evidence_ref: str = "",
    denied_at=None,
):
    """Overall Not Interested. A DM-lead item goes through the EXISTING closure request (Marketing /
    Admin approves; the item waits as NOT_INTERESTED_PENDING and is out of the active pipeline;
    the lead is never deleted). A client item is closed LOST with its reason (client lifecycle).
    A single product's refusal is NOT this: use record_response(NOT_INTERESTED) on the proposal."""
    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    if _is_lead_item(opp) or (opp.client_id is None and opp.lead_id):
        from apps.leads import services as lead_services

        req = lead_services.request_closure(
            actor=actor,
            lead_id=opp.lead_id,
            reason=reason,
            evidence_kind=evidence_kind,
            evidence_ref=evidence_ref,
            denied_at=denied_at,
        )
        opp.refresh_from_db()
        _event(opp, "NOT_INTERESTED_REQUESTED", actor, note=reason, closure_request=req.pk)
        return {"mode": "closure_request", "closure_request": req.pk, "opportunity": opp}
    return close_client_item(actor=actor, opportunity_id=opp.pk, outcome="LOST", reason=reason)


@transaction.atomic
def close_client_item(
    *, actor, opportunity_id: int, outcome: str, reason: str = "", version: int | None = None
):
    """Client-opportunity lifecycle: WON, or LOST with a mandatory reason. A DM-lead item can never
    be WON or LOST: it ends only by Convert to Client or an approved Not Interested."""
    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    if _is_lead_item(opp):
        raise CrmStateError(
            "A lead pipeline item ends only by Convert to Client or Not Interested."
        )
    _open_only(opp)
    if outcome not in ("WON", "LOST"):
        raise FieldValidationError(fields={"outcome": ["Choose WON or LOST."]})
    from . import services

    closed = services.close_opportunity(
        actor=actor,
        opportunity_id=opp.pk,
        version=opp.version if version is None else version,
        stage=outcome,
        reason=reason,
    )
    _event(closed, outcome, actor, note=reason)
    _settle_carrier(closed, actor)
    return {"mode": "closed", "opportunity": closed}


def _live_lead_items(lead, *stages):
    return Opportunity.objects.select_for_update().filter(
        lead=lead, pipeline_origin=ORIGIN_DM_LEAD, stage__in=stages or LIVE_STAGES
    )


def on_closure_requested(lead, actor) -> int:
    """A Not Interested request was filed for the lead (from the pipeline OR the lead page): its
    ACTIVE pipeline parent waits as NOT_INTERESTED_PENDING and leaves the active pipeline (and
    R06). Called inside the request's transaction."""
    n = 0
    for opp in _live_lead_items(lead, OpportunityStage.OPEN):
        _move(opp, OpportunityStage.NOT_INTERESTED_PENDING, actor, "Not Interested requested")
        _event(opp, "NOT_INTERESTED_REQUESTED", actor)
        n += 1
    return n


def on_closure_rejected(lead, actor, note: str = "") -> int:
    """Marketing / Admin rejected the request: the SAME parent is ACTIVE again (never a new one)."""
    n = 0
    for opp in _live_lead_items(lead, OpportunityStage.NOT_INTERESTED_PENDING):
        _move(opp, OpportunityStage.OPEN, actor, note or "Not Interested request rejected")
        _event(opp, "CLOSURE_REJECTED", actor, note=note)
        n += 1
    return n


def on_lead_closed(lead, actor) -> int:
    """Marketing approved the closure: the lead's pipeline parent is terminal NOT_INTERESTED (never
    LOST). Returns how many were closed."""
    n = 0
    for opp in _live_lead_items(lead):
        _move(
            opp,
            OpportunityStage.NOT_INTERESTED,
            actor,
            "Lead closed as Not Interested (approved)",
            closed=True,
        )
        _event(opp, "CLOSED", actor, note="Not Interested approved")
        _settle_carrier(opp, actor)
        n += 1
    return n


def link_converted_lead(lead, client, actor) -> int:
    """Called inside the conversion transaction: the lead's pipeline parent is terminal CONVERTED
    and
    keeps the client link as lineage. No second opportunity is opened; a future one for the client
    is opened explicitly (open_for_client). Open product requests keep running on their own."""
    n = 0
    for opp in _live_lead_items(lead):
        if opp.client_id is None:
            opp.client = client
            opp.save(update_fields=["client"])
        _move(
            opp,
            OpportunityStage.CONVERTED,
            actor,
            f"Converted to client {client.client_code}",
            closed=True,
        )
        _event(opp, "CONVERTED", actor, client=client.client_code)
        n += 1
    return n


# --- Goal Planning, proposals, outcomes -----------------------------------------------------


@transaction.atomic
def record_goal_planning(*, actor, opportunity_id: int, note: str = "", goal: dict | None = None):
    """Finance Goal: name, purpose, target amount / date, horizon, preferences and planning notes.
    An activity, never a product and never revenue. Each save is a new append-only event, so the
    history of the goal is kept and the latest is shown."""
    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    goal = goal or {}
    detail_ = {
        "goal_name": (goal.get("goal_name") or "").strip()[:120],
        "purpose": (goal.get("purpose") or "").strip()[:300],
        "target_amount": (
            str(_amount(goal.get("target_amount"), "target_amount"))
            if goal.get("target_amount") not in (None, "")
            else None
        ),
        "target_date": goal.get("target_date"),
        "horizon_years": (
            str(_amount(goal.get("horizon_years"), "horizon_years"))
            if goal.get("horizon_years") not in (None, "")
            else None
        ),
        "preferences": (goal.get("preferences") or "").strip()[:500],
    }
    ev = _event(opp, "GOAL_PLANNING", actor, note=note, **detail_)
    audit.record(
        action="crm.pipeline_goal_planning",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
    )
    return ev


@transaction.atomic
def propose_product(
    *, actor, opportunity_id: int, product: str, expected_amount=None, notes: str = ""
):
    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    if product not in PipelineProduct.values:
        raise FieldValidationError(fields={"product": ["Choose SIP, Lumpsum, Insurance or Loan."]})
    try:
        with transaction.atomic():
            prop = OpportunityProposal.objects.create(
                opportunity=opp,
                product=product,
                proposed_by=opp.rm,
                proposed_at=timezone.now(),
                expected_amount=_amount(expected_amount),
                notes=(notes or "").strip()[:MAX_NOTE],
            )
    except IntegrityError:
        raise CrmStateError("This product is already proposed on this pipeline item.") from None
    _event(
        opp,
        "PROPOSED",
        actor,
        proposal=prop,
        product=product,
        expected_amount=str(prop.expected_amount) if prop.expected_amount is not None else None,
    )
    audit.record(
        action="crm.pipeline_proposed",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        new={"product": product},
    )
    return prop


def _party(opp):
    """Name, mobile and existing client of the pipeline parent (for the downstream request)."""
    from apps.sourcing.services import _mobile

    if opp.client_id:
        c = opp.client
        return c.name, _mobile(c.mobile_normalized or c.mobile_raw), c
    lead = opp.lead
    return lead.name, _mobile(lead.phone_normalized or lead.phone_raw), None


def _carrier(actor, opp, emp, product):
    """The canonical RM-first record that Operations requests hang from (SIP / Lumpsum). Created
    once per pipeline item; no first-contact clock (the lead was already contacted)."""
    from apps.sourcing import lead_common
    from apps.sourcing.models import (
        AssignmentKind,
        EventKind,
        SourcedProspect,
        SourcingAssignment,
        SourcingStatus,
    )
    from apps.sourcing.services import name_key

    link = opp.events.filter(kind="CARRIER").order_by("id").first()
    if link is not None:
        return SourcedProspect.objects.select_for_update().get(pk=link.detail["prospect"])
    name, mobile, client = _party(opp)
    if len(mobile or "") != 10:
        raise FieldValidationError(fields={"mobile": ["The lead needs a 10-digit mobile number."]})
    dept = emp.department
    from apps.org.models import Department

    dept = dept or Department.objects.filter(code="RM").first()
    p = SourcedProspect.objects.create(
        product=product,
        name=name[:150],
        name_key=name_key(name),
        mobile=mobile,
        details=f"Pipeline item {opp.pk}",
        source_employee=emp,
        processing_department=dept,
        processing_employee=emp,
        status=SourcingStatus.ASSIGNED,
        stage="CONTACTED",
        client_owner=emp,
        assigned_rm=emp,
        existing_client=client,
        workflow="RM_FIRST",
        origin="PIPELINE",
        origin_lead=opp.lead if opp.lead_id else None,
        created_by=actor,
    )
    SourcingAssignment.objects.create(
        prospect=p,
        kind=AssignmentKind.PROCESSING,
        employee=emp,
        previous_employee=None,
        assigned_by=actor,
        reason="RM pipeline: client interested",
    )
    lead_common.event(
        p,
        EventKind.SUBMITTED,
        actor,
        new=p.status,
        note=p.details,
        meta={
            "stage": "CONTACTED",
            "workflow": "RM_FIRST",
            "origin": "PIPELINE",
            "opportunity": opp.pk,
            "origin_lead": opp.lead_id,
        },
    )
    _event(opp, "CARRIER", actor, prospect=p.pk)
    return p


def _open_downstream(actor, opp, prop, emp, extra):
    from apps.sourcing import ops_flow
    from apps.sourcing.models import Product, SourcedProspect
    from apps.sourcing.services import DuplicateSourcedProspect, submit_prospect

    product = prop.product
    try:
        if product in (PipelineProduct.SIP, PipelineProduct.LUMPSUM):
            carrier = _carrier(actor, opp, emp, Product(product))
            return ops_flow.open_request(carrier, prop, actor)
        name, mobile, client = _party(opp)
        data = {
            "product": product,
            "name": name,
            "mobile": mobile,
            "origin": "PIPELINE",
            "organization_name": getattr(opp.lead, "organization_name", "") if opp.lead_id else "",
            "estimated_value": prop.expected_amount,
            "assigned_rm": emp.pk,
            "details": f"Pipeline item {opp.pk}: {prop.notes}"[:2000],
            "existing_client": client.pk if client else None,
        }
        data.update(
            {
                k: v
                for k, v in (extra or {}).items()
                if k in ("insurance_type", "insurance_type_details", "loan_need")
            }
        )
        p = submit_prospect(actor=actor, data=data)
        if opp.lead_id:
            SourcedProspect.objects.filter(pk=p.pk, origin_lead__isnull=True).update(
                origin_lead=opp.lead
            )
            p.origin_lead_id = opp.lead_id
        prop.request = p
        prop.save(update_fields=["request"])
        return p
    except DuplicateSourcedProspect:
        raise CrmStateError("An open request for this person and product already exists.") from None


@transaction.atomic
def record_response(
    *,
    actor,
    proposal_id: int,
    version: int,
    response: str,
    interest_level: str = "",
    objection: str = "",
    next_followup_at=None,
    expected_amount=None,
    extra=None,
):
    _need_work(actor)
    emp = _employee(actor)
    prop = (
        OpportunityProposal.objects.select_for_update(of=("self",))
        .select_related("opportunity", "opportunity__lead", "opportunity__client")
        .filter(pk=proposal_id, opportunity__rm=emp)
        .first()
    )
    if prop is None:
        raise CrmNotFound()
    opp = prop.opportunity
    _open_only(opp)
    if prop.version != version:
        from apps.core.errors import ConflictError

        raise ConflictError(
            "This proposal changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    if prop.response in (ProposalResponse.INTERESTED, ProposalResponse.NOT_INTERESTED):
        raise CrmStateError("The final answer for this product is already recorded.")
    if response not in (
        ProposalResponse.INTERESTED,
        ProposalResponse.CALLBACK,
        ProposalResponse.NOT_INTERESTED,
    ):
        raise FieldValidationError(
            fields={"response": ["Choose interested, call back or not interested."]}
        )
    now = timezone.now()
    objection = (objection or "").strip()
    if response == ProposalResponse.NOT_INTERESTED and not objection:
        raise FieldValidationError(fields={"objection": ["Record the client's reason."]})
    if response == ProposalResponse.CALLBACK and (
        next_followup_at is None or next_followup_at <= now
    ):
        raise FieldValidationError(fields={"next_followup_at": ["Set a future follow-up time."]})
    amount = _amount(expected_amount)
    prop.response, prop.responded_at = response, now
    prop.interest_level = (interest_level or "")[:10]
    prop.objection = objection[:500]
    prop.next_followup_at = next_followup_at if response == ProposalResponse.CALLBACK else None
    if amount is not None:
        prop.expected_amount = amount
    prop.version += 1
    prop.save()
    request = None
    if response == ProposalResponse.INTERESTED:
        request = _open_downstream(actor, opp, prop, emp, extra)
    _event(
        opp,
        "RESPONSE",
        actor,
        proposal=prop,
        product=prop.product,
        response=response,
        request=request.pk if request else None,
        next_followup_at=prop.next_followup_at,
    )
    audit.record(
        action="crm.pipeline_response",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        new={"product": prop.product, "response": response},
    )
    return prop


@transaction.atomic
def set_followup(*, actor, opportunity_id: int, due_at, note: str = ""):
    """A follow-up date WITHOUT a call. It never counts as a call or as an actual interaction."""
    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    if due_at is None or due_at <= timezone.now():
        raise FieldValidationError(fields={"due_at": ["Set a future follow-up time."]})
    ev = _event(opp, "FOLLOWUP_SET", actor, note=note, due_at=due_at)
    audit.record(
        action="crm.pipeline_followup_set",
        entity_type="crm_opportunity",
        entity_id=opp.pk,
        actor=actor,
        new={"due_at": due_at.isoformat()},
    )
    return ev


@transaction.atomic
def log_call(
    *,
    actor,
    opportunity_id: int,
    outcome: str,
    notes: str = "",
    called_at=None,
    next_followup_at=None,
):
    """ONE real call, written ONCE to the canonical store: leads.LeadCall for a lead that is not yet
    a client, crm.RmActivity (phone call) once the client exists. Never both."""
    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    if opp.client_id is None:
        from apps.leads import services as lead_services

        call = lead_services.log_call(
            actor=actor,
            lead_id=opp.lead_id,
            outcome=outcome,
            notes=notes,
            called_at=called_at,
            next_followup_at=next_followup_at,
        )
        _event(opp, "CALL", actor, source="LEAD_CALL", call=call.pk)
        return {"source": "LEAD_CALL", "id": call.pk}
    from . import services

    act = services.log_activity(
        actor=actor,
        client_id=opp.client_id,
        kind="PHONE_CALL",
        occurred_at=called_at,
        outcome=(outcome or "")[:300],
        notes=notes,
        next_followup_at=next_followup_at,
        opportunity_id=opp.pk,
    )
    _event(opp, "CALL", actor, source="RM_ACTIVITY", call=act.pk)
    return {"source": "RM_ACTIVITY", "id": act.pk}


def _settle_carrier(opp, actor):
    """When the pipeline item closes, the carrier closes as rm_flow.resolve does: completed when a
    request completed, otherwise not interested / failed. Requests keep their own workflow."""
    from apps.sourcing import lead_common
    from apps.sourcing.models import OPEN_STATUSES, EventKind, SourcedProspect, SourcingStatus

    link = opp.events.filter(kind="CARRIER").order_by("id").first()
    if link is None:
        return
    p = SourcedProspect.objects.select_for_update().filter(pk=link.detail["prospect"]).first()
    if p is None or p.status not in OPEN_STATUSES:
        return
    reqs = list(p.requests.all())
    if any(r.status in OPEN_STATUSES for r in reqs):
        return
    now = timezone.now()
    done = any(r.status == SourcingStatus.COMPLETED for r in reqs)
    p.status = (
        SourcingStatus.COMPLETED
        if done
        else (SourcingStatus.NOT_INTERESTED if not reqs else SourcingStatus.FAILED)
    )
    p.stage = "VERIFIED" if done else "NOT_INTERESTED"
    p.closed_at, p.version = now, p.version + 1
    if not done:
        p.close_reason = "Pipeline item closed"
    p.save()
    lead_common.event(
        p,
        EventKind.STAGE if done else EventKind.NOT_INTERESTED,
        actor,
        new=p.status,
        note="Pipeline item closed",
        meta={"system": True},
    )


# --- follow-up resolution -------------------------------------------------------------------


def _latest_records(opps):
    """{opp id: (stamp, due_at | None, source)} - the latest recorded interaction of each parent
    and the follow-up that interaction left (None = it left none). Voided / corrected calls and
    corrected activities are ignored. A future follow-up is NEVER an interaction."""
    ids = [o.pk for o in opps]
    lead_of = {o.pk: o.lead_id for o in opps if o.lead_id}
    best: dict[int, tuple] = {}

    def offer(opp_id, stamp, due, source):
        cur = best.get(opp_id)
        if cur is None or stamp > cur[0]:
            best[opp_id] = (stamp, due, source)

    by_lead = {}
    for opp_id, lead_id in lead_of.items():
        by_lead.setdefault(lead_id, []).append(opp_id)
    if by_lead:
        for lead_id, logged, nf, _ in (
            LeadCall.objects.filter(lead_id__in=list(by_lead), correction__isnull=True)
            .order_by("logged_at", "id")
            .values_list("lead_id", "logged_at", "next_followup_at", "id")
        ):
            for opp_id in by_lead[lead_id]:
                offer(opp_id, logged, nf, "LEAD_CALL")
    for opp_id, logged, nf in (
        RmActivity.objects.filter(opportunity_id__in=ids, corrected_by__isnull=True)
        .order_by("logged_at", "id")
        .values_list("opportunity_id", "logged_at", "next_followup_at")
    ):
        offer(opp_id, logged, nf, "RM_ACTIVITY")
    for opp_id, at, nf in (
        OpportunityProposal.objects.filter(opportunity_id__in=ids, responded_at__isnull=False)
        .order_by("responded_at")
        .values_list("opportunity_id", "responded_at", "next_followup_at")
    ):
        offer(opp_id, at, nf, "PROPOSAL")
    for ev in OpportunityEvent.objects.filter(opportunity_id__in=ids, kind="FOLLOWUP_SET").order_by(
        "created_at", "id"
    ):
        due = ev.detail.get("due_at")
        offer(
            ev.opportunity_id,
            ev.created_at,
            datetime.fromisoformat(due) if due else None,
            "FOLLOWUP",
        )
    return best


def _last_actual(opps):
    """{opp id: latest logged_at of a real call / activity} (R06's notion of actual contact)."""
    ids = [o.pk for o in opps]
    out: dict[int, datetime] = {}
    by_lead = {}
    for o in opps:
        if o.lead_id:
            by_lead.setdefault(o.lead_id, []).append(o.pk)
    if by_lead:
        for lead_id, logged in LeadCall.objects.filter(
            lead_id__in=list(by_lead), correction__isnull=True
        ).values_list("lead_id", "logged_at"):
            for opp_id in by_lead[lead_id]:
                if opp_id not in out or logged > out[opp_id]:
                    out[opp_id] = logged
    for opp_id, logged in RmActivity.objects.filter(
        opportunity_id__in=ids, corrected_by__isnull=True
    ).values_list("opportunity_id", "logged_at"):
        if opp_id not in out or logged > out[opp_id]:
            out[opp_id] = logged
    return out


def _bucket(due, now):
    if due is None:
        return "other"
    if due < now:
        return "overdue"
    ist = to_ist(now)
    tomorrow = datetime.combine(ist.date() + timedelta(days=1), time.min, tzinfo=ist.tzinfo)
    return "today" if due < tomorrow else "upcoming"


ORDER = {"overdue": 0, "today": 1, "upcoming": 2, "other": 3}


LIFECYCLE_NAME = {
    OpportunityStage.OPEN: "ACTIVE",
    OpportunityStage.NOT_INTERESTED_PENDING: "NOT_INTERESTED_PENDING",
    OpportunityStage.NOT_INTERESTED: "NOT_INTERESTED",
    OpportunityStage.CONVERTED: "CONVERTED",
    OpportunityStage.WON: "WON",
    OpportunityStage.LOST: "LOST",
}


def _kind(o) -> str:
    """DM_LEAD or CLIENT. Legacy rows (no origin) with only a lead behave as DM-lead items."""
    if o.pipeline_origin == ORIGIN_DM_LEAD or (
        not o.pipeline_origin and o.lead_id and not o.client_id
    ):
        return ORIGIN_DM_LEAD
    return ORIGIN_CLIENT


def lifecycle_state(o) -> str:
    """The business name of the stage: a lead item is ACTIVE / NOT_INTERESTED_PENDING / CONVERTED /
    NOT_INTERESTED; a client opportunity is OPEN / WON / LOST."""
    if _kind(o) == ORIGIN_CLIENT and o.stage == OpportunityStage.OPEN:
        return "OPEN"
    return LIFECYCLE_NAME.get(o.stage, o.stage)


def pending_closure_rows(actor):
    """Lead items waiting for Marketing / Admin to decide Not Interested. Not active pipeline."""
    emp = _employee(actor)
    out = []
    for o in (
        Opportunity.objects.filter(rm=emp, stage=OpportunityStage.NOT_INTERESTED_PENDING)
        .select_related("lead")
        .order_by("-id")
    ):
        req = (
            LeadClosureRequest.objects.filter(lead_id=o.lead_id, status=ClosureStatus.PENDING)
            .order_by("-id")
            .first()
        )
        out.append(
            {
                "id": o.pk,
                "kind": ORIGIN_DM_LEAD,
                "lifecycle": "NOT_INTERESTED_PENDING",
                "name": o.lead.name,
                "lead_id": o.lead_id,
                "requested_at": req.requested_at if req else None,
                "reason": req.reason if req else "",
            }
        )
    return out


def pipeline_rows(actor, now=None):
    """The RM's open pipeline, follow-ups first: overdue, today, upcoming, other. One row per
    parent."""
    emp = _employee(actor)
    now = now or timezone.now()
    opps = list(
        Opportunity.objects.filter(rm=emp, stage=OpportunityStage.OPEN)
        .select_related("client", "lead", "product_category")
        .prefetch_related("proposals")
    )
    latest, actual = _latest_records(opps), _last_actual(opps)
    rows = []
    for o in opps:
        stamp, due, source = latest.get(o.pk, (None, None, ""))
        bucket = _bucket(due, now)
        last = actual.get(o.pk)
        rows.append(
            {
                "id": o.pk,
                "kind": _kind(o),
                "lifecycle": lifecycle_state(o),
                "allowed_outcomes": list(OUTCOMES[_kind(o)]),
                "name": o.client.name if o.client_id else o.lead.name,
                "lead_id": o.lead_id,
                "client_id": o.client_id,
                "product": "" if o.pipeline_origin else o.product_category.code,
                "status": o.stage,
                "products": [p.product for p in o.proposals.all()],
                "followup_at": due,
                "followup_source": source if due else "",
                "bucket": bucket,
                "overdue_seconds": int((now - due).total_seconds()) if bucket == "overdue" else 0,
                "last_activity_at": last,
                "rm_id": o.rm_id,
                "opened_at": o.opened_at,
                "potential_value": o.potential_value,
            }
        )
    rows.sort(key=lambda r: (ORDER[r["bucket"]], r["followup_at"] or now, r["id"]))
    counts = {k: sum(1 for r in rows if r["bucket"] == k) for k in ORDER}
    pending = pending_closure_rows(actor)
    counts["lead_pipeline"] = sum(1 for r in rows if r["kind"] == ORIGIN_DM_LEAD)
    counts["client_opportunities"] = sum(1 for r in rows if r["kind"] == ORIGIN_CLIENT)
    counts["pending_closure"] = len(pending)
    return {"as_of": now, "counts": counts, "items": rows, "pending_closure": pending}


def proposal_dict(p):
    return {
        "id": p.pk,
        "product": p.product,
        "expected_amount": p.expected_amount,
        "notes": p.notes,
        "proposed_at": p.proposed_at,
        "response": p.response,
        "responded_at": p.responded_at,
        "interest_level": p.interest_level,
        "objection": p.objection,
        "next_followup_at": p.next_followup_at,
        "request_id": p.request_id,
        "request_status": p.request.status if p.request_id else "",
        "version": p.version,
    }


# --- 19 Dec 2026: Meeting Follow-up (book / held / did not happen -> reschedule) ----------------
#
# Reuses crm.RmAppointment (the My Schedule booking) so there is ONE meeting record. A booking is
# a plan: it counts for no KPI (unchanged rule). The follow-up date of this pipeline item is the
# latest meeting date, written as an ordinary FOLLOWUP_SET event so the existing buckets, the
# calendar and the reminders pick it up. History is append-only events plus the reschedule chain.


def _meeting_party(opp):
    return {"client": opp.client_id} if opp.client_id else {"lead": opp.lead_id}


def _party_appointments(opp):
    from .models import RmAppointment

    if opp.client_id:
        return RmAppointment.objects.filter(client_id=opp.client_id, rm_id=opp.rm_id)
    return RmAppointment.objects.filter(lead_id=opp.lead_id, rm_id=opp.rm_id)


def _meeting_dict(a):
    return {
        "id": a.pk,
        "starts_at": a.starts_at,
        "ends_at": a.ends_at,
        "purpose": a.purpose,
        "mode": a.mode,
        "location": a.location,
        "status": a.status,
        "reason": a.cancel_reason if a.status in ("NOT_HELD", "CANCELLED") else "",
        "rescheduled_from": a.rescheduled_from_id,
        "version": a.version,
    }


@transaction.atomic
def book_meeting(
    *,
    actor,
    opportunity_id: int,
    starts_at,
    ends_at,
    purpose: str,
    mode: str,
    location: str = "",
    notes: str = "",
):
    from . import schedule
    from .models import AppointmentStatus

    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    if _party_appointments(opp).filter(status=AppointmentStatus.SCHEDULED).exists():
        raise CrmStateError(
            "A meeting is already planned. Mark it held, or reschedule it, before booking another."
        )
    appt = schedule.book_appointment(
        actor=actor,
        starts_at=starts_at,
        ends_at=ends_at,
        purpose=purpose,
        mode=mode,
        location=location,
        notes=notes,
        **_meeting_party(opp),
    )
    _event(opp, "MEETING_BOOKED", actor, note=purpose, appointment=appt.pk, starts_at=starts_at)
    _event(opp, "FOLLOWUP_SET", actor, note="Meeting", due_at=starts_at, appointment=appt.pk)
    return _meeting_dict(appt)


@transaction.atomic
def meeting_held(*, actor, opportunity_id: int, appointment_id: int, version: int):
    from . import schedule

    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    appt = _party_appointments(opp).filter(pk=appointment_id).first()
    if appt is None:
        raise CrmNotFound()
    appt = schedule.complete_appointment(actor=actor, appointment_id=appt.pk, version=version)
    _event(opp, "MEETING_HELD", actor, appointment=appt.pk)
    return _meeting_dict(appt)


@transaction.atomic
def meeting_not_held(
    *,
    actor,
    opportunity_id: int,
    appointment_id: int,
    version: int,
    starts_at,
    ends_at,
    reason: str,
):
    """The meeting did not happen: it is NOT completed; a new date is booked and becomes the
    follow-up. The previous meeting and its reason stay in the history."""
    from . import schedule

    _need_work(actor)
    opp = _own_opportunity(actor, opportunity_id)
    _open_only(opp)
    appt = _party_appointments(opp).filter(pk=appointment_id).first()
    if appt is None:
        raise CrmNotFound()
    new = schedule.reschedule_missed_appointment(
        actor=actor,
        appointment_id=appt.pk,
        version=version,
        starts_at=starts_at,
        ends_at=ends_at,
        reason=reason,
    )
    _event(opp, "MEETING_NOT_HELD", actor, note=reason, appointment=appt.pk)
    _event(
        opp,
        "MEETING_RESCHEDULED",
        actor,
        note=reason,
        appointment=new.pk,
        previous=appt.pk,
        starts_at=starts_at,
    )
    _event(
        opp, "FOLLOWUP_SET", actor, note="Meeting rescheduled", due_at=starts_at, appointment=new.pk
    )
    return _meeting_dict(new)


def detail(actor, opportunity_id):
    """One pipeline parent for its RM: proposals, Goal Planning, call history, event history."""
    opp = _own_opportunity(actor, opportunity_id, lock=False)
    calls = []
    if opp.lead_id:
        calls += [
            {
                "source": "LEAD_CALL",
                "id": c.pk,
                "at": c.called_at,
                "logged_at": c.logged_at,
                "outcome": c.outcome,
                "next_followup_at": c.next_followup_at,
            }
            for c in LeadCall.objects.filter(lead_id=opp.lead_id, correction__isnull=True)
        ]
    calls += [
        {
            "source": "RM_ACTIVITY",
            "id": a.pk,
            "at": a.occurred_at,
            "logged_at": a.logged_at,
            "outcome": a.outcome,
            "next_followup_at": a.next_followup_at,
        }
        for a in RmActivity.objects.filter(
            opportunity=opp, corrected_by__isnull=True, kind__is_call=True
        )
    ]
    calls.sort(key=lambda c: c["logged_at"], reverse=True)
    row = next((r for r in pipeline_rows(actor)["items"] if r["id"] == opp.pk), None) or {}
    return {
        "id": opp.pk,
        "stage": opp.stage,
        "lifecycle": lifecycle_state(opp),
        "kind": _kind(opp),
        "allowed_outcomes": list(OUTCOMES[_kind(opp)])
        if opp.stage == OpportunityStage.OPEN
        else [],
        "origin": opp.pipeline_origin,
        "lead_id": opp.lead_id,
        "client_id": opp.client_id,
        "name": opp.client.name if opp.client_id else opp.lead.name,
        "interested_at": opp.interested_at,
        "version": opp.version,
        "followup_at": row.get("followup_at"),
        "bucket": row.get("bucket", "other"),
        "last_activity_at": row.get("last_activity_at"),
        "goal_planning": [
            {"at": e.created_at, "note": e.note, "by": e.actor_id, **e.detail}
            for e in opp.events.filter(kind="GOAL_PLANNING").order_by("-id")
        ],
        "proposals": [proposal_dict(p) for p in opp.proposals.select_related("request")],
        "calls": calls,
        "meetings": [
            _meeting_dict(a) for a in _party_appointments(opp).order_by("-starts_at", "-id")
        ],
        "events": [{"kind": e.kind, "at": e.created_at, "note": e.note} for e in opp.events.all()],
    }


def link_calls(*, actor, items, reason: str = ""):
    """Declare that rows from different stores are ONE real call: R08 / R15 then count it once.
    `items` = [("LEAD_CALL"|"RM_ACTIVITY"|"SOURCING_CONTACT", id), ...] (at least two). Append-only;
    a row can belong to one key only. Requires the same permission as logging work."""
    import uuid

    from .models import CallLink, CallSource

    _need_work(actor)
    items = list(dict.fromkeys((str(s), int(i)) for s, i in items))
    if len(items) < 2 or any(s not in CallSource.values for s, _ in items):
        raise FieldValidationError(
            fields={"items": ["Give at least two calls from the known call sources."]}
        )
    key = uuid.uuid4().hex
    with transaction.atomic():
        existing = {
            (s, i): k
            for s, i, k in CallLink.objects.filter(
                source__in=[s for s, _ in items], source_id__in=[i for _, i in items]
            ).values_list("source", "source_id", "canonical_key")
            if (s, i) in items
        }
        if existing:
            key = next(iter(existing.values()))
        for s, i in items:
            if (s, i) not in existing:
                CallLink.objects.create(
                    source=s, source_id=i, canonical_key=key, created_by=actor, reason=reason[:300]
                )
    audit.record(
        action="crm.call_linked",
        entity_type="crm_call_link",
        entity_id=0,
        actor=actor,
        new={"key": key, "items": [list(x) for x in items]},
    )
    return key
