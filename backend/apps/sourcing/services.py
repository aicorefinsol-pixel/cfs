"""Common business sourcing: submit, route, assign / claim, work, link, close, targets."""

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import access, quarters
from .errors import (
    DuplicateSourcedProspect,
    SourcingConflict,
    SourcingDenied,
    SourcingNotFound,
    SourcingVersionConflict,
)
from .models import (
    OPEN_STATUSES,
    PROCESSING_DEPARTMENT,
    AssignmentKind,
    CommonTarget,
    CreditState,
    EventKind,
    FollowUpStatus,
    Product,
    QuarterFinalization,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingAssignment,
    SourcingCredit,
    SourcingStatus,
)

ENTITY = "sourcing_prospect"


def name_key(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "").casefold()
    return re.sub(r"\s+", " ", text).strip()[:160]


def _mobile(raw) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    return digits[-10:] if len(digits) >= 10 else digits


def _event(prospect, kind, actor, *, old="", new="", note="", meta=None):
    SourcedProspectEvent.objects.create(
        prospect=prospect,
        kind=kind,
        old_status=old,
        new_status=new,
        note=note[:2000],
        actor=actor,
        meta=meta or {},
    )


# --- visibility -------------------------------------------------------------------------------


def visible(user):
    """Own sourced prospects; the processing department's queue / own assignments; Admin: all.
    Anything else is invisible (404, never 403)."""
    from django.db.models import Q

    qs = SourcedProspect.objects.select_related(
        "source_employee",
        "processing_employee",
        "processing_department",
        "credit",
        "assigned_rm",
        "parent",
        "created_by",
    )
    if access.is_admin(user):
        return qs
    emp = access.employee_of(user)
    if emp is None:
        return qs.none()
    cond = Q(source_employee=emp) | Q(processing_employee=emp) | Q(assigned_rm=emp)
    if emp.department_id:
        # the unassigned queue of the employee's own processing department
        cond |= Q(processing_department_id=emp.department_id, processing_employee__isnull=True)
        # a department manager (who may assign / reassign) sees the department's whole pipeline
        if access.is_manager_of_own_department(user):
            cond |= Q(processing_department_id=emp.department_id)
    return qs.filter(cond)


def get_visible(user, pk: int, *, lock=False) -> SourcedProspect:
    qs = visible(user)
    if lock:
        qs = qs.select_for_update(of=("self",))
    row = qs.filter(pk=pk).first()
    if row is None:
        raise SourcingNotFound()
    return row


# --- submit -----------------------------------------------------------------------------------


