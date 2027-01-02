"""Phase 7.1 KRA configuration: the only write path for KRA plans, scoring rules, band schemes,
plan defaults and employee overrides. Every change is audited (performance.config.*) in the
same transaction. NOTHING here calculates a month (the KRA engine arrives in Phase 7.2).

Rules:
- HR prepares (configure_kpis), Admin approves: activate / retire (approve_kpi_config); the
  API layer checks who, these services check what.
- HR-restricted plan definitions, scoring rules, band schemes and employee overrides: only
  HR (configure_hr_kpis) prepares and edits them; activation needs a DIFFERENT approver holding
  approve_kpi_config, never one of its preparers, and recorded HR preparation (an untouched
  seeded draft is refused). Retirement needs an independent approver too.
- Narrow Admin exception: an active Admin holding both configure_kpis and approve_kpi_config may
  add or end only the HR department + HR system-role default for the registered HR_KRA family.
  This does not grant access to HR plan definitions, overrides or HR employees' KRA months.
- KRA configuration is editable only while DRAFT; ACTIVE / RETIRED rows are immutable (also at
  model level). A change needs a new version ("clone"). Activation needs a FUTURE effective
  date and complete configuration; incomplete drafts may be saved.
- Legacy (LEGACY_WEIGHTED) versions are read-only here, except that Admin may retire one
  (approved P13). The legacy services in apps.performance.services are unchanged.
- Plan for an employee on a date: an HR override (EmployeeKPIAssignment) covering the date;
  otherwise the department + system role (auth Group) default; otherwise no plan. Several
  login roles matching several defaults = ambiguous: HR must set an override.
- Changes that would alter a FINALIZED month are refused.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts import roles
from apps.audit.services import record
from apps.core.errors import AppError, ConflictError, FieldValidationError
from apps.core.timeutils import now_ist
from apps.org.models import Department

from . import metric_params, perms, preparation, self_review
from .models import (
    KPI,
    Band,
    BandScheme,
    CalculationModel,
    ComponentSource,
    ConfigurationLocked,
    DeductionKind,
    DeductionRule,
    DeductionScope,
    DeductionStacking,
    EmployeeKPIAssignment,
    EmployeeTargetOverride,
    KPIComponent,
    KPIPlanDefault,
    KPIWeight,
    KPIWeightVersion,
    ManualMatch,
    MonthlyPerformance,
    PerformanceStatus,
    ScoringRule,
    ScoringRuleStep,
    StackingMethod,
    TargetOverrideEndRequest,
    TargetOverrideEndRequestStatus,
    TargetOverrideStatus,
    TaskScope,
    VerificationPolicy,
    WeightVersionStatus,
)

TOTAL_POINTS = Decimal("10.00")
ONE_DAY = timedelta(days=1)
CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,39}$")
DRAFT, ACTIVE, RETIRED = (
    WeightVersionStatus.DRAFT,
    WeightVersionStatus.ACTIVE,
    WeightVersionStatus.RETIRED,
)
KRA = CalculationModel.KRA_POINTS
# Versions that apply to the days of their own period: ACTIVE, and RETIRED (retirement sets the
# last day, so a retired version still answers for the days before it). DRAFT never applies.
APPLYING = (ACTIVE, RETIRED)
MANUAL_SCOPES = (TaskScope.MANUAL, TaskScope.BOTH)


class ConfigConflict(ConflictError):
    code = "kpi_config_conflict"
    message = "This configuration change is not possible in the current state."


class OverrideDecisionForbidden(AppError):
    """29 Oct 2026 (maker-checker): only an Admin / Boss approver other than the proposer may
    decide a target override."""

    status_code = 403
    code = "target_override_decision_forbidden"
    message = "Another authorized approver (Admin / Boss) must decide this target override."


class OverrideEndForbidden(AppError):
    """Release A: requesting or withdrawing the ending of a target override needs the right
    authority (configure_kpis to request; only the original requester may withdraw)."""

    status_code = 403
    code = "target_override_end_forbidden"
    message = "You are not allowed to do this with a target-override end request."


class TargetOverrideEndRetired(AppError):
    """Release A: the old direct ending is retired. Nothing is changed when it is attempted."""

    status_code = 410
    code = "target_override_end_retired"
    message = (
        "Ending a target override now needs an end request that a different approver "
        "approves. Submit it with POST /api/v1/performance/target-overrides/<id>/"
        "end-requests/ (last_day and reason)."
    )


class _Refusal(Exception):
    """Raised INSIDE a transaction so the business change rolls back; the caller then audits the
    refusal and re-raises the real error OUTSIDE the transaction, so the audit row survives."""

    def __init__(self, code, error, *, override=None, end_request=None):
        super().__init__(code)
        self.code, self.error = code, error
        self.override, self.end_request = override, end_request


class DecisionRecordForbidden(AppError):
    """Package 0 / A1: only the account holding RECORD_KPI_BUSINESS_DECISION may record a final
    business decision (status + decision-register reference) on a plan line. The stamp it leaves
    is evidence of who recorded which reference, not proof that the business approved it."""

    status_code = 403
    code = "kpi_decision_record_forbidden"
    message = (
        "Recording a final business decision on a KPI line needs the dedicated "
        "decision-recording permission."
    )


class ActivationSeparationForbidden(AppError):
    """Package 0 / m1: whoever recorded a stamped business decision on a plan's lines cannot
    activate that plan; a different authorized person must."""

    status_code = 403
    code = "kpi_activation_separation_forbidden"
    message = (
        "The person who recorded a business decision on this plan cannot activate it; "
        "another authorized approver must."
    )


class ActivationAuthorityForbidden(AppError):
    """Activating a KRA plan needs an existing, active account holding approve_kpi_config. The
    service enforces this itself, so it holds for every caller and not only the HTTP view."""

    status_code = 403
    code = "kpi_activation_forbidden"
    message = "Activating a KPI plan needs an active account with the activation permission."


def _require_activation_authority(actor) -> None:
    """Reject a missing, inactive or unauthorised activator. An active superuser still passes
    has_perm() (unchanged behaviour); the dedicated-recorder superuser rule is separate."""
    if actor is None or not actor.is_active or not actor.has_perm(perms.APPROVE_KPI_CONFIG):
        raise ActivationAuthorityForbidden()


class HrApprovalNotPrepared(AppError):
    status_code = 403
    code = "hr_approval_not_prepared"
    message = "HR must prepare this HR configuration (edit or clone it) before it can be approved."


class HrApprovalNotIndependent(AppError):
    status_code = 403
    code = "hr_approval_not_independent"
    message = "You prepared or edited this HR configuration; a different approver must decide it."


def require_hr_approval(
    actor, prepared, *, action: str, entity_type: str, entity_id, need_hr_preparation: bool = True
):
    """Independent approval of HR-restricted configuration: an active holder of
    approve_kpi_config who never created or edited it (whatever role they held then), and, for an
    activation, recorded HR preparation. A refusal is audited in its own write, so call this
    BEFORE the action's transaction."""
    _require_activation_authority(actor)
    error = None
    if actor.pk in prepared.users:
        error = HrApprovalNotIndependent()
    elif need_hr_preparation and not prepared.hr_prepared:
        error = HrApprovalNotPrepared()
    elif need_hr_preparation and prepared.unprepared:
        error = HrApprovalNotPrepared(
            "HR must prepare these KPI definitions (edit or re-save them) before approval: "
            f"{', '.join(prepared.unprepared)}."
        )
    if error is not None:
        _audit(
            "hr_approval_refused",
            entity_type,
            entity_id,
            actor,
            new={"attempted": action, "refused": True, "reason": error.code},
        )
        raise error
    return prepared


def _approval_context(prepared) -> dict | None:
    if prepared is None:
        return None
    return {"hr_independent_approval": True, "prepared_by": sorted(prepared.users)}


def _preparer_context(actor, plan_version_id=None, **extra) -> dict:
    """Stored with every preparation audit row: whether the actor held HR configuration
    authority NOW, and which plan version the change belongs to."""
    context = {
        preparation.HR_PREPARER_KEY: bool(
            actor is not None and actor.has_perm(perms.CONFIGURE_HR_KPIS)
        ),
        **extra,
    }
    if plan_version_id is not None:
        context["plan_version_id"] = plan_version_id
    return context


def _require_activator_not_recorder(actor, version) -> None:
    """Reject activation when the activator is stamped as the recorder of any outcome rule on
    this plan's lines, or when the activator is unknown (no actor) while stamps exist. Runs
    before anything is written, inside the activation transaction."""
    recorders = metric_params.recorder_ids(version.weights.values_list("metric_params", flat=True))
    if recorders and (actor is None or actor.pk in recorders):
        raise ActivationSeparationForbidden()


def _require_decision_recorder(actor, old_params, new_params) -> None:
    """Demand the recording authority whenever saving would create or refresh a recording stamp.
    Deliberately stricter than require_family_authority: a missing actor (system / seeding)
    is refused too, neither configure_kpis nor approve_kpi_config is enough, and a superuser is
    refused (Django's has_perm() is True for every permission of an active superuser, so the
    dedicated permission must be held by an ordinary, non-superuser account)."""
    if not metric_params.recording_needed(old_params, new_params):
        return
    if actor is None or getattr(actor, "is_superuser", False):
        raise DecisionRecordForbidden()
    if not actor.has_perm(perms.RECORD_KPI_BUSINESS_DECISION):
        raise DecisionRecordForbidden()


# --- small helpers ----------------------------------------------------------------------------


def _conflict_on_race(func):
    """Two requests racing past the overlap / numbering checks hit a database constraint;
    report it as a conflict (409), never as a server error."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except IntegrityError as exc:
            raise ConfigConflict(
                "Someone else changed this configuration at the same time. Reload and retry."
            ) from exc

    return wrapper


# --- department authority (approved D-02: HR plans are configured and activated by Boss) ----


class HrPlanBossOnly(AppError):
    status_code = 403
    code = "hr_plan_boss_only"
    message = (
        "Only HR (performance.configure_hr_kpis) can configure the HR department's KPI plans, "
        "defaults and overrides."
    )


RM_KRA_FAMILY = "RM_KRA"
RM_DEPARTMENT_CODE = "RM"


class RmPlanDepartmentMismatch(AppError):
    """RM_KRA scores Relationship Managers' own work (R01-R16). An override may not give it to an
    employee outside the RM department, or to an inactive employee, except by the explicit,
    Admin-authorised and audited exception."""

    status_code = 409
    code = "rm_plan_department_mismatch"
    message = (
        "The RM KRA plan can only be assigned to an active employee of the Relationship "
        "Management department."
    )


def require_rm_plan_eligibility(
    actor, employee, configuration: str, *, exception_reason: str = ""
) -> bool:
    """RM_KRA override guard. Returns True when an authorised exception was used (so the caller
    can audit it). Other plan families are not affected. The exception authority is the KPI
    activation authority (Admin, approve_kpi_config), never HR, who prepares the overrides: since
    role governance (accounts 0030 / 0031) HR holds configure_hr_kpis and Boss is retired."""
    if configuration != RM_KRA_FAMILY:
        return False
    dept = employee.department.code if employee.department_id else None
    if employee.is_active and dept == RM_DEPARTMENT_CODE:
        return False
    reason = (exception_reason or "").strip()
    if reason and actor is not None and actor.has_perm(perms.APPROVE_KPI_CONFIG):
        return True  # Admin authority; the reason is recorded in the audit event
    _audit(
        "rm_plan_override_refused",
        "employee",
        employee.pk,
        actor,
        new={"department": dept, "active": employee.is_active, "refused": True},
    )
    raise RmPlanDepartmentMismatch()


def family_is_hr_restricted(configuration: str) -> bool:
    """A plan family is HR-restricted when it is registered for the HR department (or flagged),
    or when ANY HR-department default or HR employee's override uses it - so a family code
    cannot be renamed round the rule."""
    from .models import KPIPlanFamily  # local: keeps the module import list stable

    hr = perms.HR_DEPARTMENT_CODE
    family = KPIPlanFamily.objects.select_related("department").filter(code=configuration).first()
    if family is not None and (
        family.is_hr_restricted or (family.department is not None and family.department.code == hr)
    ):
        return True
    if KPIPlanDefault.objects.filter(configuration=configuration, department__code=hr).exists():
        return True
    return EmployeeKPIAssignment.objects.filter(
        weight_version__configuration=configuration,
        employee__department__code=hr,
    ).exists()


def _refuse_hr(actor, action: str, entity_id) -> None:
    _audit(
        "hr_plan_refused",
        "kpi_plan_family",
        entity_id,
        actor,
        new={"attempted": action, "refused": True},
    )
    raise HrPlanBossOnly()


def require_family_authority(actor, configuration: str, *, action: str) -> None:
    """Server-side rule for every configuration write (views check the general permission
    first). Non-HR families: configure_kpis (HR, Admin, Boss). HR-restricted: Boss only."""
    if actor is None:
        return  # migrations / system seeding
    if family_is_hr_restricted(configuration) and not actor.has_perm(perms.CONFIGURE_HR_KPIS):
        _refuse_hr(actor, action, configuration)


def require_department_authority(actor, department, *, action: str) -> None:
    """Defaults for the HR department and overrides of HR employees: configure_hr_kpis (HR)."""
    if actor is None or department is None:
        return
    code = getattr(department, "code", None)
    if code is None:
        code = Department.objects.filter(pk=department).values_list("code", flat=True).first()
    if code == perms.HR_DEPARTMENT_CODE and not actor.has_perm(perms.CONFIGURE_HR_KPIS):
        _refuse_hr(actor, action, f"department:{code}")


def _admin_can_manage_hr_plan_default(
    actor, department, role, configuration: str
) -> bool:
    """Narrow Admin exception: manage only the HR department's HR-role -> HR_KRA default.

    Admin must hold both ordinary KPI configuration and activation authority. This does not
    grant HR plan-definition, scoring-rule, band-scheme, employee-override or KRA-month access.
    """
    if actor is None or not actor.is_active:
        return False
    if not actor.groups.filter(name=roles.ADMIN).exists():
        return False
    if not (
        actor.has_perm(perms.CONFIGURE_KPIS)
        and actor.has_perm(perms.APPROVE_KPI_CONFIG)
    ):
        return False
    if getattr(role, "name", role) != roles.HR:
        return False

    department_code = getattr(department, "code", None)
    if department_code is None:
        department_code = Department.objects.filter(pk=department).values_list(
            "code", flat=True
        ).first()
    if department_code != perms.HR_DEPARTMENT_CODE:
        return False

    from .models import KPIPlanFamily

    return KPIPlanFamily.objects.filter(
        code=configuration,
        department__code=perms.HR_DEPARTMENT_CODE,
        is_hr_restricted=True,
    ).exists()


def require_shared_authority(actor, *, rule=None, scheme=None, action: str) -> None:
    """A scoring rule or band scheme used by an HR-restricted plan, or cloned from one that is,
    is changed only by a holder of configure_hr_kpis (HR)."""
    if actor is None or actor.has_perm(perms.CONFIGURE_HR_KPIS):
        return
    if hr_lineage(rule=rule, scheme=scheme):
        _refuse_hr(actor, action, f"shared:{getattr(rule or scheme, 'pk', '')}")


def used_by_hr(*, rule=None, scheme=None) -> bool:
    """True when an HR-restricted plan family uses this scoring rule or band scheme."""
    if rule is not None:
        families = (
            KPIWeight.objects.filter(scoring_rule=rule)
            .values_list("weight_version__configuration", flat=True)
            .distinct()
        )
    else:
        families = (
            KPIWeightVersion.objects.filter(Q(band_scheme=scheme) | Q(annual_band_scheme=scheme))
            .values_list("configuration", flat=True)
            .distinct()
        )
    return any(family_is_hr_restricted(code) for code in families)


def hr_lineage(*, rule=None, scheme=None) -> bool:
    """HR configuration: this rule / scheme, or one it was cloned from, is used by HR."""
    if rule is not None:
        return any(
            used_by_hr(rule=row)
            for row in ScoringRule.objects.filter(pk__in=preparation.scoring_rule_lineage(rule))
        )
    return any(
        used_by_hr(scheme=row)
        for row in BandScheme.objects.filter(pk__in=preparation.band_scheme_lineage(scheme))
    )


def kpi_hr_plan_versions(kpi) -> list[int]:
    """The HR-restricted plan versions that use this KPI definition (any status, so also
    drafts and unused clones of HR plans)."""
    return sorted(
        version_id
        for version_id, configuration in KPIWeight.objects.filter(kpi=kpi)
        .values_list("weight_version_id", "weight_version__configuration")
        .distinct()
        if family_is_hr_restricted(configuration)
    )


def require_kpi_authority(actor, kpi, *, action: str) -> list[int]:
    """A KPI definition used by HR plans is changed only with HR authority. Returns those plan
    version ids (empty for every other KPI, whose rules are unchanged)."""
    versions = kpi_hr_plan_versions(kpi)
    if actor is not None and versions and not actor.has_perm(perms.CONFIGURE_HR_KPIS):
        _refuse_hr(actor, action, f"kpi:{kpi.pk}")
    return versions


def kpi_audit_context(actor, kpi_id, versions=()) -> dict:
    return _preparer_context(actor, kpi_id=kpi_id, hr_plan_version_ids=list(versions))


def _record_hr_repreparation(actor, kpi, versions) -> None:
    """HR re-saving an HR definition unchanged records that HR has now prepared it (a seeded or
    otherwise untraceable definition gets its history this way)."""
    if (
        versions
        and actor is not None
        and actor.has_perm(perms.CONFIGURE_HR_KPIS)
        and not preparation.kpi_prepared_by_hr(kpi.pk)
    ):
        _audit(
            "kpi_reprepared",
            "kpi",
            kpi.pk,
            actor,
            new={"code": kpi.code},
            extra=kpi_audit_context(actor, kpi.pk, versions),
        )


def _shared_approval(actor, *, rule=None, scheme=None, action: str, need_hr_preparation=True):
    """Approval authority for activating or retiring a scoring rule / band scheme. HR-used ones
    need independent approval; others keep the previous rule (no-op for them)."""
    if actor is None or not hr_lineage(rule=rule, scheme=scheme):
        require_shared_authority(actor, rule=rule, scheme=scheme, action=action)
        return None
    row = rule if rule is not None else scheme
    return require_hr_approval(
        actor,
        preparation.for_scoring_rule(rule)
        if rule is not None
        else preparation.for_band_scheme(scheme),
        action=action,
        entity_type="kpi_scoring_rule" if rule is not None else "kpi_band_scheme",
        entity_id=row.pk,
        need_hr_preparation=need_hr_preparation,
    )


def today() -> date:
    return now_ist().date()


def _audit(action, entity_type, entity_id, actor, *, old=None, new=None, extra=None):
    record(
        action=f"performance.config.{action}",
        entity_type=entity_type,
        entity_id=entity_id,
        actor=actor,
        old=old,
        new=new,
        extra=extra,
    )


def _s(value):
    """JSON-safe audit value (dates as ISO text, decimals as exact text)."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _code(value, field_name="code") -> str:
    code = (value or "").strip().upper()
    if not CODE_RE.match(code):
        raise FieldValidationError(
            fields={field_name: ["Use capital letters, digits and _ (start with a letter)."]}
        )
    return code


