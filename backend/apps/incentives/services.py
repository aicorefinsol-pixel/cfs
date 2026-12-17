"""Incentive workflow services (see models). Every step is audited; nobody approves or pays
their own incentive; only VERIFIED transactions count; a statement is paid at most once."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone
from rest_framework import status as http

from apps.audit import services as audit
from apps.core.errors import AppError, ConflictError, FieldValidationError

from . import perms
from .models import (
    IncentiveMinimum,
    IncentivePayment,
    IncentivePlan,
    IncentiveSlab,
    IncentiveStatement,
    MinimumMeasure,
    PlanStatus,
    SlabBasis,
    StatementStatus,
)

BUCKETS = ("SIP", "LUMPSUM", "INSURANCE", "LOAN", "ALL")
CENT = Decimal("0.01")


class IncentiveNotAllowed(AppError):
    status_code = http.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class IncentiveNotFound(AppError):
    status_code = http.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class IncentiveState(ConflictError):
    code = "invalid_state"
    message = "This incentive record cannot be changed in its current status."


def _need(actor, perm):
    if not actor.has_perm(perm):
        raise IncentiveNotAllowed()


def _own(actor, statement) -> bool:
    employee = getattr(actor, "employee", None)
    return employee is not None and statement.employee_id == employee.pk


# --- plans -----------------------------------------------------------------------------------


@transaction.atomic
def create_plan(
    *,
    actor,
    code: str,
    name: str,
    effective_from: date,
    effective_to=None,
    min_kra_score=None,
    notes: str = "",
    activation_bonus=Decimal("0"),
    requires_finalized_kra: bool = True,
) -> IncentivePlan:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    code = (code or "").strip().upper()
    if not code:
        raise FieldValidationError(fields={"code": ["This field is required."]})
    last = IncentivePlan.objects.select_for_update().filter(code=code).order_by("-version").first()
    plan = IncentivePlan.objects.create(
        code=code,
        version=(last.version + 1) if last else 1,
        name=(name or "").strip()[:120] or code,
        effective_from=effective_from,
        effective_to=effective_to,
        min_kra_score=min_kra_score,
        activation_bonus=activation_bonus or Decimal("0"),
        requires_finalized_kra=requires_finalized_kra,
        notes=(notes or "").strip(),
        created_by=actor,
    )
    audit.record(
        action="incentive.plan_created",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        new={"code": code, "version": plan.version, "effective_from": effective_from.isoformat()},
    )
    return plan


def _draft(plan_id) -> IncentivePlan:
    plan = IncentivePlan.objects.select_for_update().filter(pk=plan_id).first()
    if plan is None:
        raise IncentiveNotFound()
    if plan.status != PlanStatus.DRAFT:
        raise IncentiveState("Only a DRAFT plan can be changed; create a new version.")
    return plan


@transaction.atomic
def add_slab(
    *,
    actor,
    plan_id: int,
    kpi_bucket: str,
    min_amount,
    rate_pct,
    max_amount=None,
    basis: str = SlabBasis.AMOUNT,
) -> IncentiveSlab:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    plan = _draft(plan_id)
    if kpi_bucket not in BUCKETS:
        raise FieldValidationError(fields={"kpi_bucket": [f"Choose one of {', '.join(BUCKETS)}."]})
    if basis not in SlabBasis.values:
        raise FieldValidationError(fields={"basis": ["Choose AMOUNT or COMMISSION."]})
    slab = IncentiveSlab.objects.create(
        plan=plan,
        kpi_bucket=kpi_bucket,
        basis=basis,
        min_amount=min_amount,
        max_amount=max_amount,
        rate_pct=rate_pct,
    )
    audit.record(
        action="incentive.slab_added",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        new={
            "bucket": kpi_bucket,
            "basis": basis,
            "min": str(min_amount),
            "max": str(max_amount) if max_amount is not None else None,
            "rate_pct": str(rate_pct),
        },
    )
    _values_changed(plan, actor, "slab added")
    return slab


@transaction.atomic
def add_minimum(
    *, actor, plan_id: int, kpi_bucket: str, measure: str, threshold
) -> IncentiveMinimum:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    plan = _draft(plan_id)
    if kpi_bucket not in BUCKETS or measure not in MinimumMeasure.values:
        raise FieldValidationError(fields={"kpi_bucket": ["Choose a valid bucket and measure."]})
    minimum = IncentiveMinimum.objects.create(
        plan=plan, kpi_bucket=kpi_bucket, measure=measure, threshold=threshold
    )
    audit.record(
        action="incentive.minimum_added",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        new={"bucket": kpi_bucket, "measure": measure, "threshold": str(threshold)},
    )
    _values_changed(plan, actor, "minimum added")
    return minimum


# --- I-05 (round 2): editing the figures of a DRAFT plan, and new versions --------------------
# Values change only while the plan is DRAFT (service + database trigger, migration 0003); every
# change is audited with the old and new values. If Boss had already confirmed the figures, any
# change re-opens the confirmation, so a plan is never activated with figures nobody confirmed.


def _values_changed(plan, actor, what: str) -> None:
    from apps.audit.models import AuditLog

    if plan.has_placeholder_values:
        return
    confirmed = AuditLog.objects.filter(
        action="incentive.plan_values_confirmed",
        entity_type="incentive_plan",
        entity_id=str(plan.pk),
    ).exists()
    if confirmed:
        plan.has_placeholder_values = True
        plan.save(update_fields=["has_placeholder_values"])
        audit.record(
            action="incentive.plan_values_reopened",
            entity_type="incentive_plan",
            entity_id=plan.pk,
            actor=actor,
            old={"has_placeholder_values": False},
            new={"has_placeholder_values": True, "changed": what},
        )


def _slab_values(slab) -> dict:
    return {
        "bucket": slab.kpi_bucket,
        "basis": slab.basis,
        "min": str(slab.min_amount),
        "max": str(slab.max_amount) if slab.max_amount is not None else None,
        "rate_pct": str(slab.rate_pct),
    }


def _minimum_values(minimum) -> dict:
    return {
        "bucket": minimum.kpi_bucket,
        "measure": minimum.measure,
        "threshold": str(minimum.threshold),
    }


def _reason(reason: str) -> str:
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Say why the figure is removed."]})
    return reason[:500]


def _amount_value(value, field, *, allow_none=False):
    if value is None and allow_none:
        return None
    try:
        value = Decimal(str(value))
    except Exception:
        raise FieldValidationError(fields={field: ["Enter a number."]}) from None
    if not value.is_finite() or value < 0:
        raise FieldValidationError(fields={field: ["Enter a number of at least 0."]})
    return value


_UNSET = object()


@transaction.atomic
def update_slab(
    *,
    actor,
    slab_id: int,
    kpi_bucket=_UNSET,
    basis=_UNSET,
    min_amount=_UNSET,
    max_amount=_UNSET,
    rate_pct=_UNSET,
) -> IncentiveSlab:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    slab = IncentiveSlab.objects.select_related("plan").filter(pk=slab_id).first()
    if slab is None:
        raise IncentiveNotFound()
    plan = _draft(slab.plan_id)
    slab = IncentiveSlab.objects.select_for_update().get(pk=slab_id)
    old = _slab_values(slab)
    if kpi_bucket is not _UNSET:
        if kpi_bucket not in BUCKETS:
            raise FieldValidationError(
                fields={"kpi_bucket": [f"Choose one of {', '.join(BUCKETS)}."]}
            )
        slab.kpi_bucket = kpi_bucket
    if basis is not _UNSET:
        if basis not in SlabBasis.values:
            raise FieldValidationError(fields={"basis": ["Choose AMOUNT or COMMISSION."]})
        slab.basis = basis
    if min_amount is not _UNSET:
        slab.min_amount = _amount_value(min_amount, "min_amount")
    if max_amount is not _UNSET:
        slab.max_amount = _amount_value(max_amount, "max_amount", allow_none=True)
    if rate_pct is not _UNSET:
        slab.rate_pct = _amount_value(rate_pct, "rate_pct")
        if slab.rate_pct > 100:
            raise FieldValidationError(fields={"rate_pct": ["At most 100%."]})
    if slab.max_amount is not None and slab.max_amount <= slab.min_amount:
        raise FieldValidationError(fields={"max_amount": ["Must be above the minimum."]})
    new = _slab_values(slab)
    if new == old:
        return slab
    slab.save()
    audit.record(
        action="incentive.slab_changed",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        old=old,
        new={"slab_id": slab.pk, **new},
    )
    _values_changed(plan, actor, f"slab {slab.pk}")
    return slab


@transaction.atomic
def delete_slab(*, actor, slab_id: int, reason: str) -> None:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    slab = IncentiveSlab.objects.filter(pk=slab_id).first()
    if slab is None:
        raise IncentiveNotFound()
    plan = _draft(slab.plan_id)
    reason = _reason(reason)
    old = _slab_values(slab)
    slab.delete()
    audit.record(
        action="incentive.slab_removed",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        old={"slab_id": slab_id, **old},
        new={"reason": reason},
    )
    _values_changed(plan, actor, f"slab {slab_id} removed")


@transaction.atomic
def update_minimum(
    *, actor, minimum_id: int, kpi_bucket=_UNSET, measure=_UNSET, threshold=_UNSET
) -> IncentiveMinimum:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    minimum = IncentiveMinimum.objects.filter(pk=minimum_id).first()
    if minimum is None:
        raise IncentiveNotFound()
    plan = _draft(minimum.plan_id)
    minimum = IncentiveMinimum.objects.select_for_update().get(pk=minimum_id)
    old = _minimum_values(minimum)
    if kpi_bucket is not _UNSET:
        if kpi_bucket not in BUCKETS:
            raise FieldValidationError(fields={"kpi_bucket": ["Choose a valid bucket."]})
        minimum.kpi_bucket = kpi_bucket
    if measure is not _UNSET:
        if measure not in MinimumMeasure.values:
            raise FieldValidationError(fields={"measure": ["Choose AMOUNT or COUNT."]})
        minimum.measure = measure
    if threshold is not _UNSET:
        minimum.threshold = _amount_value(threshold, "threshold")
    new = _minimum_values(minimum)
    if new == old:
        return minimum
    minimum.save()
    audit.record(
        action="incentive.minimum_changed",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        old=old,
        new={"minimum_id": minimum.pk, **new},
    )
    _values_changed(plan, actor, f"minimum {minimum.pk}")
    return minimum


@transaction.atomic
def delete_minimum(*, actor, minimum_id: int, reason: str) -> None:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    minimum = IncentiveMinimum.objects.filter(pk=minimum_id).first()
    if minimum is None:
        raise IncentiveNotFound()
    plan = _draft(minimum.plan_id)
    reason = _reason(reason)
    old = _minimum_values(minimum)
    minimum.delete()
    audit.record(
        action="incentive.minimum_removed",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        old={"minimum_id": minimum_id, **old},
        new={"reason": reason},
    )
    _values_changed(plan, actor, f"minimum {minimum_id} removed")


@transaction.atomic
def new_plan_version(*, actor, plan_id: int, effective_from: date) -> IncentivePlan:
    """A DRAFT copy (version + 1) of any version, with its slabs and minimums, to change the
    figures of an ACTIVE or RETIRED plan without touching it. The copy's figures stay
    'awaiting confirmation' (Boss confirms them before activation); the source is unchanged."""
    _need(actor, perms.CONFIGURE_INCENTIVES)
    source = IncentivePlan.objects.prefetch_related("slabs", "minimums").filter(pk=plan_id).first()
    if source is None:
        raise IncentiveNotFound()
    if effective_from is None:
        raise FieldValidationError(fields={"effective_from": ["This field is required."]})
    if IncentivePlan.objects.filter(code=source.code, status=PlanStatus.DRAFT).exists():
        raise IncentiveState("A DRAFT version of this plan already exists; edit that one.")
    last = (
        IncentivePlan.objects.select_for_update()
        .filter(code=source.code)
        .order_by("-version")
        .first()
    )
    copy = IncentivePlan.objects.create(
        code=source.code,
        version=last.version + 1,
        name=source.name,
        effective_from=effective_from,
        effective_to=None,
        min_kra_score=source.min_kra_score,
        requires_finalized_kra=source.requires_finalized_kra,
        activation_bonus=source.activation_bonus,
        has_placeholder_values=True,
        notes=source.notes,
        created_by=actor,
    )
    for slab in source.slabs.all():
        IncentiveSlab.objects.create(
            plan=copy,
            kpi_bucket=slab.kpi_bucket,
            basis=slab.basis,
            min_amount=slab.min_amount,
            max_amount=slab.max_amount,
            rate_pct=slab.rate_pct,
        )
    for minimum in source.minimums.all():
        IncentiveMinimum.objects.create(
            plan=copy,
            kpi_bucket=minimum.kpi_bucket,
            measure=minimum.measure,
            threshold=minimum.threshold,
        )
    audit.record(
        action="incentive.plan_versioned",
        entity_type="incentive_plan",
        entity_id=copy.pk,
        actor=actor,
        new={
            "code": copy.code,
            "version": copy.version,
            "from_version": source.version,
            "effective_from": effective_from.isoformat(),
        },
    )
    return copy


def activation_problems(plan) -> list[str]:
    problems = []
    if plan.has_placeholder_values:
        # D-33: policy figures marked for confirmation never become live by themselves.
        problems.append(
            "The plan's values are placeholders awaiting confirmation; Admin must "
            "confirm or change them first."
        )
    slabs = list(plan.slabs.all())
    if not slabs and not plan.activation_bonus:
        problems.append("The plan has no slabs and no activation bonus.")
    by_key = {}
    for slab in slabs:
        by_key.setdefault((slab.kpi_bucket, slab.basis), []).append(slab)
    for key, rows in by_key.items():
        rows.sort(key=lambda r: r.min_amount)
        for a, b in zip(rows, rows[1:], strict=False):  # neighbouring pairs
            if a.max_amount is None or a.max_amount > b.min_amount:
                problems.append(f"Slabs for {key[0]} / {key[1]} overlap.")
    overlap = IncentivePlan.objects.filter(code=plan.code, status=PlanStatus.ACTIVE).exclude(
        pk=plan.pk
    )
    for other in overlap:
        if other.effective_to is None or other.effective_to >= plan.effective_from:
            problems.append(
                f"Version {other.version} of {plan.code} is active in this period; "
                "retire it or end it first."
            )
    return problems


@transaction.atomic
def activate_plan(*, actor, plan_id: int) -> IncentivePlan:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    plan = _draft(plan_id)
    problems = activation_problems(plan)
    if problems:
        raise ConflictError(
            "The plan is incomplete and stays inactive: " + " ".join(problems),
            code="incentive_plan_incomplete",
        )
    plan.status, plan.activated_by, plan.activated_at = PlanStatus.ACTIVE, actor, timezone.now()
    plan.save(update_fields=["status", "activated_by", "activated_at"])
    audit.record(
        action="incentive.plan_activated",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        new={"status": PlanStatus.ACTIVE},
    )
    return plan


@transaction.atomic
def confirm_plan_values(*, actor, plan_id: int, note: str) -> IncentivePlan:
    """Boss confirms that a DRAFT plan's minimums, slabs and bonus are the approved figures
    (they may first be changed with add_slab / add_minimum on a new version). Audited."""
    _need(actor, perms.CONFIGURE_INCENTIVES)
    note = (note or "").strip()
    if not note:
        raise FieldValidationError(
            fields={"note": ["Say who approved these figures (e.g. the policy reference)."]}
        )
    plan = _draft(plan_id)
    if not plan.has_placeholder_values:
        raise IncentiveState("This plan's values are already confirmed.")
    plan.has_placeholder_values = False
    plan.save(update_fields=["has_placeholder_values"])
    audit.record(
        action="incentive.plan_values_confirmed",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        old={"has_placeholder_values": True},
        new={"has_placeholder_values": False, "note": note[:500]},
    )
    return plan


@transaction.atomic
def retire_plan(*, actor, plan_id: int) -> IncentivePlan:
    _need(actor, perms.CONFIGURE_INCENTIVES)
    plan = IncentivePlan.objects.select_for_update().filter(pk=plan_id).first()
    if plan is None:
        raise IncentiveNotFound()
    if plan.status != PlanStatus.ACTIVE:
        raise IncentiveState()
    plan.status = PlanStatus.RETIRED
    plan.save(update_fields=["status"])
    audit.record(
        action="incentive.plan_retired",
        entity_type="incentive_plan",
        entity_id=plan.pk,
        actor=actor,
        new={"status": PlanStatus.RETIRED},
    )
    return plan


# --- statements ------------------------------------------------------------------------------


def _plan_for(day: date):
    from django.db.models import Q

    return (
        IncentivePlan.objects.filter(status=PlanStatus.ACTIVE, effective_from__lte=day)
        .filter(Q(effective_to__isnull=True) | Q(effective_to__gte=day))
        .prefetch_related("slabs")
        .order_by("-effective_from", "-version")
        .first()
    )


def _rate(slabs, total):
    for slab in sorted(slabs, key=lambda s: s.min_amount, reverse=True):
        if total >= slab.min_amount and (slab.max_amount is None or total < slab.max_amount):
            return slab
    return None


def _verified(employee, year, month):
    import calendar

    from apps.crm.models import BusinessTransaction, TransactionStatus

    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    return BusinessTransaction.objects.filter(
        rm=employee,
        status=TransactionStatus.VERIFIED,
        transaction_date__gte=start,
        transaction_date__lte=end,
    )


def check_minimums(plan, employee, year, month) -> list[dict]:
    verified = _verified(employee, year, month)
    rows = []
    for m in plan.minimums.all():
        qs = (
            verified
            if m.kpi_bucket == "ALL"
            else verified.filter(product_category__kpi_bucket=m.kpi_bucket)
        )
        if m.measure == MinimumMeasure.COUNT:
            value = Decimal(qs.count())
        else:
            field = "annualized_amount" if m.kpi_bucket == "INSURANCE" else "amount"
            value = qs.aggregate(t=Sum(field))["t"] or Decimal("0")
        met = value >= m.threshold
        rows.append(
            {
                "bucket": m.kpi_bucket,
                "measure": m.measure,
                "threshold": str(m.threshold),
                "value": str(value),
                "met": met,
                "message": ""
                if met
                else (f"{m.kpi_bucket} minimum not met ({value} < {m.threshold})."),
            }
        )
    return rows


def compute_lines(plan, employee, year, month):
    verified = _verified(employee, year, month)
    slabs = list(plan.slabs.all())
    lines = []
    for bucket, basis in sorted({(s.kpi_bucket, s.basis) for s in slabs}):
        qs = verified if bucket == "ALL" else verified.filter(product_category__kpi_bucket=bucket)
        field = (
            "commission_credited"
            if basis == SlabBasis.COMMISSION
            else ("annualized_amount" if bucket == "INSURANCE" else "amount")
        )
        total = qs.aggregate(t=Sum(field))["t"] or Decimal("0")
        slab = _rate([s for s in slabs if (s.kpi_bucket, s.basis) == (bucket, basis)], total)
        payout = (
            (total * slab.rate_pct / 100).quantize(CENT, ROUND_HALF_UP) if slab else Decimal("0")
        )
        lines.append(
            {
                "bucket": bucket,
                "basis": basis,
                "total": str(total),
                "transactions": qs.count(),
                "slab_id": slab.pk if slab else None,
                "rate_pct": str(slab.rate_pct) if slab else None,
                "payout": str(payout),
                "transaction_ids": list(qs.values_list("id", flat=True)),
            }
        )
    return lines


@transaction.atomic
def calculate(*, actor, employee_id: int, year: int, month: int) -> IncentiveStatement:
    """Eligibility: the month's KRA must be FINALIZED (reviewed) and reach the plan gate. Amounts
    come only from VERIFIED transactions. A statement can be recalculated until it is approved."""
    from apps.org.models import Employee
    from apps.performance.models import MonthlyPerformance, PerformanceStatus

    _need(actor, perms.APPROVE_INCENTIVE)
    employee = Employee.objects.filter(pk=employee_id).first()
    if employee is None:
        raise IncentiveNotFound()
    if getattr(actor, "employee", None) is not None and actor.employee.pk == employee.pk:
        raise IncentiveNotAllowed("You cannot calculate your own incentive.")
    plan = _plan_for(date(year, month, 1))
    if plan is None:
        raise ConflictError(
            "No ACTIVE incentive plan covers this month (incentive rules are "
            "inactive until approved and activated).",
            code="no_active_incentive_plan",
        )
    performance = MonthlyPerformance.objects.filter(
        employee=employee, year=year, month=month
    ).first()
    reasons, score = [], None
    finalized = performance is not None and performance.status == PerformanceStatus.FINALIZED
    if finalized:
        score = performance.scaled_total
    if plan.requires_finalized_kra and not finalized:
        reasons.append("The KRA month is not finalized (manager verification pending).")
    if plan.min_kra_score is not None and (score is None or Decimal(score) < plan.min_kra_score):
        reasons.append(f"KRA score {score} is below the plan gate {plan.min_kra_score}.")
    minimums = check_minimums(plan, employee, year, month)
    reasons += [m["message"] for m in minimums if not m["met"]]
    eligible = not reasons
    reason = " ".join(reasons)[:300]
    lines = compute_lines(plan, employee, year, month) if eligible else []
    if eligible and plan.activation_bonus:
        lines.append(
            {
                "bucket": "BONUS",
                "basis": "ACTIVATION_BONUS",
                "total": None,
                "transactions": 0,
                "slab_id": None,
                "rate_pct": None,
                "payout": str(plan.activation_bonus),
                "transaction_ids": [],
            }
        )
    lines = [{"minimums": minimums}] + lines if minimums else lines
    total = sum((Decimal(line["payout"]) for line in lines if "payout" in line), Decimal("0"))
    statement = (
        IncentiveStatement.objects.select_for_update()
        .filter(employee=employee, year=year, month=month)
        .first()
    )
    now = timezone.now()
    if statement is not None:
        if statement.status not in (StatementStatus.CALCULATED, StatementStatus.ON_HOLD):
            raise IncentiveState("An approved or paid statement is never recalculated.")
        statement.plan, statement.kra_score, statement.eligible = plan, score, eligible
        statement.ineligible_reason, statement.total_amount, statement.lines = reason, total, lines
        statement.calculated_by, statement.calculated_at = actor, now
        statement.version += 1
        statement.save()
    else:
        statement = IncentiveStatement.objects.create(
            employee=employee,
            year=year,
            month=month,
            plan=plan,
            kra_score=score,
            eligible=eligible,
            ineligible_reason=reason,
            total_amount=total,
            lines=lines,
            calculated_by=actor,
            calculated_at=now,
        )
    audit.record(
        action="incentive.calculated",
        entity_type="incentive_statement",
        entity_id=statement.pk,
        actor=actor,
        new={
            "employee": employee.pk,
            "year": year,
            "month": month,
            "plan": plan.pk,
            "eligible": eligible,
            "total": str(total),
            "reason": reason,
        },
    )
    return statement


def _statement(statement_id, version=None) -> IncentiveStatement:
    statement = IncentiveStatement.objects.select_for_update().filter(pk=statement_id).first()
    if statement is None:
        raise IncentiveNotFound()
    if version is not None and statement.version != version:
        raise ConflictError(
            "This statement changed since you opened it. Reload and try again.",
            code="version_conflict",
        )
    return statement


@transaction.atomic
def approve(*, actor, statement_id: int, version: int) -> IncentiveStatement:
    _need(actor, perms.APPROVE_INCENTIVE)
    statement = _statement(statement_id, version)
    if _own(actor, statement):
        raise IncentiveNotAllowed("You cannot approve your own incentive.")
    if statement.status != StatementStatus.CALCULATED:
        raise IncentiveState()
    if not statement.eligible:
        raise IncentiveState("An ineligible statement cannot be approved.")
    statement.status, statement.approved_by = StatementStatus.APPROVED, actor
    statement.approved_at = timezone.now()
    statement.version += 1
    statement.save()
    audit.record(
        action="incentive.approved",
        entity_type="incentive_statement",
        entity_id=statement.pk,
        actor=actor,
        new={"status": StatementStatus.APPROVED, "total": str(statement.total_amount)},
    )
    return statement


@transaction.atomic
def hold(
    *, actor, statement_id: int, version: int, reason: str = "", release: bool = False
) -> IncentiveStatement:
    _need(actor, perms.HOLD_INCENTIVE)
    statement = _statement(statement_id, version)
    if _own(actor, statement):
        raise IncentiveNotAllowed()
    if release:
        if statement.status != StatementStatus.ON_HOLD:
            raise IncentiveState()
        statement.status, statement.hold_reason = StatementStatus.CALCULATED, ""
    else:
        if statement.status not in (StatementStatus.CALCULATED, StatementStatus.APPROVED):
            raise IncentiveState()
        reason = (reason or "").strip()
        if not reason:
            raise FieldValidationError(fields={"reason": ["Give the reason for the hold."]})
        # A held approved statement must be approved again after release.
        statement.status, statement.hold_reason = StatementStatus.ON_HOLD, reason[:2000]
        statement.approved_by, statement.approved_at = None, None
    statement.version += 1
    statement.save()
    audit.record(
        action="incentive.released" if release else "incentive.held",
        entity_type="incentive_statement",
        entity_id=statement.pk,
        actor=actor,
        new={"status": statement.status, "reason": reason},
    )
    return statement


@transaction.atomic
def mark_paid(
    *, actor, statement_id: int, version: int, paid_on: date, payment_ref: str
) -> IncentivePayment:
    _need(actor, perms.MARK_INCENTIVE_PAID)
    statement = _statement(statement_id, version)
    if _own(actor, statement):
        raise IncentiveNotAllowed("You cannot record the payment of your own incentive.")
    if statement.status != StatementStatus.APPROVED:
        raise IncentiveState("Only an approved statement can be paid.")
    payment_ref = (payment_ref or "").strip()
    if not payment_ref:
        raise FieldValidationError(fields={"payment_ref": ["Give the payment reference."]})
    if paid_on > timezone.localdate():
        raise FieldValidationError(fields={"paid_on": ["Cannot be in the future."]})
    try:
        with transaction.atomic():
            payment = IncentivePayment.objects.create(
                statement=statement,
                amount=statement.total_amount,
                paid_on=paid_on,
                payment_ref=payment_ref[:120],
                recorded_by=actor,
            )
    except IntegrityError:
        raise IncentiveState("This statement is already paid.") from None
    statement.status = StatementStatus.PAID
    statement.version += 1
    statement.save(update_fields=["status", "version"])
    audit.record(
        action="incentive.paid",
        entity_type="incentive_statement",
        entity_id=statement.pk,
        actor=actor,
        new={
            "payment": payment.pk,
            "amount": str(payment.amount),
            "paid_on": paid_on.isoformat(),
            "payment_ref": payment.payment_ref,
        },
    )
    return payment
