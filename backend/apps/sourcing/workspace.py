"""The interactive prospect page: one read model with everything the page needs (info, flow,
calls, follow-ups, assignment history, documents, evidence, client, credit, and what THIS caller
may do). The source employee gets the same read-only view; every action flag is False for them."""

from django.db.models import Max
from django.utils import timezone

from . import access, client_services, services, stages
from .models import (
    OPEN_STATUSES,
    FollowUpStatus,
    Product,
    SourcingCredit,
    SourcingStatus,
)
from .workflow_services import CLOSED_BY_USER


def _emp(e):
    return None if e is None else {"id": e.pk, "full_name": e.full_name}


def _user_name(u):
    return None if u is None else (u.get_full_name() or u.get_username())


def abilities(user, p) -> dict:
    admin = access.is_admin(user)
    processor = access.is_processor(user, p)
    manager = access.can_assign(user, p.product) and p.workflow != "RM_FIRST"
    is_open = p.status in OPEN_STATUSES
    assigned = p.processing_employee_id is not None
    rm_product = p.product in (Product.SIP, Product.LUMPSUM)
    return {
        "can_work": (admin or processor) and is_open and assigned,
        "can_assign": manager and is_open,
        "can_claim": (not assigned)
        and is_open
        and p.product != Product.INSURANCE
        and access.processes_product(user, p.product),
        "can_select_rm": rm_product and (admin or processor or manager) and is_open and assigned,
        "can_submit_evidence": processor
        and is_open
        and assigned
        and p.status in (SourcingStatus.ASSIGNED, SourcingStatus.IN_PROGRESS),
        "can_reopen": manager and p.status in CLOSED_BY_USER,
        "can_reverse": admin and p.status == SourcingStatus.COMPLETED,
        "can_manage_followups": (admin or processor or manager) and is_open and assigned,
        "read_only": not (admin or processor or manager),
    }


