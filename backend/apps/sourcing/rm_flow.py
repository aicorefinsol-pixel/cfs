"""RM-first qualification of SIP / Lumpsum leads (workflow RM_FIRST).

Any employee creates the lead and picks the responsible RM (identity 1: source, immutable;
identity 2: assigned RM). The RM, not Operations, owns the first stages:

  First Contact (2h) -> Product Proposal and the client's ACTUAL answer per product
       interested   -> an Operations request is opened for THAT product (ops_flow)
       call back    -> a dated follow-up is required
       not interested -> recorded with the objection; no request is created

There is no SLA on the proposal stage (none was specified). The RM never completes the
purchase and never touches the Operations request; Operations never edits the RM's call log or
proposals. The source employee sees the whole journey read-only."""

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import access, sla_services
from .errors import SourcingConflict, SourcingDenied, SourcingVersionConflict
from .lead_common import event, notify, work_credit
from .models import (
    OPEN_STATUSES,
    AssignmentKind,
    EventKind,
    LeadProposal,
    Product,
    ProposalResponse,
    SlaStage,
    SourcedProspect,
    SourcingAssignment,
    SourcingStatus,
    WorkRole,
)
from .services import ENTITY, get_visible

RM_FIRST, OPS_REQUEST = "RM_FIRST", "OPS_REQUEST"
SELLABLE = (Product.SIP, Product.LUMPSUM)
# The products the RM may choose on the Purpose / Product stage. Loan and Insurance are recorded as
# the chosen product;
# they are raised through their own existing lead workflows (they have no Operations request here).
SELECTABLE = (Product.SIP, Product.LUMPSUM, Product.LOAN, Product.INSURANCE)


def _bump(p, **f):
    for k, v in f.items():
        setattr(p, k, v)
    p.version += 1
    p.save()


def _lead(actor, pk, version=None) -> SourcedProspect:
    p = get_visible(actor, pk, lock=True)
    if p.workflow != RM_FIRST:
        raise SourcingConflict("This is not an RM-first SIP / Lumpsum lead.")
    if version is not None and p.version != version:
        raise SourcingVersionConflict()
    return p


def _rm_access(actor, p):
    """The assigned RM (or Admin). Source and Operations are read-only on the RM's work."""
    if access.is_admin(actor) or (
        p.assigned_rm_id
        and access.employee_of(actor)
        and access.employee_of(actor).pk == p.assigned_rm_id
    ):
        return p.assigned_rm
    raise SourcingDenied()


def _open(p):
    if p.status not in OPEN_STATUSES:
        raise SourcingConflict("This lead is closed.")


def begin(p, actor) -> None:
    """Lead created: the RM's 2h First Contact clock starts now and the RM is told."""
    sla_services.start(p, SlaStage.RM_FIRST_CONTACT, p.assigned_rm, actor=actor)
    SourcingAssignment.objects.create(
        prospect=p,
        kind=AssignmentKind.PROCESSING,
        employee=p.assigned_rm,
        previous_employee=None,
        assigned_by=actor,
        reason="RM selected by the lead creator",
    )
    notify(
        [p.assigned_rm.user] if p.assigned_rm.user_id else [],
        f"New lead for you: {p.lead_no} {p.name}",
        f"{p.source_employee.full_name if p.source_employee_id else 'Admin'} "
        f"raised a {p.get_product_display()} lead. "
        "First contact is due within 2 working hours.",
        f"lead-new:{p.pk}",
    )


def first_contact_done(p, actor, emp) -> None:
    row = sla_services.complete(p, SlaStage.RM_FIRST_CONTACT, emp, actor=actor)
    if row is not None:
        work_credit(p, emp, WorkRole.RM, "FIRST_CONTACT", sla=row)
        if p.stage in ("ASSIGNED", "SUBMITTED"):
            old = p.stage
            _bump(p, stage="CONTACTED")
            event(p, EventKind.STAGE, actor, old=old, new="CONTACTED", meta={"system": True})


def _amount(raw):
    if raw in (None, ""):
        return None
    try:
        v = Decimal(str(raw))
    except InvalidOperation:
        raise FieldValidationError(fields={"expected_amount": ["Enter a number."]}) from None
    if v < 0:
        raise FieldValidationError(fields={"expected_amount": ["It cannot be negative."]})
    return v