@transaction.atomic
def submit_prospect(*, actor, data: dict) -> SourcedProspect:
    """Any active employee sources a prospect. The source employee is the caller, for ever.

    An Admin who has NO employee record may also create a lead (Dec 2026, Option A): created_by is
    that
    Admin, source_employee stays NULL, nobody earns sourcing credit, and the lead follows the normal
    workflow. An Admin who does have an employee record is treated as that employee, as before."""
    from apps.org.models import Department

    source = access.employee_of(actor)
    if source is None and not access.is_admin(actor):
        raise SourcingDenied()
    try:
        product = Product(data.get("product"))
    except ValueError:
        raise FieldValidationError(
            fields={"product": ["Choose Insurance, Loan, SIP or Lumpsum."]}
        ) from None
    existing_client = _existing_client(
        source, data.get("existing_client"), actor, data.get("mobile")
    )
    data = _prefill_from_client(existing_client, data)
    name = (data.get("name") or "").strip()
    if not name:
        raise FieldValidationError(fields={"name": ["Enter the prospect's name."]})
    organization = (data.get("organization_name") or "").strip()
    # Organization name is maintained on Marketing Lead Management records. It is optional
    # on this separate company-sourcing flow; keep it when another trusted flow supplies it.
    mobile = _mobile(data.get("mobile"))
    if len(mobile) != 10:
        raise FieldValidationError(fields={"mobile": ["Enter a 10-digit mobile number."]})
    value = data.get("estimated_value")
    if value in (None, ""):
        value = None
    else:
        try:
            value = Decimal(str(value))
        except InvalidOperation:
            raise FieldValidationError(fields={"estimated_value": ["Enter a number."]}) from None
        if value < 0:
            raise FieldValidationError(fields={"estimated_value": ["It cannot be negative."]})
    dept = Department.objects.filter(code=PROCESSING_DEPARTMENT[product]).first()
    if dept is None:
        raise SourcingConflict("The processing department does not exist.")
    workflow, rm = "STANDARD", None
    if product == Product.INSURANCE:
        workflow = "INS_V2"
    elif product in (Product.SIP, Product.LUMPSUM):
        from .workflow_services import active_rms

        wanted = _int(data.get("assigned_rm"))
        if (
            wanted is None
            and source is not None
            and existing_client is not None
            and existing_client.assigned_rm_id == source.pk
        ):
            wanted = (
                source.pk
            )  # the client's responsible RM submits from the client's own profile: no re-selection
        rm = next((e for e in active_rms() if e.pk == wanted), None)
        if rm is None:
            raise FieldValidationError(
                fields={
                    "assigned_rm": [
                        "Select the Relationship Manager who will contact this prospect."
                    ]
                }
            )
        workflow, dept = "RM_FIRST", (rm.department or dept)
    elif product == Product.LOAN:
        # Loan P4 (7 Dec 2026): the referring RM is the RM who submitted it (from a client profile
        # or directly) or one the creator names; a non-RM creator may leave it empty.
        from .workflow_services import active_rms

        wanted = _int(data.get("assigned_rm"))
        rms = {e.pk: e for e in active_rms()}
        if wanted is not None:
            rm = rms.get(wanted)
            if rm is None:
                raise FieldValidationError(
                    fields={"assigned_rm": ["Choose an active Relationship Manager."]}
                )
        elif source is not None and source.pk in rms:
            rm = source
    key = name_key(name)
    if SourcedProspect.objects.filter(
        product=product, name_key=key, mobile=mobile, status__in=OPEN_STATUSES
    ).exists():
        raise DuplicateSourcedProspect()
    try:
        with transaction.atomic():
            prospect = SourcedProspect.objects.create(
                product=product,
                name=name[:150],
                organization_name=organization[:150],
                name_key=key,
                mobile=mobile,
                details=(data.get("details") or "")[:2000],
                estimated_value=value,
                source_employee=source,
                processing_department=dept,
                created_by=actor,
                workflow=workflow,
                assigned_rm=rm,
                processing_employee=rm if workflow == "RM_FIRST" else None,
                status=SourcingStatus.ASSIGNED
                if workflow == "RM_FIRST"
                else SourcingStatus.SUBMITTED,
                stage="ASSIGNED" if workflow == "RM_FIRST" else "SUBMITTED",
                client_owner=rm if workflow == "RM_FIRST" else None,
                existing_client=existing_client,
                origin=(data.get("origin") or "LEADS")[:24],
            )
    except IntegrityError:  # the partial unique index is the real guard under concurrency
        raise DuplicateSourcedProspect() from None
    if product == Product.INSURANCE:
        prospect.insurance_prospect = _route_to_insurance(actor, prospect, data)
        prospect.save(update_fields=["insurance_prospect"])
    _event(
        prospect,
        EventKind.SUBMITTED,
        actor,
        new=prospect.status,
        note=prospect.details,
        meta={
            "stage": "SUBMITTED",
            "workflow": workflow,
            "origin": prospect.origin,
            "existing_client": existing_client.pk if existing_client else None,
            **({"admin_created": True} if source is None else {}),
        },
    )
    if workflow == "INS_V2":
        from . import insurance_flow

        insurance_flow.begin(prospect, actor)
    elif workflow == "RM_FIRST":
        from . import rm_flow

        rm_flow.begin(prospect, actor)
    elif product == Product.LOAN:
        from . import loan_flow

        loan_flow.begin(
            prospect,
            actor,
            referring_rm=rm,
            loan_need=data.get("loan_need") or "",
            documents_held=data.get("documents_held"),
        )
    record(
        action="sourcing.prospect_submitted",
        entity_type=ENTITY,
        entity_id=prospect.pk,
        actor=actor,
        new={"product": product, "department": dept.code},
        extra={
            "source_employee_id": source.pk if source else None,
            **({"admin_created": True} if source is None else {}),
        },
    )
    return prospect


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _existing_client(source, raw, actor, mobile=None):
    """The CFS client a lead is attached to. The caller's own client (RM profile) or any client for
        Admin are
    allowed by id. Any other employee may link a client ONLY by quoting that client's own mobile
    number, so a
    guessed id never opens or attaches an unrelated client (no IDOR)."""
    if raw in (None, ""):
        return None
    from apps.clients.models import Client

    c = Client.objects.filter(pk=_int(raw), is_active=True).first()
    own = c is not None and (
        access.is_admin(actor) or (source is not None and c.assigned_rm_id == source.pk)
    )
    same_mobile = c is not None and mobile and _mobile(mobile) == (c.mobile_normalized or "")
    if c is None or not (own or same_mobile):
        raise FieldValidationError(
            fields={"existing_client": ["Choose a client whose mobile number matches this lead."]}
        )
    return c