def lead_block(user, p) -> dict:
    """The unified-lead part of the workspace: identities, stage clocks, the product workflow's
    own records (quotations / payment, proposals / requests) and the work credits. The source
    employee, RM and Operations all read this; only the stage owner may act (abilities)."""
    from . import insurance_flow, rm_flow, sla_services
    from .models import LeadWorkCredit, SlaStage

    me = access.employee_of(user)
    admin = access.is_admin(user)
    held = bool(me and (p.processing_employee_id == me.pk))
    is_rm = bool(me and p.assigned_rm_id == me.pk)
    is_open = p.status in OPEN_STATUSES
    open_stages = set(p.slas.filter(completed_at__isnull=True).values_list("stage", flat=True))
    slas = sla_services.slas_of(p)
    can_act = (admin or held) and is_open
    ab = {
        "can_prepare_quotation": can_act and SlaStage.INS_QUOTATION in open_stages,
        "can_decide_quotation": can_act
        and p.workflow == "INS_V2"
        and p.quotations.filter(decision="PENDING").exists(),
        "can_share_payment_link": can_act and SlaStage.INS_PAYMENT_LINK in open_stages,
        "can_confirm_payment": can_act and SlaStage.INS_PAYMENT_CONFIRM in open_stages,
        "can_propose": (admin or is_rm)
        and is_open
        and p.workflow == "RM_FIRST"
        and SlaStage.RM_FIRST_CONTACT not in open_stages,
        "can_respond": (admin or is_rm) and is_open and p.workflow == "RM_FIRST",
        "can_reassign_rm": is_open
        and p.workflow == "RM_FIRST"
        and (admin or bool(me and p.assigned_rm and p.assigned_rm.reporting_manager_id == me.pk)),
        "can_record_kyc": can_act
        and p.workflow == "OPS_REQUEST"
        and not p.kyc_status
        and SlaStage.OPS_DOC_COLLECTION in open_stages,
        "can_complete_documents": can_act
        and p.kyc_status == "NO"
        and SlaStage.OPS_DOC_COLLECTION in open_stages,
        "can_collect_from_rm": can_act
        and p.workflow == "OPS_REQUEST"
        and p.kyc_status == "NO"
        and SlaStage.OPS_DOC_COLLECTION in open_stages
        and bool(p.assigned_rm_id)
        and not p.rm_document_requests.filter(status="ACTIVE")
        .exclude(task__status__in=("COMPLETED", "CANCELLED"))
        .exists(),
        "can_goal_plan": (admin or is_rm)
        and is_open
        and p.workflow == "RM_FIRST"
        and SlaStage.RM_FIRST_CONTACT not in open_stages
        and not p.proposals.exists(),
        "can_select_product": (admin or is_rm)
        and is_open
        and p.workflow == "RM_FIRST"
        and SlaStage.RM_FIRST_CONTACT not in open_stages
        and not p.proposals.exists(),
        "can_onboard": can_act
        and p.workflow == "OPS_REQUEST"
        and p.stage in ("DOCS_COLLECTED", "KYC_DONE"),
        "can_share_purchase_link": can_act and SlaStage.OPS_PURCHASE_LINK in open_stages,
        "can_record_outcome": can_act and SlaStage.OPS_PURCHASE_OUTCOME in open_stages,
        "can_submit_overdue_reason": bool(admin or held)
        and any(x["reason_required"] for x in slas),
    }
    out = {
        "lead_no": p.lead_no,
        "workflow": p.workflow,
        "origin": p.origin,
        "assigned_rm": _emp(p.assigned_rm),
        "existing_client": None
        if p.existing_client_id is None
        else {
            "id": p.existing_client_id,
            "name": p.existing_client.name,
            "code": p.existing_client.client_code,
        },
        "parent": None if p.parent_id is None else {"id": p.parent_id, "lead_no": p.parent.lead_no},
        "requests": [
            {
                "id": r.pk,
                "lead_no": r.lead_no,
                "product": r.product,
                "stage": r.stage,
                "stage_label": stages.label(r.product, r.stage),
                "status": r.status,
                "processing_employee": _emp(r.processing_employee),
            }
            for r in p.requests.select_related("processing_employee").order_by("id")
        ],
        "slas": slas,
        "abilities": ab,
        "work_credits": [
            {
                "employee": _emp(w.employee),
                "role": w.role,
                "kind": w.kind,
                "sla_met": w.sla_met,
                "at": w.occurred_at,
            }
            for w in LeadWorkCredit.objects.filter(prospect=p)
            .select_related("employee")
            .order_by("id")
        ],
        "role_of_viewer": (
            "admin"
            if admin
            else "source"
            if me and p.source_employee_id == me.pk
            else "rm"
            if is_rm
            else "processor"
            if held
            else "viewer"
        ),
    }
    if p.workflow == "INS_V2":
        out.update(insurance_flow.snapshot(p))
    if p.workflow == "RM_FIRST":
        out.update(rm_flow.snapshot(p))
        out["purpose_product"] = {
            "goal_planning": p.goal_planning_at is not None,
            "goal_planning_at": p.goal_planning_at,
            "goal_planning_note": p.goal_planning_note,
            "selected_product": p.selected_product or None,
            "options": [str(x) for x in rm_flow.SELECTABLE],
        }
    if p.workflow == "OPS_REQUEST":
        from . import ops_flow

        out["kyc_status"] = p.kyc_status or None
        out["rm_document_requests"] = ops_flow.rm_document_requests(p)
    if p.product == "LOAN":
        from . import loan_flow

        out["loan"] = loan_flow.snapshot(p, user)
    from . import journey

    out["journey"] = journey.build(
        user,
        p,
        abilities(user, p),
        ab,
        slas,
        payment=out.get("payment"),
        quotations=out.get("quotations") or (),
        proposals=out.get("proposals") or (),
        loan=out.get("loan"),
    )
    return out