@transaction.atomic
def propose_product(*, actor, prospect_id: int, version: int, data: dict) -> LeadProposal:
    p = _lead(actor, prospect_id, version)
    rm = _rm_access(actor, p)
    _open(p)
    if sla_services.open_clock(p, SlaStage.RM_FIRST_CONTACT) is not None:
        raise SourcingConflict("Log the first contact before proposing products.")
    product = data.get("product")
    if product not in SELLABLE:
        raise FieldValidationError(fields={"product": ["Choose SIP or Lumpsum."]})
    if p.goal_planning_at is not None and p.selected_product != product:
        # Goal Planning never replaces the product choice: once it is used, the next stage needs the
        # selected product.
        raise FieldValidationError(
            fields={
                "product": [
                    "Select the product first (SIP, Lumpsum, Loan or Insurance), then propose it."
                ]
            }
        )
    now = timezone.now()
    try:
        with transaction.atomic():
            prop = LeadProposal.objects.create(
                prospect=p,
                product=product,
                proposed_at=now,
                proposed_by=rm or access.employee_of(actor),
                notes=(data.get("notes") or "")[:2000],
            )
    except IntegrityError:
        raise SourcingConflict("This product is already proposed on the lead.") from None
    work_credit(p, prop.proposed_by, WorkRole.RM, f"PROPOSAL_{product}")
    if p.stage in ("ASSIGNED", "CONTACTED"):
        _bump(p, stage="PROPOSED")
    else:
        _bump(p)
    event(
        p,
        EventKind.PROPOSAL,
        actor,
        new=product,
        note=prop.notes,
        meta={"proposal": prop.pk, "product": product},
    )
    record(
        action="sourcing.product_proposed",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"product": product},
    )
    return prop


@transaction.atomic
def save_goal_planning(*, actor, prospect_id: int, version: int, note: str = "") -> SourcedProspect:
    """Goal Planning on the Purpose / Product stage. It is recorded and restarts the stage clock (a
        NEW cycle; earlier
    cycles stay on record), and the lead stays where it is: it never advances, and it is never a
    product choice."""
    p = _lead(actor, prospect_id, version)
    rm = _rm_access(actor, p)
    _open(p)
    if sla_services.open_clock(p, SlaStage.RM_FIRST_CONTACT) is not None:
        raise SourcingConflict("Log the first contact before Goal Planning.")
    if p.proposals.exists():
        raise SourcingConflict(
            "A product is already proposed on this lead; Goal Planning can no longer be changed."
        )
    emp = rm or access.employee_of(actor)
    now = timezone.now()
    first = p.goal_planning_at is None
    row = sla_services.restart(
        p,
        SlaStage.RM_PRODUCT_SELECTION,
        emp or p.assigned_rm,
        actor=actor,
        reason="Goal Planning saved",
        at=now,
    )
    _bump(
        p, goal_planning_at=now, goal_planning_by=emp, goal_planning_note=(note or "").strip()[:500]
    )
    event(
        p,
        EventKind.NOTE,
        actor,
        new="GOAL_PLANNING",
        note=(note or "").strip()[:500] or "Goal Planning selected",
        meta={
            "goal_planning": True,
            "first": first,
            "sla": row.pk,
            "cycle": row.cycle,
            "stage": p.stage,
        },
    )
    record(
        action="sourcing.goal_planning_saved",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"cycle": row.cycle, "stage": p.stage},
    )
    return p