def _text(value, field_name, *, required=True, max_length=None) -> str:
    text = (value or "").strip()
    if required and not text:
        raise FieldValidationError(fields={field_name: ["This field is required."]})
    if max_length is not None and len(text) > max_length:
        raise FieldValidationError(fields={field_name: [f"Use at most {max_length} characters."]})
    return text


def _decimal(value, field_name, *, low=None, high=None, places=2, positive=False):
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise FieldValidationError(fields={field_name: ["Enter a number."]}) from None
    if number != number.quantize(Decimal(1).scaleb(-places)):
        raise FieldValidationError(fields={field_name: [f"Use at most {places} decimal places."]})
    if positive and number <= 0:
        raise FieldValidationError(fields={field_name: ["Must be greater than 0."]})
    if low is not None and number < low:
        raise FieldValidationError(fields={field_name: [f"Must be at least {low}."]})
    if high is not None and number > high:
        raise FieldValidationError(fields={field_name: [f"Must be at most {high}."]})
    return number


def _choice(value, choices, field_name, *, allow_blank=True) -> str:
    value = value or ""
    if value == "" and allow_blank:
        return ""
    if value not in choices.values:
        raise FieldValidationError(fields={field_name: [f"Unknown value: {value}."]})
    return value


def _period(effective_from, effective_to) -> None:
    if effective_to is not None and effective_to < effective_from:
        raise FieldValidationError(fields={"effective_to": ["Must be on or after the start."]})


def _overlaps(qs, start: date, end: date | None):
    """Rows of qs (with effective_from / effective_to) overlapping [start, end]."""
    qs = qs.exclude(effective_to__lt=start)
    if end is not None:
        qs = qs.exclude(effective_from__gt=end)
    return qs


def _covers(row, day: date) -> bool:
    return row.effective_from <= day and (row.effective_to is None or row.effective_to >= day)


def _months_overlapping(qs, start: date, end: date | None):
    qs = qs.filter(period_end__gte=start)
    if end is not None:
        qs = qs.filter(period_start__lte=end)
    return qs


# --- KPI master ---------------------------------------------------------------------------


KPI_POLICY_FIELDS = (
    "description",
    "unit",
    "direction",
    "category",
    "evidence_source",
    "metric_code",
)
# These change how an existing plan scores, so they are frozen once an ACTIVE or RETIRED plan
# uses the KPI (create a new KPI instead). Description, category and evidence source are free.
KPI_SCORING_FIELDS = ("unit", "direction", "metric_code")


def _clean_kpi(values: dict) -> dict:
    from . import metrics
    from .models import KpiDirection, KpiUnit

    clean = {}
    for name, value in values.items():
        if name == "description":
            clean[name] = (value or "").strip()
        elif name == "unit":
            clean[name] = _choice(value, KpiUnit, name)
        elif name == "direction":
            clean[name] = _choice(value or "HIGHER", KpiDirection, name, allow_blank=False)
        elif name == "category":
            clean[name] = _text(value, name, required=False, max_length=60)
        elif name == "evidence_source":
            clean[name] = _text(value, name, required=False, max_length=200)
        elif name == "metric_code":
            code = (value or "").strip().upper()
            if code and not metrics.known(code):
                raise FieldValidationError(fields={name: ["Choose one of the system metrics."]})
            clean[name] = code
        else:
            raise TypeError(f"Unknown KPI field: {name}")
    return clean


def create_kpi(*, actor, code: str, name: str, **values) -> KPI:
    """KPI master extension (configurable; the code is permanent). New KPIs are KRA-only, so the
    legacy engine's rules are untouched."""
    from .models import ScoreSource

    code = _code(code)
    name = _text(name, "name", max_length=120)
    clean = _clean_kpi({k: v for k, v in values.items() if k in KPI_POLICY_FIELDS})
    if set(values) - set(KPI_POLICY_FIELDS):
        raise TypeError(f"Unknown KPI fields: {sorted(set(values) - set(KPI_POLICY_FIELDS))}")
    with transaction.atomic():
        if KPI.objects.filter(code=code).exists():
            raise ConfigConflict("A KPI with this code already exists.")
        kpi = KPI.objects.create(
            code=code, name=name, score_source=ScoreSource.MANAGER, kra_only=True, **clean
        )
        _audit(
            "kpi_created",
            "kpi",
            kpi.pk,
            actor,
            new={"code": code, "name": name, **{k: _s(v) for k, v in clean.items()}},
            extra=kpi_audit_context(actor, kpi.pk),
        )
    return kpi


def update_kpi(*, actor, kpi: KPI, **changes) -> KPI:
    if set(changes) - set(KPI_POLICY_FIELDS):
        raise TypeError(f"Unknown KPI fields: {sorted(set(changes) - set(KPI_POLICY_FIELDS))}")
    versions = require_kpi_authority(actor, kpi, action="update_kpi")  # before any transaction
    clean = _clean_kpi(changes)
    with transaction.atomic():
        kpi = KPI.objects.select_for_update().get(pk=kpi.pk)
        changed = {k: v for k, v in clean.items() if getattr(kpi, k) != v}
        if not changed:
            _record_hr_repreparation(actor, kpi, versions)
            return kpi
        if (
            set(changed) & set(KPI_SCORING_FIELDS)
            and KPIWeight.objects.filter(
                kpi=kpi, weight_version__status__in=(ACTIVE, RETIRED)
            ).exists()
        ):
            raise ConfigurationLocked(
                "This KPI is used by an active or retired plan; its unit, direction and metric "
                "cannot change. Create a new KPI for the new definition."
            )
        old = {k: getattr(kpi, k) for k in changed}
        for name, value in changed.items():
            setattr(kpi, name, value)
        kpi.save(update_fields=[*changed, "updated_at"])
        _audit(
            "kpi_updated",
            "kpi",
            kpi.pk,
            actor,
            old={k: _s(v) for k, v in old.items()},
            new={k: _s(v) for k, v in changed.items()},
            extra=kpi_audit_context(actor, kpi.pk, versions),
        )
    return kpi


def create_plan_family(*, actor, code: str, name: str, department=None):
    """Register a plan family for a department. The HR department's families need
    configure_hr_kpis (HR)."""
    from .models import KPIPlanFamily

    code = _code(code)
    name = _text(name, "name", max_length=120)
    require_department_authority(actor, department, action="create_plan_family")
    with transaction.atomic():
        if KPIPlanFamily.objects.filter(code=code).exists():
            raise ConfigConflict("This plan family already exists.")
        if (
            KPIPlanDefault.objects.filter(configuration=code)
            .exclude(department=department)
            .exists()
            and department is not None
        ):
            raise ConfigConflict("Plan defaults of another department already use this family.")
        row = KPIPlanFamily.objects.create(
            code=code,
            name=name,
            department=department,
            is_hr_restricted=bool(
                department is not None and department.code == perms.HR_DEPARTMENT_CODE
            ),
        )
        _audit(
            "plan_family_created",
            "kpi_plan_family",
            row.pk,
            actor,
            new={"code": code, "name": name, "department": department.code if department else None},
        )
    return row


def update_kpi_description(*, actor, kpi: KPI, description: str) -> KPI:
    """Only the description is editable: KPI codes and names are shared with legacy history
    (KRA names live on plan lines), and creating KPIs would change the legacy activation rule
    ("every active KPI"), so neither is offered here."""
    description = (description or "").strip()
    versions = require_kpi_authority(actor, kpi, action="update_kpi_description")
    with transaction.atomic():
        kpi = KPI.objects.select_for_update().get(pk=kpi.pk)
        if description == kpi.description:
            _record_hr_repreparation(actor, kpi, versions)
            return kpi
        old = kpi.description
        kpi.description = description
        kpi.save(update_fields=["description", "updated_at"])
        _audit(
            "kpi_updated",
            "kpi",
            kpi.pk,
            actor,
            old={"description": old},
            new={"description": description},
            extra=kpi_audit_context(actor, kpi.pk, versions),
        )
    return kpi


# --- plan versions (KPIWeightVersion, calculation_model KRA_POINTS) -------------------------


def _lock_version(version) -> KPIWeightVersion:
    return KPIWeightVersion.objects.select_for_update().get(pk=version.pk)


def _require_kra(version) -> None:
    if version.calculation_model != KRA:
        raise ConfigConflict(
            "Legacy weight versions are read-only here.", code="legacy_configuration"
        )


def _require_kra_draft(version) -> None:
    _require_kra(version)
    if version.status != DRAFT:
        raise ConfigurationLocked()


def _plan_snapshot(version) -> dict:
    return {
        "configuration": version.configuration,
        "version": version.version,
        "name": version.name,
        "calculation_model": version.calculation_model,
        "status": version.status,
        "effective_from": _s(version.effective_from),
        "effective_to": _s(version.effective_to),
        "band_scheme_id": version.band_scheme_id,
        "credit_on_time": _s(version.credit_on_time),
        "credit_late": _s(version.credit_late),
        "credit_overdue": _s(version.credit_overdue),
        "deduction_stacking_method": version.deduction_stacking_method,
        "month_deduction_cap_pct": _s(version.month_deduction_cap_pct),
        "annual_band_scheme_id": version.annual_band_scheme_id,
    }


def _clean_plan_values(values: dict) -> dict:
    clean = {}
    for name, value in values.items():
        if name == "name":
            clean[name] = _text(value, "name", max_length=120)
        elif name in ("credit_on_time", "credit_late", "credit_overdue"):
            clean[name] = _decimal(value, name, low=Decimal("0"), high=Decimal("1"))
        elif name == "deduction_stacking_method":
            clean[name] = _choice(value, StackingMethod, name)
        elif name == "band_scheme":
            if value is not None and value.status == RETIRED:
                raise FieldValidationError(fields={name: ["This band scheme is retired."]})
            clean[name] = value
        elif name in ("effective_from", "effective_to"):
            clean[name] = value
        elif name == "month_deduction_cap_pct":
            cap = _decimal(value, name, low=Decimal("0.01"), high=Decimal("100"))
            if cap is None:
                raise FieldValidationError(fields={name: ["Give the month deduction cap (%)."]})
            clean[name] = cap
        elif name == "annual_band_scheme":
            clean[name] = value
        else:  # programming error, never user input
            raise TypeError(f"Unknown plan field: {name}")
    return clean


PLAN_FIELDS = (
    "name",
    "effective_from",
    "effective_to",
    "band_scheme",
    "credit_on_time",
    "credit_late",
    "credit_overdue",
    "deduction_stacking_method",
    "month_deduction_cap_pct",
    "annual_band_scheme",
)


@_conflict_on_race
def create_plan_version(
    *,
    actor,
    configuration: str,
    name: str,
    effective_from: date,
    effective_to=None,
    band_scheme=None,
    credit_on_time=Decimal("1.00"),
    credit_late=Decimal("0.25"),
    credit_overdue=Decimal("0.00"),
    deduction_stacking_method: str = "",
    month_deduction_cap_pct=None,
    annual_band_scheme=None,
) -> KPIWeightVersion:
    """A new DRAFT KRA plan version; the number continues within its family. A family that
    holds legacy versions (e.g. OPERATIONS) never receives KRA versions."""
    configuration = _code(configuration, "configuration")
    require_family_authority(actor, configuration, action="create_plan_version")
    values = _clean_plan_values(
        {
            "name": name,
            "effective_from": effective_from,
            "effective_to": effective_to,
            "band_scheme": band_scheme,
            "credit_on_time": credit_on_time,
            "credit_late": credit_late,
            "credit_overdue": credit_overdue,
            "deduction_stacking_method": deduction_stacking_method,
            **(
                {"month_deduction_cap_pct": month_deduction_cap_pct}
                if month_deduction_cap_pct is not None
                else {}
            ),
            **(
                {"annual_band_scheme": annual_band_scheme} if annual_band_scheme is not None else {}
            ),
        }
    )
    _period(values["effective_from"], values["effective_to"])
    with transaction.atomic():
        family = list(
            KPIWeightVersion.objects.select_for_update().filter(configuration=configuration)
        )
        if any(v.calculation_model != KRA for v in family):
            raise ConfigConflict(
                f"{configuration} is a legacy configuration family; use another family code.",
                code="legacy_configuration",
            )
        version = KPIWeightVersion.objects.create(
            configuration=configuration,
            version=max((v.version for v in family), default=0) + 1,
            calculation_model=KRA,
            status=DRAFT,
            created_by=actor,
            **values,
        )
        _audit(
            "plan_created",
            "kpi_plan_version",
            version.pk,
            actor,
            new=_plan_snapshot(version),
            extra=_preparer_context(actor, version.pk),
        )
    return version


def update_plan_version(*, actor, version, **changes) -> KPIWeightVersion:
    require_family_authority(actor, version.configuration, action="update_plan_version")
    values = _clean_plan_values(changes)
    with transaction.atomic():
        version = _lock_version(version)
        _require_kra_draft(version)
        old = _plan_snapshot(version)
        for name, value in values.items():
            setattr(version, name, value)
        _period(version.effective_from, version.effective_to)
        version.save()
        new = _plan_snapshot(version)
        changed = {k: v for k, v in new.items() if old[k] != v}
        if changed:
            _audit(
                "plan_updated",
                "kpi_plan_version",
                version.pk,
                actor,
                old={k: old[k] for k in changed},
                new=changed,
                extra=_preparer_context(actor, version.pk),
            )
    return version


