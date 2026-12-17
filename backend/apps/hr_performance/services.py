"""HR Performance submissions: every write goes through here, in one transaction.

Lock order (always the same, so concurrent callers cannot deadlock): the month head row
(HrMonth) first, then the revision. Every mutation re-reads the revision under that lock, checks
its state and (where the caller passed one) its version, then writes an Event row and an audit row.

Business rules NOT decided here (open owner decisions, see the implementation report): what counts
as a "qualifying" IAP, the minimum attendees, the qualified-lead / consent definition, the zero-IAP
and no-submission scoring behaviour. This module only records and verifies what HR reports."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.audit import services as audit
from apps.core.errors import ConflictError, FieldValidationError

from . import access
from .errors import HrPerfNotAllowed, HrPerfNotFound
from .evidence import MAX_EVIDENCE_PER_REVISION, inspect_upload
from .models import (
    Event,
    EventKind,
    Evidence,
    EvidenceKind,
    HrMonth,
    IapEntry,
    Revision,
    RevisionState,
)

MAX_ENTRIES_PER_REVISION = 100
MAX_COUNT = 100_000
MIN_REASON_CHARS = 10
MIN_EMPTY_NOTE_CHARS = 10  # provisional safeguard: a "no IAP this month" claim needs an explanation
MAX_NOTES = 2000
MAX_TITLE = 200

IN_FLIGHT = (RevisionState.DRAFT, RevisionState.SUBMITTED)


# --------------------------------------------------------------------------- helpers


def _today() -> date:
    from apps.core.timeutils import IST

    return timezone.now().astimezone(IST).date()


def _text(value, field: str, max_len: int, *, required=False, label="This field") -> str:
    value = (value or "").strip() if isinstance(value, str) or value is None else str(value).strip()
    if required and not value:
        raise FieldValidationError(fields={field: [f"{label} is required."]})
    if len(value) > max_len:
        raise FieldValidationError(fields={field: [f"At most {max_len} characters."]})
    return value


def _count(value, field: str, *, required=True) -> int:
    if value is None or value == "":
        if required:
            raise FieldValidationError(fields={field: ["This field is required."]})
        return 0
    if isinstance(value, bool) or isinstance(value, float) and value != int(value):
        raise FieldValidationError(fields={field: ["Enter a whole number."]})
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise FieldValidationError(fields={field: ["Enter a whole number."]}) from None
    if number < 0 or number > MAX_COUNT:
        raise FieldValidationError(fields={field: [f"Enter a number from 0 to {MAX_COUNT}."]})
    return number


def _date(value, field: str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise FieldValidationError(fields={field: ["Enter a valid date (YYYY-MM-DD)."]}) from None


def _version_check(row, expected_version) -> None:
    if expected_version is not None and int(expected_version) != row.version:
        raise ConflictError(
            "This submission changed since you opened it. Reload and try again.",
            code="version_conflict",
        )


def _event(revision: Revision, kind: str, actor, *, reason: str = "", detail: dict | None = None):
    return Event.objects.create(
        revision=revision, kind=kind, actor=actor, reason=reason, detail=detail or {}
    )


def _audit(action: str, revision: Revision, actor, old=None, new=None):
    audit.record(
        action=action,
        entity_type="hr_performance.revision",
        entity_id=revision.pk,
        actor=actor,
        old=old,
        new=new,
    )


def _check_period(year: int, month: int) -> None:
    if not (2020 <= year <= 2100) or not (1 <= month <= 12):
        raise FieldValidationError(fields={"month": ["Choose a valid month."]})
    today = _today()
    if (year, month) > (today.year, today.month):
        raise FieldValidationError(fields={"month": ["A future month cannot be submitted."]})


def _lock_revision(revision_id: int) -> tuple[HrMonth, Revision]:
    """Lock the month head, then the revision (the fixed order). 404 if it does not exist."""
    head_id = Revision.objects.filter(pk=revision_id).values_list("month_id", flat=True).first()
    if head_id is None:
        raise HrPerfNotFound()
    month = HrMonth.objects.select_for_update().select_related("employee").get(pk=head_id)
    revision = Revision.objects.select_for_update().get(pk=revision_id)
    return month, revision


def _own_or_deny(actor, month: HrMonth) -> None:
    employee = access.employee_of(actor)
    if employee is None or employee.pk != month.employee_id:
        # Same answer as "does not exist": never confirm another person's submission.
        raise HrPerfNotFound()


def _require_draft(revision: Revision) -> None:
    if revision.state != RevisionState.DRAFT:
        raise ConflictError(
            "Only a draft can be changed. Create a correction to change an approved month.",
            code="not_a_draft",
        )


def _live_entries(revision: Revision):
    return revision.entries.filter(removed=False)


def _live_evidence(revision: Revision):
    return revision.evidence.filter(removed=False)


# --------------------------------------------------------------------------- selectors


def baseline_for(employee_id: int, year: int, month: int) -> Revision | None:
    """The APPROVED revision of a month (the only one that may feed scoring)."""
    return (
        Revision.objects.filter(
            month__employee_id=employee_id,
            month__year=year,
            month__month=month,
            state=RevisionState.APPROVED,
        )
        .select_related("month")
        .first()
    )


def totals(revision: Revision) -> dict[str, Any]:
    """Raw counts only; the scoring definitions (qualifying IAP, minimum attendees) are not applied
    here because they are still open decisions."""
    entries = list(_live_entries(revision).values("attendees", "qualified_leads", "appointments"))
    return {
        "iap_count": len(entries),
        "attendees": sum(e["attendees"] for e in entries),
        "qualified_leads": sum(e["qualified_leads"] for e in entries),
        "appointments": sum(e["appointments"] for e in entries),
    }


def visible_revisions(user):
    """Revisions the user may read: own for HR, all for Admin / Boss, none otherwise."""
    qs = Revision.objects.select_related("month", "month__employee")
    if access.can_read_all(user):
        # Admin and Boss read what was handed in (submitted, decided, replaced); the HR person's
        # working drafts and withdrawn drafts stay private to them.
        return qs.exclude(state__in=[RevisionState.DRAFT, RevisionState.WITHDRAWN])
    if access.can_submit(user):
        return qs.filter(month__employee_id=access.employee_of(user).pk)
    return qs.none()


def get_visible_revision(user, revision_id: int) -> Revision:
    revision = visible_revisions(user).filter(pk=revision_id).first()
    if revision is None:
        raise HrPerfNotFound()
    return revision


# --------------------------------------------------------------------------- draft lifecycle


@transaction.atomic
def open_draft(actor, year: int, month: int) -> Revision:
    """Return this month's editable draft, creating it (or a correction of the approved baseline)
    if none is in flight. Idempotent: calling twice never creates two live revisions."""
    if not access.can_submit(actor):
        raise HrPerfNotAllowed()
    _check_period(year, month)
    employee = access.employee_of(actor)
    head, _ = HrMonth.objects.get_or_create(employee=employee, year=year, month=month)
    head = HrMonth.objects.select_for_update().get(pk=head.pk)

    in_flight = head.revisions.filter(state__in=IN_FLIGHT).select_for_update().first()
    if in_flight is not None:
        if in_flight.state == RevisionState.SUBMITTED:
            raise ConflictError(
                "This month is waiting for Admin. It cannot be edited until Admin decides.",
                code="submitted_pending",
            )
        return in_flight

    baseline = head.revisions.filter(state=RevisionState.APPROVED).first()
    number = head.next_revision_no
    head.next_revision_no = number + 1
    head.save(update_fields=["next_revision_no"])
    revision = Revision.objects.create(
        month=head,
        revision_no=number,
        state=RevisionState.DRAFT,
        corrects=baseline,
        notes=baseline.notes if baseline else "",
        created_by=actor,
    )
    if baseline is not None:
        # A correction starts from the approved figures; evidence is NOT copied (new proof is
        # uploaded for the correction, and the approved evidence stays with the baseline).
        for entry in _live_entries(baseline):
            IapEntry.objects.create(
                revision=revision,
                held_on=entry.held_on,
                title=entry.title,
                attendees=entry.attendees,
                qualified_leads=entry.qualified_leads,
                appointments=entry.appointments,
                notes=entry.notes,
            )
    _event(
        revision,
        EventKind.CREATED,
        actor,
        detail={"corrects": baseline.pk if baseline else None},
    )
    _audit("hr_performance.draft_opened", revision, actor, new={"revision_no": number})
    return revision


@transaction.atomic
def update_notes(actor, revision_id: int, notes: str, *, expected_version=None) -> Revision:
    month, revision = _lock_revision(revision_id)
    _own_or_deny(actor, month)
    _require_draft(revision)
    _version_check(revision, expected_version)
    old = revision.notes
    revision.notes = _text(notes, "notes", MAX_NOTES)
    revision.version += 1
    revision.save(update_fields=["notes", "version"])
    _audit(
        "hr_performance.notes_updated",
        revision,
        actor,
        old={"notes": old},
        new={"notes": revision.notes},
    )
    return revision


@transaction.atomic
def withdraw(actor, revision_id: int, *, reason: str = "") -> Revision:
    """HR abandons their own draft. History is kept (state WITHDRAWN); an approved baseline is
    untouched."""
    month, revision = _lock_revision(revision_id)
    _own_or_deny(actor, month)
    _require_draft(revision)
    revision.state = RevisionState.WITHDRAWN
    revision.version += 1
    revision.save(update_fields=["state", "version"])
    _event(revision, EventKind.WITHDRAWN, actor, reason=_text(reason, "reason", 500))
    _audit("hr_performance.withdrawn", revision, actor)
    return revision


# --------------------------------------------------------------------------- entries


def _clean_entry(revision: Revision, month: HrMonth, data: dict, *, exclude_id=None) -> dict:
    held_on = _date(data.get("held_on"), "held_on")
    if (held_on.year, held_on.month) != (month.year, month.month):
        raise FieldValidationError(
            fields={"held_on": ["The date must fall inside the submission month."]}
        )
    if held_on > _today():
        raise FieldValidationError(fields={"held_on": ["An IAP in the future cannot be reported."]})
    title = _text(data.get("title"), "title", MAX_TITLE, required=True, label="The IAP title")
    attendees = _count(data.get("attendees"), "attendees")
    leads = _count(data.get("qualified_leads"), "qualified_leads", required=False)
    appointments = _count(data.get("appointments"), "appointments", required=False)
    if appointments > leads:
        raise FieldValidationError(
            fields={"appointments": ["Appointments cannot be more than qualified leads."]}
        )
    duplicate = _live_entries(revision).filter(held_on=held_on, title__iexact=title)
    if exclude_id is not None:
        duplicate = duplicate.exclude(pk=exclude_id)
    if duplicate.exists():
        raise FieldValidationError(
            fields={"title": ["An IAP with this title is already listed for that date."]}
        )
    return {
        "held_on": held_on,
        "title": title,
        "attendees": attendees,
        "qualified_leads": leads,
        "appointments": appointments,
        "notes": _text(data.get("notes"), "notes", MAX_NOTES),
    }


@transaction.atomic
def add_entry(actor, revision_id: int, data: dict) -> IapEntry:
    month, revision = _lock_revision(revision_id)
    _own_or_deny(actor, month)
    _require_draft(revision)
    if _live_entries(revision).count() >= MAX_ENTRIES_PER_REVISION:
        raise FieldValidationError(
            fields={"title": [f"At most {MAX_ENTRIES_PER_REVISION} IAPs per month."]}
        )
    clean = _clean_entry(revision, month, data)
    entry = IapEntry.objects.create(revision=revision, **clean)
    revision.version += 1
    revision.save(update_fields=["version"])
    _audit(
        "hr_performance.entry_added", revision, actor, new={"entry": entry.pk, **_entry_view(entry)}
    )
    return entry


def _locked_entry(actor, entry_id: int) -> tuple[HrMonth, Revision, IapEntry]:
    revision_id = IapEntry.objects.filter(pk=entry_id).values_list("revision_id", flat=True).first()
    if revision_id is None:
        raise HrPerfNotFound()
    month, revision = _lock_revision(revision_id)
    _own_or_deny(actor, month)
    entry = IapEntry.objects.select_for_update().get(pk=entry_id)
    return month, revision, entry


def _entry_view(entry: IapEntry) -> dict:
    return {
        "held_on": entry.held_on.isoformat(),
        "title": entry.title,
        "attendees": entry.attendees,
        "qualified_leads": entry.qualified_leads,
        "appointments": entry.appointments,
    }


@transaction.atomic
def update_entry(actor, entry_id: int, data: dict, *, expected_version=None) -> IapEntry:
    """`expected_version` is the REVISION's version the screen was showing."""
    month, revision, entry = _locked_entry(actor, entry_id)
    _require_draft(revision)
    _version_check(revision, expected_version)
    if entry.removed:
        raise ConflictError("This IAP was removed.", code="entry_removed")
    old = _entry_view(entry)
    merged = {
        **old,
        "notes": entry.notes,
        **{
            k: v
            for k, v in data.items()
            if k in {"held_on", "title", "attendees", "qualified_leads", "appointments", "notes"}
        },
    }
    clean = _clean_entry(revision, month, merged, exclude_id=entry.pk)
    for key, value in clean.items():
        setattr(entry, key, value)
    entry.save()
    revision.version += 1
    revision.save(update_fields=["version"])
    _audit("hr_performance.entry_updated", revision, actor, old=old, new=_entry_view(entry))
    return entry