@transaction.atomic
def select_product(*, actor, prospect_id: int, version: int, product: str) -> SourcedProspect:
    """The RM chooses ONE product (SIP, Lumpsum, Loan or Insurance). This is what unlocks the next
        stage; the lead's
    stage does not change here. The selection can be corrected until a product is proposed."""
    p = _lead(actor, prospect_id, version)
    rm = _rm_access(actor, p)
    _open(p)
    if sla_services.open_clock(p, SlaStage.RM_FIRST_CONTACT) is not None:
        raise SourcingConflict("Log the first contact before choosing the product.")
    if product not in [str(x) for x in SELECTABLE]:
        raise FieldValidationError(fields={"product": ["Choose SIP, Lumpsum, Loan or Insurance."]})
    if p.proposals.exists():
        raise SourcingConflict("A product is already proposed on this lead.")
    emp = rm or access.employee_of(actor)
    now = timezone.now()
    row = sla_services.complete(p, SlaStage.RM_PRODUCT_SELECTION, emp, actor=actor, at=now)
    old = p.selected_product
    _bump(p, selected_product=product, selected_product_at=now)
    event(
        p,
        EventKind.NOTE,
        actor,
        old=old,
        new=f"PRODUCT:{product}",
        note=f"Product selected: {product}",
        meta={"selected_product": product, "sla": row.pk if row else None, "stage": p.stage},
    )
    record(
        action="sourcing.product_selected",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"product": product},
    )
    return p


@transaction.atomic
def record_response(
    *, actor, prospect_id: int, version: int, proposal_id: int, data: dict
) -> LeadProposal:
    p = _lead(actor, prospect_id, version)
    rm = _rm_access(actor, p)
    _open(p)
    prop = LeadProposal.objects.select_for_update().filter(pk=proposal_id, prospect=p).first()
    if prop is None:
        raise SourcingConflict("Proposal not found on this lead.")
    if prop.response in (ProposalResponse.INTERESTED, ProposalResponse.NOT_INTERESTED):
        raise SourcingConflict("The client's final answer for this product is already recorded.")
    resp = data.get("response")
    if resp not in (
        ProposalResponse.INTERESTED,
        ProposalResponse.CALLBACK,
        ProposalResponse.NOT_INTERESTED,
    ):
        raise FieldValidationError(
            fields={"response": ["Choose interested, call back or not interested."]}
        )
    objection = (data.get("objection") or "").strip()
    nxt = data.get("next_followup_at")
    now = timezone.now()
    if resp == ProposalResponse.NOT_INTERESTED and not objection:
        raise FieldValidationError(fields={"objection": ["Record the client's reason."]})
    if resp == ProposalResponse.CALLBACK:
        if nxt is None or nxt <= now:
            raise FieldValidationError(
                fields={"next_followup_at": ["Set a future follow-up time."]}
            )
    prop.response, prop.responded_at = resp, now
    prop.interest_level = (data.get("interest_level") or "")[:10]
    prop.objection = objection[:500]
    prop.next_followup_at = nxt
    prop.expected_amount = _amount(data.get("expected_amount"))
    prop.version += 1
    prop.save()
    if resp == ProposalResponse.CALLBACK:
        from .workflow_services import _add_followup

        _add_followup(
            p, actor, nxt, f"{prop.product}: {objection or 'client asked for a call back'}"
        )
    request = None
    if resp == ProposalResponse.INTERESTED:
        from . import ops_flow

        request = ops_flow.open_request(p, prop, actor)
        work_credit(p, rm or p.assigned_rm, WorkRole.RM, f"INTERESTED_{prop.product}")
        if p.stage in ("PROPOSED", "CONTACTED", "ASSIGNED"):
            _bump(p, stage="IN_PIPELINE")
    else:
        _bump(p)
    event(
        p,
        EventKind.PROPOSAL,
        actor,
        new=f"{prop.product}:{resp}",
        note=objection or "",
        meta={
            "proposal": prop.pk,
            "product": prop.product,
            "response": resp,
            "request": request.pk if request else None,
        },
    )
    record(
        action="sourcing.proposal_response",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"product": prop.product, "response": resp},
    )
    resolve(p, actor)
    return prop