def delete_plan_version(*, actor, version) -> None:
    """Only a DRAFT KRA version (never activated, so nothing refers to it) can be deleted."""
    require_family_authority(actor, version.configuration, action="delete_plan_version")
    with transaction.atomic():
        version = _lock_version(version)
        _require_kra_draft(version)
        if version.assignments.exists():
            raise ConfigConflict("Employee overrides refer to this version.")
        snapshot = _plan_snapshot(version)
        for line in version.weights.all():
            for component in line.components.all():
                component.delete()
            line.delete()
        for rule in version.deduction_rules.all():
            rule.delete()
        pk = version.pk
        version.delete()
        _audit("plan_deleted", "kpi_plan_version", pk, actor, old=snapshot)


@_conflict_on_race
def clone_plan_version(*, actor, version) -> KPIWeightVersion:
    """A new DRAFT version of the same family with every line, component and deduction rule
    copied (the way to change an ACTIVE plan)."""
    require_family_authority(actor, version.configuration, action="clone_plan_version")
    with transaction.atomic():
        source = _lock_version(version)
        _require_kra(source)
        latest = (
            KPIWeightVersion.objects.select_for_update()
            .filter(configuration=source.configuration)
            .order_by("-version")
            .first()
        )
        copy = KPIWeightVersion.objects.create(
            configuration=source.configuration,
            version=latest.version + 1,
            name=source.name,
            effective_from=source.effective_from,
            effective_to=source.effective_to,
            calculation_model=KRA,
            status=DRAFT,
            created_by=actor,
            band_scheme=source.band_scheme,
            credit_on_time=source.credit_on_time,
            credit_late=source.credit_late,
            credit_overdue=source.credit_overdue,
            deduction_stacking_method=source.deduction_stacking_method,
            month_deduction_cap_pct=source.month_deduction_cap_pct,
            annual_band_scheme=source.annual_band_scheme,
        )
        for line in source.weights.order_by("position", "id"):
            new_line = KPIWeight.objects.create(
                weight_version=copy,
                kpi=line.kpi,
                weight=line.weight,
                display_name=line.display_name,
                scoring_rule=line.scoring_rule,
                position=line.position,
                **{
                    name: getattr(line, name)
                    for name in LINE_POLICY_FIELDS
                    if name != "metric_params"
                },
                # Package 0: parameter values carry over, recording evidence does not (the new
                # version's outcome rules are pending until recorded again); digests start empty.
                metric_params=metric_params.carry_for_clone(line.metric_params),
            )
            for component in line.components.order_by("position", "id"):
                KPIComponent.objects.create(
                    plan_line=new_line,
                    position=component.position,
                    source_type=component.source_type,
                    responsibility=component.responsibility,
                    label=component.label,
                    contribution_share=component.contribution_share,
                    task_scope=component.task_scope,
                    manual_match=component.manual_match,
                    verification_policy=component.verification_policy,
                    metric_code=component.metric_code,
                    target_value=component.target_value,
                    direction=component.direction,
                    scoring_rule=component.scoring_rule,
                )
        for rule in source.deduction_rules.order_by("id"):
            DeductionRule.objects.create(
                plan_version=copy,
                code=rule.code,
                name=rule.name,
                kind=rule.kind,
                scope=rule.scope,
                min_pct=rule.min_pct,
                max_pct=rule.max_pct,
                ceiling_band=rule.ceiling_band,
                stacking=rule.stacking,
                cap_pct=rule.cap_pct,
                uncapped=rule.uncapped,
                priority=rule.priority,
                description=rule.description,
                cap_points=rule.cap_points,
                trigger_kpi=rule.trigger_kpi,
                trigger_basis=rule.trigger_basis,
                trigger_comparator=rule.trigger_comparator,
                trigger_threshold=rule.trigger_threshold,
                trigger_group=rule.trigger_group,
                trigger_component=rule.trigger_component,
                trigger_detail_key=rule.trigger_detail_key,
                is_active=rule.is_active,
            )
        _audit(
            "plan_cloned",
            "kpi_plan_version",
            copy.pk,
            actor,
            new=_plan_snapshot(copy),
            extra=_preparer_context(actor, copy.pk, source_version_id=source.pk),
        )
    return copy


def plan_activation_problems(version) -> list[str]:
    """Everything that stops a KRA draft from being activated (empty = ready)."""
    problems = []
    start = version.effective_from
    if start <= today():
        problems.append("The effective date must be in the future.")
    if version.effective_to is not None and version.effective_to < start:
        problems.append("The end date is before the start date.")
    for name in ("credit_on_time", "credit_late", "credit_overdue"):
        if getattr(version, name) is None:
            problems.append(f"Set the task credit {name}.")
    scheme = version.band_scheme
    if scheme is None:
        problems.append("Choose a band scheme.")
    elif scheme.status != ACTIVE or not _covers(scheme, start):
        problems.append(f"Band scheme {scheme} must be ACTIVE on {start}.")

    lines = list(version.weights.select_related("kpi", "scoring_rule").order_by("position", "id"))
    if not lines:
        problems.append("Add the KPI lines.")
    total = sum((line.weight for line in lines), Decimal("0"))
    if lines and total != TOTAL_POINTS:
        problems.append(f"Line weights must total exactly 10.00 (they total {total}).")
    for line in lines:
        name = line.label
        if not line.kpi.is_active:
            problems.append(f"{name}: the KPI is inactive.")
        rule = line.scoring_rule
        if rule is None:
            problems.append(f"{name}: choose a scoring rule.")
        elif rule.status != ACTIVE or not _covers(rule, start):
            problems.append(f"{name}: scoring rule {rule} must be ACTIVE on {start}.")
        components = list(line.components.select_related("responsibility__template"))
        if not components:
            problems.append(f"{name}: add at least one component.")
        problems.extend(
            f"{name}: {p}" for p in metric_params.line_activation_problems(line, components)
        )
        if any(c.source_type in MEASURED_SOURCES for c in components):
            problems.extend(
                f"{name}: {p}"
                for p in _target_problems(line.kpi, line.target_basis, line.target_value)
            )
            if line.target_value is None:
                problems.append(f"{name}: set the target.")
            elif line.target_is_placeholder:
                problems.append(
                    f"{name}: the target {line.target_value} is a placeholder awaiting approval "
                    "(policy figure marked for confirmation). Confirm or replace it first."
                )
        type_keys, category_keys = {}, {}
        for component in components:
            problems.extend(_component_problems(name, component))
            if component.source_type != ComponentSource.RESPONSIBILITY_TASKS:
                continue
            if component.task_scope not in MANUAL_SCOPES:
                continue
            resp = component.responsibility
            if component.manual_match == ManualMatch.TASK_TYPE and resp.template_id:
                if resp.template_id in type_keys:
                    problems.append(
                        f"{name}: {resp.name} and {type_keys[resp.template_id]} match manual "
                        "tasks by the same task type."
                    )
                type_keys.setdefault(resp.template_id, resp.name)
            if component.manual_match == ManualMatch.CATEGORY:
                key = (resp.category_id, resp.department_id)
                if key in category_keys:
                    problems.append(
                        f"{name}: {resp.name} and {category_keys[key]} match manual tasks by "
                        "the same category and department."
                    )
                category_keys.setdefault(key, resp.name)

    rules = list(version.deduction_rules.select_related("ceiling_band").order_by("code"))
    priorities = {}
    for rule in rules:
        label = f"Deduction {rule.code}"
        if not rule.scope:
            problems.append(f"{label}: choose the scope.")
        if not rule.stacking:
            problems.append(f"{label}: choose stacking or non-stacking.")
        if rule.priority is None:
            problems.append(f"{label}: set the priority.")
        elif rule.priority in priorities:
            problems.append(
                f"{label}: priority {rule.priority} is also used by {priorities[rule.priority]}."
            )
        else:
            priorities[rule.priority] = rule.code
        if rule.kind != DeductionKind.SCORE_CAP and rule.cap_pct is None and not rule.uncapped:
            problems.append(f"{label}: set a cap or mark it uncapped.")
        if rule.trigger_kpi_id is not None:
            if rule.trigger_kpi_id not in {line.kpi_id for line in lines}:
                problems.append(f"{label}: the trigger KPI is not a line of this plan.")
            if rule.kind == DeductionKind.PERCENT_RANGE and rule.min_pct != rule.max_pct:
                problems.append(
                    f"{label}: an automatic (triggered) deduction needs one fixed percentage "
                    "(minimum = maximum)."
                )
            if rule.kind == DeductionKind.BAND_CEILING:
                problems.append(f"{label}: a band ceiling cannot be triggered automatically.")
        if rule.kind == DeductionKind.BAND_CEILING:
            if rule.ceiling_band_id is None:
                problems.append(f"{label}: choose the ceiling band.")
            elif rule.ceiling_band.scheme_id != version.band_scheme_id:
                problems.append(f"{label}: the ceiling band is not in the plan's band scheme.")
    if rules and not version.deduction_stacking_method:
        problems.append("Choose how stacking deductions combine (deduction stacking method).")

    # A RETIRED version still applies to the days of its own period (resolve_plan), so it
    # clashes exactly like an ACTIVE one: two versions covering one day would be ambiguous.
    clash = _overlaps(
        KPIWeightVersion.objects.filter(
            configuration=version.configuration, status__in=(ACTIVE, RETIRED)
        ).exclude(pk=version.pk),
        start,
        version.effective_to,
    ).order_by("version")
    for other in clash:
        if other.status == ACTIVE:
            problems.append(f"{other} is ACTIVE for part of this period; retire it first.")
        else:
            problems.append(
                f"{other} (retired) still applies until {other.effective_to.isoformat()}; "
                "start this version after that day."
            )
    return problems


def plan_readiness(version) -> list[str]:
    """Phase 7.5A, read-only: what would stop Admin activating this version right now (empty =
    ready). The same state checks as activate_plan_version (same messages), then
    plan_activation_problems unchanged. Nothing is locked, written or audited; activation
    re-checks everything under its locks and remains the only authority."""
    if version.calculation_model != KRA:
        return ["Legacy weight versions are read-only here."]
    if version.status != DRAFT:
        return ["Only a draft plan can be activated."]
    return plan_activation_problems(version)


def _component_problems(line_name, component) -> list[str]:
    problems = []
    if component.source_type == ComponentSource.MANUAL_ENTRY:
        return problems  # label enforced by the database
    if component.source_type in MEASURED_SOURCES:
        if component.source_type == ComponentSource.METRIC:
            from . import metrics

            if not metrics.known(component.metric_code):
                problems.append(f"{line_name}: unknown system metric {component.metric_code}.")
            else:
                # 29 Oct 2026: the KPI's unit must be the registered metric's unit, so a target
                # is never read in another unit (e.g. a fraction against a whole percentage).
                unit = metrics.unit_of(component.metric_code)
                kpi_unit = component.plan_line.kpi.unit
                if kpi_unit and unit and kpi_unit != unit:
                    problems.append(
                        f"{line_name}: the KPI unit {kpi_unit} does not match the system metric "
                        f"{component.metric_code} ({unit})."
                    )
        return problems
    resp = component.responsibility
    where = f"{line_name} / {resp.name}"
    if not resp.is_active:
        problems.append(f"{where}: the responsibility is inactive.")
    if not component.task_scope:
        problems.append(f"{where}: choose the task scope.")
    if not component.verification_policy:
        problems.append(f"{where}: choose the verification policy.")
    if component.task_scope in MANUAL_SCOPES:
        if not component.manual_match:
            problems.append(f"{where}: choose how manual tasks are matched.")
        elif component.manual_match == ManualMatch.TASK_TYPE and resp.template_id is None:
            problems.append(f"{where}: the responsibility has no task type to match.")
    if component.verification_policy == VerificationPolicy.REQUIRED:
        # Phase 7.2 decision D5: verification-required scoring needs tasks that can be verified.
        template = resp.template
        if template is None or not template.verification_required:
            problems.append(
                f"{where}: verification is required, but the responsibility's task type has no "
                "verification step."
            )
        if component.task_scope in MANUAL_SCOPES and component.manual_match == ManualMatch.CATEGORY:
            problems.append(
                f"{where}: verification is required, so manual tasks cannot be matched by "
                "category (such tasks may have no verification step)."
            )
    return problems


def activate_plan_version(*, actor, version) -> KPIWeightVersion:
    """Admin: DRAFT -> ACTIVE once the configuration is complete. Never automatic."""
    _require_activation_authority(actor)  # every call, before anything is read or written
    approval = None
    if family_is_hr_restricted(version.configuration):
        approval = require_hr_approval(
            actor,
            preparation.for_plan(version),
            action="activate_plan_version",
            entity_type="kpi_plan_version",
            entity_id=version.pk,
        )
    with transaction.atomic():
        version = _lock_version(version)
        _require_kra(version)
        if version.status != DRAFT:
            raise ConfigConflict("Only a draft plan can be activated.")
        _require_activator_not_recorder(actor, version)
        # Lock what the checks rely on, so a concurrent retirement cannot slip in between.
        list(
            ScoringRule.objects.select_for_update().filter(
                pk__in=version.weights.values("scoring_rule_id")
            )
        )
        if version.band_scheme_id:
            list(BandScheme.objects.select_for_update().filter(pk=version.band_scheme_id))
        problems = plan_activation_problems(version)
        if problems:
            raise FieldValidationError(
                "This plan cannot be activated yet.", fields={"activation": problems}
            )
        # Package 0: fingerprint the metric parameters while the version (and so its lines) is
        # still DRAFT. The digests are written by this one save, which also flips the status;
        # they are not LIFECYCLE_FIELDS, so no later save of an ACTIVE / RETIRED row may write them.
        lines = list(
            version.weights.select_related("kpi")
            .prefetch_related("components")
            .order_by("position", "id")
        )
        line_digests, manifest, digest = metric_params.compute_digests(lines)
        for line in lines:
            if line.pk in line_digests:
                line.params_digest = line_digests[line.pk]
                line.save(update_fields=["params_digest"])
        version.params_manifest = manifest
        version.params_digest = digest
        version.status = ACTIVE
        version.activated_by = actor
        version.activated_at = timezone.now()
        version.save(
            update_fields=[
                "status",
                "activated_by",
                "activated_at",
                "params_digest",
                "params_manifest",
            ]
        )
        _audit(
            "plan_activated",
            "kpi_plan_version",
            version.pk,
            actor,
            old={"status": DRAFT},
            new={
                **_plan_snapshot(version),
                **({"params_digest": digest, "params_manifest": manifest} if digest else {}),
            },
            extra=_approval_context(approval),
        )
    return version


def retire_plan_version(*, actor, version, last_day: date, reason: str) -> KPIWeightVersion:
    """Admin: ACTIVE -> RETIRED with a last day (legacy or KRA; approved P13 retires the legacy
    OPERATIONS v1 this way, audited, instead of by migration). Its lines never change."""
    approval = None
    if actor is not None and family_is_hr_restricted(version.configuration):
        approval = require_hr_approval(
            actor,
            preparation.for_plan(version),
            action="retire_plan_version",
            entity_type="kpi_plan_version",
            entity_id=version.pk,
            need_hr_preparation=False,
        )
    reason = _text(reason, "reason")
    with transaction.atomic():
        version = _lock_version(version)
        if version.status != ACTIVE:
            raise ConfigConflict("Only an active version can be retired.")
        if last_day < version.effective_from:
            raise FieldValidationError(fields={"last_day": ["Cannot end before it starts."]})
        if version.effective_to is not None and last_day > version.effective_to:
            raise FieldValidationError(
                fields={"last_day": ["Must be on or before the version's current last day."]}
            )
        if _overlaps(version.assignments.all(), last_day + ONE_DAY, None).exists():
            raise ConfigConflict(
                "Employee overrides of this version run past that day; end them first."
            )
        if MonthlyPerformance.objects.filter(
            weight_version=version,
            period_end__gt=last_day,
            status=PerformanceStatus.FINALIZED,
        ).exists():
            # Phase 7.2: non-final months are recalculated with the plan of their last day (D9)
            raise ConfigConflict("Finalized monthly records of this version run past that day.")
        if version.calculation_model == KRA:
            _refuse_replanning_reviewed_months(version, last_day)
        old = {"status": version.status, "effective_to": _s(version.effective_to)}
        version.status = RETIRED
        version.effective_to = last_day
        version.retired_by = actor
        version.retired_at = timezone.now()
        version.retire_reason = reason
        version.save(
            update_fields=["status", "effective_to", "retired_by", "retired_at", "retire_reason"]
        )
        _audit(
            "plan_retired",
            "kpi_plan_version",
            version.pk,
            actor,
            old=old,
            new={"status": RETIRED, "effective_to": last_day.isoformat(), "reason": reason},
            extra={
                "calculation_model": version.calculation_model,
                **(_approval_context(approval) or {}),
            },
        )
    return version


