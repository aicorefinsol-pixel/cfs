"""Scoped reads for responsibilities, schedules and occurrences.

HR and Admin see everything; an Operations Manager sees their own department's (the department
of their own ACTIVE employee record). A user who holds only `recurring.view_own_responsibilities`
(Digital Marketing Executive, Relationship Manager) sees just the responsibilities they own on
today's IST business date, and nothing of schedules or occurrences. Everyone else sees nothing here
(their generated tasks are in the normal task views). Records outside scope answer 404.
"""

from django.db.models import Prefetch, Q
from django.utils.dateparse import parse_date

from apps.core.errors import FieldValidationError
from apps.org.selectors import own_employee, team_department_id

from . import perms
from .models import (
    OccurrenceStatus,
    RecurringSchedule,
    Responsibility,
    ResponsibilityOwner,
    ScheduleOccurrence,
)
from .services import today_ist


def can_view_any(user) -> bool:
    return any(
        user.has_perm(p)
        for p in (
            perms.VIEW_ALL_RESPONSIBILITIES,
            perms.MANAGE_ALL_RESPONSIBILITIES,
            perms.MANAGE_TEAM_RESPONSIBILITIES,
        )
    )


def _department_scope(user, field: str):
    if user.has_perm(perms.VIEW_ALL_RESPONSIBILITIES) or user.has_perm(
        perms.MANAGE_ALL_RESPONSIBILITIES
    ):
        return Q()
    department_id = team_department_id(user)
    if user.has_perm(perms.MANAGE_TEAM_RESPONSIBILITIES) and department_id is not None:
        return Q(**{field: department_id})
    return None


def is_own_only(user) -> bool:
    """True for a user who may see only the responsibilities they currently own. Anyone holding a
    broader responsibility permission is NOT own-only, so their existing scope is unchanged."""
    return bool(
        getattr(user, "is_authenticated", False)
        and user.has_perm(perms.VIEW_OWN_RESPONSIBILITIES)
        and not can_view_any(user)
    )


def own_current_owner_rows(user):
    """The ownership rows that make a responsibility "currently owned" by this user, today (IST):
    their own ACTIVE employee record, started, not ended, not superseded, responsibility active."""
    employee = own_employee(user)
    if employee is None or not employee.is_active:
        return ResponsibilityOwner.objects.none()
    today = today_ist()
    return ResponsibilityOwner.objects.filter(
        employee=employee,
        effective_from__lte=today,
        superseded_at__isnull=True,
        responsibility__is_active=True,
    ).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=today))


def visible_responsibilities(user):
    if not user.is_authenticated:
        return Responsibility.objects.none()

    scope = _department_scope(user, "department_id")

    # Existing HR, Admin and Operations Manager scope stays unchanged.
    if scope is not None:
        owners = ResponsibilityOwner.objects.select_related("employee", "assigned_by")
        return (
            Responsibility.objects.select_related("department", "category", "template")
            .prefetch_related(Prefetch("owners", queryset=owners), "schedules")
            .filter(scope)
        )

    # Own-only access: no owner history, no schedules (nothing is prefetched or joined for them).
    if is_own_only(user):
        return Responsibility.objects.select_related("department", "category").filter(
            pk__in=own_current_owner_rows(user).values("responsibility_id")
        )

    return Responsibility.objects.none()


def filter_responsibilities(qs, params):
    """Optional list filters, applied on top of the caller's visibility scope (never widening it):
    `search` = case-insensitive text in the name or code (whitespace-trimmed; blank = no filter),
    `department` = department id, `is_active` = true/false, `owner` = current-owner employee id
    (the ownership row valid today). Filtering is done in the database over the WHOLE allowed
    set, so a search is never limited to one page of results.

    Dec 2026: a responsibility deleted by an Admin (soft delete, `deleted_at` set) is left out of
    every
    list, search and filter result. Nothing is removed: the row, its owners, schedules and generated
    tasks stay, and `include_deleted=true` (an explicit opt-in used by the restore screen) brings
    the
    deleted rows back. Detail, edit and restore requests do not go through this filter."""
    params = params or {}
    if str(params.get("include_deleted") or "").lower() not in ("true", "1"):
        qs = qs.filter(deleted_at__isnull=True)
    search = (params.get("search") or "").strip()
    if search:
        qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
    if (department := _id(params, "department")) is not None:
        qs = qs.filter(department_id=department)
    raw_active = params.get("is_active")
    if raw_active not in (None, ""):
        if str(raw_active).lower() not in ("true", "false", "1", "0"):
            raise FieldValidationError(fields={"is_active": ["Use true or false."]})
        qs = qs.filter(is_active=str(raw_active).lower() in ("true", "1"))
    if (owner := _id(params, "owner")) is not None:
        today = today_ist()
        qs = qs.filter(
            pk__in=ResponsibilityOwner.objects.filter(
                employee_id=owner, effective_from__lte=today, superseded_at__isnull=True
            )
            .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=today))
            .values("responsibility_id")
        )
    return qs


def visible_schedules(user):
    qs = RecurringSchedule.objects.select_related("responsibility")
    scope = (
        _department_scope(user, "responsibility__department_id") if user.is_authenticated else None
    )
    return qs.none() if scope is None else qs.filter(scope)


def _date(params, name):
    raw = params.get(name)
    if not raw:
        return None
    try:
        value = parse_date(raw)
    except ValueError:
        value = None
    if value is None:
        raise FieldValidationError(fields={name: ["Use a real date as YYYY-MM-DD."]})
    return value


def _id(params, name):
    raw = params.get(name)
    if not raw:
        return None
    if not str(raw).isdigit():
        raise FieldValidationError(fields={name: ["Must be a number."]})
    return int(raw)


def visible_occurrences(user, params=None):
    params = params or {}
    qs = ScheduleOccurrence.objects.select_related(
        "schedule", "schedule__responsibility", "task", "assignee"
    )
    scope = (
        _department_scope(user, "schedule__responsibility__department_id")
        if user.is_authenticated
        else None
    )
    if scope is None:
        return qs.none()
    qs = qs.filter(scope)
    status = params.get("status")
    if status:
        if status not in OccurrenceStatus.values:
            raise FieldValidationError(
                fields={"status": [f"Use one of: {', '.join(OccurrenceStatus.values)}."]}
            )
        qs = qs.filter(status=status)
    if (value := _date(params, "from")) is not None:
        qs = qs.filter(occurrence_date__gte=value)
    if (value := _date(params, "to")) is not None:
        qs = qs.filter(occurrence_date__lte=value)
    if (value := _id(params, "responsibility")) is not None:
        qs = qs.filter(schedule__responsibility_id=value)
    if (value := _id(params, "schedule")) is not None:
        qs = qs.filter(schedule_id=value)
    return qs.order_by("-occurrence_date", "-id")