def resolve(parent: SourcedProspect, actor) -> None:
    """Close the canonical RM-first lead once every product is settled. The parent carries no
    credit of its own: credit sits on each completed request."""
    if parent.status not in OPEN_STATUSES:
        return
    props = list(parent.proposals.select_related("request"))
    if not props or any(
        pr.response in (ProposalResponse.PENDING, ProposalResponse.CALLBACK) for pr in props
    ):
        return
    reqs = [pr.request for pr in props if pr.request_id]
    if any(r.status in OPEN_STATUSES for r in reqs):
        return
    done = any(r.status == SourcingStatus.COMPLETED for r in reqs)
    parent.refresh_from_db()
    now = timezone.now()
    if done:
        _bump(parent, status=SourcingStatus.COMPLETED, stage="VERIFIED", closed_at=now)
        event(
            parent,
            EventKind.STAGE,
            actor,
            new="VERIFIED",
            note="All products settled",
            meta={"system": True},
        )
    else:
        why = "No product went ahead"
        _bump(
            parent,
            status=SourcingStatus.NOT_INTERESTED if not reqs else SourcingStatus.FAILED,
            stage="NOT_INTERESTED",
            closed_at=now,
            close_reason=why,
        )
        event(parent, EventKind.NOT_INTERESTED, actor, new=parent.status, note=why)
        sla_services.stop_open_clocks(parent, actor, why)  # a closed lead carries no running clock


@transaction.atomic
def reassign_rm(
    *, actor, prospect_id: int, version: int, rm_id: int, reason: str
) -> SourcedProspect:
    """Admin, or the current RM's reporting manager, moves the lead to another RM. The earlier
    RM's call log, proposals and stage clocks stay with that RM; open follow-ups and the open
    First Contact clock move on; the source employee never changes."""
    from .workflow_services import active_rms

    p = _lead(actor, prospect_id, version)
    _open(p)
    me = access.employee_of(actor)
    mgr = bool(me and p.assigned_rm and p.assigned_rm.reporting_manager_id == me.pk)
    if not (access.is_admin(actor) or mgr):
        raise SourcingDenied()
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for the change."]})
    rm = next((e for e in active_rms() if e.pk == rm_id), None)
    if rm is None:
        raise FieldValidationError(fields={"rm": ["Choose an active Relationship Manager."]})
    if rm.pk == p.assigned_rm_id:
        raise FieldValidationError(fields={"rm": ["This RM is already assigned."]})
    prev = p.assigned_rm
    _bump(
        p,
        assigned_rm=rm,
        processing_employee=rm,
        processing_department=rm.department or p.processing_department,
    )
    sla_services.hold(p, rm)  # only clocks still waiting; held clocks keep their person
    moved = p.followups.filter(status="PENDING").update(assigned_employee=rm)
    SourcingAssignment.objects.create(
        prospect=p,
        kind=AssignmentKind.PROCESSING,
        employee=rm,
        previous_employee=prev,
        assigned_by=actor,
        reason=reason[:500],
    )
    for r in p.requests.filter(status__in=OPEN_STATUSES):
        r.assigned_rm, r.client_owner = rm, rm
        r.version += 1
        r.save()
    event(
        p,
        EventKind.ASSIGNED,
        actor,
        note=f"RM {prev.full_name} -> {rm.full_name}: {reason}",
        meta={"rm": rm.pk, "previous_rm": prev.pk, "followups_moved": moved},
    )
    record(
        action="sourcing.rm_reassigned",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"rm_id": rm.pk, "previous": prev.pk, "reason": reason},
    )
    notify(
        [rm.user] if rm.user_id else [],
        f"Lead moved to you: {p.lead_no} {p.name}",
        reason,
        f"lead-rm:{p.pk}:{rm.pk}",
    )
    return p


def snapshot(p) -> dict:
    out = []
    for pr in p.proposals.select_related("proposed_by", "request").order_by("id"):
        out.append(
            {
                "id": pr.pk,
                "product": pr.product,
                "response": pr.response,
                "proposed_at": pr.proposed_at,
                "proposed_by": pr.proposed_by.full_name,
                "notes": pr.notes,
                "responded_at": pr.responded_at,
                "interest_level": pr.interest_level,
                "objection": pr.objection,
                "next_followup_at": pr.next_followup_at,
                "expected_amount": str(pr.expected_amount)
                if pr.expected_amount is not None
                else None,
                "request": (
                    {
                        "id": pr.request_id,
                        "lead_no": pr.request.lead_no,
                        "status": pr.request.status,
                        "stage": pr.request.stage,
                    }
                    if pr.request_id
                    else None
                ),
            }
        )
    return {"proposals": out}
