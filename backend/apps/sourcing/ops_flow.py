"""Operations request (workflow OPS_REQUEST): ONE request per interested product of an RM-first
lead, created automatically when the RM records the client's interest.

  request opened  -> Document Collection (3h, from queue entry; Operations is notified)
  documents done  -> client onboarding (an existing CFS client is linked, never duplicated)
  onboarded       -> Share Purchase Link (4h)
  link shared     -> Purchase Outcome (24h observation; never assumed successful)
  outcome         -> SUCCESS goes through the existing evidence service (auto-verification, the
                     source employee's credit, client creation) / FAILED closes the request.

The request is a child SourcedProspect: same source employee, same RM, its own status, stage,
evidence, credit and history. Operations works only the request; the RM's call log, proposals and
the parent lead are not editable here."""

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import access, sla_services
from .errors import SourcingConflict, SourcingDenied, SourcingVersionConflict
from .lead_common import event, notify, users_of_department, work_credit
from .models import (
    OPEN_STATUSES,
    EventKind,
    SlaStage,
    SourcedProspect,
    SourcingStatus,
    WorkRole,
)
from .services import ENTITY, get_visible

OPS_REQUEST = "OPS_REQUEST"
RM_DOC_CATEGORY = "LEAD_DOCUMENTS"


def _bump(p, **f):
    for k, v in f.items():
        setattr(p, k, v)
    p.version += 1
    p.save()


def open_request(parent: SourcedProspect, proposal, actor) -> SourcedProspect:
    """Create the linked request (idempotent per parent+product) and start Document Collection."""
    from apps.org.models import Department

    existing = SourcedProspect.objects.filter(parent=parent, product=proposal.product).first()
    if existing is not None:
        return existing
    ops = Department.objects.filter(code="OPS").first()
    if ops is None:
        raise SourcingConflict("The Operations department does not exist.")
    try:
        with transaction.atomic():
            r = SourcedProspect.objects.create(
                product=proposal.product,
                name=parent.name,
                name_key=parent.name_key,
                mobile=parent.mobile,
                details=parent.details,
                estimated_value=proposal.expected_amount or parent.estimated_value,
                source_employee=parent.source_employee,
                processing_department=ops,
                created_by=actor,
                workflow=OPS_REQUEST,
                parent=parent,
                assigned_rm=parent.assigned_rm,
                client_owner=parent.assigned_rm,
                existing_client=parent.existing_client,
                origin=parent.origin,
                stage="REQUESTED",
            )
    except IntegrityError:
        return SourcedProspect.objects.get(parent=parent, product=proposal.product)
    proposal.request = r
    proposal.save(update_fields=["request"])
    event(
        r,
        EventKind.SUBMITTED,
        actor,
        new=r.status,
        note=r.details,
        meta={"stage": "REQUESTED", "workflow": OPS_REQUEST},
    )
    sla_services.start(r, SlaStage.OPS_DOC_COLLECTION, None, actor=actor)
    event(
        r,
        EventKind.REQUEST,
        actor,
        new="REQUESTED",
        note=f"Opened from {parent.lead_no} after {parent.assigned_rm.full_name} recorded interest",
        meta={"parent": parent.pk, "product": proposal.product},
    )
    event(
        parent,
        EventKind.REQUEST,
        actor,
        new=r.lead_no,
        note=f"{proposal.product} request {r.lead_no} sent to Operations",
        meta={"request": r.pk, "product": proposal.product},
    )
    record(
        action="sourcing.request_opened",
        entity_type=ENTITY,
        entity_id=r.pk,
        actor=actor,
        new={"parent": parent.pk, "product": proposal.product},
    )
    notify(
        users_of_department("OPS"),
        f"New Operations request {r.lead_no}: {r.name}",
        f"{r.get_product_display()} for {r.name}, raised by "
        f"{parent.source_employee.full_name if parent.source_employee_id else 'Admin'}, "
        f"RM {parent.assigned_rm.full_name}. Document collection is due in 3 working hours.",
        f"ops-req:{r.pk}",
    )
    return r