# --- plan lines --------------------------------------------------------------------------------


def _line_snapshot(line) -> dict:
    return {
        "plan_version_id": line.weight_version_id,
        "kpi": line.kpi.code,
        "weight": _s(line.weight),
        "display_name": line.display_name,
        "scoring_rule_id": line.scoring_rule_id,
        "position": line.position,
        "target_value": _s(line.target_value),
        "target_basis": line.target_basis,
        "target_is_placeholder": line.target_is_placeholder,
        "target_note": line.target_note,
        "group_label": line.group_label,
        "evidence_required": line.evidence_required,
        "metric_params": line.metric_params,
    }


def _clean_metric_params(value) -> dict:
    try:
        return metric_params.clean_metric_params(value)
    except ValueError as exc:
        raise FieldValidationError(fields={"metric_params": [str(exc)]}) from exc


def _clean_line_values(values: dict) -> dict:
    clean = {}
    for name, value in values.items():
        if name == "weight":
            clean[name] = _decimal(value, "weight", low=Decimal("0"), high=TOTAL_POINTS, places=3)
        elif name == "display_name":
            clean[name] = _text(value, name, required=False, max_length=120)
        elif name == "scoring_rule":
            if value is not None and value.status == RETIRED:
                raise FieldValidationError(fields={name: ["This scoring rule is retired."]})
            clean[name] = value
        elif name == "position":
            clean[name] = int(value)
        elif name == "target_value":
            clean[name] = _decimal(value, name, low=Decimal("0"), high=Decimal("1e13"), places=4)
        elif name == "target_basis":
            if value not in ("PER_MONTH", "PER_WORKING_DAY"):
                raise FieldValidationError(fields={name: ["Choose PER_MONTH or PER_WORKING_DAY."]})
            clean[name] = value
        elif name in ("target_is_placeholder", "evidence_required"):
            clean[name] = bool(value)
        elif name == "target_note":
            clean[name] = _text(value, name, required=False, max_length=200)
        elif name == "group_label":
            clean[name] = _text(value, name, required=False, max_length=80)
        elif name == "metric_params":
            clean[name] = _clean_metric_params(value)
        else:
            raise TypeError(f"Unknown line field: {name}")
    return clean


LINE_POLICY_FIELDS = (
    "target_value",
    "target_basis",
    "target_is_placeholder",
    "target_note",
    "group_label",
    "evidence_required",
    "metric_params",
)
PLACEHOLDER_APPROVAL_MIN = 10


def _target_problems(kpi, basis, target_value) -> list[str]:
    """29 Oct 2026: a line's target must fit its KPI. A percentage cannot be a per-working-day
    target (only counts and amounts accumulate per day), and a higher-is-better target must be
    greater than 0 (achievement divides by it; a lower-is-better target of 0 is valid)."""
    problems = []
    if basis == "PER_WORKING_DAY" and kpi.unit == "PERCENT":
        problems.append("A percentage KPI cannot have a per-working-day target; use PER_MONTH.")
    percent = _percent_target_problems(kpi, target_value)
    if percent:
        problems.extend(percent)
    elif target_value is not None and kpi.direction == "HIGHER" and target_value <= 0:
        problems.append("A higher-is-better target must be greater than 0.")
    return problems


# PERCENT metrics whose actual may legitimately exceed 100 (the metric is not a share of a whole):
# R05 closures / meetings (see metrics.rm.r05_meeting_to_closure). Their targets have no 100 cap.
PERCENT_ABOVE_100_METRICS = frozenset({"RM_R05"})


def _percent_target_problems(kpi, target_value) -> list[str]:
    """A PERCENT KPI is measured in percentage points (90 means 90%, see metrics.ratio; 0.9 means
    0.9%; nothing is ever rescaled). Its target is:
    - higher is better: greater than 0 (achievement divides by it);
    - lower is better: 0 or more (0 is the ideal, e.g. R06 stale pipeline);
    - at most 100, except for a metric that can exceed 100 (PERCENT_ABOVE_100_METRICS, R05),
      whose stretch targets are not capped.
    A mistyped fraction (0.9 for 90) cannot be told from a real small target and is not guessed."""
    if kpi.unit != "PERCENT" or target_value is None:
        return []
    lower = kpi.direction == "LOWER"
    uncapped = kpi.metric_code in PERCENT_ABOVE_100_METRICS
    too_low = target_value < 0 if lower else target_value <= 0
    if too_low or (not uncapped and target_value > 100):
        floor = "0 or more" if lower else "greater than 0"
        bounds = f"{floor} (it may exceed 100)" if uncapped else f"{floor} and at most 100"
        return [
            f"A percentage target is entered in percentage points: {bounds} "
            "(90 means 90%, 0.9 means 0.9%; nothing is rescaled)."
        ]
    return []


def _clean_placeholder_approval(line, values: dict, reference) -> str:
    """Clearing a placeholder (True -> False) is the business owner's approval of the target:
    it needs an explicit approval reason / reference (recorded in the audit trail). Seeded
    placeholder values are never treated as approved without it."""
    clearing = line.target_is_placeholder and values.get("target_is_placeholder") is False
    reference = (reference or "").strip()
    if not clearing:
        return ""
    if len(reference) < PLACEHOLDER_APPROVAL_MIN:
        raise FieldValidationError(
            fields={
                "placeholder_approval_reference": [
                    "Clearing a placeholder confirms the business owner approved this target: "
                    "give the approval reason or reference "
                    f"(at least {PLACEHOLDER_APPROVAL_MIN} characters)."
                ]
            }
        )
    target = values.get("target_value", line.target_value)
    if target is None:
        raise FieldValidationError(
            fields={"target_value": ["Set the approved target before clearing the placeholder."]}
        )
    return reference


@_conflict_on_race
def create_plan_line(
    *,
    actor,
    version,
    kpi: KPI,
    weight,
    display_name: str = "",
    scoring_rule=None,
    position: int | None = None,
    **policy,
) -> KPIWeight:
    require_family_authority(actor, version.configuration, action="create_plan_line")
    unknown = set(policy) - set(LINE_POLICY_FIELDS)
    if unknown:
        raise TypeError(f"Unknown line fields: {sorted(unknown)}")
    values = _clean_line_values(
        {"weight": weight, "display_name": display_name, "scoring_rule": scoring_rule, **policy}
    )
    if not kpi.is_active:
        raise FieldValidationError(fields={"kpi": ["This KPI is inactive."]})
    target_problems = _target_problems(
        kpi, values.get("target_basis", "PER_MONTH"), values.get("target_value")
    )
    if target_problems:
        raise FieldValidationError(fields={"target_value": target_problems})
    with transaction.atomic():
        version = _lock_version(version)
        _require_kra_draft(version)
        if version.weights.filter(kpi=kpi).exists():
            raise ConfigConflict("This KPI already has a line in this plan.")
        if "metric_params" in values:  # recording evidence is stamped by the server, not typed
            _require_decision_recorder(actor, {}, values["metric_params"])
            values["metric_params"] = metric_params.stamp_recorded_evidence(
                {}, values["metric_params"], actor=actor, now=timezone.now()
            )
        line = KPIWeight.objects.create(
            weight_version=version,
            kpi=kpi,
            position=position if position is not None else version.weights.count() + 1,
            **values,
        )
        _audit(
            "line_created",
            "kpi_plan_line",
            line.pk,
            actor,
            new=_line_snapshot(line),
            extra=_preparer_context(actor, version.pk),
        )
    return line


def update_plan_line(
    *, actor, line, placeholder_approval_reference: str = "", **changes
) -> KPIWeight:
    """Edit a DRAFT plan line (an ACTIVE plan is changed through a new version: clone, edit,
    retire the old one, activate the new one from a future date). 29 Oct 2026: the target must
    fit the KPI (_target_problems) and clearing a placeholder needs the owner's approval
    reference, which is audited."""
    require_family_authority(actor, line.weight_version.configuration, action="update_plan_line")
    values = _clean_line_values(changes)
    with transaction.atomic():
        version = _lock_version(line.weight_version)
        _require_kra_draft(version)
        line = KPIWeight.objects.select_related("kpi").get(pk=line.pk)
        reference = _clean_placeholder_approval(line, values, placeholder_approval_reference)
        target_problems = _target_problems(
            line.kpi,
            values.get("target_basis", line.target_basis),
            values.get("target_value", line.target_value),
        )
        if target_problems:
            raise FieldValidationError(fields={"target_value": target_problems})
        old = _line_snapshot(line)
        if "metric_params" in values:  # recording evidence is stamped by the server, not typed
            _require_decision_recorder(actor, line.metric_params, values["metric_params"])
            values["metric_params"] = metric_params.stamp_recorded_evidence(
                line.metric_params, values["metric_params"], actor=actor, now=timezone.now()
            )
        for name, value in values.items():
            setattr(line, name, value)
        line.save()
        new = _line_snapshot(line)
        changed = {k: v for k, v in new.items() if old[k] != v}
        if changed:
            _audit(
                "line_updated",
                "kpi_plan_line",
                line.pk,
                actor,
                old={k: old[k] for k in changed},
                new=changed,
                extra=_preparer_context(
                    actor,
                    version.pk,
                    **({"placeholder_approval_reference": reference} if reference else {}),
                ),
            )
        if reference:
            _audit(
                "line_placeholder_cleared",
                "kpi_plan_line",
                line.pk,
                actor,
                old={"target_is_placeholder": True, "target_value": old["target_value"]},
                new={
                    "target_is_placeholder": False,
                    "target_value": new["target_value"],
                    "target_basis": new["target_basis"],
                },
                extra=_preparer_context(
                    actor,
                    version.pk,
                    placeholder_approval_reference=reference,
                    kpi=line.kpi.code,
                ),
            )
    return line


def delete_plan_line(*, actor, line) -> None:
    require_family_authority(actor, line.weight_version.configuration, action="delete_plan_line")
    with transaction.atomic():
        version = _lock_version(line.weight_version)
        _require_kra_draft(version)
        line = KPIWeight.objects.select_related("kpi").get(pk=line.pk)
        snapshot = _line_snapshot(line)
        for component in line.components.all():
            component.delete()
        pk = line.pk
        line.delete()
        _audit(
            "line_deleted",
            "kpi_plan_line",
            pk,
            actor,
            old=snapshot,
            extra=_preparer_context(actor, version.pk),
        )


# --- components ----------------------------------------------------------------------------


COMPONENT_FIELDS = (
    "source_type",
    "responsibility",
    "label",
    "contribution_share",
    "task_scope",
    "manual_match",
    "verification_policy",
    "position",
    "metric_code",
    "target_value",
    "direction",
    "scoring_rule",
)
MEASURED_SOURCES = (ComponentSource.METRIC, ComponentSource.MANUAL_ACTUAL)


def _component_snapshot(component) -> dict:
    return {
        "plan_line_id": component.plan_line_id,
        "source_type": component.source_type,
        "responsibility_id": component.responsibility_id,
        "label": component.label,
        "contribution_share": _s(component.contribution_share),
        "task_scope": component.task_scope,
        "manual_match": component.manual_match,
        "verification_policy": component.verification_policy,
        "position": component.position,
        "metric_code": component.metric_code,
        "target_value": _s(component.target_value),
        "direction": component.direction,
        "scoring_rule_id": component.scoring_rule_id,
    }


def _clean_component_target(values: dict) -> dict:
    """The OPTIONAL per-component target, direction and benchmark (Insurance child KPIs I01-I18).

    All blank = the component is judged against its LINE's target (unchanged behaviour). A blank
    direction means HIGHER (as seeded); a benchmark (scoring rule) needs the component target: it
    converts the component's achievement into a credit % that the PROPORTIONAL line then averages
    by share."""
    target = values.get("target_value")
    if target in ("", None):
        target = None
    else:
        target = _decimal(
            target, "target_value", places=4, positive=True, high=Decimal("999999999999")
        )
    from .models import KpiDirection

    direction = (values.get("direction") or "").strip().upper()
    if direction and direction not in KpiDirection.values:
        raise FieldValidationError(fields={"direction": ["Choose HIGHER or LOWER."]})
    rule = values.get("scoring_rule")
    if direction and target is None:
        raise FieldValidationError(
            fields={"target_value": ["A direction needs the component target."]}
        )
    if rule is not None and target is None:
        raise FieldValidationError(
            fields={"scoring_rule": ["A benchmark needs the component target."]}
        )
    return {"target_value": target, "direction": direction, "scoring_rule": rule}


def _clean_component(values: dict) -> dict:
    return {**_clean_component_base(values), **_clean_component_target(values)}


def _clean_component_base(values: dict) -> dict:
    """Validate a complete set of component values. A draft may leave task scope, manual
    matching and verification empty (activation requires them)."""
    source = _choice(values.get("source_type"), ComponentSource, "source_type", allow_blank=False)
    resp = values.get("responsibility")
    label = _text(values.get("label"), "label", required=False, max_length=120)
    share = _decimal(
        values.get("contribution_share"),
        "contribution_share",
        places=6,
        positive=True,
        high=Decimal("999"),
    )
    scope = _choice(values.get("task_scope"), TaskScope, "task_scope")
    match = _choice(values.get("manual_match"), ManualMatch, "manual_match")
    policy = _choice(values.get("verification_policy"), VerificationPolicy, "verification_policy")
    metric_code = (values.get("metric_code") or "").strip().upper()
    if source in MEASURED_SOURCES:
        if resp is not None or scope or match or policy:
            raise FieldValidationError(
                fields={
                    "source_type": [
                        "A measured component has no responsibility, task scope, matching or "
                        "verification."
                    ]
                }
            )
        if source == ComponentSource.METRIC:
            from . import metrics

            if not metrics.known(metric_code):
                raise FieldValidationError(
                    fields={"metric_code": ["Choose one of the system metrics."]}
                )
            label = label or metrics.REGISTRY[metric_code]["label"][:120]
        else:
            metric_code = ""
            if not label:
                raise FieldValidationError(fields={"label": ["Name the actual MIS enters."]})
        return {
            "source_type": source,
            "responsibility": None,
            "label": label,
            "contribution_share": share,
            "task_scope": "",
            "manual_match": "",
            "verification_policy": "",
            "metric_code": metric_code,
        }
    if metric_code:
        raise FieldValidationError(
            fields={"metric_code": ["Only a system-metric component has a metric."]}
        )
    if source == ComponentSource.MANUAL_ENTRY:
        if resp is not None:
            raise FieldValidationError(
                fields={"responsibility": ["A manual-entry component has no responsibility."]}
            )
        if not label:
            raise FieldValidationError(fields={"label": ["Name the manual-entry component."]})
        if scope or match or policy:
            raise FieldValidationError(
                fields={
                    "source_type": [
                        "A manual-entry component has no task scope, matching or verification."
                    ]
                }
            )
    else:
        if resp is None:
            raise FieldValidationError(fields={"responsibility": ["Choose the responsibility."]})
        if not resp.is_active:
            raise FieldValidationError(
                fields={"responsibility": ["This responsibility is inactive."]}
            )
        if scope == TaskScope.SCHEDULED and match not in ("", ManualMatch.NONE):
            raise FieldValidationError(
                fields={"manual_match": ["Scheduled-only components do not match manual tasks."]}
            )
        if scope == TaskScope.SCHEDULED:
            match = ""
        if match == ManualMatch.TASK_TYPE and resp.template_id is None:
            raise FieldValidationError(
                fields={"manual_match": ["This responsibility has no task type to match."]}
            )
    return {
        "source_type": source,
        "responsibility": resp,
        "label": label,
        "contribution_share": share,
        "task_scope": scope,
        "manual_match": match,
        "verification_policy": policy,
        "metric_code": "",
    }


