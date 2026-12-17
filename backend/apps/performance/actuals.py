"""Evidence-backed KPI actuals (MIS), the monthly Review Log and the employee acknowledgement.

RM policy v3 s11: actuals are entered by MIS / Operations from system reports, never by the
employee; a figure without evidence scores zero (an entry without an evidence reference is
refused, and a MANUAL_ACTUAL component without an entry blocks finalization); the reviewer
records the discussion and any corrective action (owner and due date) in the Review Log, and
the employee acknowledges the finalized month.
"""

from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import AppError, ConflictError, FieldValidationError

from . import config_services, perms, self_review
from .models import (
    ComponentSource,
    KpiActualEntry,
    KPIComponent,
    MonthAcknowledgement,
    MonthlyPerformance,
    PerformanceStatus,
    ReviewNote,
)
from .services import month_bounds


class ActualNotAllowed(AppError):
    status_code = 403
    code = "actual_entry_forbidden"
    message = "Only MIS / Operations may enter KPI actuals, and never for their own month."


class MonthFinalized(ConflictError):
    code = "month_finalized"
    message = "This month is finalized; actuals can no longer change (reopen it first)."


def _value(raw) -> Decimal:
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        raise FieldValidationError(fields={"actual_value": ["Enter a number."]}) from None
    if not value.is_finite() or value < 0 or value != value.quantize(Decimal("0.0001")):
        raise FieldValidationError(
            fields={"actual_value": ["Use a number of at least 0 with at most 4 decimal places."]}
        )
    return value


def plan_component(employee, year: int, month: int, component_id: int) -> KPIComponent:
    """The MANUAL_ACTUAL component, which must belong to the plan applying to the month."""
    _, period_end = month_bounds(year, month)
    resolution = config_services.resolve_plan(employee, period_end)
    if resolution.version is None:
        raise FieldValidationError(fields={"component": ["No KPI plan applies to this month."]})
    component = (
        KPIComponent.objects.select_related("plan_line__kpi")
        .filter(
            pk=component_id,
            plan_line__weight_version=resolution.version,
            source_type=ComponentSource.MANUAL_ACTUAL,
        )
        .first()
    )
    if component is None:
        raise FieldValidationError(
            fields={
                "component": [
                    "Choose an MIS-entered component of the plan that applies to this month."
                ]
            }
        )
    return component


def _manual_components(version):
    return (
        KPIComponent.objects.select_related("plan_line__kpi")
        .filter(plan_line__weight_version=version, source_type=ComponentSource.MANUAL_ACTUAL)
        .order_by("plan_line__position", "position", "id")
    )


def eligible_employees(*, actor, year: int, month: int) -> list[dict]:
    """P-03 (round 2) picker: the active employees whose plan for the month has at least one
    MIS-entered (MANUAL_ACTUAL) component - never the actor's own record. Least data: id, name
    and department only (MIS holds no employee-directory permission)."""
    from apps.org.models import Employee

    if not actor.has_perm(perms.ENTER_KPI_ACTUALS):
        raise ActualNotAllowed()
    _, period_end = month_bounds(year, month)
    own = getattr(getattr(actor, "employee", None), "pk", None)
    rows = []
    for employee in (
        Employee.objects.filter(is_active=True)
        .exclude(pk=own)
        .select_related("department", "user")
        .order_by("full_name", "id")
    ):
        version = config_services.resolve_plan(employee, period_end).version
        if version is None or not _manual_components(version).exists():
            continue
        rows.append(
            {
                "id": employee.pk,
                "full_name": employee.full_name,
                "department": employee.department.code,
                "department_name": employee.department.name,
                "plan": f"{version.configuration} v{version.version}",
            }
        )
    return rows