@transaction.atomic
def remove_entry(actor, entry_id: int, *, expected_version=None) -> IapEntry:
    """Soft removal: the row stays (history), and no longer counts."""
    month, revision, entry = _locked_entry(actor, entry_id)
    _require_draft(revision)
    _version_check(revision, expected_version)
    if not entry.removed:
        entry.removed = True
        entry.removed_at = timezone.now()
        entry.save(update_fields=["removed", "removed_at", "updated_at"])
        revision.version += 1
        revision.save(update_fields=["version"])
        _audit("hr_performance.entry_removed", revision, actor, old=_entry_view(entry))
    return entry


# --------------------------------------------------------------------------- evidence


@transaction.atomic
def add_evidence(actor, revision_id: int, upload, *, kind: str = "", entry_id=None) -> Evidence:
    month, revision = _lock_revision(revision_id)
    _own_or_deny(actor, month)
    _require_draft(revision)
    kind = kind or EvidenceKind.OTHER
    if kind not in EvidenceKind.values:
        raise FieldValidationError(fields={"kind": ["Choose a valid evidence type."]})
    if _live_evidence(revision).count() >= MAX_EVIDENCE_PER_REVISION:
        raise FieldValidationError(
            fields={"file": [f"At most {MAX_EVIDENCE_PER_REVISION} files per submission."]}
        )
    entry = None
    if entry_id not in (None, ""):
        entry = _live_entries(revision).filter(pk=entry_id).first()
        if entry is None:
            raise FieldValidationError(
                fields={"entry": ["That IAP is not part of this submission."]}
            )
    checked = inspect_upload(upload)  # extension, size, content signature (FieldValidationError)
    upload.seek(0)
    evidence = Evidence(
        revision=revision,
        entry=entry,
        kind=kind,
        original_filename=checked.original_filename,
        size_bytes=checked.size_bytes,
        sha256=checked.sha256,
        uploaded_by=actor,
    )
    # The stored name is generated (evidence_path); the user's filename is metadata only.
    evidence.file.save(checked.original_filename, ContentFile(upload.read()), save=False)
    evidence.save()
    revision.version += 1
    revision.save(update_fields=["version"])
    _audit(
        "hr_performance.evidence_added",
        revision,
        actor,
        new={"evidence": evidence.pk, "sha256": checked.sha256, "size": checked.size_bytes},
    )
    return evidence