def _line_version(line) -> KPIWeightVersion:
    version = _lock_version(line.weight_version)
    _require_kra_draft(version)
    return version


@_conflict_on_race
def create_component(
    *,
    actor,
    line,
    source_type,
    responsibility=None,
    label="",
    contribution_share=Decimal("1"),
    task_scope="",
    manual_match="",
    verification_policy="",
    position=None,
    metric_code="",
    target_value=None,
    direction="",
    scoring_rule=None,
) -> KPIComponent:
    require_family_authority(actor, line.weight_version.configuration, action="create_component")
    values = _clean_component(
        {
            "source_type": source_type,
            "responsibility": responsibility,
            "label": label,
            "contribution_share": contribution_share,
            "task_scope": task_scope,
            "manual_match": manual_match,
            "verification_policy": verification_policy,
            "metric_code": metric_code,
            "target_value": target_value,
            "direction": direction,
            "scoring_rule": scoring_rule,
        }
    )
    with transaction.atomic():
        _line_version(line)
        if (
            values["responsibility"] is not None
            and line.components.filter(responsibility=values["responsibility"]).exists()
        ):
            raise ConfigConflict("This responsibility is already a component of this line.")
        component = KPIComponent.objects.create(
            plan_line=line,
            position=position if position is not None else line.components.count() + 1,
            **values,
        )
        _audit(
            "component_created",
            "kpi_component",
            component.pk,
            actor,
            new=_component_snapshot(component),
            extra=_preparer_context(actor, component.plan_line.weight_version_id),
        )
    return component


def update_component(*, actor, component, **changes) -> KPIComponent:
    require_family_authority(
        actor, component.plan_line.weight_version.configuration, action="update_component"
    )
    unknown = set(changes) - set(COMPONENT_FIELDS)
    if unknown:
        raise TypeError(f"Unknown component fields: {sorted(unknown)}")
    with transaction.atomic():
        component = KPIComponent.objects.select_related("plan_line").get(pk=component.pk)
        _line_version(component.plan_line)
        changes = dict(changes)
        position = changes.pop("position", None)
        current = {
            name: getattr(component, name) for name in COMPONENT_FIELDS if name != "position"
        }
        values = _clean_component({**current, **changes})
        resp = values["responsibility"]
        if (
            resp is not None
            and component.plan_line.components.filter(responsibility=resp)
            .exclude(pk=component.pk)
            .exists()
        ):
            raise ConfigConflict("This responsibility is already a component of this line.")
        old = _component_snapshot(component)
        for name, value in values.items():
            setattr(component, name, value)
        if position is not None:
            component.position = int(position)
        component.save()
        new = _component_snapshot(component)
        changed = {k: v for k, v in new.items() if old[k] != v}
        if changed:
            _audit(
                "component_updated",
                "kpi_component",
                component.pk,
                actor,
                old={k: old[k] for k in changed},
                new=changed,
                extra=_preparer_context(actor, component.plan_line.weight_version_id),
            )
    return component


def delete_component(*, actor, component) -> None:
    require_family_authority(
        actor, component.plan_line.weight_version.configuration, action="delete_component"
    )
    with transaction.atomic():
        component = KPIComponent.objects.select_related("plan_line").get(pk=component.pk)
        _line_version(component.plan_line)
        snapshot = _component_snapshot(component)
        pk = component.pk
        plan_version_id = component.plan_line.weight_version_id
        component.delete()
        _audit(
            "component_deleted",
            "kpi_component",
            pk,
            actor,
            old=snapshot,
            extra=_preparer_context(actor, plan_version_id),
        )


# --- deduction rules -------------------------------------------------------------------------


DEDUCTION_FIELDS = (
    "name",
    "kind",
    "scope",
    "min_pct",
    "max_pct",
    "ceiling_band",
    "stacking",
    "cap_pct",
    "uncapped",
    "priority",
    "description",
    "cap_points",
    "trigger_kpi",
    "trigger_basis",
    "trigger_comparator",
    "trigger_threshold",
    "trigger_group",
    "is_active",
)


def _deduction_snapshot(rule) -> dict:
    return {
        "plan_version_id": rule.plan_version_id,
        "code": rule.code,
        "name": rule.name,
        "kind": rule.kind,
        "scope": rule.scope,
        "min_pct": _s(rule.min_pct),
        "max_pct": _s(rule.max_pct),
        "ceiling_band_id": rule.ceiling_band_id,
        "stacking": rule.stacking,
        "cap_pct": _s(rule.cap_pct),
        "uncapped": rule.uncapped,
        "priority": rule.priority,
        "description": rule.description,
        "cap_points": _s(rule.cap_points),
        "trigger_kpi": rule.trigger_kpi.code if rule.trigger_kpi_id else None,
        "trigger_basis": rule.trigger_basis,
        "trigger_comparator": rule.trigger_comparator,
        "trigger_threshold": _s(rule.trigger_threshold),
        "trigger_group": rule.trigger_group,
        "is_active": rule.is_active,
    }


def _clean_deduction(values: dict, version) -> dict:
    """No penalty arithmetic is configured or assumed here: the range bounds the percentage HR
    may apply; scope, stacking, cap, priority and ceiling band are HR's configuration."""
    kind = _choice(values.get("kind"), DeductionKind, "kind", allow_blank=False)
    hundred = Decimal("100")
    low = _decimal(values.get("min_pct"), "min_pct", low=Decimal("0"), high=hundred)
    high = _decimal(values.get("max_pct"), "max_pct", low=Decimal("0"), high=hundred)
    band = values.get("ceiling_band")
    cap = _decimal(values.get("cap_pct"), "cap_pct", high=hundred, positive=True)
    uncapped = bool(values.get("uncapped"))
    priority = values.get("priority")
    cap_points = _decimal(
        values.get("cap_points"), "cap_points", low=Decimal("0"), high=TOTAL_POINTS
    )
    trigger_kpi = values.get("trigger_kpi")
    basis = values.get("trigger_basis") or ""
    comparator = values.get("trigger_comparator") or ""
    threshold = _decimal(
        values.get("trigger_threshold"),
        "trigger_threshold",
        places=4,
        low=Decimal("0"),
        high=Decimal("1000"),
    )
    if trigger_kpi is not None:
        if basis not in ("ACTUAL", "ACHIEVEMENT"):
            raise FieldValidationError(fields={"trigger_basis": ["Choose ACTUAL or ACHIEVEMENT."]})
        if comparator not in ("LT", "GT"):
            raise FieldValidationError(fields={"trigger_comparator": ["Choose LT or GT."]})
        if threshold is None:
            raise FieldValidationError(fields={"trigger_threshold": ["Give the threshold."]})
    elif basis or comparator or threshold is not None:
        raise FieldValidationError(fields={"trigger_kpi": ["Choose the KPI that triggers it."]})
    if kind == DeductionKind.SCORE_CAP:
        if cap_points is None:
            raise FieldValidationError(fields={"cap_points": ["Give the score cap (points)."]})
        if low is not None or high is not None or band is not None:
            raise FieldValidationError(
                fields={"kind": ["A score cap has no percentage range or ceiling band."]}
            )
    elif cap_points is not None:
        raise FieldValidationError(fields={"cap_points": ["Only a score cap has cap points."]})
    if kind == DeductionKind.SCORE_CAP:
        pass
    elif kind == DeductionKind.PERCENT_RANGE:
        if low is None or high is None:
            raise FieldValidationError(fields={"min_pct": ["Give the percentage range."]})
        if low > high:
            raise FieldValidationError(fields={"max_pct": ["Must be at least the minimum."]})
        if band is not None:
            raise FieldValidationError(
                fields={"ceiling_band": ["Only a band-ceiling rule has a ceiling band."]}
            )
    else:
        if low is not None or high is not None:
            raise FieldValidationError(
                fields={"min_pct": ["A band-ceiling rule has no percentage range."]}
            )
        if band is not None and band.scheme_id != version.band_scheme_id:
            raise FieldValidationError(
                fields={"ceiling_band": ["Choose a band of the plan's band scheme."]}
            )
    if cap is not None and uncapped:
        raise FieldValidationError(fields={"cap_pct": ["A capped rule cannot be uncapped."]})
    if priority is not None and int(priority) < 1:
        raise FieldValidationError(fields={"priority": ["Use 1 or more."]})
    return {
        "name": _text(values.get("name"), "name", max_length=120),
        "kind": kind,
        "scope": _choice(values.get("scope"), DeductionScope, "scope"),
        "min_pct": low,
        "max_pct": high,
        "ceiling_band": band,
        "stacking": _choice(values.get("stacking"), DeductionStacking, "stacking"),
        "cap_pct": cap,
        "uncapped": uncapped,
        "priority": int(priority) if priority is not None else None,
        "description": (values.get("description") or "").strip(),
        "cap_points": cap_points,
        "trigger_kpi": trigger_kpi,
        "trigger_basis": basis if trigger_kpi is not None else "",
        "trigger_comparator": comparator if trigger_kpi is not None else "",
        "trigger_threshold": threshold if trigger_kpi is not None else None,
        "trigger_group": (values.get("trigger_group") or "").strip()[:40],
        "is_active": True if values.get("is_active") is None else bool(values.get("is_active")),
    }


@_conflict_on_race
def create_deduction_rule(*, actor, version, code: str, **values) -> DeductionRule:
    require_family_authority(actor, version.configuration, action="create_deduction_rule")
    unknown = set(values) - set(DEDUCTION_FIELDS)
    if unknown:
        raise TypeError(f"Unknown deduction fields: {sorted(unknown)}")
    code = _code(code)
    with transaction.atomic():
        version = _lock_version(version)
        _require_kra_draft(version)
        clean = _clean_deduction(values, version)
        if version.deduction_rules.filter(code=code).exists():
            raise ConfigConflict("This plan already has a deduction rule with this code.")
        rule = DeductionRule.objects.create(plan_version=version, code=code, **clean)
        _audit(
            "deduction_rule_created",
            "kpi_deduction_rule",
            rule.pk,
            actor,
            new=_deduction_snapshot(rule),
            extra=_preparer_context(actor, version.pk),
        )
    return rule


def update_deduction_rule(*, actor, rule, **changes) -> DeductionRule:
    require_family_authority(actor, rule.plan_version.configuration, action="update_deduction_rule")
    unknown = set(changes) - set(DEDUCTION_FIELDS)
    if unknown:
        raise TypeError(f"Unknown deduction fields: {sorted(unknown)}")
    with transaction.atomic():
        version = _lock_version(rule.plan_version)
        _require_kra_draft(version)
        rule = DeductionRule.objects.get(pk=rule.pk)
        current = {name: getattr(rule, name) for name in DEDUCTION_FIELDS}
        clean = _clean_deduction({**current, **changes}, version)
        old = _deduction_snapshot(rule)
        for name, value in clean.items():
            setattr(rule, name, value)
        rule.save()
        new = _deduction_snapshot(rule)
        changed = {k: v for k, v in new.items() if old[k] != v}
        if changed:
            _audit(
                "deduction_rule_updated",
                "kpi_deduction_rule",
                rule.pk,
                actor,
                old={k: old[k] for k in changed},
                new=changed,
                extra=_preparer_context(actor, version.pk),
            )
    return rule


def delete_deduction_rule(*, actor, rule) -> None:
    require_family_authority(actor, rule.plan_version.configuration, action="delete_deduction_rule")
    with transaction.atomic():
        version = _lock_version(rule.plan_version)
        _require_kra_draft(version)
        rule = DeductionRule.objects.get(pk=rule.pk)
        snapshot = _deduction_snapshot(rule)
        pk = rule.pk
        rule.delete()
        _audit(
            "deduction_rule_deleted",
            "kpi_deduction_rule",
            pk,
            actor,
            old=snapshot,
            extra=_preparer_context(actor, version.pk),
        )


# --- scoring rules and band schemes (shared versioned-config mechanics) ---------------------


def _versioned_snapshot(row) -> dict:
    return {
        "code": row.code,
        "version": row.version,
        "name": row.name,
        "status": row.status,
        "effective_from": _s(row.effective_from),
        "effective_to": _s(row.effective_to),
    }


def _rule_snapshot(rule) -> dict:
    return {
        **_versioned_snapshot(rule),
        "method": rule.method,
        "below_min_score_pct": _s(rule.below_min_score_pct),
        "steps": [
            [_s(s.min_achievement_pct), _s(s.score_pct)]
            for s in rule.steps.order_by("-min_achievement_pct")
        ],
    }


def _scheme_snapshot(scheme) -> dict:
    return {
        **_versioned_snapshot(scheme),
        "bands": [
            [b.name, _s(b.min_points), b.position] for b in scheme.bands.order_by("-min_points")
        ],
    }


def _clean_steps(steps) -> list[tuple[Decimal, Decimal]]:
    hundred = Decimal("100")
    clean, seen = [], set()
    for index, step in enumerate(steps or []):
        low = _decimal(
            step.get("min_achievement_pct"),
            f"steps.{index}.min_achievement_pct",
            low=Decimal("0"),
            high=hundred,
        )
        score = _decimal(
            step.get("score_pct"), f"steps.{index}.score_pct", low=Decimal("0"), high=hundred
        )
        if low is None or score is None:
            raise FieldValidationError(fields={f"steps.{index}": ["Give both values."]})
        if low in seen:
            raise FieldValidationError(
                fields={f"steps.{index}.min_achievement_pct": ["Each minimum must be unique."]}
            )
        seen.add(low)
        clean.append((low, score))
    return clean


def _clean_bands(bands) -> list[tuple[str, Decimal, int]]:
    clean, names, minimums = [], set(), set()
    for index, band in enumerate(bands or []):
        name = _text(band.get("name"), f"bands.{index}.name", max_length=60)
        low = _decimal(
            band.get("min_points"), f"bands.{index}.min_points", low=Decimal("0"), high=TOTAL_POINTS
        )
        if low is None:
            raise FieldValidationError(fields={f"bands.{index}.min_points": ["Required."]})
        if name.lower() in names or low in minimums:
            raise FieldValidationError(
                fields={f"bands.{index}": ["Band names and minimum points must be unique."]}
            )
        names.add(name.lower())
        minimums.add(low)
        position = band.get("position")
        clean.append((name, low, int(position) if position is not None else index + 1))
    return clean


def _next_version(model, code) -> int:
    latest = model.objects.select_for_update().filter(code=code).order_by("-version").first()
    return (latest.version + 1) if latest else 1


def _scoring_method(value) -> str:
    value = value or "STEPS"
    if value not in ("STEPS", "PROPORTIONAL"):
        raise FieldValidationError(fields={"method": ["Choose STEPS or PROPORTIONAL."]})
    return value


@_conflict_on_race  # Round 3 (G-26): on the create, as in the 18 Oct baseline
def create_scoring_rule(
    *,
    actor,
    code: str,
    name: str,
    effective_from: date,
    effective_to=None,
    below_min_score_pct=None,
    steps=(),
    method: str = "STEPS",
) -> ScoringRule:
    code = _code(code)
    name = _text(name, "name", max_length=120)
    below = _decimal(
        below_min_score_pct, "below_min_score_pct", low=Decimal("0"), high=Decimal("100")
    )
    clean_steps = _clean_steps(steps)
    _period(effective_from, effective_to)
    with transaction.atomic():
        rule = ScoringRule.objects.create(
            code=code,
            version=_next_version(ScoringRule, code),
            name=name,
            status=DRAFT,
            effective_from=effective_from,
            effective_to=effective_to,
            below_min_score_pct=below,
            created_by=actor,
            method=_scoring_method(method),
        )
        for low, score in clean_steps:
            ScoringRuleStep.objects.create(rule=rule, min_achievement_pct=low, score_pct=score)
        _audit(
            "scoring_rule_created",
            "kpi_scoring_rule",
            rule.pk,
            actor,
            new=_rule_snapshot(rule),
            extra=_preparer_context(actor),
        )
    return rule