def _prefill_from_client(client, data):
    data = dict(data)
    if client is None:
        return data
    data["name"] = (data.get("name") or "").strip() or client.name
    data["mobile"] = data.get("mobile") or client.mobile_normalized
    data["origin"] = "RM_CLIENT"
    return data


def _route_to_insurance(actor, prospect, data):
    """Reuse insurance.Prospect: created unassigned in the Insurance queue, source recorded."""
    from apps.insurance import services as ins
    from apps.insurance.models import InsuranceOption, OptionKind

    other = InsuranceOption.objects.filter(kind=OptionKind.SOURCE_CATEGORY, code="OTHER").first()
    if other is None or not data.get("insurance_type"):
        raise FieldValidationError(
            fields={"insurance_type": ["Choose the insurance type for an Insurance prospect."]}
        )
    created = ins.create_prospect(
        actor=actor,
        sourced_by=prospect.source_employee,
        admin_sourced=prospect.source_employee_id is None,
        data={
            "name": prospect.name,
            "insurance_type": data["insurance_type"],
            "insurance_type_details": data.get("insurance_type_details", ""),
            "source_category": other.pk,
            "source_details": "Company-wide sourcing (employee referral)",
            "estimated_premium": data.get("estimated_value") or "",
            "initial_remarks": prospect.details,
        },
    )
    return created


# --- assign / claim / work --------------------------------------------------------------------


def _check_version(prospect, version):
    if prospect.version != version:
        raise SourcingVersionConflict()


def _open(prospect):
    if prospect.status not in OPEN_STATUSES:
        raise SourcingConflict("This prospect is closed.")


@transaction.atomic
def assign(
    *, actor, prospect_id: int, version: int, employee_id: int | None, claim=False, reason: str = ""
):
    from apps.org.models import Employee

    p = get_visible(actor, prospect_id, lock=True)
    _check_version(p, version)
    _open(p)
    if p.workflow == "RM_FIRST":
        raise SourcingConflict(
            "An RM-first lead is moved to another RM with the RM reassignment action."
        )
    me = access.employee_of(actor)
    if claim:
        if p.product == Product.INSURANCE or not access.processes_product(actor, p.product):
            raise SourcingDenied()
        target = me
    else:
        if not access.can_assign(actor, p.product):
            raise SourcingDenied()
        target = Employee.objects.filter(
            pk=employee_id, is_active=True, department_id=p.processing_department_id
        ).first()
        if target is None:
            raise FieldValidationError(
                fields={"employee": ["Choose an active employee of the processing department."]}
            )
    old = p.status
    previous = p.processing_employee
    if previous is not None and previous.pk == target.pk:
        raise FieldValidationError(
            fields={"employee": ["The prospect is already assigned to this employee."]}
        )
    p.processing_employee = target
    p.status = SourcingStatus.ASSIGNED if p.status == SourcingStatus.SUBMITTED else p.status
    if p.stage in ("", "SUBMITTED"):
        p.stage = "ASSIGNED"
    p.version += 1
    p.save()
    if p.insurance_prospect_id:
        _assign_insurance(actor, p, target)
    SourcingAssignment.objects.create(
        prospect=p,
        kind=AssignmentKind.PROCESSING,
        employee=target,
        previous_employee=previous,
        assigned_by=actor,
        reason=(reason or "")[:500],
    )
    moved = p.followups.filter(status=FollowUpStatus.PENDING).update(assigned_employee=target)
    from . import sla_services

    sla_services.hold(p, target)  # clocks still waiting in the queue are now held by this person
    note = f"{previous.full_name if previous else 'queue'} -> {target.full_name}"
    if reason:
        note += f": {reason.strip()}"
    _event(
        p,
        EventKind.ASSIGNED,
        actor,
        old=old,
        new=p.status,
        note=note,
        meta={
            "employee_id": target.pk,
            "previous_employee_id": previous.pk if previous else None,
            "followups_moved": moved,
            "claim": bool(claim),
        },
    )
    record(
        action="sourcing.prospect_assigned",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"processing_employee_id": target.pk},
    )
    return p