@transaction.atomic
def remove_evidence(actor, evidence_id: int, *, expected_version=None) -> Evidence:
    """Soft removal only: the file and row remain for audit; the evidence stops counting."""
    revision_id = (
        Evidence.objects.filter(pk=evidence_id).values_list("revision_id", flat=True).first()
    )
    if revision_id is None:
        raise HrPerfNotFound()
    month, revision = _lock_revision(revision_id)
    _own_or_deny(actor, month)
    _require_draft(revision)
    _version_check(revision, expected_version)
    evidence = Evidence.objects.select_for_update().get(pk=evidence_id)
    if not evidence.removed:
        evidence.removed = True
        evidence.removed_at = timezone.now()
        evidence.save(update_fields=["removed", "removed_at"])
        revision.version += 1
        revision.save(update_fields=["version"])
        _audit("hr_performance.evidence_removed", revision, actor, old={"evidence": evidence.pk})
    return evidence


def get_evidence_for_download(user, evidence_id: int) -> Evidence:
    """Permission-checked lookup. HR: own only. Admin and Boss: any. Removed files stay readable
    by Admin / Boss (audit) but not by HR."""
    evidence = (
        Evidence.objects.select_related("revision", "revision__month")
        .filter(pk=evidence_id)
        .first()
    )
    if evidence is None:
        raise HrPerfNotFound()
    if access.can_read_all(user):
        if evidence.revision.state in (RevisionState.DRAFT, RevisionState.WITHDRAWN):
            raise HrPerfNotFound()
        return evidence
    if (
        access.can_submit(user)
        and evidence.revision.month.employee_id == access.employee_of(user).pk
    ):
        if evidence.removed:
            raise HrPerfNotFound()
        return evidence
    raise HrPerfNotFound()


