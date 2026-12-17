"""Scoped reads. Every queryset comes from apps.insurance.scope (assigned records only); without
the access conditions every queryset is empty (the API answers 403 before it gets here)."""

import re

from django.db.models import Q
from django.utils import timezone

from apps.core.errors import FieldValidationError

from . import scope
from .access import is_insurance_manager
from .models import (
    InsuranceFollowUp,
    InsuranceOption,
    OptionKind,
    Prospect,
    ProspectStatus,
)

_SERIAL = re.compile(r"^(?:ip-?)?0*(\d{1,12})$", re.IGNORECASE)
_MAX_SEARCH = 100


def prospects(user):
    qs = Prospect.objects.select_related(
        "insurance_type",
        "source_category",
        "responsible_employee",
        "source_employee",
        "conversion",
        "created_by",
        "updated_by",
    )
    return qs.filter(pk__in=scope.prospects(user).values("pk"))


def _int_param(params, name):
    raw = (params.get(name) or "").strip()
    if not raw:
        return None
    if not raw.isdigit():
        raise FieldValidationError(fields={name: ["Must be a whole number."]})
    return int(raw)


def filter_prospects(qs, params):
    """q: name (contains) or serial (IP-000012, 12); status; insurance_type (id);
    responsible (employee id, or "none" for prospects without one)."""
    if q := (params.get("q") or "").strip()[:_MAX_SEARCH]:
        condition = Q(name__icontains=q)
        if match := _SERIAL.match(q):
            condition |= Q(pk=int(match.group(1)))
        qs = qs.filter(condition)
    if status := (params.get("status") or "").strip():
        if status not in ProspectStatus.values:
            raise FieldValidationError(fields={"status": ["Not a valid status."]})
        qs = qs.filter(status=status)
    if (type_id := _int_param(params, "insurance_type")) is not None:
        qs = qs.filter(insurance_type_id=type_id)
    responsible = (params.get("responsible") or "").strip()
    if responsible.lower() == "none":
        qs = qs.filter(responsible_employee__isnull=True)
    elif (employee_id := _int_param(params, "responsible")) is not None:
        qs = qs.filter(responsible_employee_id=employee_id)
    return qs.order_by("-id")


def history(user, prospect_id: int):
    return (
        scope.prospect_events(user)
        .filter(prospect_id=prospect_id)
        .select_related("actor")
        .order_by("id")
    )


def active_options(kind: str):
    return InsuranceOption.objects.filter(kind=kind, is_active=True).order_by(
        "sort_order", "label", "id"
    )


def option_lists() -> dict:
    return {
        "insurance_types": list(active_options(OptionKind.INSURANCE_TYPE)),
        "source_categories": list(active_options(OptionKind.SOURCE_CATEGORY)),
        "statuses": [{"code": c, "label": label} for c, label in ProspectStatus.choices],
    }


def responsible_candidates(user):
    """Who the caller may assign records to. An Insurance Manager: active employees of the
    Insurance department (code INS). Everyone else: only themselves (assigned-only model)."""
    from apps.org.models import Employee

    from .access import INSURANCE_DEPARTMENT_CODE

    if is_insurance_manager(user):
        return Employee.objects.filter(
            is_active=True, department__code=INSURANCE_DEPARTMENT_CODE
        ).order_by("full_name", "id")
    me = scope.acting_employee(user)
    if me is None:
        return Employee.objects.none()
    return Employee.objects.filter(pk=me.pk)


def followups(user, *, queue="all"):
    """Return access-scoped follow-ups filtered by queue."""

    qs = scope.prospect_follow_ups(user).select_related(
        "prospect",
        "assigned_employee",
        "created_by",
        "completed_contact",
        "completed_by",
        "cancelled_by",
    )

    now = timezone.now()
    today = timezone.localdate()

    if queue == "overdue":
        qs = qs.filter(
            status=InsuranceFollowUp.Status.PENDING,
            scheduled_at__lt=now,
        )
    elif queue == "today":
        qs = qs.filter(
            status=InsuranceFollowUp.Status.PENDING,
            scheduled_at__date=today,
        )
    elif queue == "upcoming":
        qs = qs.filter(
            status=InsuranceFollowUp.Status.PENDING,
            scheduled_at__date__gt=today,
        )
    elif queue == "completed":
        qs = qs.filter(status=InsuranceFollowUp.Status.COMPLETED)
    elif queue == "cancelled":
        qs = qs.filter(status=InsuranceFollowUp.Status.CANCELLED)
    elif queue != "all":
        raise FieldValidationError(fields={"queue": ["Invalid queue filter."]})

    return qs.order_by("scheduled_at", "id")