def workspace(user, pk: int) -> dict:
    p = services.get_visible(user, pk)
    now = timezone.now()
    flow = [{"code": c, "label": lab, "kind": kind} for c, lab, kind in stages.flow(p.product)]
    abil = abilities(user, p)
    contacts = [
        {
            "id": c.pk,
            "contacted_at": c.contacted_at,
            "mode": c.mode,
            "mode_label": c.get_mode_display(),
            "outcome": c.outcome,
            "outcome_label": c.get_outcome_display(),
            "notes": c.notes,
            "next_followup_at": c.next_followup_at,
            "caller": _emp(c.caller),
        }
        for c in p.contacts.select_related("caller")
    ]
    followups = [
        {
            "id": f.pk,
            "due_at": f.due_at,
            "note": f.note,
            "status": f.status,
            "status_label": f.get_status_display(),
            "assigned_employee": _emp(f.assigned_employee),
            "overdue": f.status == FollowUpStatus.PENDING and f.due_at < now,
            "reschedule_reason": f.reschedule_reason,
            "outcome": f.outcome,
            "closed_at": f.closed_at,
            "rescheduled_from": f.rescheduled_from_id,
        }
        for f in p.followups.select_related("assigned_employee").order_by("due_at", "id")
    ]
    assignments = [
        {
            "id": a.pk,
            "kind": a.kind,
            "kind_label": a.get_kind_display(),
            "employee": _emp(a.employee),
            "previous_employee": _emp(a.previous_employee),
            "assigned_by": _user_name(a.assigned_by),
            "assigned_at": a.assigned_at,
            "reason": a.reason,
        }
        for a in p.assignments.select_related("employee", "previous_employee", "assigned_by")
    ]
    documents = [
        {
            "id": d.pk,
            "title": d.title,
            "reference": d.reference,
            "uploaded_by": _user_name(d.uploaded_by),
            "created_at": d.created_at,
        }
        for d in p.documents.select_related("uploaded_by")
    ]
    evidence = [
        {
            "id": e.pk,
            "reference": e.reference,
            "event_date": e.event_date,
            "amount": str(e.amount),
            "instalment_amount": None if e.instalment_amount is None else str(e.instalment_amount),
            "category": e.category,
            "proof_ref": e.proof_ref,
            "details": e.details,
            "transaction": e.transaction_id,
            "submitted_by": _user_name(e.submitted_by),
            "submitted_at": e.submitted_at,
            "auto_verified_at": e.auto_verified_at,
            "voided": e.voided_at is not None,
            "voided_at": e.voided_at,
            "void_reason": e.void_reason,
        }
        for e in p.evidence.select_related("submitted_by")
    ]
    credit = SourcingCredit.objects.filter(prospect=p).first()
    txn_ids = {e["transaction"] for e in evidence if e["transaction"]} | (
        {p.transaction_id} if p.transaction_id else set()
    )
    business_transactions = [
        {
            "id": t.pk,
            "status": t.status,
            "amount": str(t.amount),
            "date": t.transaction_date,
            "reference": t.external_ref,
            "product": t.product_category.name,
        }
        for t in _transactions(txn_ids)
    ]
    last = p.events.aggregate(m=Max("created_at"))["m"]
    return {
        "id": p.pk,
        "info": {
            "name": p.name,
            "mobile": p.mobile,
            "product": p.product,
            "product_label": p.get_product_display(),
            "source_employee": _emp(p.source_employee),
            "processing_department": {
                "code": p.processing_department.code,
                "name": p.processing_department.name,
            },
            "processing_employee": _emp(p.processing_employee),
            "client_owner": _emp(p.client_owner),
            "expected_value": None if p.estimated_value is None else str(p.estimated_value),
            "details": p.details,
            "stage": p.stage,
            "stage_label": stages.label(p.product, p.stage),
            "lead_no": p.lead_no,
            "status": p.status,
            "status_label": p.get_status_display(),
            "close_reason": p.close_reason,
            "created_at": p.created_at,
            "last_activity": last,
        },
        "version": p.version,
        "flow": flow,
        # INS_V2, RM_FIRST and OPS_REQUEST leads move only through their own business actions: no
        # manual stage list for them.
        "stage_options": stages.options(p.product, p.stage)
        if abil["can_work"] and p.workflow == "STANDARD"
        else [],
        "abilities": abil,
        "contacts": contacts,
        "followups": followups,
        "assignments": assignments,
        "documents": documents,
        "evidence": evidence,
        "business_transactions": business_transactions,
        "insurance_record": None
        if not p.insurance_prospect_id
        else {"prospect_id": p.insurance_prospect_id},
        "client": client_services.client_of(p),
        "credit": None
        if credit is None
        else {
            "state": credit.state,
            "amount": str(credit.amount),
            "quarter_start": credit.quarter_start,
            "credited_at": credit.credited_at,
            "reversal_reason": credit.reversal_reason,
        },
        "lead": lead_block(user, p),
        "assignable_employees": _assignable(p) if abil["can_assign"] else [],
        "relationship_managers": _rms() if abil["can_select_rm"] else [],
    }


def _transactions(ids):
    if not ids:
        return []
    from apps.crm.models import BusinessTransaction

    return list(
        BusinessTransaction.objects.filter(pk__in=ids)
        .select_related("product_category")
        .order_by("id")
    )


def _assignable(p):
    from apps.org.models import Employee

    return [
        {"id": e.pk, "full_name": e.full_name}
        for e in Employee.objects.filter(
            is_active=True, department_id=p.processing_department_id
        ).order_by("full_name")
    ]


def _rms():
    from .workflow_services import active_rms

    return [
        {"id": e.pk, "full_name": e.full_name, "department": e.department.name}
        for e in active_rms()
    ]