def eligible_components(*, actor, employee, year: int, month: int) -> dict:
    """P-03 (round 2) picker: the MANUAL_ACTUAL components of the plan applying to the
    employee-month, each with its current (latest, not superseded) entry. Same rules as entry:
    the permission, never one's own month; a FINALIZED month is reported so the screen locks."""
    if not actor.has_perm(perms.ENTER_KPI_ACTUALS) or self_review.is_self(actor, employee):
        raise ActualNotAllowed()
    _, period_end = month_bounds(year, month)
    version = config_services.resolve_plan(employee, period_end).version
    performance = MonthlyPerformance.objects.filter(
        employee=employee, year=year, month=month
    ).first()
    finalized = performance is not None and performance.status == PerformanceStatus.FINALIZED
    components = []
    if version is not None:
        current = {
            e.component_id: e
            for e in KpiActualEntry.objects.filter(
                employee=employee, year=year, month=month, superseded_by__isnull=True
            )
        }
        for c in _manual_components(version):
            line = c.plan_line
            entry = current.get(c.pk)
            components.append(
                {
                    "component": c.pk,
                    "label": c.label or line.label,
                    "kpi_code": line.kpi.code,
                    "kpi_name": line.kpi.name,
                    "line": line.label,
                    "unit": line.kpi.unit,
                    "target_value": line.target_value,
                    "target_basis": line.target_basis,
                    "current_value": entry.actual_value if entry else None,
                    "current_evidence_ref": entry.evidence_ref if entry else "",
                    "current_entered_at": entry.entered_at if entry else None,
                }
            )
    return {
        "employee": employee.pk,
        "year": year,
        "month": month,
        "plan": f"{version.configuration} v{version.version}" if version else "",
        "month_finalized": finalized,
        "components": components,
    }


def enter_actual(
    *,
    actor,
    employee,
    year: int,
    month: int,
    component_id: int,
    actual_value,
    evidence_ref: str,
    note: str = "",
) -> KpiActualEntry:
    if not actor.has_perm(perms.ENTER_KPI_ACTUALS):
        raise ActualNotAllowed()
    if self_review.is_self(actor, employee):
        raise ActualNotAllowed()
    evidence_ref = (evidence_ref or "").strip()
    if not evidence_ref:
        raise FieldValidationError(
            fields={
                "evidence_ref": [
                    "Give the evidence (report reference, file or log) - a figure without evidence "
                    "does not count."
                ]
            }
        )
    if len(evidence_ref) > 300:
        raise FieldValidationError(fields={"evidence_ref": ["At most 300 characters."]})
    value = _value(actual_value)
    component = plan_component(employee, year, month, component_id)
    with transaction.atomic():
        from django.db import connection

        with connection.cursor() as cur:  # one writer per employee-month-component at a time
            cur.execute(
                "SELECT pg_advisory_xact_lock(%s, %s)",
                [7201, hash((employee.pk, year, month, component.pk)) % (2**31)],
            )
        performance = (
            MonthlyPerformance.objects.select_for_update()
            .filter(employee=employee, year=year, month=month)
            .first()
        )
        if performance is not None and performance.status == PerformanceStatus.FINALIZED:
            raise MonthFinalized()
        previous = (
            KpiActualEntry.objects.select_for_update(of=("self",))
            .filter(
                employee=employee,
                year=year,
                month=month,
                component=component,
                superseded_by__isnull=True,
            )
            .order_by("-entered_at", "-id")
            .first()
        )
        if previous is not None and not (note or "").strip():
            raise FieldValidationError(
                fields={"note": ["Say why the earlier actual is being corrected."]}
            )
        entry = KpiActualEntry.objects.create(
            employee=employee,
            year=year,
            month=month,
            component=component,
            actual_value=value,
            evidence_ref=evidence_ref,
            note=(note or "").strip(),
            entered_by=actor,
            supersedes=previous,
        )
        record(
            action="performance.actual_entered",
            entity_type="monthly_performance",
            entity_id=performance.pk if performance else f"{employee.pk}:{year}-{month}",
            actor=actor,
            old={"actual_value": str(previous.actual_value)} if previous else None,
            new={
                "entry_id": entry.pk,
                "component_id": component.pk,
                "kpi": component.plan_line.kpi.code,
                "actual_value": str(value),
                "evidence_ref": evidence_ref,
            },
            extra={"employee_id": employee.pk, "year": year, "month": month},
        )
    return entry


