"""R-06 (18 Oct, round 2): Admin management of the CRM option lists (crm.manage_crm_options).

Product categories carry the KPI bucket that decides which RM revenue KPI (R01-R04) and which
incentive bucket a verified transaction counts for; activity kinds carry the meeting / call
flags that R08 and R11 count. Changing those after use would silently re-classify history, so:
- the code never changes after creation (records and reports reference it);
- a category's kpi_bucket can change only while NO transaction uses the category;
- an activity kind's is_meeting / is_call can change only while NO activity uses the kind;
- name, sort order and active state can always change. Retiring hides the option for NEW
  records only; existing records keep it.
Every change is audited (old -> new)."""

from django.db import transaction
from rest_framework import status as http

from apps.audit import services as audit
from apps.core.errors import AppError, ConflictError, FieldValidationError

from . import perms
from .models import (
    ActivityKind,
    BusinessTransaction,
    IntakeStatus,
    KpiBucket,
    ProductCategory,
    RmActivity,
    TransactionIntake,
)


class OptionsNotAllowed(AppError):
    status_code = http.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class OptionNotFound(AppError):
    status_code = http.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class OptionInUse(ConflictError):
    code = "option_in_use"


def _need(actor):
    if not actor.has_perm(perms.MANAGE_CRM_OPTIONS):
        raise OptionsNotAllowed()


def _code(value):
    code = (value or "").strip().upper().replace(" ", "_")
    if not code:
        raise FieldValidationError(fields={"code": ["This field is required."]})
    if len(code) > 30:
        raise FieldValidationError(fields={"code": ["At most 30 characters."]})
    return code


def _name(value):
    name = (value or "").strip()
    if not name:
        raise FieldValidationError(fields={"name": ["This field is required."]})
    return name[:80]


def _category_values(c):
    return {
        "code": c.code,
        "name": c.name,
        "kpi_bucket": c.kpi_bucket,
        "sort_order": c.sort_order,
        "is_active": c.is_active,
    }


def _kind_values(k):
    return {
        "code": k.code,
        "name": k.name,
        "is_meeting": k.is_meeting,
        "is_call": k.is_call,
        "sort_order": k.sort_order,
        "is_active": k.is_active,
    }


@transaction.atomic
def save_category(
    *,
    actor,
    category_id=None,
    code=None,
    name=None,
    kpi_bucket=None,
    sort_order=None,
    is_active=None,
) -> ProductCategory:
    _need(actor)
    if kpi_bucket is not None and kpi_bucket not in KpiBucket.values:
        raise FieldValidationError(
            fields={"kpi_bucket": [f"Choose one of {', '.join(KpiBucket.values)}."]}
        )
    if category_id is None:
        code = _code(code)
        if ProductCategory.objects.filter(code=code).exists():
            raise FieldValidationError(fields={"code": ["This code already exists."]})
        item = ProductCategory.objects.create(
            code=code,
            name=_name(name),
            kpi_bucket=kpi_bucket or KpiBucket.NONE,
            sort_order=sort_order or 0,
            is_active=True if is_active is None else is_active,
        )
        old = None
    else:
        item = ProductCategory.objects.select_for_update().filter(pk=category_id).first()
        if item is None:
            raise OptionNotFound()
        old = _category_values(item)
        if name is not None:
            item.name = _name(name)
        if kpi_bucket is not None and kpi_bucket != item.kpi_bucket:
            # Fixed by any transaction (an accepted intake always has one), and while an intake
            # is PENDING: the bucket decides who may review it and which frequency is valid.
            # A refused (NOT_ACCEPTED) intake creates nothing and fixes nothing. Checked here,
            # after this row is locked: submit_intake locks the same row before it stores an
            # intake (and the intake's foreign key also needs the row), so a new pending intake
            # cannot slip in between this check and the save.
            if (
                BusinessTransaction.objects.filter(product_category=item).exists()
                or TransactionIntake.objects.filter(
                    product_category=item, status=IntakeStatus.PENDING
                ).exists()
            ):
                raise OptionInUse(
                    "Transactions already use this category, so its KPI bucket is fixed. "
                    "Create a new category and retire this one instead.",
                    fields={"kpi_bucket": ["Fixed: transactions use this category."]},
                )
            item.kpi_bucket = kpi_bucket
        if sort_order is not None:
            item.sort_order = sort_order
        if is_active is not None:
            item.is_active = is_active
        if _category_values(item) == old:
            return item
        item.save()
    audit.record(
        action="crm.product_category_saved",
        entity_type="crm_option",
        entity_id=f"category:{item.pk}",
        actor=actor,
        old=old,
        new=_category_values(item),
    )
    return item


@transaction.atomic
def save_activity_kind(
    *,
    actor,
    kind_id=None,
    code=None,
    name=None,
    is_meeting=None,
    is_call=None,
    sort_order=None,
    is_active=None,
) -> ActivityKind:
    _need(actor)
    if kind_id is None:
        code = _code(code)
        if ActivityKind.objects.filter(code=code).exists():
            raise FieldValidationError(fields={"code": ["This code already exists."]})
        item = ActivityKind(
            code=code,
            name=_name(name),
            is_meeting=bool(is_meeting),
            is_call=bool(is_call),
            sort_order=sort_order or 0,
            is_active=True if is_active is None else is_active,
        )
        old = None
    else:
        item = ActivityKind.objects.select_for_update().filter(pk=kind_id).first()
        if item is None:
            raise OptionNotFound()
        old = _kind_values(item)
        if name is not None:
            item.name = _name(name)
        flags_change = (is_meeting is not None and is_meeting != item.is_meeting) or (
            is_call is not None and is_call != item.is_call
        )
        if flags_change and RmActivity.objects.filter(kind=item).exists():
            raise OptionInUse(
                "Activities already use this kind, so whether it counts as a meeting or a call "
                "is fixed. Create a new kind and retire this one instead.",
                fields={"is_meeting": ["Fixed: activities use this kind."]},
            )
        if is_meeting is not None:
            item.is_meeting = is_meeting
        if is_call is not None:
            item.is_call = is_call
        if sort_order is not None:
            item.sort_order = sort_order
        if is_active is not None:
            item.is_active = is_active
        if _kind_values(item) == old:
            return item
    if item.is_meeting and item.is_call:
        raise FieldValidationError(fields={"is_call": ["A kind is a meeting or a call, not both."]})
    item.save()
    audit.record(
        action="crm.activity_kind_saved",
        entity_type="crm_option",
        entity_id=f"activity_kind:{item.pk}",
        actor=actor,
        old=old,
        new=_kind_values(item),
    )
    return item