def _req(actor, pk, version=None) -> SourcedProspect:
    p = get_visible(actor, pk, lock=True)
    if p.workflow != OPS_REQUEST:
        raise SourcingConflict("This is not an Operations request.")
    if version is not None and p.version != version:
        raise SourcingVersionConflict()
    if p.status not in OPEN_STATUSES:
        raise SourcingConflict("This request is closed.")
    return p


def _ops(actor, p):
    """The Operations employee holding the request (or Admin). RM, source: read-only."""
    if p.processing_employee_id is None:
        raise SourcingConflict("Take this request from the Operations queue first.")
    if access.is_admin(actor) or access.is_processor(actor, p):
        return access.employee_of(actor) or p.processing_employee
    raise SourcingDenied()


def _stage(p, actor, new, note=""):
    old = p.stage
    _bump(
        p,
        stage=new,
        status=SourcingStatus.IN_PROGRESS if p.status == SourcingStatus.ASSIGNED else p.status,
    )
    event(p, EventKind.STAGE, actor, old=old, new=new, note=note, meta={"system": True})


KYC_YES, KYC_NO = "YES", "NO"
KYC_DONE_STAGE, KYC_NOT_DONE_STAGE = "KYC_DONE", "KYC_NOT_DONE"


@transaction.atomic
def record_kyc(
    *, actor, prospect_id: int, version: int, status: str, note: str = ""
) -> SourcedProspect:
    """KYC Status, asked BEFORE Document Collection. YES: Document Collection is skipped (its clock
        is stopped and
    stays on record; no document task is needed) and the request moves on to onboarding. NO:
    Document Collection
    becomes mandatory. The answer is recorded once."""
    p = _req(actor, prospect_id, version)
    emp = _ops(actor, p)
    status = (status or "").strip().upper()
    if status not in (KYC_YES, KYC_NO):
        raise FieldValidationError(fields={"status": ["Choose YES or NO."]})
    if p.kyc_status:
        raise SourcingConflict(f"KYC status is already recorded as {p.kyc_status}.")
    if sla_services.open_clock(p, SlaStage.OPS_DOC_COLLECTION) is None:
        raise SourcingConflict("This request is no longer at the KYC / document stage.")
    now = timezone.now()
    _bump(p, kyc_status=status, kyc_recorded_at=now, kyc_recorded_by=emp)
    if status == KYC_YES:
        sla_services.stop_stage(
            p,
            SlaStage.OPS_DOC_COLLECTION,
            actor,
            "KYC already done: document collection skipped",
            now=now,
            why="KYC already done, document collection skipped",
        )
        _stage(p, actor, KYC_DONE_STAGE, (note or "KYC done: document collection skipped")[:300])
    else:
        _stage(
            p,
            actor,
            KYC_NOT_DONE_STAGE,
            (note or "KYC not done: document collection required")[:300],
        )
    record(
        action="sourcing.kyc_status_recorded",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"kyc_status": status},
    )
    return p


def _task_user_ok(rm):
    return rm is not None and rm.is_active and rm.user_id is not None and rm.user.is_active


def sync_rm_document_requests(p) -> None:
    """Close an active request whose task has finished (completed or cancelled), so a new request
    is possible."""
    from apps.tasks.models import TaskStatus

    from .models import RmDocumentRequest, RmDocumentRequestStatus

    for r in (
        RmDocumentRequest.objects.select_for_update()
        .filter(prospect=p, status=RmDocumentRequestStatus.ACTIVE)
        .select_related("task")
    ):
        if r.task.status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED):
            r.status, r.closed_at = RmDocumentRequestStatus.CLOSED, timezone.now()
            r.save(update_fields=["status", "closed_at"])