# --------------------------------------------------------------------------- submit / decide


@transaction.atomic
def submit(actor, revision_id: int, *, expected_version=None) -> Revision:
    month, revision = _lock_revision(revision_id)
    _own_or_deny(actor, month)
    _require_draft(revision)
    _version_check(revision, expected_version)
    if (month.year, month.month) > (_today().year, _today().month):
        raise FieldValidationError(fields={"month": ["A future month cannot be submitted."]})
    entries = _live_entries(revision).count()
    if entries == 0:
        if len((revision.notes or "").strip()) < MIN_EMPTY_NOTE_CHARS:
            raise FieldValidationError(
                fields={
                    "notes": [
                        "No IAP is listed. Explain why in the notes (at least "
                        f"{MIN_EMPTY_NOTE_CHARS} characters) or add the IAPs."
                    ]
                }
            )
    elif _live_evidence(revision).count() == 0:
        raise FieldValidationError(
            fields={
                "evidence": [
                    "Upload at least one evidence file (for example the attendance sheet)."
                ]
            }
        )
    revision.state = RevisionState.SUBMITTED
    revision.version += 1
    revision.submitted_by = actor
    revision.submitted_at = timezone.now()
    revision.save(update_fields=["state", "version", "submitted_by", "submitted_at"])
    _event(revision, EventKind.SUBMITTED, actor, detail=totals(revision))
    _audit("hr_performance.submitted", revision, actor, new=totals(revision))
    return revision