def _assign_insurance(actor, p, target):
    """Hand the linked insurance.Prospect to the processing employee. The caller is already proven
    authorised (Admin or Insurance Manager, see access.can_assign); an unassigned prospect is
    outside Insurance's assigned-only scope, so the hand-over is written here, with the same
    history event and audit record an Insurance edit writes. The source employee is untouched."""
    from apps.insurance import services as ins
    from apps.insurance.models import EventKind as InsEvent
    from apps.insurance.models import Prospect, ProspectEvent

    ip = Prospect.objects.select_for_update(of=("self",)).get(pk=p.insurance_prospect_id)
    old = ip.responsible_employee_id
    ip.responsible_employee = target
    ip.version += 1
    ip.updated_by = actor
    ip.save()
    ProspectEvent.objects.create(
        prospect=ip,
        kind=InsEvent.DETAILS_UPDATED,
        old_status="",
        new_status="",
        changes={"responsible_employee": {"old": old, "new": target.pk}, "via": "company_sourcing"},
        actor=actor,
    )
    record(
        action=ins.AUDIT_UPDATED,
        entity_type=ins.ENTITY,
        entity_id=ip.pk,
        actor=actor,
        old={"responsible_employee": old},
        new={"responsible_employee": target.pk},
        extra={"via": "company_sourcing"},
    )


@transaction.atomic
def set_status(*, actor, prospect_id: int, version: int, status: str, note: str = ""):
    """Processing employee (or Admin) moves an open prospect between IN_PROGRESS, FAILED, CANCELLED.
    COMPLETED is never set by hand: only a verified completion event completes a prospect."""
    p = get_visible(actor, prospect_id, lock=True)
    _check_version(p, version)
    _open(p)
    me = access.employee_of(actor)
    allowed = access.is_admin(actor) or (me and p.processing_employee_id == me.pk)
    if status == SourcingStatus.CANCELLED and me and p.source_employee_id == me.pk:
        allowed = True  # the source may withdraw their own prospect
    if not allowed:
        raise SourcingDenied()
    if status not in (SourcingStatus.IN_PROGRESS, SourcingStatus.FAILED, SourcingStatus.CANCELLED):
        raise FieldValidationError(
            fields={"status": ["Choose In progress, Failed or Cancelled. Completion is automatic."]}
        )
    if status in (SourcingStatus.FAILED, SourcingStatus.CANCELLED) and not (note or "").strip():
        raise FieldValidationError(fields={"note": ["Give the reason."]})
    if SourcingCredit.objects.filter(prospect=p, state=CreditState.CREDITED).exists():
        raise SourcingConflict("A credited prospect cannot be closed.")
    old = p.status
    p.status = status
    if status != SourcingStatus.IN_PROGRESS:
        p.closed_at, p.close_reason = timezone.now(), note[:500]
    p.version += 1
    p.save()
    if status != SourcingStatus.IN_PROGRESS:
        from .workflow_services import cancel_pending_followups

        cancel_pending_followups(p, actor, f"Prospect {status.lower()}")
    _event(p, EventKind.STATUS, actor, old=old, new=status, note=note)
    record(
        action="sourcing.prospect_status_changed",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        old={"status": old},
        new={"status": status, "note": note},
    )
    if status != SourcingStatus.IN_PROGRESS and p.workflow == "OPS_REQUEST" and p.parent_id:
        from . import rm_flow

        rm_flow.resolve(p.parent, actor)
    return p


@transaction.atomic
def log_activity(*, actor, prospect_id: int, kind: str, note: str):
    """Call / note log. The source employee, the processing employee and Admin may write it."""
    p = get_visible(actor, prospect_id, lock=True)
    me = access.employee_of(actor)
    ok = access.is_admin(actor) or (
        me and me.pk in (p.source_employee_id, p.processing_employee_id)
    )
    if not ok:
        raise SourcingDenied()
    note = (note or "").strip()
    if not note:
        raise FieldValidationError(fields={"note": ["Write what happened."]})
    if kind not in (EventKind.CALL, EventKind.NOTE):
        raise FieldValidationError(fields={"kind": ["Choose Call or Note."]})
    _event(p, kind, actor, note=note)
    return p