@transaction.atomic
def collect_from_rm(
    *, actor, prospect_id: int, version: int | None = None, required_documents: str = ""
):
    """Document Collection > "Collect From RM": a task for the lead's CURRENT assigned RM, in that
        RM's normal task
    list, naming the lead, the client, the documents and who asked. One active request at a time.
    Ownership, source
    and credit of the lead are not touched."""
    from apps.notifications.models import Notification, NotificationKind
    from apps.tasks import services as task_services
    from apps.tasks.models import TaskCategory

    from .models import RmDocumentRequest, RmDocumentRequestStatus

    p = _req(actor, prospect_id, version)
    emp = _ops(actor, p)
    if p.kyc_status != KYC_NO or sla_services.open_clock(p, SlaStage.OPS_DOC_COLLECTION) is None:
        raise SourcingConflict(
            "Collect From RM is available while Document Collection is open (KYC status NO)."
        )
    docs = (required_documents or "").strip()
    if not docs:
        raise FieldValidationError(
            fields={"required_documents": ["List the documents the RM must collect."]}
        )
    rm = p.assigned_rm
    if not _task_user_ok(rm):
        raise SourcingConflict("The lead has no active assigned RM. Ask Admin to assign one first.")
    sync_rm_document_requests(p)
    if RmDocumentRequest.objects.filter(prospect=p, status=RmDocumentRequestStatus.ACTIVE).exists():
        raise SourcingConflict("A document request to the RM is already active for this lead.")
    category = TaskCategory.objects.filter(code=RM_DOC_CATEGORY, is_active=True).first()
    if category is None:
        raise SourcingConflict(
            "The 'Lead document collection' task category is missing "
            "or inactive. An Admin must activate it."
        )
    parent = p.parent or p
    now = timezone.now()
    from apps.core.timeutils import to_ist

    asker = emp.full_name if emp else (actor.get_full_name() or actor.email)
    contact = p.mobile or "not recorded"
    description = (
        f"Lead: {p.lead_no} ({parent.lead_no})\n"
        f"Client: {p.name}\nContact: {contact}\n"
        f"Product: {p.get_product_display()}\n"
        f"Required documents:\n{docs}\n\n"
        f"Raised by: {asker} (Operations)\n"
        f"Request date: {to_ist(now):%d %b %Y %H:%M} IST\n\n"
        "Please collect these documents from the client, attach "
        "them to this task and mark the task complete. "
        "Operations will see them on the lead."
    )
    task = task_services._create_task_record(
        actor=actor,
        fields={
            "title": f"Collect documents from client: {p.name} ({p.lead_no})"[:200],
            "description": description,
            "task_type": "ADHOC",
            "priority": "MEDIUM",
            "department": rm.department or p.processing_department,
            "category": category,
            "assigned_to": rm,
            "received_at": None,
            "received_at_source": None,
            "acknowledgment_required": False,
            "verification_required": False,
            "template": None,
            "trigger_at": None,
        },
        audit_extra={"source": "sourcing.collect_from_rm", "lead": p.pk},
    )
    req = RmDocumentRequest.objects.create(
        prospect=p,
        rm=rm,
        requested_by=emp,
        requested_by_user=actor,
        task=task,
        required_documents=docs[:4000],
    )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=rm.user,
                task=task,
                kind=NotificationKind.TASK_GENERATED,
                title=f"{task.reference}: collect documents for {p.lead_no} {p.name}"[:200],
                body=f"{asker} (Operations) asked you to collect documents from the client: {docs}"[
                    :500
                ],
                dedup_key=f"rm-docs:{req.pk}:{rm.user_id}",
            )
        ],
        ignore_conflicts=True,
    )
    event(
        p,
        EventKind.DOCUMENT,
        actor,
        new="RM_REQUESTED",
        note=f"Documents requested from RM {rm.full_name}: {docs[:200]}",
        meta={"rm_document_request": req.pk, "task": task.pk, "rm": rm.pk},
    )
    record(
        action="sourcing.rm_documents_requested",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"request": req.pk, "task": task.pk, "rm": rm.pk},
    )
    return req