def update_scoring_rule(*, actor, rule, steps=None, **changes) -> ScoringRule:
    require_shared_authority(actor, rule=rule, action="update_scoring_rule")
    with transaction.atomic():
        rule = ScoringRule.objects.select_for_update().get(pk=rule.pk)
        if rule.status != DRAFT:
            raise ConfigurationLocked()
        old = _rule_snapshot(rule)
        for name, value in changes.items():
            if name == "name":
                rule.name = _text(value, "name", max_length=120)
            elif name == "below_min_score_pct":
                rule.below_min_score_pct = _decimal(
                    value, name, low=Decimal("0"), high=Decimal("100")
                )
            elif name in ("effective_from", "effective_to"):
                setattr(rule, name, value)
            elif name == "method":
                rule.method = _scoring_method(value)
            else:
                raise TypeError(f"Unknown scoring rule field: {name}")
        _period(rule.effective_from, rule.effective_to)
        rule.save()
        if steps is not None:
            clean_steps = _clean_steps(steps)
            for step in rule.steps.all():
                step.delete()
            for low, score in clean_steps:
                ScoringRuleStep.objects.create(rule=rule, min_achievement_pct=low, score_pct=score)
        new = _rule_snapshot(rule)
        if new != old:
            _audit(
                "scoring_rule_updated",
                "kpi_scoring_rule",
                rule.pk,
                actor,
                old=old,
                new=new,
                extra=_preparer_context(actor),
            )
    return rule


@_conflict_on_race
def clone_scoring_rule(*, actor, rule) -> ScoringRule:
    require_shared_authority(actor, rule=rule, action="clone_scoring_rule")
    with transaction.atomic():
        source = ScoringRule.objects.select_for_update().get(pk=rule.pk)
        copy = ScoringRule.objects.create(
            code=source.code,
            version=_next_version(ScoringRule, source.code),
            name=source.name,
            status=DRAFT,
            effective_from=source.effective_from,
            effective_to=source.effective_to,
            below_min_score_pct=source.below_min_score_pct,
            created_by=actor,
            method=source.method,
        )
        for step in source.steps.all():
            ScoringRuleStep.objects.create(
                rule=copy, min_achievement_pct=step.min_achievement_pct, score_pct=step.score_pct
            )
        _audit(
            "scoring_rule_cloned",
            "kpi_scoring_rule",
            copy.pk,
            actor,
            new=_rule_snapshot(copy),
            extra=_preparer_context(actor, source_rule_id=source.pk),
        )
    return copy


def _activation_basics(row, model, kind: str) -> list[str]:
    problems = []
    if row.effective_from <= today():
        problems.append("The effective date must be in the future.")
    clash = _overlaps(
        model.objects.filter(code=row.code, status=ACTIVE).exclude(pk=row.pk),
        row.effective_from,
        row.effective_to,
    )
    for other in clash:
        problems.append(f"{kind} {other} is ACTIVE for part of this period; retire it first.")
    return problems


def activate_scoring_rule(*, actor, rule) -> ScoringRule:
    approval = _shared_approval(actor, rule=rule, action="activate_scoring_rule")
    with transaction.atomic():
        rule = ScoringRule.objects.select_for_update().get(pk=rule.pk)
        if rule.status != DRAFT:
            raise ConfigConflict("Only a draft scoring rule can be activated.")
        problems = _activation_basics(rule, ScoringRule, "Scoring rule")
        if rule.method != "PROPORTIONAL":
            if not rule.steps.exists():
                problems.append("Add the benchmark steps.")
            if rule.below_min_score_pct is None:
                problems.append("Set the score below the lowest step.")
        if problems:
            raise FieldValidationError(
                "This scoring rule cannot be activated yet.", fields={"activation": problems}
            )
        rule.status = ACTIVE
        rule.activated_by = actor
        rule.activated_at = timezone.now()
        rule.save(update_fields=["status", "activated_by", "activated_at"])
        _audit(
            "scoring_rule_activated",
            "kpi_scoring_rule",
            rule.pk,
            actor,
            old={"status": DRAFT},
            new=_rule_snapshot(rule),
            extra=_approval_context(approval),
        )
    return rule


def _retire(
    row, *, actor, last_day: date, reason: str, in_use, action: str, entity: str, approval=None
):
    reason = _text(reason, "reason")
    if row.status != ACTIVE:
        raise ConfigConflict("Only an active version can be retired.")
    if last_day < row.effective_from:
        raise FieldValidationError(fields={"last_day": ["Cannot end before it starts."]})
    if row.effective_to is not None and last_day > row.effective_to:
        raise FieldValidationError(
            fields={"last_day": ["Must be on or before the current last day."]}
        )
    users = [str(v) for v in in_use if v.effective_to is None or v.effective_to > last_day]
    if users:
        raise ConfigConflict(
            f"Active plans use it after that day: {', '.join(users)}. Retire them first."
        )
    old = {"status": row.status, "effective_to": _s(row.effective_to)}
    row.status = RETIRED
    row.effective_to = last_day
    row.retired_by = actor
    row.retired_at = timezone.now()
    row.retire_reason = reason
    row.save(update_fields=["status", "effective_to", "retired_by", "retired_at", "retire_reason"])
    _audit(
        action,
        entity,
        row.pk,
        actor,
        old=old,
        new={"status": RETIRED, "effective_to": last_day.isoformat(), "reason": reason},
        extra=_approval_context(approval),
    )
    return row


def retire_scoring_rule(*, actor, rule, last_day: date, reason: str) -> ScoringRule:
    approval = _shared_approval(
        actor, rule=rule, action="retire_scoring_rule", need_hr_preparation=False
    )
    with transaction.atomic():
        rule = ScoringRule.objects.select_for_update().get(pk=rule.pk)
        in_use = KPIWeightVersion.objects.filter(
            status=ACTIVE, weights__scoring_rule=rule
        ).distinct()
        return _retire(
            rule,
            actor=actor,
            last_day=last_day,
            reason=reason,
            in_use=in_use,
            action="scoring_rule_retired",
            entity="kpi_scoring_rule",
            approval=approval,
        )


@_conflict_on_race
def create_band_scheme(
    *,
    actor,
    code: str,
    name: str,
    effective_from: date,
    effective_to=None,
    bands=(),
) -> BandScheme:
    code = _code(code)
    name = _text(name, "name", max_length=120)
    clean_bands = _clean_bands(bands)
    _period(effective_from, effective_to)
    with transaction.atomic():
        scheme = BandScheme.objects.create(
            code=code,
            version=_next_version(BandScheme, code),
            name=name,
            status=DRAFT,
            effective_from=effective_from,
            effective_to=effective_to,
            created_by=actor,
        )
        for band_name, low, position in clean_bands:
            Band.objects.create(scheme=scheme, name=band_name, min_points=low, position=position)
        _audit(
            "band_scheme_created",
            "kpi_band_scheme",
            scheme.pk,
            actor,
            new=_scheme_snapshot(scheme),
            extra=_preparer_context(actor),
        )
    return scheme


def update_band_scheme(*, actor, scheme, bands=None, **changes) -> BandScheme:
    require_shared_authority(actor, scheme=scheme, action="update_band_scheme")
    with transaction.atomic():
        scheme = BandScheme.objects.select_for_update().get(pk=scheme.pk)
        if scheme.status != DRAFT:
            raise ConfigurationLocked()
        old = _scheme_snapshot(scheme)
        for name, value in changes.items():
            if name == "name":
                scheme.name = _text(value, "name", max_length=120)
            elif name in ("effective_from", "effective_to"):
                setattr(scheme, name, value)
            else:
                raise TypeError(f"Unknown band scheme field: {name}")
        _period(scheme.effective_from, scheme.effective_to)
        scheme.save()
        if bands is not None:
            clean_bands = _clean_bands(bands)
            in_use = DeductionRule.objects.filter(ceiling_band__scheme=scheme)
            if in_use.exists():
                raise ConfigConflict(
                    "Deduction rules use these bands as a ceiling; change those rules first."
                )
            for band in scheme.bands.all():
                band.delete()
            for band_name, low, position in clean_bands:
                Band.objects.create(
                    scheme=scheme, name=band_name, min_points=low, position=position
                )
        new = _scheme_snapshot(scheme)
        if new != old:
            _audit(
                "band_scheme_updated",
                "kpi_band_scheme",
                scheme.pk,
                actor,
                old=old,
                new=new,
                extra=_preparer_context(actor),
            )
    return scheme


@_conflict_on_race
def clone_band_scheme(*, actor, scheme) -> BandScheme:
    require_shared_authority(actor, scheme=scheme, action="clone_band_scheme")
    with transaction.atomic():
        source = BandScheme.objects.select_for_update().get(pk=scheme.pk)
        copy = BandScheme.objects.create(
            code=source.code,
            version=_next_version(BandScheme, source.code),
            name=source.name,
            status=DRAFT,
            effective_from=source.effective_from,
            effective_to=source.effective_to,
            created_by=actor,
        )
        for band in source.bands.all():
            Band.objects.create(
                scheme=copy, name=band.name, min_points=band.min_points, position=band.position
            )
        _audit(
            "band_scheme_cloned",
            "kpi_band_scheme",
            copy.pk,
            actor,
            new=_scheme_snapshot(copy),
            extra=_preparer_context(actor, source_scheme_id=source.pk),
        )
    return copy


def activate_band_scheme(*, actor, scheme) -> BandScheme:
    approval = _shared_approval(actor, scheme=scheme, action="activate_band_scheme")
    with transaction.atomic():
        scheme = BandScheme.objects.select_for_update().get(pk=scheme.pk)
        if scheme.status != DRAFT:
            raise ConfigConflict("Only a draft band scheme can be activated.")
        problems = _activation_basics(scheme, BandScheme, "Band scheme")
        if not scheme.bands.exists():
            problems.append("Add the bands.")
        elif not scheme.bands.filter(min_points=0).exists():
            problems.append("One band must start at 0 so that every total has a band.")
        if problems:
            raise FieldValidationError(
                "This band scheme cannot be activated yet.", fields={"activation": problems}
            )
        scheme.status = ACTIVE
        scheme.activated_by = actor
        scheme.activated_at = timezone.now()
        scheme.save(update_fields=["status", "activated_by", "activated_at"])
        _audit(
            "band_scheme_activated",
            "kpi_band_scheme",
            scheme.pk,
            actor,
            old={"status": DRAFT},
            new=_scheme_snapshot(scheme),
            extra=_approval_context(approval),
        )
    return scheme


def retire_band_scheme(*, actor, scheme, last_day: date, reason: str) -> BandScheme:
    approval = _shared_approval(
        actor, scheme=scheme, action="retire_band_scheme", need_hr_preparation=False
    )
    with transaction.atomic():
        scheme = BandScheme.objects.select_for_update().get(pk=scheme.pk)
        in_use = KPIWeightVersion.objects.filter(status=ACTIVE, band_scheme=scheme)
        return _retire(
            scheme,
            actor=actor,
            last_day=last_day,
            reason=reason,
            in_use=in_use,
            action="band_scheme_retired",
            entity="kpi_band_scheme",
            approval=approval,
        )


# --- plan defaults (department + system role) ----------------------------------------------


def system_role(name: str) -> Group:
    """The canonical system role: one of the four auth Groups (apps.accounts.roles)."""
    if name not in roles.ROLE_NAMES:
        raise FieldValidationError(fields={"role": [f"Use one of: {', '.join(roles.ROLE_NAMES)}."]})
    return Group.objects.get(name=name)


def _kra_family(configuration: str) -> str:
    configuration = _code(configuration, "configuration")
    models_in_family = set(
        KPIWeightVersion.objects.filter(configuration=configuration).values_list(
            "calculation_model", flat=True
        )
    )
    if not models_in_family:
        raise FieldValidationError(fields={"configuration": ["No KRA plan has this code."]})
    if models_in_family != {KRA}:
        raise FieldValidationError(
            fields={"configuration": ["A legacy configuration cannot be a plan default."]}
        )
    return configuration


def _default_snapshot(row) -> dict:
    return {
        "department_id": row.department_id,
        "role": row.role.name,
        "configuration": row.configuration,
        "effective_from": _s(row.effective_from),
        "effective_to": _s(row.effective_to),
    }


def _refuse_finalized_kra_months(department, role, start: date, end: date | None) -> None:
    finalized = _months_overlapping(
        MonthlyPerformance.objects.filter(
            status=PerformanceStatus.FINALIZED,
            calculation_model=KRA,
            department=department,
            role_name=role.name,
        ),
        start,
        end,
    )
    if finalized.exists():
        raise ConfigConflict("This would change months that are already finalized.")


@_conflict_on_race
def create_plan_default(
    *,
    actor,
    department,
    role: str,
    configuration: str,
    effective_from: date,
    effective_to=None,
) -> KPIPlanDefault:
    group = system_role(role)
    # No self-assignment: a default that would apply to the acting user (own department + one
    # of their roles) is set by another authorised user (checked before the other inputs).
    self_review.check_default(
        actor,
        department,
        group.name,
        "create_plan_default",
        entity_id=f"{getattr(department, 'pk', department)}:{group.name}",
    )
    configuration = _kra_family(configuration)
    admin_hr_default = _admin_can_manage_hr_plan_default(
        actor, department, group, configuration
    )
    if not admin_hr_default:
        require_department_authority(actor, department, action="create_plan_default")
        require_family_authority(actor, configuration, action="create_plan_default")
    if configuration == RM_KRA_FAMILY and getattr(department, "code", None) != RM_DEPARTMENT_CODE:
        _audit(
            "rm_plan_default_refused",
            "department",
            getattr(department, "pk", None),
            actor,
            new={"refused": True},
        )
        raise RmPlanDepartmentMismatch()
    _period(effective_from, effective_to)
    with transaction.atomic():
        current = KPIPlanDefault.objects.select_for_update().filter(
            department=department, role=group
        )
        if _overlaps(current, effective_from, effective_to).exists():
            raise ConfigConflict(
                "This department and role already have a plan default in this period."
            )
        _refuse_finalized_kra_months(department, group, effective_from, effective_to)
        row = KPIPlanDefault.objects.create(
            department=department,
            role=group,
            configuration=configuration,
            effective_from=effective_from,
            effective_to=effective_to,
            created_by=actor,
        )
        _audit(
            "default_created",
            "kpi_plan_default",
            row.pk,
            actor,
            new=_default_snapshot(row),
            extra={"admin_hr_default_scope": True} if admin_hr_default else None,
        )
    return row


def end_plan_default(*, actor, default, last_day: date) -> KPIPlanDefault:
    admin_hr_default = _admin_can_manage_hr_plan_default(
        actor, default.department_id, default.role, default.configuration
    )
    if not admin_hr_default:
        require_department_authority(actor, default.department_id, action="end_plan_default")
    self_review.check_default(
        actor, default.department_id, default.role.name, "end_plan_default", entity_id=default.pk
    )
    with transaction.atomic():
        row = KPIPlanDefault.objects.select_for_update().select_related("role").get(pk=default.pk)
        if last_day < row.effective_from:
            raise FieldValidationError(fields={"last_day": ["Cannot end before it starts."]})
        if row.effective_to is not None and last_day >= row.effective_to:
            raise ConfigConflict("This default already ends on or before that day.")
        _refuse_finalized_kra_months(row.department, row.role, last_day + ONE_DAY, row.effective_to)
        old = {"effective_to": _s(row.effective_to)}
        row.effective_to = last_day
        row.ended_by = actor
        row.ended_at = timezone.now()
        row.save(update_fields=["effective_to", "ended_by", "ended_at"])
        _audit(
            "default_ended",
            "kpi_plan_default",
            row.pk,
            actor,
            old=old,
            new={"effective_to": last_day.isoformat()},
            extra={"admin_hr_default_scope": True} if admin_hr_default else None,
        )
    return row


# --- employee overrides (EmployeeKPIAssignment with a reason) -------------------------------