def timeline(user, prospect_id: int) -> list[dict]:
    """Everything the source employee may follow, oldest first: sourcing history (submission,
    assignment, status, calls, link, credit) plus, for Insurance, the Insurance module's own status
    changes and contact log of the linked prospect (reused, not copied)."""
    p = get_visible(user, prospect_id)
    rows = [
        {
            "id": f"s{e.pk}",
            "origin": "sourcing",
            "kind": e.kind,
            "old_status": e.old_status,
            "new_status": e.new_status,
            "note": e.note,
            "meta": e.meta or {},
            "actor_name": None
            if e.actor is None
            else (e.actor.get_full_name() or e.actor.get_username()),
            "created_at": e.created_at,
        }
        for e in p.events.select_related("actor").order_by("id")
    ]
    if p.insurance_prospect_id:
        from apps.insurance.models import InsuranceContact, ProspectEvent

        for e in (
            ProspectEvent.objects.filter(prospect_id=p.insurance_prospect_id)
            .exclude(new_status="", old_status="")
            .select_related("actor")
        ):
            rows.append(
                {
                    "id": f"ip{e.pk}",
                    "origin": "insurance",
                    "kind": "STAGE",
                    "old_status": e.old_status,
                    "new_status": e.new_status,
                    "note": "",
                    "meta": {},
                    "actor_name": None
                    if e.actor is None
                    else (e.actor.get_full_name() or e.actor.get_username()),
                    "created_at": e.created_at,
                }
            )
        for c in InsuranceContact.objects.filter(
            prospect_id=p.insurance_prospect_id
        ).select_related("logged_by"):
            rows.append(
                {
                    "id": f"ic{c.pk}",
                    "origin": "insurance",
                    "kind": "CALL",
                    "old_status": "",
                    "new_status": "",
                    "meta": {},
                    "note": f"{c.get_mode_display()} / {c.get_outcome_display()}: {c.notes}",
                    "actor_name": None
                    if c.logged_by is None
                    else (c.logged_by.get_full_name() or c.logged_by.get_username()),
                    "created_at": c.contacted_at,
                }
            )
    rows.sort(key=lambda r: r["created_at"])
    return rows


def transaction_candidates(user, prospect_id: int, q: str = "") -> list:
    """Existing CRM business transactions the processing employee (or Admin) may link to a Loan /
    SIP / Lumpsum prospect: read through the CRM's own scoped selector, restricted to the
    prospect's product bucket, not rejected / reversed, not already linked to another prospect."""
    from apps.crm import selectors as crm_selectors
    from apps.crm.models import TransactionStatus

    p = get_visible(user, prospect_id)
    me = access.employee_of(user)
    if p.product == Product.INSURANCE:
        raise SourcingConflict("An Insurance prospect completes through Convert to Client.")
    if not (access.is_admin(user) or (me and p.processing_employee_id == me.pk)):
        raise SourcingDenied()
    qs = (
        crm_selectors.transactions(user, {"q": q or ""})
        .filter(product_category__kpi_bucket=p.product)
        .exclude(status__in=[TransactionStatus.REJECTED, TransactionStatus.REVERSED])
    )
    qs = qs.exclude(
        pk__in=SourcedProspect.objects.exclude(pk=p.pk)
        .filter(transaction__isnull=False)
        .values("transaction_id")
    )
    return list(qs.order_by("-id")[:25])


@transaction.atomic
def link_transaction(*, actor, prospect_id: int, version: int, transaction_id: int):
    """Loan / SIP / Lumpsum: the processing employee links the crm.BusinessTransaction they
    submitted. Credit follows only when MIS / Ops VERIFY it (or immediately if it already is)."""
    from apps.crm.models import BusinessTransaction, TransactionStatus

    p = get_visible(actor, prospect_id, lock=True)
    _check_version(p, version)
    _open(p)
    me = access.employee_of(actor)
    if p.product == Product.INSURANCE:
        raise SourcingConflict("An Insurance prospect completes through Convert to Client.")
    if not (access.is_admin(actor) or (me and p.processing_employee_id == me.pk)):
        raise SourcingDenied()
    txn = (
        BusinessTransaction.objects.select_for_update()
        .select_related("product_category")
        .filter(pk=transaction_id)
        .first()
    )
    if txn is None or txn.product_category.kpi_bucket != p.product:
        raise FieldValidationError(
            fields={"transaction": [f"Choose a {p.product} business transaction."]}
        )
    if p.transaction_id == txn.pk:
        # linking the same transaction again changes nothing: no second event, no second credit
        return p
    if SourcedProspect.objects.filter(transaction=txn).exclude(pk=p.pk).exists():
        raise SourcingConflict("This transaction is already linked to another prospect.")
    if txn.status in (TransactionStatus.REJECTED, TransactionStatus.REVERSED):
        raise SourcingConflict("A rejected or reversed transaction cannot complete a prospect.")
    p.transaction = txn
    if p.status == SourcingStatus.SUBMITTED:
        p.status = SourcingStatus.IN_PROGRESS
    p.version += 1
    p.save()
    _event(p, EventKind.LINKED, actor, note=f"transaction {txn.pk} ({txn.status})")
    if txn.status == TransactionStatus.VERIFIED:
        from . import credit_services

        credit_services.on_transaction_verified(txn=txn, actor=actor)
    return p


