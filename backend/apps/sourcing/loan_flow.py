"""Loan referral workflow P4.1-P4.7 on the ONE canonical lead (7 Dec 2026).

The Loan lead is a normal SourcedProspect (product LOAN, workflow STANDARD) with a linked
LoanCase. Four identities stay separate and are never merged:

  source employee   immutable creator/submitter (business credit only at verified disbursement)
  referring RM      SourcedProspect.assigned_rm (read-only on the case, except their own P4.5 task)
  Loan Manager      SourcedProspect.processing_employee: owns the client and the case until closure
  other employees   only explicitly assigned tasks

  P4.1 RM records the referral         done when the lead is created (referral log row)
  P4.2 Loan Manager contacts client    2 working hours; checklist to client AND RM (LN-22)
  P4.3 collect documents, chase        every 2 working days; one stage occurrence per chase
  P4.4 inform RM after client silence  starts after 2 working days of silence; same working day
  P4.5 RM collects documents           2 working days from the moment the RM was informed
  P4.6 Loan Manager confirms complete  same working day; then P6 (the existing stages) opens
  P4.7 Wednesday review 11:30 + day-end control 17:30   recorded only when someone records it

P6 is NOT re-implemented: login/sanction/disbursement are the existing manual stages
(APPLICATION_SUBMITTED, PROCESSING, SANCTIONED, DISBURSEMENT_PENDING, DISBURSED) driven by the
existing set_stage service, evidence and verification. P4.6 only lifts the gate in front of them.

KPI / control references (L09, L13, LN-07, LN-22, LN-25) are LABELS carried on events and rows so a
report can group by them. This module defines no KPI, weight or deduction."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import access, sla_services
from .errors import SourcingConflict, SourcingDenied, SourcingVersionConflict
from .lead_common import event, notify, users_of_department, work_credit
from .models import (
    OPEN_STATUSES,
    EventKind,
    LeadStageSla,
    LoanCase,
    LoanContactKind,
    LoanContactLog,
    LoanReview,
    LoanReviewLine,
    Product,
    SlaStage,
    SourcedProspect,
    SourcingStatus,
    WorkRole,
)
from .services import ENTITY, get_visible

S = SlaStage

# Existing references only; nothing here is a definition.
REFERENCES = {
    S.LOAN_P4_2: {"step": "P4.2", "kpi": "L09", "controls": ["LN-22"], "day_end": "LN-07"},
    S.LOAN_P4_3: {"step": "P4.3", "kpi": "L09", "controls": ["LN-22"], "day_end": "LN-07"},
    S.LOAN_P4_4: {"step": "P4.4", "kpi": None, "controls": ["LN-22"]},
    S.LOAN_P4_5: {"step": "P4.5", "kpi": "L09", "controls": ["LN-22"], "weekly_review": "RM"},
    S.LOAN_P4_6: {"step": "P4.6", "kpi": None, "controls": ["LN-22"]},
}
REVIEW_REFS = ["P4.7", "L13", "LN-07", "LN-25"]
P4_STAGES = tuple(REFERENCES)
# P6 = the existing stages, in order. Anything from APPLICATION_SUBMITTED onward needs P4.6.
P6_STAGES = (
    "APPLICATION_SUBMITTED",
    "PROCESSING",
    "SANCTIONED",
    "DISBURSEMENT_PENDING",
    "DISBURSED",
)
BUCKETS = {
    "APPLICATION_SUBMITTED": "LOGIN",
    "PROCESSING": "LOGIN",
    "SANCTIONED": "SANCTION",
    "DISBURSEMENT_PENDING": "DISBURSEMENT",
    "DISBURSED": "DISBURSEMENT",
}
SILENCE_WORKING_DAYS = 2
CHANNELS = ("CALL", "WHATSAPP", "EMAIL", "SMS", "IN_PERSON", "OTHER")


# --- small helpers -----------------------------------------------------------------------------


def _bump(p, **f):
    for k, v in f.items():
        setattr(p, k, v)
    p.version += 1
    p.save()


def _check(p, version):
    if p.version != version:
        raise SourcingVersionConflict()


def _emp(user):
    return access.employee_of(user)


def case_of(p) -> LoanCase:
    try:
        return p.loan_case
    except LoanCase.DoesNotExist:
        raise SourcingConflict("This is not a Loan referral case.") from None


def _lock_case(p) -> LoanCase:
    case = LoanCase.objects.select_for_update().filter(prospect=p).first()
    if case is None:
        raise SourcingConflict("This is not a Loan referral case.")
    return case


def _manager_only(actor, p):
    """The Loan Manager (the lead's processing employee) or Admin. Never the RM or the source."""
    if access.is_admin(actor) or access.is_processor(actor, p):
        return
    raise SourcingDenied()


def _rm_only(actor, case):
    emp = _emp(actor)
    if access.is_admin(actor) or (emp is not None and case.referring_rm_id == emp.pk):
        return
    raise SourcingDenied()


def _open(p):
    if p.status not in OPEN_STATUSES:
        raise SourcingConflict("This Loan case is closed.")


def _when(raw, now):
    if raw is None:
        return now
    if raw > now + timedelta(minutes=5):
        raise FieldValidationError(fields={"occurred_at": ["This cannot be in the future."]})
    return raw


def _channel(raw, *, required=True):
    value = (raw or "").strip().upper()
    if not value and not required:
        return ""
    if value not in CHANNELS:
        raise FieldValidationError(fields={"channel": [f"Choose one of: {', '.join(CHANNELS)}."]})
    return value


def _items(raw, field, *, required=False):
    out, seen = [], set()
    for x in raw or []:
        t = " ".join(str(x).split())[:120]
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    if required and not out:
        raise FieldValidationError(fields={field: ["List at least one document."]})
    return out


def _log(
    case,
    kind,
    actor,
    now,
    *,
    occurred_at=None,
    channel="",
    recipient="",
    remarks="",
    received=None,
    sla=None,
    meta=None,
    refs=None,
):
    meta = dict(meta or {})
    if refs:
        meta["refs"] = list(refs)
    return LoanContactLog.objects.create(
        case=case,
        kind=kind,
        occurred_at=occurred_at or now,
        actor=actor,
        channel=channel,
        recipient=recipient[:150],
        checklist_ref=case.checklist_ref,
        outstanding=list(case.outstanding),
        received=list(received or []),
        remarks=(remarks or "")[:2000],
        sla=sla,
        meta=meta,
    )


def _start(p, stage, employee, *, at=None, actor=None):
    return sla_services.start(p, stage, employee, at=at, actor=actor)


def _finish(p, stage, employee, *, now, actor, required=True):
    return sla_services.complete(p, stage, employee, at=now, actor=actor, required=required)


def _ref_event(p, actor, note, **meta):
    event(p, EventKind.LOAN_P4, actor, note=note, meta=meta)


# --- P4.1 --------------------------------------------------------------------------------------


def begin(
    p: SourcedProspect, actor, *, referring_rm, loan_need="", documents_held=None
) -> LoanCase:
    """P4.1: the referral is recorded in the CRM (this lead) with the client, the need and the
    documents already held. P4.2's clock starts now and runs from queue entry."""
    now = timezone.now()
    held = _items(documents_held, "documents_held")
    case = LoanCase.objects.create(
        prospect=p,
        referring_rm=referring_rm,
        loan_need=(loan_need or p.details or "")[:2000],
        documents_held=held,
    )
    _log(
        case,
        LoanContactKind.REFERRAL,
        actor,
        now,
        refs=["P4.1"],
        remarks=case.loan_need,
        received=held,
        meta={
            "referring_rm": referring_rm.pk if referring_rm else None,
            "existing_client": p.existing_client_id,
            "origin": p.origin,
        },
    )
    note = (
        f"P4.1 referral recorded by {referring_rm.full_name}"
        if referring_rm
        else "P4.1 Loan lead recorded (no referring RM; RM-side steps do not apply)"
    )
    _ref_event(p, actor, note, step="P4.1", referring_rm=referring_rm.pk if referring_rm else None)
    _start(p, S.LOAN_P4_2, None, actor=actor)
    notify(
        users_of_department("LOAN"),
        f"New Loan referral {p.lead_no}",
        f"{p.name}: contact the client and send the checklist within 2 working hours.",
        f"loan-new:{p.pk}",
    )
    return case


# --- P4.2 --------------------------------------------------------------------------------------


@transaction.atomic
def send_checklist(
    *,
    actor,
    prospect_id,
    version,
    checklist,
    channel,
    checklist_ref="",
    occurred_at=None,
    remarks="",
):
    """P4.2: the checklist counts as sent ONLY through this action: one LN-22 row to the client and
    one to the RM, each with recipient, time, actor and the checklist reference."""
    p = get_visible(actor, prospect_id, lock=True)
    _manager_only(actor, p)  # authority before version: a stranger learns nothing from a 409
    _check(p, version)
    _open(p)
    if p.processing_employee_id is None:
        raise SourcingConflict("Assign a Loan Manager before working this case.")
    case = _lock_case(p)
    if case.checklist_sent_at is not None:
        raise SourcingConflict("The checklist has already been sent. Record chases under P4.3.")
    now = timezone.now()
    items = _items(checklist, "checklist", required=True)
    channel = _channel(channel)
    when = _when(occurred_at, now)
    mgr = _emp(actor) or p.processing_employee
    case.checklist = items
    case.checklist_ref = (checklist_ref or f"LN-22/{p.lead_no}/1")[:60]
    held = {x.lower() for x in case.documents_held}
    case.outstanding = [x for x in items if x.lower() not in held]
    case.checklist_sent_at = when
    case.silence_since = when
    row = _finish(p, S.LOAN_P4_2, mgr, now=now, actor=actor)
    _log(
        case,
        LoanContactKind.CHECKLIST_CLIENT,
        actor,
        now,
        occurred_at=when,
        channel=channel,
        recipient=p.name,
        remarks=remarks,
        sla=row,
        refs=["P4.2", "L09", "LN-22"],
        meta={"items": items},
    )
    if case.referring_rm_id:
        _log(
            case,
            LoanContactKind.CHECKLIST_RM,
            actor,
            now,
            occurred_at=when,
            channel=channel,
            recipient=case.referring_rm.full_name,
            remarks=remarks,
            sla=row,
            refs=["P4.2", "LN-22"],
            meta={"items": items},
        )
        notify(
            [case.referring_rm.user],
            f"Document checklist for {p.lead_no}",
            f"{p.name}: checklist sent to the client "
            f"({len(items)} items). Ref {case.checklist_ref}.",
            f"loan-checklist:{p.pk}:rm",
        )
    case.version += 1
    case.save()
    work_credit(p, mgr, WorkRole.LOAN_MGR, "p4_2_contact", sla=row, at=now)
    _next_after_documents(p, case, mgr, now, actor)
    _bump(p)
    _ref_event(
        p,
        actor,
        f"P4.2 checklist {case.checklist_ref} sent to the client"
        + (" and the RM" if case.referring_rm_id else ""),
        step="P4.2",
        refs=["L09", "LN-22"],
    )
    record(
        action="sourcing.loan_checklist_sent",
        entity_type=ENTITY,
        entity_id=p.pk,
        actor=actor,
        new={"items": len(items)},
    )
    return p


def _next_after_documents(p, case, mgr, now, actor):
    """Chase clock while documents are outstanding; file-completion clock once nothing is."""
    if case.file_complete_at is not None:
        return
    if case.outstanding:
        if sla_services.open_clock(p, S.LOAN_P4_3) is None:
            _start(p, S.LOAN_P4_3, mgr, at=now, actor=actor)
    elif (
        sla_services.open_clock(p, S.LOAN_P4_6) is None
        and not LeadStageSla.objects.filter(
            prospect=p, stage=S.LOAN_P4_6, completed_at__isnull=False
        ).exists()
    ):
        _start(p, S.LOAN_P4_6, mgr, at=now, actor=actor)


# --- P4.3 --------------------------------------------------------------------------------------


@transaction.atomic
def record_chase(
    *,
    actor,
    prospect_id,
    version,
    channel,
    client_responded=False,
    received=None,
    occurred_at=None,
    remarks="",
):
    """P4.3: ONE chase occurrence. Appends a log row (never overwrites an earlier one), updates the
    outstanding list from what the client actually gave, and opens the next 2-working-day cycle
    while documents remain. A client reply restarts the silence period."""
    p = get_visible(actor, prospect_id, lock=True)
    _manager_only(actor, p)  # authority before version: a stranger learns nothing from a 409
    _check(p, version)
    _open(p)
    case = _lock_case(p)
    if case.checklist_sent_at is None:
        raise SourcingConflict("Send the checklist first (P4.2).")
    if case.file_complete_at is not None:
        raise SourcingConflict("The file is already complete.")
    now = timezone.now()
    when = _when(occurred_at, now)
    channel = _channel(channel)
    got = _items(received, "received")
    mgr = _emp(actor) or p.processing_employee
    _apply_received(case, got)
    if client_responded or got:
        case.last_client_response_at = when
        case.silence_since = when
        case.rm_informed_at = None  # a new silence episode may start
    row = _finish(p, S.LOAN_P4_3, mgr, now=now, actor=actor, required=False)
    _log(
        case,
        LoanContactKind.CHASE,
        actor,
        now,
        occurred_at=when,
        channel=channel,
        recipient=p.name,
        remarks=remarks,
        received=got,
        sla=row,
        refs=["P4.3", "L09", "LN-22"],
        meta={
            "client_responded": bool(client_responded or got),
            "outstanding_after": list(case.outstanding),
        },
    )
    if got:
        _log(
            case,
            LoanContactKind.DOCS_RECEIVED,
            actor,
            now,
            occurred_at=when,
            channel=channel,
            recipient=p.name,
            received=got,
            sla=row,
            refs=["P4.3", "LN-22"],
        )
    case.version += 1
    case.save()
    if row is not None:
        work_credit(p, mgr, WorkRole.LOAN_MGR, "p4_3_chase", sla=row, at=now)
    _after_outstanding_change(p, case, mgr, now, actor, closer=None)
    _bump(p)
    _ref_event(
        p,
        actor,
        f"P4.3 chase recorded; {len(case.outstanding)} document(s) outstanding",
        step="P4.3",
        refs=["L09", "LN-22"],
    )
    return p


def _apply_received(case, got):
    lowered = {g.lower() for g in got}
    case.outstanding = [x for x in case.outstanding if x.lower() not in lowered]


def _after_outstanding_change(p, case, mgr, now, actor, *, closer):
    """Keep the clocks honest after the outstanding list changed."""
    if case.file_complete_at is not None:
        return
    if case.outstanding:
        if sla_services.open_clock(p, S.LOAN_P4_3) is None:
            _start(p, S.LOAN_P4_3, mgr, at=now, actor=actor)
        return
    # nothing outstanding: the chase loop ends, an open RM stage is superseded, P4.6 starts
    sla_services.complete(p, S.LOAN_P4_3, mgr, at=now, actor=actor, required=False)
    if sla_services.open_clock(p, S.LOAN_P4_5) is not None:
        sla_services.complete(p, S.LOAN_P4_5, closer, at=now, actor=actor)
        case.rm_docs_done_at = now
        case.save(update_fields=["rm_docs_done_at"])
    _next_after_documents(p, case, mgr, now, actor)


# --- P4.4 --------------------------------------------------------------------------------------


def sweep(now=None) -> dict:
    """Scheduled (idempotent): after 2 WORKING days of client silence open P4.4 for the Loan
    Manager, due the same working day. The clock starts at the moment the silence threshold was
    crossed, so a late sweep never hides a late notification. Cases with no referring RM have no
    P4.4/P4.5 (recorded at creation)."""
    now = now or timezone.now()
    opened = 0
    cases = (
        LoanCase.objects.filter(
            file_complete_at__isnull=True,
            referring_rm__isnull=False,
            silence_since__isnull=False,
            rm_informed_at__isnull=True,
            prospect__status__in=OPEN_STATUSES,
        )
        .exclude(outstanding=[])
        .select_related("prospect")
    )
    for pk in list(cases.values_list("pk", flat=True)[:500]):
        with transaction.atomic():
            case = (
                LoanCase.objects.select_for_update(of=("self",))
                .select_related("prospect", "referring_rm")
                .get(pk=pk)
            )
            p = case.prospect
            if (
                case.file_complete_at
                or case.rm_informed_at
                or not case.outstanding
                or p.status not in OPEN_STATUSES
                or p.processing_employee_id is None
            ):
                continue
            threshold = sla_services.add_working_days(case.silence_since, SILENCE_WORKING_DAYS)
            if threshold > now:
                continue
            if LeadStageSla.objects.filter(
                prospect=p, stage=S.LOAN_P4_4, started_at__gte=case.silence_since
            ).exists():
                continue
            _start(p, S.LOAN_P4_4, p.processing_employee, at=threshold)
            notify(
                [p.processing_employee.user],
                f"Inform the RM: {p.lead_no}",
                f"{p.name} has not responded for {SILENCE_WORKING_DAYS} working days. "
                "Tell the RM today.",
                f"loan-silence:{p.pk}:{case.silence_since:%Y%m%d%H%M}",
            )
            opened += 1
    return {"p4_4_opened": opened}


@transaction.atomic
def inform_rm_of_silence(*, actor, prospect_id, version, method, remarks="", occurred_at=None):
    """P4.4: the Loan Manager tells the RM. Records last client contact, the silence period, when
        and
    how the RM was told and by whom. Starts the RM's 2-working-day P4.5."""
    p = get_visible(actor, prospect_id, lock=True)
    _manager_only(actor, p)  # authority before version: a stranger learns nothing from a 409
    _check(p, version)
    _open(p)
    case = _lock_case(p)
    if case.referring_rm_id is None:
        raise SourcingConflict("There is no referring RM on this case.")
    clock = sla_services.open_clock(p, S.LOAN_P4_4)
    if clock is None:
        raise SourcingConflict("The client has not been silent for 2 working days yet.")
    now = timezone.now()
    when = _when(occurred_at, now)
    method = _channel(method)
    mgr = _emp(actor) or p.processing_employee
    last = case.last_client_response_at or case.checklist_sent_at
    from apps.calendars import services as cal

    silent_days = max(
        0,
        len(
            cal.working_days(
                last.astimezone(timezone.get_current_timezone()).date(),
                now.astimezone(timezone.get_current_timezone()).date(),
            )
        )
        - 1,
    )
    row = _finish(p, S.LOAN_P4_4, mgr, now=now, actor=actor)
    case.rm_informed_at = now
    case.version += 1
    case.save()
    _log(
        case,
        LoanContactKind.RM_INFORMED_SILENCE,
        actor,
        now,
        occurred_at=when,
        channel=method,
        recipient=case.referring_rm.full_name,
        remarks=remarks,
        sla=row,
        refs=["P4.4", "LN-22"],
        meta={
            "last_client_contact": last.isoformat(),
            "silence_working_days": silent_days,
            "informed_at": now.isoformat(),
            "manager": mgr.pk,
        },
    )
    work_credit(p, mgr, WorkRole.LOAN_MGR, "p4_4_inform_rm", sla=row, at=now)
    _start(p, S.LOAN_P4_5, case.referring_rm, at=now, actor=actor)
    notify(
        [case.referring_rm.user],
        f"Client documents needed: {p.lead_no}",
        f"{p.name} has not responded. Collect the pending documents within 2 working days.",
        f"loan-rm-collect:{p.pk}:{now:%Y%m%d%H%M}",
    )
    _bump(p)
    _ref_event(
        p,
        actor,
        f"P4.4 RM {case.referring_rm.full_name} informed of client silence by {method}",
        step="P4.4",
        refs=["LN-22"],
    )
    return p


# --- P4.5 --------------------------------------------------------------------------------------


@transaction.atomic
def rm_record_documents(
    *, actor, prospect_id, version, received, channel, evidence_ref="", remarks="", occurred_at=None
):
    """P4.5: the RM records documents collected from the client. Partial collection keeps the stage
    open; the stage completes when nothing is outstanding. This never changes the Loan Manager's
    ownership and cannot touch any other case-management stage."""
    p = get_visible(actor, prospect_id, lock=True)
    case = _lock_case(p)
    _rm_only(actor, case)
    _check(p, version)
    _open(p)
    clock = sla_services.open_clock(p, S.LOAN_P4_5)
    if clock is None:
        raise SourcingConflict("The Loan Manager has not asked you to collect documents.")
    got = _items(received, "received", required=True)
    now = timezone.now()
    when = _when(occurred_at, now)
    channel = _channel(channel)
    rm = _emp(actor) or case.referring_rm
    outstanding_before = list(case.outstanding)
    _apply_received(case, got)
    case.last_client_response_at = when
    case.silence_since = when
    case.version += 1
    case.save()
    _log(
        case,
        LoanContactKind.RM_DOCS_RECEIVED,
        actor,
        now,
        occurred_at=when,
        channel=channel,
        recipient=p.name,
        remarks=remarks,
        received=got,
        sla=clock,
        refs=["P4.5", "L09", "LN-22"],
        meta={"evidence_ref": (evidence_ref or "")[:120], "outstanding_before": outstanding_before},
    )
    mgr = p.processing_employee
    if not case.outstanding:
        case.rm_docs_done_at = now
        case.save(update_fields=["rm_docs_done_at"])
        row = _finish(p, S.LOAN_P4_5, rm, now=now, actor=actor)
        work_credit(p, rm, WorkRole.RM, "p4_5_docs_collected", sla=row, at=now)
        sla_services.complete(p, S.LOAN_P4_3, mgr, at=now, actor=actor, required=False)
        _next_after_documents(p, case, mgr, now, actor)
    if mgr is not None:
        notify(
            [mgr.user],
            f"RM collected documents: {p.lead_no}",
            f"{rm.full_name} recorded {len(got)} document(s); {len(case.outstanding)} outstanding.",
            f"loan-rm-docs:{p.pk}:{now:%Y%m%d%H%M%S}",
        )
    _bump(p)
    _ref_event(
        p,
        actor,
        f"P4.5 RM recorded {len(got)} document(s); {len(case.outstanding)} outstanding",
        step="P4.5",
        refs=["L09", "LN-22"],
    )
    return p


# --- P4.6 and the start of P6 -----------------------------------------------------------------


@transaction.atomic
def confirm_file_complete(*, actor, prospect_id, version, channel, remarks="", occurred_at=None):
    """P4.6: verified complete against the actual checklist (nothing outstanding), the RM informed
    the same working day, then P6 opens through the existing stage service."""
    p = get_visible(actor, prospect_id, lock=True)
    _manager_only(actor, p)  # authority before version: a stranger learns nothing from a 409
    _check(p, version)
    _open(p)
    case = _lock_case(p)
    if case.checklist_sent_at is None:
        raise SourcingConflict("Send the checklist first (P4.2).")
    if case.file_complete_at is not None:
        raise SourcingConflict("The file is already confirmed complete.")
    if case.outstanding:
        raise FieldValidationError(
            fields={"outstanding": [f"{len(case.outstanding)} document(s) are still outstanding."]}
        )
    now = timezone.now()
    when = _when(occurred_at, now)
    channel = _channel(channel)
    mgr = _emp(actor) or p.processing_employee
    if sla_services.open_clock(p, S.LOAN_P4_5) is not None:
        raise SourcingConflict("The RM's document collection (P4.5) is still open.")
    row = sla_services.open_clock(p, S.LOAN_P4_6) or _start(
        p, S.LOAN_P4_6, mgr, at=now, actor=actor
    )
    row = _finish(p, S.LOAN_P4_6, mgr, now=now, actor=actor)
    case.file_complete_at = now
    case.p6_started_at = now
    case.version += 1
    case.save()
    _log(
        case,
        LoanContactKind.FILE_COMPLETE,
        actor,
        now,
        occurred_at=when,
        channel=channel,
        recipient=p.name,
        remarks=remarks,
        sla=row,
        refs=["P4.6", "LN-22"],
        meta={"checklist": list(case.checklist)},
    )
    if case.referring_rm_id:
        _log(
            case,
            LoanContactKind.RM_INFORMED_COMPLETE,
            actor,
            now,
            occurred_at=when,
            channel=channel,
            recipient=case.referring_rm.full_name,
            sla=row,
            refs=["P4.6", "LN-22"],
        )
        notify(
            [case.referring_rm.user],
            f"File complete: {p.lead_no}",
            f"{p.name}: the Loan file is complete and has moved to login.",
            f"loan-complete:{p.pk}",
        )
    work_credit(p, mgr, WorkRole.LOAN_MGR, "p4_6_file_complete", sla=row, at=now)
    _advance_to_documents_received(p, actor)
    _bump(p)
    _ref_event(
        p,
        actor,
        "P4.6 file confirmed complete; P6 (login, sanction, disbursement) may start",
        step="P4.6",
        refs=["LN-22"],
    )
    return p


def _advance_to_documents_received(p, actor):
    """Put the lead on the existing Documents Received stage (forward only) so P6's manual stages
    follow from there through the existing service."""
    from . import stages

    order = [k for k, _l, _m in stages.FLOWS[Product.LOAN]]
    if p.stage in order and order.index(p.stage) < order.index("DOCS_RECEIVED"):
        old = p.stage
        p.stage = "DOCS_RECEIVED"
        if p.status == SourcingStatus.ASSIGNED:
            p.status = SourcingStatus.IN_PROGRESS
        event(
            p,
            EventKind.STAGE,
            actor,
            old=old,
            new="DOCS_RECEIVED",
            note="P4.6 complete: documents received",
            meta={"product": p.product, "backward": False, "p4": True},
        )


def p6_gate(p, target_stage: str) -> None:
    """Called by set_stage: a P4-governed Loan lead cannot enter login/sanction/disbursement until
    P4.6 has confirmed the file. Leads that never had a LoanCase (older data) are not gated."""
    if p.product != Product.LOAN or target_stage not in P6_STAGES:
        return
    case = LoanCase.objects.filter(prospect=p).first()
    if case is not None and case.file_complete_at is None:
        raise FieldValidationError(
            fields={
                "stage": [
                    "P4.6 must confirm the file is complete before login, sanction or disbursement."
                ]
            }
        )


# --- reassignment ------------------------------------------------------------------------------


@transaction.atomic
def reassign_referring_rm(*, actor, prospect_id, version, employee_id, reason):
    """Admin or the Loan department manager moves the referring-RM role. The Loan Manager and the
    source are untouched; stage rows keep who held them, and an open P4.5 becomes the new RM's."""
    p = get_visible(actor, prospect_id, lock=True)
    if not (access.is_admin(actor) or access.can_assign(actor, p.product)):
        raise SourcingDenied()
    _check(p, version)
    _open(p)
    case = _lock_case(p)
    text = (reason or "").strip()
    if not text:
        raise FieldValidationError(fields={"reason": ["Give the reason."]})
    from .workflow_services import active_rms

    rm = next((e for e in active_rms() if e.pk == employee_id), None)
    if rm is None:
        raise FieldValidationError(fields={"employee": ["Choose an active Relationship Manager."]})
    old = case.referring_rm
    case.referring_rm = rm
    case.version += 1
    case.save()
    now = timezone.now()
    _log(
        case,
        LoanContactKind.REFERRAL,
        actor,
        now,
        remarks=text,
        refs=["P4.1"],
        meta={"reassigned_rm_from": old.pk if old else None, "to": rm.pk},
    )
    _bump(p, assigned_rm=rm)
    _ref_event(
        p,
        actor,
        f"Referring RM changed from {old.full_name if old else 'none'} to {rm.full_name}: {text}",
        step="P4.1",
    )
    if sla_services.open_clock(p, S.LOAN_P4_5) is not None:
        notify(
            [rm.user],
            f"Client documents needed: {p.lead_no}",
            f"{p.name}: you now own the pending document collection.",
            f"loan-rm-reassign:{p.pk}:{rm.pk}",
        )
    return p


# --- P4.7 --------------------------------------------------------------------------------------


def bucket_of(p) -> str:
    return BUCKETS.get(p.stage, "LEAD")


def _wednesday_of(day):
    return day - timedelta(days=day.weekday()) + timedelta(days=2)


@transaction.atomic
def record_review(*, actor, held_at, attendees, summary, lines):
    """P4.7: record that a Wednesday review WAS held. Nothing is created by the clock. Lines carry
    the actual stage at review time, the comment, the next action and its owner."""
    emp = _emp(actor)
    if not (
        access.is_admin(actor)
        or (emp is not None and emp.department_id and emp.department.code == "LOAN")
    ):
        raise SourcingDenied()
    now = timezone.now()
    if held_at is None or held_at > now + timedelta(minutes=5):
        raise FieldValidationError(
            fields={"held_at": ["Enter when the review was held (not in the future)."]}
        )
    if not lines:
        raise FieldValidationError(fields={"lines": ["Add at least one case discussed."]})
    names = [" ".join(str(a).split())[:100] for a in (attendees or []) if str(a).strip()]
    review = LoanReview.objects.create(
        scheduled_for=_wednesday_of(timezone.localtime(held_at).date()),
        held_at=held_at,
        held_by=actor,
        attendees=names,
        summary=(summary or "")[:4000],
        refs=REVIEW_REFS,
    )
    for ln in lines:
        p = get_visible(actor, ln.get("prospect"), lock=False)
        if p.product != Product.LOAN or not LoanCase.objects.filter(prospect=p).exists():
            raise FieldValidationError(
                fields={"lines": ["Only Loan referral cases can be reviewed here."]}
            )
        owner = None
        if ln.get("next_owner"):
            from apps.org.models import Employee

            owner = Employee.objects.filter(pk=ln["next_owner"], is_active=True).first()
            if owner is None:
                raise FieldValidationError(
                    fields={"lines": ["The next-action owner is not an active employee."]}
                )
        LoanReviewLine.objects.create(
            review=review,
            prospect=p,
            bucket=bucket_of(p),
            stage_at_review=p.stage,
            comment=(ln.get("comment") or "")[:2000],
            next_action=(ln.get("next_action") or "")[:1000],
            next_owner=owner,
            next_due=ln.get("next_due"),
        )
        event(
            p,
            EventKind.LOAN_P4,
            actor,
            note=f"P4.7 pipeline review ({bucket_of(p)}): "
            f"{(ln.get('comment') or '').strip()[:300]}",
            meta={
                "step": "P4.7",
                "review": review.pk,
                "refs": REVIEW_REFS,
                "next_action": ln.get("next_action", ""),
            },
        )
    record(
        action="sourcing.loan_review_recorded",
        entity_type="sourcing.LoanReview",
        entity_id=review.pk,
        actor=actor,
        new={"lines": len(lines)},
    )
    return review


# --- reporting ---------------------------------------------------------------------------------


def _rows(user, params, now):
    from .services import visible

    qs = (
        visible(user)
        .filter(product=Product.LOAN, loan_case__isnull=False)
        .select_related("loan_case__referring_rm", "processing_employee", "source_employee")
    )
    if (params.get("status") or "open") == "open":
        qs = qs.filter(status__in=OPEN_STATUSES)
    out = []
    for p in qs.order_by("id")[:500]:
        slas = [
            sla_services.describe(r, now)
            for r in p.slas.filter(stage__in=P4_STAGES)
            .select_related("employee", "completed_by")
            .order_by("id")
        ]
        past = [s for s in slas if s["state"] == "OVERDUE"]
        out.append(
            {
                "id": p.pk,
                "lead_no": p.lead_no,
                "name": p.name,
                "stage": p.stage,
                "stage_label": _stage_label(p),
                "bucket": bucket_of(p),
                "loan_manager": (
                    {"id": p.processing_employee_id, "full_name": p.processing_employee.full_name}
                    if p.processing_employee_id
                    else None
                ),
                "referring_rm": (
                    {
                        "id": p.loan_case.referring_rm_id,
                        "full_name": p.loan_case.referring_rm.full_name,
                    }
                    if p.loan_case.referring_rm_id
                    else None
                ),
                "source": (
                    {"id": p.source_employee_id, "full_name": p.source_employee.full_name}
                    if p.source_employee_id
                    else None
                ),
                "outstanding": len(p.loan_case.outstanding),
                "file_complete": p.loan_case.file_complete_at is not None,
                "past_standard": bool(past),
                "overdue_stages": [
                    {
                        "stage": s["stage"],
                        "label": s["label"],
                        "overdue_seconds": s["overdue_seconds"],
                        "responsible": s["responsible"],
                        "refs": REFERENCES.get(s["stage"], {}),
                    }
                    for s in past
                ],
            }
        )
    return out


def _stage_label(p):
    from . import stages

    return stages.label(p.product, p.stage)


def pipeline(user, params=None, now=None) -> dict:
    """The Wednesday-review view: every visible Loan case by actual stage with its past-standard
    state. READ ONLY: viewing creates no review."""
    now = now or timezone.now()
    rows = _rows(user, params or {}, now)
    buckets = {
        b: [r for r in rows if r["bucket"] == b]
        for b in ("LEAD", "LOGIN", "SANCTION", "DISBURSEMENT")
    }
    return {
        "server_now": now,
        "refs": REVIEW_REFS,
        "total": len(rows),
        "counts": {k: len(v) for k, v in buckets.items()},
        "buckets": buckets,
    }


def day_end_control(user, now=None) -> dict:
    """The 17:30 control: the open Loan cases past their applicable standard, and where each is."""
    now = now or timezone.now()
    rows = [r for r in _rows(user, {}, now) if r["past_standard"]]
    return {"server_now": now, "refs": ["LN-07", "LN-25"], "count": len(rows), "cases": rows}


def rm_weekly_flags(user, now=None) -> dict:
    """P4.5 late for an RM: open-and-overdue or completed-late rows, for the RM's weekly review.
    An RM sees their own; Admin sees all. The rows are the preserved delay record itself."""
    now = now or timezone.now()
    emp = _emp(user)
    qs = LeadStageSla.objects.filter(stage=S.LOAN_P4_5).select_related(
        "employee", "prospect", "completed_by"
    )
    if not access.is_admin(user):
        if emp is None:
            return {"server_now": now, "flags": []}
        qs = qs.filter(employee=emp)
    flags = []
    for r in qs.order_by("-id")[:200]:
        d = sla_services.describe(r, now)
        if d["state"] in ("OVERDUE", "DONE_LATE"):
            flags.append(
                {
                    "lead_no": r.prospect.lead_no,
                    "prospect": r.prospect_id,
                    "name": r.prospect.name,
                    "state": d["state"],
                    "due_at": r.due_at,
                    "completed_at": r.completed_at,
                    "overdue_seconds": d["overdue_seconds"],
                    "rm": {"id": r.employee_id, "full_name": r.employee.full_name},
                    "refs": REFERENCES[S.LOAN_P4_5],
                }
            )
    return {"server_now": now, "flags": flags}


def day_end_notice(now=None) -> dict:
    """Beat job (17:30 IST, working days): tell Admin and the Loan team how many cases are past
    standard. A notification only; no record of a review is created. Idempotent per day."""
    now = now or timezone.now()
    from django.contrib.auth import get_user_model

    from apps.accounts import roles
    from apps.calendars import services as cal

    local = timezone.localtime(now)
    if not cal.is_working_day(local.date()):
        return {"sent": 0}
    admins = list(get_user_model().objects.filter(groups__name=roles.ADMIN, is_active=True))
    if not admins:
        return {"sent": 0}
    rows = [r for r in _rows(admins[0], {}, now) if r["past_standard"]]
    if not rows:
        return {"sent": 0}
    recipients = admins + users_of_department("LOAN")
    notify(
        recipients,
        f"Loan cases past standard: {len(rows)}",
        "Day-end control (LN-07 / LN-25): open the Loan pipeline to see each case and its stage.",
        f"loan-dayend:{local.date().isoformat()}",
    )
    return {"sent": len(recipients), "cases": len(rows)}


def wednesday_notice(now=None) -> dict:
    """Beat job (Wednesday 11:30 IST): reminder only. The review is real only once recorded."""
    now = now or timezone.now()
    from django.contrib.auth import get_user_model

    from apps.accounts import roles

    local = timezone.localtime(now)
    if local.weekday() != 2:
        return {"sent": 0}
    rms = list(
        get_user_model().objects.filter(
            employee__in=LoanCase.objects.filter(
                file_complete_at__isnull=True, referring_rm__isnull=False
            ).values_list("referring_rm", flat=True),
            is_active=True,
        )
    )
    admins = list(get_user_model().objects.filter(groups__name=roles.ADMIN, is_active=True))
    recipients = users_of_department("LOAN") + rms + admins
    notify(
        recipients,
        "Loan pipeline review today, 11:30 AM",
        "Lead, Login, Sanction and Disbursement (L13). Record the review after it is held.",
        f"loan-wed:{local.date().isoformat()}",
    )
    return {"sent": len(recipients)}


# --- workspace ---------------------------------------------------------------------------------


def snapshot(p, viewer=None) -> dict | None:
    case = LoanCase.objects.filter(prospect=p).select_related("referring_rm").first()
    if case is None:
        return None
    emp = _emp(viewer) if viewer is not None else None
    is_mgr = bool(
        viewer is not None and (access.is_admin(viewer) or access.is_processor(viewer, p))
    )
    is_rm = bool(emp and case.referring_rm_id == emp.pk) or bool(
        viewer is not None and access.is_admin(viewer)
    )
    log = [
        {
            "id": r.pk,
            "kind": r.kind,
            "label": r.get_kind_display(),
            "occurred_at": r.occurred_at,
            "recorded_at": r.recorded_at,
            "actor": getattr(r.actor, "full_name", "") or str(r.actor),
            "channel": r.channel,
            "recipient": r.recipient,
            "checklist_ref": r.checklist_ref,
            "outstanding": r.outstanding,
            "received": r.received,
            "remarks": r.remarks,
            "log_ref": r.log_ref,
            "refs": (r.meta or {}).get("refs", []),
        }
        for r in case.log.select_related("actor").order_by("-id")[:100]
    ]
    open_p45 = sla_services.open_clock(p, S.LOAN_P4_5) if p.status in OPEN_STATUSES else None
    live = p.status in OPEN_STATUSES and case.file_complete_at is None
    return {
        "case_id": case.pk,
        "version": case.version,
        "referring_rm": (
            {"id": case.referring_rm_id, "full_name": case.referring_rm.full_name}
            if case.referring_rm_id
            else None
        ),
        "loan_need": case.loan_need,
        "documents_held": case.documents_held,
        "checklist": case.checklist,
        "checklist_ref": case.checklist_ref,
        "outstanding": case.outstanding,
        "checklist_sent_at": case.checklist_sent_at,
        "last_client_response_at": case.last_client_response_at,
        "silence_since": case.silence_since,
        "rm_informed_at": case.rm_informed_at,
        "file_complete_at": case.file_complete_at,
        "p6_started_at": case.p6_started_at,
        "p6_stage": p.stage if case.file_complete_at else None,
        "bucket": bucket_of(p),
        "references": {k: v for k, v in REFERENCES.items()},
        "review_refs": REVIEW_REFS,
        "abilities": {
            "send_checklist": bool(
                is_mgr and live and case.checklist_sent_at is None and p.processing_employee_id
            ),
            "record_chase": bool(is_mgr and live and case.checklist_sent_at is not None),
            "inform_rm": bool(
                is_mgr and live and sla_services.open_clock(p, S.LOAN_P4_4) is not None
            ),
            "rm_record_documents": bool(
                is_rm and open_p45 is not None and p.status in OPEN_STATUSES
            ),
            "confirm_complete": bool(
                is_mgr
                and live
                and case.checklist_sent_at is not None
                and not case.outstanding
                and open_p45 is None
            ),
        },
        "log": log,
    }