def rm_document_requests(p) -> list[dict]:
    """What the lead page shows: every request to the RM with its task status and the files
    attached to the task."""
    from apps.tasks.models import TaskStatus

    from .models import RmDocumentRequest

    out = []
    for r in (
        RmDocumentRequest.objects.filter(prospect=p)
        .select_related("task", "rm", "requested_by")
        .order_by("-id")
    ):
        files = [
            {
                "id": a.pk,
                "filename": a.original_filename,
                "size_bytes": a.size_bytes,
                "uploaded_at": a.created_at,
                "uploaded_by": a.uploaded_by.get_full_name() or a.uploaded_by.email,
            }
            for a in r.task.attachments.select_related("uploaded_by").order_by("id")
        ]
        out.append(
            {
                "id": r.pk,
                "status": r.status,
                "task_id": r.task_id,
                "task_reference": r.task.reference,
                "task_status": r.task.status,
                "completed": r.task.status == TaskStatus.COMPLETED,
                "rm": {"id": r.rm_id, "full_name": r.rm.full_name},
                "requested_by": r.requested_by.full_name if r.requested_by_id else "",
                "requested_at": r.requested_at,
                "required_documents": r.required_documents,
                "files": files,
            }
        )
    return out


@transaction.atomic
def complete_documents(*, actor, prospect_id: int, version: int, note: str = "") -> SourcedProspect:
    p = _req(actor, prospect_id, version)
    emp = _ops(actor, p)
    if p.kyc_status != KYC_NO:
        raise SourcingConflict(
            "Record KYC status as NO first."
            if not p.kyc_status
            else "KYC is already done: there are no documents to collect."
        )
    from .models import SourcingDocument

    if not SourcingDocument.objects.filter(prospect=p).exists():
        raise FieldValidationError(fields={"documents": ["Add the collected documents first."]})
    row = sla_services.complete(p, SlaStage.OPS_DOC_COLLECTION, emp, actor=actor, required=True)
    work_credit(p, emp, WorkRole.OPERATIONS, "DOCUMENTS_COLLECTED", sla=row)
    _stage(p, actor, "DOCS_COLLECTED", note)
    record(action="sourcing.documents_collected", entity_type=ENTITY, entity_id=p.pk, actor=actor)
    return p


@transaction.atomic
def onboard_client(*, actor, prospect_id: int, version: int, note: str = "") -> SourcedProspect:
    """Onboarding check. An active CFS client with this mobile is LINKED (and must belong to the
    RM on the lead: relationships are never silently moved); otherwise the client is created once,
    by the verified purchase, which also looks the mobile up first. Never a duplicate."""
    from apps.clients.conversion import normalize_mobile
    from apps.clients.models import Client

    p = _req(actor, prospect_id, version)
    emp = _ops(actor, p)
    if not p.kyc_status:
        raise SourcingConflict("Record KYC status before onboarding the client.")
    if sla_services.open_clock(p, SlaStage.OPS_DOC_COLLECTION) is not None:
        raise SourcingConflict("Complete document collection before onboarding the client.")
    client = (
        Client.objects.filter(mobile_normalized=normalize_mobile(p.mobile))
        .select_related("assigned_rm")
        .first()
    )
    linked = ""
    if client is not None:
        if not client.is_active:
            raise SourcingConflict(
                f"Client {client.client_code} is inactive. Ask Admin to reactivate it first."
            )
        if client.assigned_rm_id != p.client_owner_id:
            raise SourcingConflict(
                f"This mobile already belongs to client {client.client_code}, owned by "
                f"{client.assigned_rm.full_name}. Ask Admin to reconcile the RM before onboarding."
            )
        _bump(p, existing_client=client)
        linked = f"existing client {client.client_code} linked"
    else:
        linked = "new client will be created on the verified purchase"
    work_credit(p, emp, WorkRole.OPERATIONS, "ONBOARDED")
    _stage(p, actor, "ONBOARDED", linked)
    sla_services.start(p, SlaStage.OPS_PURCHASE_LINK, emp, actor=actor)
    event(
        p,
        EventKind.CLIENT,
        actor,
        note=linked,
        meta={"existing_client": client.pk if client else None},
    )
    record(
        action="sourcing.client_onboarded",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"result": linked},
    )
    return p