def add_review_note(
    *,
    actor,
    performance,
    discussion: str,
    corrective_action: str = "",
    action_owner=None,
    due_date=None,
) -> ReviewNote:
    if not actor.has_perm(perms.MANAGE_PERFORMANCE):
        raise ActualNotAllowed("Only a performance reviewer may write the review log.")
    self_review.check_month(actor, performance, "add_review_note")
    discussion = (discussion or "").strip()
    if not discussion:
        raise FieldValidationError(fields={"discussion": ["Record the review discussion."]})
    corrective_action = (corrective_action or "").strip()
    if corrective_action and (action_owner is None or due_date is None):
        raise FieldValidationError(
            fields={"action_owner": ["A corrective action needs an owner and a due date."]}
        )
    with transaction.atomic():
        note = ReviewNote.objects.create(
            monthly_performance=performance,
            discussion=discussion,
            corrective_action=corrective_action,
            action_owner=action_owner,
            due_date=due_date,
            created_by=actor,
        )
        record(
            action="performance.review_note_added",
            entity_type="monthly_performance",
            entity_id=performance.pk,
            actor=actor,
            new={
                "note_id": note.pk,
                "corrective_action": bool(corrective_action),
                "due_date": due_date.isoformat() if due_date else None,
            },
        )
    return note


def current_acknowledgement(performance):
    """Item M: when the employee acknowledged the month's CURRENT finalization, else None.
    The finalization round is the month's reopen_count. A month acknowledged before item M has
    only the legacy employee_acknowledged_at: it belongs to the current round when the month was
    never reopened, or when it was given after the latest finalization."""
    row = (
        MonthAcknowledgement.objects.filter(
            monthly_performance_id=performance.pk, finalization_round=performance.reopen_count
        )
        .values_list("acknowledged_at", flat=True)
        .first()
    )
    if row is not None:
        return row
    legacy = performance.employee_acknowledged_at
    if legacy is None:
        return None
    if performance.reopen_count == 0:
        return legacy
    if performance.finalized_at is not None and legacy >= performance.finalized_at:
        return legacy
    return None


def acknowledge(*, actor, performance) -> MonthlyPerformance:
    """The employee acknowledges their FINALIZED month (policy s11 'both sign'). No score, status
    or version changes. Item M: each finalization round is acknowledged once; a month reopened
    and finalized again can be acknowledged again, and every earlier acknowledgement is kept
    (append-only MonthAcknowledgement rows, with the figures acknowledged). The legacy
    employee_acknowledged_at keeps the FIRST acknowledgement and is never overwritten."""
    if not self_review.is_self(actor, performance.employee):
        raise ActualNotAllowed("Only the employee acknowledges their own month.")
    if performance.status != PerformanceStatus.FINALIZED:
        raise ConflictError(
            "Only a finalized month can be acknowledged.", code="month_not_finalized"
        )
    if current_acknowledgement(performance) is not None:
        return performance  # idempotent: this finalization is already acknowledged
    now = timezone.now()
    try:
        with transaction.atomic():
            locked = MonthlyPerformance.objects.select_for_update().get(pk=performance.pk)
            if locked.status != PerformanceStatus.FINALIZED:
                raise ConflictError(
                    "Only a finalized month can be acknowledged.", code="month_not_finalized"
                )
            MonthAcknowledgement.objects.create(
                monthly_performance=locked,
                finalization_round=locked.reopen_count,
                acknowledged_at=now,
                acknowledged_by=actor,
                final_total=locked.final_total,
                band_name=locked.band_name or "",
            )
            if locked.employee_acknowledged_at is None:
                # QuerySet.update(): the finalized record's scores are never re-saved; the
                # integrity trigger allows this one metadata field to be set once.
                MonthlyPerformance.objects.filter(
                    pk=locked.pk, employee_acknowledged_at__isnull=True
                ).update(employee_acknowledged_at=now)
            record(
                action="performance.month_acknowledged",
                entity_type="monthly_performance",
                entity_id=locked.pk,
                actor=actor,
                new={"acknowledged_at": now.isoformat(), "finalization_round": locked.reopen_count},
            )
    except IntegrityError:
        pass  # a concurrent acknowledgement of the same round won: the result is the same
    performance.refresh_from_db()
    return performance