# --- common quarterly targets (I15-I18) -------------------------------------------------------

INITIAL_TARGETS = {
    "I15": (Decimal("30000"), None),
    "I16": (Decimal("30000"), None),
    "I17": (Decimal("1"), Decimal("2000000")),
    "I18": (Decimal("300000"), None),
}


def target_for(code: str, quarter: date) -> CommonTarget | None:
    return (
        CommonTarget.objects.filter(code=code, effective_from__lte=quarter)
        .order_by("-effective_from", "-version")
        .first()
    )


@transaction.atomic
def set_target(
    *,
    actor,
    code: str,
    effective_from: date,
    target_value,
    min_average_ticket=None,
    reason: str = "",
) -> CommonTarget:
    """Admin only. Adds a NEW version; never edits one. A finalised (or already-ended quarter that
    was finalised) cannot receive a version.

    The target VALUE and the I17 minimum average ticket are versioned here. The line WEIGHT is not:
    scoring uses the approved Insurance plan (parent weight x child share), never this table, so the
    stored `weight` is the fixed 0.125 of the guide and cannot be set."""
    if not access.is_admin(actor):
        raise SourcingDenied()
    if code not in INITIAL_TARGETS:
        raise FieldValidationError(fields={"code": ["Choose I15, I16, I17 or I18."]})
    if effective_from != quarters.quarter_start(effective_from):
        raise FieldValidationError(
            fields={
                "effective_from": ["Use the first day of a quarter (1 Jan, 1 Apr, 1 Jul, 1 Oct)."]
            }
        )
    if QuarterFinalization.objects.filter(quarter_start__gte=effective_from).exists():
        raise FieldValidationError(
            fields={"effective_from": ["That quarter is finalised and can no longer be changed."]}
        )
    try:
        value = Decimal(str(target_value))
    except InvalidOperation:
        raise FieldValidationError(fields={"target_value": ["Enter a number."]}) from None
    if value <= 0:
        raise FieldValidationError(fields={"target_value": ["The target must be above zero."]})
    ticket = None
    if code == "I17":
        try:
            ticket = Decimal(
                str(
                    min_average_ticket
                    if min_average_ticket not in (None, "")
                    else INITIAL_TARGETS["I17"][1]
                )
            )
        except InvalidOperation:
            raise FieldValidationError(fields={"min_average_ticket": ["Enter a number."]}) from None
        if ticket <= 0:
            raise FieldValidationError(fields={"min_average_ticket": ["It must be above zero."]})
    previous = CommonTarget.objects.filter(code=code).order_by("-version").first()
    row = CommonTarget.objects.create(
        code=code,
        effective_from=effective_from,
        version=(previous.version + 1) if previous else 1,
        target_value=value,
        min_average_ticket=ticket,
        weight=Decimal("0.125"),
        reason=(reason or "")[:500],
        created_by=actor,
    )
    record(
        action="sourcing.target_changed",
        entity_type="sourcing_common_target",
        entity_id=row.pk,
        actor=actor,
        old={"value": str(previous.target_value)} if previous else None,
        new={
            "code": code,
            "value": str(value),
            "effective_from": str(effective_from),
            "version": row.version,
        },
        extra={"reason": row.reason},
    )
    return row


@transaction.atomic
def finalize_quarter(*, actor, quarter_start: date) -> QuarterFinalization:
    if not access.is_admin(actor):
        raise SourcingDenied()
    if quarter_start != quarters.quarter_start(quarter_start):
        raise FieldValidationError(fields={"quarter_start": ["Use the first day of a quarter."]})
    if quarters.quarter_end(quarter_start) >= timezone.localdate():
        raise FieldValidationError(fields={"quarter_start": ["The quarter has not ended yet."]})
    row, created = QuarterFinalization.objects.get_or_create(
        quarter_start=quarter_start, defaults={"finalized_by": actor}
    )
    if created:
        record(
            action="sourcing.quarter_finalized",
            entity_type="sourcing_common_target",
            entity_id=row.pk,
            actor=actor,
            new={"quarter_start": str(quarter_start)},
        )
    return row