def _refuse_finalized_employee_months(employee, start: date, end: date | None) -> None:
    finalized = _months_overlapping(
        MonthlyPerformance.objects.filter(employee=employee, status=PerformanceStatus.FINALIZED),
        start,
        end,
    )
    if finalized.exists():
        raise ConfigConflict("This would change months that are already finalized.")


def _refuse_reviewed_employee_months(employee, start: date, end: date | None) -> None:
    """29 Oct 2026: a target change never silently re-plans a month that is FINALIZED, UNDER
    REVIEW, or CALCULATED after its month end (closed): only a still-running (provisional) month
    and future months may change. HR returns or reopens a month through the audited workflow."""
    from .services import _period_window

    _refuse_finalized_employee_months(employee, start, end)
    rows = _months_overlapping(
        MonthlyPerformance.objects.filter(
            employee=employee,
            calculation_model=KRA,
            status__in=(PerformanceStatus.UNDER_REVIEW, PerformanceStatus.CALCULATED),
        ),
        start,
        end,
    )
    for row in rows:
        if row.status == PerformanceStatus.UNDER_REVIEW:
            raise ConfigConflict("This would change a month that is under review.")
        _, month_end = _period_window(row.period_start, row.period_end)
        if row.cutoff_at is not None and row.cutoff_at >= month_end:
            raise ConfigConflict(
                f"This would change {row.year}-{row.month:02d}, which is already calculated after "
                "its month end. Start the target from a later month."
            )


def _refuse_replanning_reviewed_months(version, last_day: date) -> None:
    """29 Oct 2026: retiring a KRA version never silently re-plans a month after `last_day` that
    is UNDER REVIEW or CALCULATED after its month end (a recalculation would use another plan,
    D9). Only still-running (provisional) months and future months may move to the next plan."""
    from .services import _period_window

    rows = MonthlyPerformance.objects.filter(
        weight_version=version,
        period_end__gt=last_day,
        status__in=(PerformanceStatus.UNDER_REVIEW, PerformanceStatus.CALCULATED),
    )
    for row in rows:
        if row.status == PerformanceStatus.UNDER_REVIEW:
            raise ConfigConflict(
                f"{row.year}-{row.month:02d} of this version is under review; retire it from a "
                "later day."
            )
        _, month_end = _period_window(row.period_start, row.period_end)
        if row.cutoff_at is not None and row.cutoff_at >= month_end:
            raise ConfigConflict(
                f"{row.year}-{row.month:02d} of this version is already calculated after its "
                "month end; retire it from a later day."
            )


@_conflict_on_race
def create_override(
    *,
    actor,
    employee,
    version,
    effective_from: date,
    effective_to=None,
    reason: str,
    rm_exception_reason: str = "",
) -> EmployeeKPIAssignment:
    """HR override: this ACTIVE version applies to the employee for the period, whatever the
    department + role default says. RM_KRA only goes to active RM-department employees unless
    an Admin-authorised exception reason is given (audited)."""
    require_department_authority(actor, employee.department_id, action="create_override")
    require_family_authority(actor, version.configuration, action="create_override")
    rm_exception = require_rm_plan_eligibility(
        actor, employee, version.configuration, exception_reason=rm_exception_reason
    )
    self_review.check(
        actor, employee, "create_override", entity_type="employee", entity_id=employee.pk
    )  # no self-assignment (checked first)
    reason = _text(reason, "reason")
    _period(effective_from, effective_to)
    with transaction.atomic():
        version = _lock_version(version)
        _require_kra(version)  # legacy versions keep their own (legacy) assignment service
        if version.status != ACTIVE:
            raise ConfigConflict("Only an active plan version can be assigned.")
        if effective_from < version.effective_from:
            raise FieldValidationError(
                fields={"effective_from": ["Cannot start before the version takes effect."]}
            )
        if version.effective_to is not None and (
            effective_to is None or effective_to > version.effective_to
        ):
            raise FieldValidationError(
                fields={"effective_to": ["Must end by the version's last day."]}
            )
        current = EmployeeKPIAssignment.objects.select_for_update().filter(employee=employee)
        if _overlaps(current, effective_from, effective_to).exists():
            raise ConfigConflict("The employee already has an override in this period.")
        _refuse_finalized_employee_months(employee, effective_from, effective_to)
        row = EmployeeKPIAssignment.objects.create(
            employee=employee,
            weight_version=version,
            effective_from=effective_from,
            effective_to=effective_to,
            assigned_by=actor,
            reason=reason,
        )
        _audit(
            "override_created",
            "employee",
            employee.pk,
            actor,
            new={
                "assignment_id": row.pk,
                "weight_version_id": version.pk,
                "effective_from": effective_from.isoformat(),
                "effective_to": _s(effective_to),
                "reason": reason,
                **({"rm_plan_exception": rm_exception_reason.strip()} if rm_exception else {}),
            },
        )
    return row


def end_override(*, actor, assignment, last_day: date, reason: str = "") -> EmployeeKPIAssignment:
    require_department_authority(actor, assignment.employee.department_id, action="end_override")
    # Round 3 (G-29): ending an override of an HR-restricted plan needs the same family
    # authority (Boss) as creating it.
    require_family_authority(actor, assignment.weight_version.configuration, action="end_override")
    self_review.check(
        actor,
        assignment.employee,
        "end_override",
        entity_type="employee",
        entity_id=assignment.employee_id,
    )  # no self-assignment
    with transaction.atomic():
        row = EmployeeKPIAssignment.objects.select_for_update().get(pk=assignment.pk)
        if last_day < row.effective_from:
            raise FieldValidationError(fields={"last_day": ["Cannot end before it starts."]})
        if row.effective_to is not None and last_day >= row.effective_to:
            raise ConfigConflict("This override already ends on or before that day.")
        _refuse_finalized_employee_months(row.employee, last_day + ONE_DAY, row.effective_to)
        old = {"effective_to": _s(row.effective_to)}
        row.effective_to = last_day
        row.save(update_fields=["effective_to"])
        _audit(
            "override_ended",
            "employee",
            row.employee_id,
            actor,
            old=old,
            new={"assignment_id": row.pk, "effective_to": last_day.isoformat()},
            extra={"reason": (reason or "").strip()} if (reason or "").strip() else None,
        )
    return row


# --- per-employee KPI target overrides (item G, approved 23 Oct 2026) -------------------------

MEASURED_LINE_SOURCES = (ComponentSource.METRIC, ComponentSource.MANUAL_ACTUAL)
MAX_TARGET = Decimal("99999999999999.9999")


def _measured_kpi_for_employee(employee, kpi, day: date) -> bool:
    """A target override is only meaningful for a KPI that is a MEASURED line (METRIC /
    MANUAL_ACTUAL) of a KRA plan that can apply to the employee: the plan resolved for them on
    the start day, or any KRA plan version of a family registered for their department."""
    from .models import KPIPlanFamily

    lines = KPIWeight.objects.filter(
        kpi=kpi,
        components__source_type__in=MEASURED_LINE_SOURCES,
        weight_version__calculation_model=CalculationModel.KRA_POINTS,
    )
    resolution = resolve_plan(employee, day)
    if resolution.version is not None and lines.filter(weight_version=resolution.version).exists():
        return True
    families = KPIPlanFamily.objects.filter(department_id=employee.department_id).values_list(
        "code", flat=True
    )
    return lines.filter(weight_version__configuration__in=list(families)).exists()


def audit_override_refusal(
    actor,
    attempted,
    reason_code,
    *,
    entity_type="employee",
    entity_id="",
    employee_id=None,
    target_override_id=None,
    end_request_id=None,
) -> None:
    """Release A: one audit row for a refused target-override action. Only ids and codes are
    recorded - never the request payload. Call it OUTSIDE any transaction that is about to roll
    back (the services raise a _Refusal inside and audit it after the rollback)."""
    new = {"attempted": attempted, "refused": True, "reason": reason_code}
    if target_override_id is not None:
        new["target_override_id"] = target_override_id
    if end_request_id is not None:
        new["end_request_id"] = end_request_id
    _audit(
        "target_override_refused",
        entity_type,
        entity_id,
        actor,
        new=new,
        extra={"employee_id": employee_id} if employee_id is not None else None,
    )


def _audit_refusal(actor, attempted, reason_code, *, override=None, end_request=None) -> None:
    if end_request is not None and override is None:
        override = end_request.override
    audit_override_refusal(
        actor,
        attempted,
        reason_code,
        entity_id=override.employee_id if override is not None else "",
        employee_id=override.employee_id if override is not None else None,
        target_override_id=override.pk if override is not None else None,
        end_request_id=end_request.pk if end_request is not None else None,
    )


def _bind_plan(employee, kpi, day: date):
    """Release A: the plan version a new override is set against, and the basis of that
    version's measured line - or (None, "") when no plan resolves for the employee on `day` or
    the resolved plan has no measured line for the KPI. Traceability only: the KRA engine still
    matches an override by employee and KPI."""
    version = resolve_plan(employee, day).version
    if version is None:
        return None, ""
    line = (
        KPIWeight.objects.filter(
            weight_version=version, kpi=kpi, components__source_type__in=MEASURED_LINE_SOURCES
        )
        .distinct()
        .first()
    )
    if line is None:
        return None, ""
    return version, line.target_basis


def _binding_drift(row) -> str:
    """ "" when the override is unbound (legacy-compatible) or its binding still holds; otherwise
    why it no longer does."""
    if row.plan_version_id is None:
        return ""
    line = (
        KPIWeight.objects.filter(
            weight_version_id=row.plan_version_id,
            kpi_id=row.kpi_id,
            components__source_type__in=MEASURED_LINE_SOURCES,
        )
        .distinct()
        .first()
    )
    if line is None:
        return (
            "The plan version this target was set against no longer has this KPI as a "
            "measured line. Propose the target again against the current plan."
        )
    if line.target_basis != row.bound_target_basis:
        return (
            f"The target basis of the plan line changed from {row.bound_target_basis} to "
            f"{line.target_basis} since this target was proposed. Propose it again."
        )
    return ""


@_conflict_on_race
def create_target_override(
    *, actor, employee, kpi, target_value, effective_from: date, effective_to=None, reason: str
) -> EmployeeTargetOverride:
    """Item G: this employee's own target for one KPI over a period, used by the KRA engine
    instead of the plan line's target (in the line's own basis). The shared plan and every
    other employee's target are unchanged. Same authority rules as plan overrides: HR-department
    employees need Boss, nobody sets their own target, and finalized months never change.

    29 Oct 2026: the override is PROPOSED here and takes effect only when an authorized person
    other than the proposer approves it (decide_target_override). Months that are finalized,
    under review or already calculated after their month end are never re-planned.

    Release A: the plan version resolved for the employee on `effective_from` and the basis of
    its measured line are recorded with the proposal (null / "" when none resolves); the
    overlap rule is also enforced by a database trigger (performance 0018)."""
    require_department_authority(actor, employee.department_id, action="create_target_override")
    self_review.check(
        actor, employee, "create_target_override", entity_type="employee", entity_id=employee.pk
    )  # no self-assignment (checked first)
    reason = _text(reason, "reason", max_length=1000)
    _period(effective_from, effective_to)
    if not employee.is_active:
        raise FieldValidationError(fields={"employee": ["This employee is not active."]})
    if not kpi.is_active:
        raise FieldValidationError(fields={"kpi": ["This KPI is not active."]})
    if target_value is None:
        raise FieldValidationError(fields={"target_value": ["This field is required."]})
    value = _decimal(target_value, "target_value", low=Decimal("0"), high=MAX_TARGET, places=4)
    percent_problems = _percent_target_problems(kpi, value)
    if percent_problems:
        raise FieldValidationError(fields={"target_value": percent_problems})
    if kpi.direction == "HIGHER" and value <= 0:
        raise FieldValidationError(
            fields={"target_value": ["A higher-is-better target must be greater than 0."]}
        )
    if not _measured_kpi_for_employee(employee, kpi, effective_from):
        raise FieldValidationError(
            fields={
                "kpi": [
                    "This KPI is not a measured line of a KRA plan for this employee's department."
                ]
            }
        )
    with transaction.atomic():
        employee.__class__.objects.select_for_update().get(pk=employee.pk)
        current = EmployeeTargetOverride.objects.select_for_update().filter(
            employee=employee,
            kpi=kpi,
            status__in=(TargetOverrideStatus.PROPOSED, TargetOverrideStatus.APPROVED),
        )
        if _overlaps(current, effective_from, effective_to).exists():
            raise ConfigConflict(
                "The employee already has a target override for this KPI in this period."
            )
        _refuse_reviewed_employee_months(employee, effective_from, effective_to)
        bound_version, bound_basis = _bind_plan(employee, kpi, effective_from)
        row = EmployeeTargetOverride.objects.create(
            employee=employee,
            kpi=kpi,
            target_value=value,
            effective_from=effective_from,
            effective_to=effective_to,
            reason=reason,
            created_by=actor,
            status=TargetOverrideStatus.PROPOSED,
            plan_version=bound_version,
            bound_target_basis=bound_basis,
        )
        _audit(
            "target_override_created",
            "employee",
            employee.pk,
            actor,
            new={
                "target_override_id": row.pk,
                "kpi": kpi.code,
                "target_value": str(value),
                "effective_from": effective_from.isoformat(),
                "effective_to": _s(effective_to),
                "reason": reason,
                "status": TargetOverrideStatus.PROPOSED,
                "plan_version_id": bound_version.pk if bound_version else None,
                "bound_target_basis": bound_basis,
                "binding": "BOUND" if bound_version else "UNBOUND",
            },
        )
    return row


def decide_target_override(
    *, actor, override, decision: str, note: str = ""
) -> EmployeeTargetOverride:
    """29 Oct 2026: approve or reject a PROPOSED employee target override. Only an authorized
    approver (performance.approve_kpi_config; for HR-department employees too, without any
    authority over their KRA months) who is neither the proposer nor the employee may decide; a
    rejection needs a note. Approval
    re-checks the overlap and that no finalized, under-review or closed calculated month would
    be re-planned. Audited; the row's decision is final (database guard).

    Release A: an approval also re-validates the plan binding (a bound override whose plan line
    or target basis no longer matches is refused; an unbound legacy override is approved as
    before and flagged UNBOUND in the audit), and every refusal here is audited."""
    if decision not in (TargetOverrideStatus.APPROVED, TargetOverrideStatus.REJECTED):
        raise FieldValidationError(fields={"decision": ["Choose APPROVED or REJECTED."]})
    if actor is None or not actor.has_perm(perms.APPROVE_KPI_CONFIG):
        _audit_refusal(
            actor, "decide_target_override", "missing_approval_permission", override=override
        )
        raise OverrideDecisionForbidden(
            "Only an Admin or Boss approver may decide a target override."
        )
    self_review.check_own(
        actor,
        override.employee,
        "decide_target_override",
        entity_type="employee",
        entity_id=override.employee_id,
    )
    note = (note or "").strip()
    if not note:  # 30 Oct 2026 (Release A): every decision is explained (database rule too)
        raise FieldValidationError(
            fields={
                "note": [
                    "Give the reason for rejecting."
                    if decision == TargetOverrideStatus.REJECTED
                    else "Give the reason for approving."
                ]
            }
        )
    try:
        with transaction.atomic():
            row = (
                EmployeeTargetOverride.objects.select_for_update()
                .select_related("employee", "kpi")
                .get(pk=override.pk)
            )
            if row.created_by_id == actor.pk:
                raise _Refusal(
                    "proposer_cannot_decide",
                    OverrideDecisionForbidden(
                        "The proposer cannot decide their own target override; another "
                        "authorized approver must."
                    ),
                    override=row,
                )
            if row.status != TargetOverrideStatus.PROPOSED:
                raise ConfigConflict("This target override has already been decided.")
            if decision == TargetOverrideStatus.APPROVED:
                others = (
                    EmployeeTargetOverride.objects.select_for_update()
                    .filter(
                        employee_id=row.employee_id,
                        kpi_id=row.kpi_id,
                        status=TargetOverrideStatus.APPROVED,
                    )
                    .exclude(pk=row.pk)
                )
                if _overlaps(others, row.effective_from, row.effective_to).exists():
                    raise ConfigConflict("An approved target override already covers this period.")
                _refuse_reviewed_employee_months(row.employee, row.effective_from, row.effective_to)
                drift = _binding_drift(row)
                if drift:
                    raise _Refusal("plan_binding_drift", ConfigConflict(drift), override=row)
            row.status = decision
            row.decided_by = actor
            row.decided_at = timezone.now()
            row.decision_note = note[:1000]
            row.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
            _audit(
                f"target_override_{decision.lower()}",
                "employee",
                row.employee_id,
                actor,
                old={"status": TargetOverrideStatus.PROPOSED},
                new={
                    "target_override_id": row.pk,
                    "kpi": row.kpi.code,
                    "target_value": str(row.target_value),
                    "status": decision,
                    "effective_from": row.effective_from.isoformat(),
                    "effective_to": _s(row.effective_to),
                    "note": note,
                    "plan_version_id": row.plan_version_id,
                    "bound_target_basis": row.bound_target_basis,
                    "binding": "BOUND" if row.plan_version_id else "UNBOUND",
                    "proposed_by": row.created_by_id,
                },
            )
    except _Refusal as refusal:
        _audit_refusal(actor, "decide_target_override", refusal.code, override=refusal.override)
        raise refusal.error from None
    return row