def _is_own_submission(actor, month: HrMonth, revision: Revision) -> bool:
    return (
        revision.created_by_id == actor.pk
        or revision.submitted_by_id == actor.pk
        or month.employee.user_id == actor.pk
    )


@transaction.atomic
def decide(actor, revision_id: int, decision: str, reason: str = "") -> dict:
    """Admin approves or rejects a SUBMITTED revision. Returns {"revision", "recalculation"}."""
    if not access.can_verify(actor):
        raise HrPerfNotAllowed("Only Admin can approve or reject a submission.")
    if decision not in ("APPROVE", "REJECT"):
        raise FieldValidationError(fields={"decision": ["Choose APPROVE or REJECT."]})
    reason = _text(reason, "reason", 1000)
    if decision == "REJECT" and len(reason) < MIN_REASON_CHARS:
        raise FieldValidationError(
            fields={
                "reason": [
                    f"Give the reason for rejecting (at least {MIN_REASON_CHARS} characters)."
                ]
            }
        )
    month, revision = _lock_revision(revision_id)
    if _is_own_submission(actor, month, revision):
        raise HrPerfNotAllowed("You cannot decide your own submission.")
    if revision.state != RevisionState.SUBMITTED:
        raise ConflictError(
            "This submission is no longer waiting for a decision.", code="not_submitted"
        )

    if decision == "REJECT":
        revision.state = RevisionState.REJECTED
        revision.version += 1
        revision.save(update_fields=["state", "version"])
        _event(revision, EventKind.REJECTED, actor, reason=reason)
        _audit("hr_performance.rejected", revision, actor, new={"reason": reason})
        return {"revision": revision, "recalculation": {"state": "NOT_NEEDED"}}

    if _month_is_finalized(month):
        raise ConflictError(
            (
                "This month's performance is already finalized; it "
                "cannot take a new approved baseline."
            ),
            code="month_finalized",
        )
    previous = (
        Revision.objects.select_for_update()
        .filter(month=month, state=RevisionState.APPROVED)
        .exclude(pk=revision.pk)
        .first()
    )
    if previous is not None:
        previous.state = RevisionState.SUPERSEDED
        previous.version += 1
        previous.save(update_fields=["state", "version"])
        _event(previous, EventKind.SUPERSEDED, actor, detail={"by": revision.pk})
    revision.state = RevisionState.APPROVED
    revision.version += 1
    revision.save(update_fields=["state", "version"])
    _event(revision, EventKind.APPROVED, actor, reason=reason, detail=totals(revision))
    _audit(
        "hr_performance.approved",
        revision,
        actor,
        new={"supersedes": previous.pk if previous else None, **totals(revision)},
    )
    recalculation = _refresh_stale_calculation(actor, month, revision)
    return {"revision": revision, "recalculation": recalculation}