@transaction.atomic
def share_purchase_link(*, actor, prospect_id: int, version: int, data: dict) -> SourcedProspect:
    p = _req(actor, prospect_id, version)
    emp = _ops(actor, p)
    ref = (data.get("link_ref") or "").strip()
    if not ref:
        raise FieldValidationError(
            fields={"link_ref": ["Enter the purchase link or reference you shared."]}
        )
    now = timezone.now()
    row = sla_services.complete(p, SlaStage.OPS_PURCHASE_LINK, emp, at=now, actor=actor)
    if row is None:
        raise SourcingConflict("Onboard the client before sharing the purchase link.")
    work_credit(p, emp, WorkRole.OPERATIONS, "PURCHASE_LINK", sla=row)
    sla_services.start(p, SlaStage.OPS_PURCHASE_OUTCOME, emp, at=now, actor=actor)
    _stage(p, actor, "AWAITING_PURCHASE", f"Link shared via {(data.get('channel') or 'n/a')[:40]}")
    event(
        p,
        EventKind.PURCHASE,
        actor,
        new="LINK_SHARED",
        note=ref[:300],
        meta={"channel": data.get("channel", "")},
    )
    record(action="sourcing.purchase_link_shared", entity_type=ENTITY, entity_id=p.pk, actor=actor)
    return p


@transaction.atomic
def record_outcome(
    *,
    actor,
    prospect_id: int,
    version: int,
    outcome: str,
    data: dict | None = None,
    reason: str = "",
) -> dict:
    """SUCCESS needs the product evidence (reference, date, amount, proof) and runs the existing
    evidence service. FAILED needs a reason. Nothing is assumed from elapsed time."""
    from . import evidence_services, rm_flow

    p = _req(actor, prospect_id, version)
    emp = _ops(actor, p)
    if sla_services.open_clock(p, SlaStage.OPS_PURCHASE_OUTCOME) is None:
        raise SourcingConflict("Share the purchase link first.")
    if outcome not in ("SUCCESS", "FAILED"):
        raise FieldValidationError(fields={"outcome": ["Choose success or failed."]})
    now = timezone.now()
    parent = p.parent
    if outcome == "FAILED":
        reason = (reason or "").strip()
        if not reason:
            raise FieldValidationError(
                fields={"reason": ["Record why the purchase did not happen."]}
            )
        row = sla_services.complete(p, SlaStage.OPS_PURCHASE_OUTCOME, emp, at=now, actor=actor)
        work_credit(p, emp, WorkRole.OPERATIONS, "PURCHASE_CHECKED", sla=row)
        old = p.status
        _bump(
            p,
            status=SourcingStatus.FAILED,
            stage="PURCHASE_FAILED",
            closed_at=now,
            close_reason=reason[:500],
        )
        event(p, EventKind.PURCHASE, actor, old=old, new="FAILED", note=reason)
        record(
            action="sourcing.purchase_failed",
            entity_type=ENTITY,
            entity_id=p.pk,
            actor=actor,
            new={"reason": reason},
        )
        rm_flow.resolve(parent, actor)
        return {"status": p.status, "stage": p.stage, "credited": False}
    return evidence_services.submit_evidence(actor=actor, prospect_id=p.pk, data=data or {})


def before_evidence(p) -> None:
    """Purchase evidence is only accepted once the purchase link has been shared."""
    if sla_services.open_clock(p, SlaStage.OPS_PURCHASE_OUTCOME) is None:
        raise SourcingConflict(
            "Share the purchase link with the client before recording the purchase."
        )


def after_success(actor, p) -> None:
    """The verified purchase closes the observation clock and records the Operations and RM work.
    The source employee's business credit was granted by the evidence service (once)."""
    from . import rm_flow

    emp = access.employee_of(actor) or p.processing_employee
    row = sla_services.complete(p, SlaStage.OPS_PURCHASE_OUTCOME, emp, actor=actor)
    work_credit(p, p.processing_employee or emp, WorkRole.OPERATIONS, "PURCHASE_SUCCESS", sla=row)
    work_credit(p, p.assigned_rm, WorkRole.RM, "CLIENT_HANDLED")
    event(p, EventKind.PURCHASE, actor, new="SUCCESS", note="Purchase verified")
    if p.parent_id:
        rm_flow.resolve(p.parent, actor)