def end_target_override(
    *, actor, override, last_day: date, reason: str = ""
) -> EmployeeTargetOverride:
    """RETIRED (Release A). Ending an approved override is now a request that a DIFFERENT
    approver decides (request_target_override_end / decide_target_override_end). This direct
    path never changes anything any more."""
    raise TargetOverrideEndRetired()


def _check_end_day(row, last_day: date) -> None:
    if last_day < row.effective_from:
        raise FieldValidationError(fields={"last_day": ["Cannot end before it starts."]})
    if row.effective_to is not None and last_day >= row.effective_to:
        raise ConfigConflict("This target override already ends on or before that day.")


@_conflict_on_race
def request_target_override_end(
    *, actor, override, last_day: date, reason: str
) -> TargetOverrideEndRequest:
    """Release A: ask to end an APPROVED employee target override on `last_day`. Needs
    performance.configure_kpis (HR, Admin, Boss; Boss for an HR-department employee) and never
    for your own target. A mandatory reason is stored with the request; nothing changes until a
    different approver approves it (decide_target_override_end). One pending request per
    override. Months that are finalized, under review or calculated after their month end are
    never re-planned."""
    if actor is None or not actor.has_perm(perms.CONFIGURE_KPIS):
        _audit_refusal(
            actor, "request_target_override_end", "missing_configure_permission", override=override
        )
        raise OverrideEndForbidden(
            "Only a KPI configuration user may request the ending of a target override."
        )
    require_department_authority(
        actor, override.employee.department_id, action="request_target_override_end"
    )
    self_review.check(
        actor,
        override.employee,
        "request_target_override_end",
        entity_type="employee",
        entity_id=override.employee_id,
    )
    reason = _text(reason, "reason", max_length=1000)
    if last_day is None:
        raise FieldValidationError(fields={"last_day": ["This field is required."]})
    with transaction.atomic():
        row = (
            EmployeeTargetOverride.objects.select_for_update()
            .select_related("employee", "kpi")
            .get(pk=override.pk)
        )
        if row.status != TargetOverrideStatus.APPROVED:
            raise ConfigConflict(
                "Only an approved target override can be ended; a proposal is "
                "approved or rejected instead."
            )
        if row.ended_at is not None:
            raise ConfigConflict("This target override has already been ended.")
        _check_end_day(row, last_day)
        if TargetOverrideEndRequest.objects.filter(
            override=row, status=TargetOverrideEndRequestStatus.PROPOSED
        ).exists():
            raise ConfigConflict("This target override already has a pending end request.")
        _refuse_reviewed_employee_months(row.employee, last_day + ONE_DAY, row.effective_to)
        request = TargetOverrideEndRequest.objects.create(
            override=row, last_day=last_day, reason=reason, requested_by=actor
        )
        _audit(
            "target_override_end_requested",
            "employee",
            row.employee_id,
            actor,
            new={
                "target_override_id": row.pk,
                "end_request_id": request.pk,
                "kpi": row.kpi.code,
                "last_day": last_day.isoformat(),
                "current_effective_to": _s(row.effective_to),
                "reason": reason,
            },
        )
    return request


def decide_target_override_end(
    *, actor, end_request, decision: str, note: str = ""
) -> TargetOverrideEndRequest:
    """Release A: approve or reject a PENDING end request. Only an authorized approver
    (performance.approve_kpi_config; for an HR-department employee too, without any authority
    over their KRA months) who is neither the requester nor the employee may decide, with a
    mandatory note. Approval re-checks
    the dates and the reviewed-month protection under the row locks, then ends the override:
    effective_to = the requested last day, ended_at = the decision time, ended_by = this
    approver. A rejection leaves the override unchanged. A decision is final."""
    if decision not in (
        TargetOverrideEndRequestStatus.APPROVED,
        TargetOverrideEndRequestStatus.REJECTED,
    ):
        raise FieldValidationError(fields={"decision": ["Choose APPROVED or REJECTED."]})
    if actor is None or not actor.has_perm(perms.APPROVE_KPI_CONFIG):
        _audit_refusal(
            actor,
            "decide_target_override_end",
            "missing_approval_permission",
            end_request=end_request,
        )
        raise OverrideDecisionForbidden(
            "Only an Admin or Boss approver may decide the ending of a target override."
        )
    employee = end_request.override.employee
    self_review.check_own(
        actor, employee, "decide_target_override_end", entity_type="employee", entity_id=employee.pk
    )
    note = _text(note, "note", max_length=1000)
    try:
        with transaction.atomic():
            req = (
                TargetOverrideEndRequest.objects.select_for_update(of=("self",))
                .select_related("override")
                .get(pk=end_request.pk)
            )
            if req.requested_by_id == actor.pk:
                raise _Refusal(
                    "requester_cannot_decide",
                    OverrideDecisionForbidden(
                        "The requester cannot decide their own end request; another authorized "
                        "approver must."
                    ),
                    end_request=req,
                )
            if req.status != TargetOverrideEndRequestStatus.PROPOSED:
                raise ConfigConflict("This end request has already been decided or withdrawn.")
            row = (
                EmployeeTargetOverride.objects.select_for_update()
                .select_related("employee", "kpi")
                .get(pk=req.override_id)
            )
            now = timezone.now()
            if decision == TargetOverrideEndRequestStatus.APPROVED:
                if row.status != TargetOverrideStatus.APPROVED or row.ended_at is not None:
                    raise ConfigConflict("This target override has already been ended.")
                _check_end_day(row, req.last_day)
                _refuse_reviewed_employee_months(
                    row.employee, req.last_day + ONE_DAY, row.effective_to
                )
            req.status = decision
            req.decided_by = actor
            req.decided_at = now
            req.decision_note = note
            req.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
            if decision == TargetOverrideEndRequestStatus.APPROVED:
                old = {"effective_to": _s(row.effective_to)}
                row.effective_to = req.last_day
                row.ended_by = actor
                row.ended_at = now
                row.save(update_fields=["effective_to", "ended_by", "ended_at"])
                _audit(
                    "target_override_ended",
                    "employee",
                    row.employee_id,
                    actor,
                    old=old,
                    new={
                        "target_override_id": row.pk,
                        "effective_to": req.last_day.isoformat(),
                        "end_request_id": req.pk,
                    },
                    extra={"reason": req.reason, "requested_by": req.requested_by_id},
                )
            _audit(
                f"target_override_end_{decision.lower()}",
                "employee",
                row.employee_id,
                actor,
                old={"status": TargetOverrideEndRequestStatus.PROPOSED},
                new={
                    "target_override_id": row.pk,
                    "end_request_id": req.pk,
                    "status": decision,
                    "last_day": req.last_day.isoformat(),
                    "note": note,
                    "requested_by": req.requested_by_id,
                },
            )
    except _Refusal as refusal:
        _audit_refusal(
            actor, "decide_target_override_end", refusal.code, end_request=refusal.end_request
        )
        raise refusal.error from None
    return req


def withdraw_target_override_end(*, actor, end_request, reason: str) -> TargetOverrideEndRequest:
    """Release A: the ORIGINAL requester withdraws a still-PENDING end request, with a mandatory
    reason. The record is kept; the override is unchanged. Approved, rejected or already
    withdrawn requests cannot be withdrawn."""
    if actor is None or actor.pk != end_request.requested_by_id:
        _audit_refusal(
            actor, "withdraw_target_override_end", "not_the_requester", end_request=end_request
        )
        raise OverrideEndForbidden("Only the original requester can withdraw an end request.")
    reason = _text(reason, "reason", max_length=1000)
    with transaction.atomic():
        req = (
            TargetOverrideEndRequest.objects.select_for_update(of=("self",))
            .select_related("override")
            .get(pk=end_request.pk)
        )
        if req.status != TargetOverrideEndRequestStatus.PROPOSED:
            raise ConfigConflict("Only a pending end request can be withdrawn.")
        req.status = TargetOverrideEndRequestStatus.WITHDRAWN
        req.withdrawn_by = actor
        req.withdrawn_at = timezone.now()
        req.withdrawal_reason = reason
        req.save(update_fields=["status", "withdrawn_by", "withdrawn_at", "withdrawal_reason"])
        _audit(
            "target_override_end_withdrawn",
            "employee",
            req.override.employee_id,
            actor,
            old={"status": TargetOverrideEndRequestStatus.PROPOSED},
            new={
                "target_override_id": req.override_id,
                "end_request_id": req.pk,
                "status": req.status,
                "reason": reason,
            },
        )
    return req


# --- target history (read-only) ----------------------------------------------------------------

TARGET_HISTORY_FIELDS = (
    "target_value",
    "target_basis",
    "target_is_placeholder",
    "target_note",
    "weight",
)
TARGET_HISTORY_ACTIONS = ("line_created", "line_updated", "line_placeholder_cleared")


def _target_fields(value):
    if not isinstance(value, dict):
        return None
    return {k: v for k, v in value.items() if k in TARGET_HISTORY_FIELDS}


def target_history(configuration: str, kpi) -> dict:
    """29 Oct 2026, read-only: one KPI's target in every version of a plan family (status,
    effective dates, value, basis, placeholder, note) and the audited target changes of its lines
    (who, when, old / new, placeholder approval reference). Actor ids only."""
    from apps.audit.models import AuditLog

    versions, line_version = [], {}
    for version in KPIWeightVersion.objects.filter(configuration=configuration).order_by("version"):
        line = version.weights.filter(kpi=kpi).first()
        if line is not None:
            line_version[str(line.pk)] = version.version
        versions.append(
            {
                "version": version.version,
                "status": version.status,
                "effective_from": version.effective_from,
                "effective_to": version.effective_to,
                "activated_at": version.activated_at,
                "retired_at": version.retired_at,
                "in_plan": line is not None,
                "target_value": line.target_value if line else None,
                "target_basis": line.target_basis if line else "",
                "target_is_placeholder": line.target_is_placeholder if line else None,
                "target_note": line.target_note if line else "",
                "weight": line.weight if line else None,
            }
        )
    events = []
    rows = AuditLog.objects.filter(
        entity_type="kpi_plan_line",
        entity_id__in=list(line_version),
        action__in=[f"performance.config.{a}" for a in TARGET_HISTORY_ACTIONS],
    ).order_by("occurred_at", "id")
    for row in rows:
        old, new = _target_fields(row.old_value), _target_fields(row.new_value)
        action = row.action.rsplit(".", 1)[-1]
        if action == "line_updated" and not (old or new):
            continue  # a change of other line fields (name, position...)
        events.append(
            {
                "at": row.occurred_at,
                "actor": row.actor_user_id,
                "action": action,
                "version": line_version.get(row.entity_id),
                "old": old,
                "new": new,
                "approval_reference": (row.context or {}).get("placeholder_approval_reference", ""),
            }
        )
    counts = {status: 0 for status in TargetOverrideStatus.values}
    for status in EmployeeTargetOverride.objects.filter(kpi=kpi).values_list("status", flat=True):
        counts[status] += 1
    return {
        "configuration": configuration,
        "kpi": kpi.code,
        "unit": kpi.unit,
        "direction": kpi.direction,
        "versions": versions,
        "events": events,
        "overrides": counts,
    }


# --- plan resolution ---------------------------------------------------------------------------


class ResolutionState:
    RESOLVED = "RESOLVED"
    NO_PLAN = "NO_PLAN"
    AMBIGUOUS_ROLE = "AMBIGUOUS_ROLE"


@dataclass
class PlanResolution:
    state: str
    source: str | None = None  # OVERRIDE / DEFAULT
    reason: str = ""
    version: KPIWeightVersion | None = None
    override: EmployeeKPIAssignment | None = None
    default: KPIPlanDefault | None = None
    roles: list[str] = field(default_factory=list)
    matching_defaults: list[KPIPlanDefault] = field(default_factory=list)


def resolve_plan(employee, day: date) -> PlanResolution:
    """Which plan applies to the employee on the day, and why. Read-only."""
    login_roles = (
        sorted(employee.user.groups.values_list("name", flat=True)) if employee.user_id else []
    )
    override = (
        EmployeeKPIAssignment.objects.select_related("weight_version")
        .filter(employee=employee, effective_from__lte=day)
        .exclude(effective_to__lt=day)
        .first()
    )
    if override is not None:
        version = override.weight_version
        # A RETIRED version still applies within its own period (its last day included), so a
        # month that ended before the retirement date keeps its plan.
        if version.status in APPLYING and _covers(version, day):
            return PlanResolution(
                ResolutionState.RESOLVED,
                "OVERRIDE",
                "HR override.",
                version=version,
                override=override,
                roles=login_roles,
            )
        return PlanResolution(
            ResolutionState.NO_PLAN,
            "OVERRIDE",
            f"The HR override points at {version}, which does not apply on this day.",
            override=override,
            roles=login_roles,
        )
    if not employee.user_id:
        return PlanResolution(
            ResolutionState.NO_PLAN,
            None,
            "The employee has no login, so no system role; set an override.",
        )
    defaults = list(
        KPIPlanDefault.objects.select_related("role", "department")
        .filter(
            department_id=employee.department_id,
            role__name__in=login_roles,
            effective_from__lte=day,
        )
        .exclude(effective_to__lt=day)
        .order_by("role__name")
    )
    if not defaults:
        return PlanResolution(
            ResolutionState.NO_PLAN,
            None,
            "No plan default for this department and the employee's system role(s).",
            roles=login_roles,
        )
    if len(defaults) > 1:
        return PlanResolution(
            ResolutionState.AMBIGUOUS_ROLE,
            None,
            "Several of the employee's system roles have a plan default; HR must set an override.",
            roles=login_roles,
            matching_defaults=defaults,
        )
    default = defaults[0]
    # ACTIVE, or RETIRED but still within its own period (retirement sets its last day): a month
    # that ended before a plan change keeps its plan. Two versions covering the day are never
    # chosen between silently.
    covering = list(
        KPIWeightVersion.objects.filter(
            configuration=default.configuration,
            status__in=APPLYING,
            calculation_model=KRA,
            effective_from__lte=day,
        )
        .exclude(effective_to__lt=day)
        .order_by("version")
    )
    if not covering:
        return PlanResolution(
            ResolutionState.NO_PLAN,
            "DEFAULT",
            f"No ACTIVE version of {default.configuration} covers this day "
            "(and no retired version covered it).",
            default=default,
            roles=login_roles,
            matching_defaults=defaults,
        )
    if len(covering) > 1:
        names = ", ".join(f"{v} ({v.status.lower()})" for v in covering)
        return PlanResolution(
            ResolutionState.NO_PLAN,
            "DEFAULT",
            f"Several versions of {default.configuration} cover this day ({names}); their "
            "effective dates must be corrected before this day can be scored.",
            default=default,
            roles=login_roles,
            matching_defaults=defaults,
        )
    version = covering[0]
    return PlanResolution(
        ResolutionState.RESOLVED,
        "DEFAULT",
        "Department + system role default.",
        version=version,
        default=default,
        roles=login_roles,
        matching_defaults=defaults,
    )