# --------------------------------------------------------------------------- scoring link


def _month_is_finalized(month: HrMonth) -> bool:
    from apps.performance.models import MonthlyPerformance, PerformanceStatus

    return MonthlyPerformance.objects.filter(
        employee_id=month.employee_id,
        year=month.year,
        month=month.month,
        status=PerformanceStatus.FINALIZED,
    ).exists()


def _refresh_stale_calculation(actor, month: HrMonth, revision: Revision) -> dict:
    """After an approval, bring a CALCULATED month that uses an HR metric up to date. UNDER_REVIEW
    months are never recalculated (existing policy): they are reported as stale so the Boss knows.
    A failure here never undoes the approval (nested savepoint)."""
    from apps.performance.models import MonthlyPerformance, PerformanceStatus

    from .metrics import HR_METRIC_CODES

    performance = (
        MonthlyPerformance.objects.filter(
            employee_id=month.employee_id, year=month.year, month=month.month
        )
        .select_related("weight_version")
        .first()
    )
    if performance is None or performance.weight_version_id is None:
        return {"state": "NO_CALCULATION"}
    uses_hr = performance.weight_version.weights.filter(
        Q(kpi__metric_code__in=HR_METRIC_CODES) | Q(components__metric_code__in=HR_METRIC_CODES)
    ).exists()
    if not uses_hr:
        return {"state": "NOT_AFFECTED"}
    if performance.status == PerformanceStatus.UNDER_REVIEW:
        _audit(
            "hr_performance.calculation_stale",
            revision,
            actor,
            new={"performance": performance.pk, "status": performance.status},
        )
        return {
            "state": "STALE_UNDER_REVIEW",
            "message": (
                "The month is under review and was not recalculated. The "
                "Boss must reopen or recalculate it."
            ),
        }
    if performance.status != PerformanceStatus.CALCULATED:
        return {"state": "NOT_RECALCULATED", "status": performance.status}
    from apps.performance import kra_engine
    from apps.performance.services import PerformanceError

    try:
        with transaction.atomic():
            kra_engine.calculate_kra_month(
                actor=actor, employee=month.employee, year=month.year, month=month.month
            )
    except PerformanceError as exc:  # includes UnderReviewNotRecalculated / locked / no plan
        return {"state": "RECALCULATION_FAILED", "message": str(exc)}
    _audit(
        "hr_performance.calculation_refreshed", revision, actor, new={"performance": performance.pk}
    )
    return {"state": "RECALCULATED"}


# --------------------------------------------------------------------------- listings


def my_months(actor) -> list[dict]:
    """HR's own months with the state of the newest revision and of the baseline."""
    if not access.can_submit(actor):
        raise HrPerfNotAllowed()
    employee = access.employee_of(actor)
    rows = []
    for head in HrMonth.objects.filter(employee=employee).order_by("-year", "-month"):
        revisions = list(head.revisions.order_by("-revision_no"))
        rows.append(
            {
                "head": head,
                "latest": revisions[0] if revisions else None,
                "baseline": next((r for r in revisions if r.state == RevisionState.APPROVED), None),
            }
        )
    return rows


def queue(actor, state: str = "pending"):
    if not access.can_read_all(actor):
        raise HrPerfNotAllowed()
    qs = Revision.objects.select_related("month", "month__employee", "submitted_by")
    if state == "pending":
        qs = qs.filter(state=RevisionState.SUBMITTED)
    elif state == "decided":
        qs = qs.filter(
            state__in=[RevisionState.APPROVED, RevisionState.REJECTED, RevisionState.SUPERSEDED]
        )
    else:
        qs = qs.exclude(state__in=[RevisionState.DRAFT, RevisionState.WITHDRAWN])
    return qs.order_by("submitted_at", "pk")


def history(revision: Revision):
    return revision.events.select_related("actor").order_by("at", "pk")


def month_history(revision: Revision):
    """Every revision of the same month, newest first (for the status and history panel)."""
    return (
        Revision.objects.filter(month_id=revision.month_id)
        .select_related("created_by", "submitted_by")
        .order_by("-revision_no")
    )


def latest_revision_no(month: HrMonth) -> int:
    return month.revisions.aggregate(n=Max("revision_no"))["n"] or 0
