"""Leave Phase 4 services: submit, approve, reject, withdraw, revoke, day-end consumption,
escalation, reminders and the reminder setting.

Everything is OFF unless LEAVE_REQUESTS_ENABLED is true (the default is off). The Phase 3 ledger
(`ledger_services`) is the ONLY place a balance is posted: this module never writes a ledger entry
itself and never keeps a balance. No balance is reserved at submission; approval reserves every
charged day in ONE transaction (a failure on any day rolls everything back and the request stays
pending); the day-end sweep consumes a reserved day exactly once.

Lock order (documented, always the same): employee request lock `leave_req_emp:{employee}` (the
database trigger takes the identical text) -> request lock `leave_req:{request}` -> employee row ->
ledger buckets in ASCENDING leave-year order (the ledger services and its trigger take those).

Reviewer authority is checked here on the backend on every decision, with the EXPLICIT permission
(never the superuser flag), the applicant/reviewer independence and the applicant category.
"""

import functools
import hashlib
import logging
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts import roles
from apps.audit.services import record
from apps.core.errors import FieldValidationError
from apps.notifications.models import Notification, NotificationKind
from apps.performance.perms import HR_DEPARTMENT_CODE
from apps.realtime.events import publish_to_user

from . import ledger as lg
from . import ledger_services as lsvc
from . import perms, policy
from . import requests as rq
from . import services as base
from .errors import (
    LeaveNotFound,
    LeavePermissionDenied,
    LeaveRequestsDisabled,
    LeaveStateError,
    LedgerInsufficientBalance,
    RequestBalanceChanged,
    RequestBeyondLeavingDate,
    RequestDuplicate,
    RequestNothingToRevoke,
    RequestOverlap,
    RequestReviewerNotEligible,
    RequestSelfReview,
    RequestStale,
)
from .models import (
    EscalationStatus,
    LeaveEscalation,
    LeaveRequest,
    LeaveRequestDay,
    LeaveRequestEvent,
    LeaveRequestSettings,
    LeaveType,
)

logger = logging.getLogger(__name__)

REQUEST_ENTITY = "leave_request"
ESCALATION_ENTITY = "leave_escalation"
REFUSED = "leave.request_refused"
CLIENT_KEY_CONSTRAINT = "leave_req_client_key_uniq"
OVERLAP_TEXT = "leave_request_day_overlap"
EVENT_UPDATED = "leave.request_updated"
MAX_TEXT = 2000
# The existing system identity (seeded by recurring migration 0002 as an INACTIVE login-less
# user that only authors system-generated records; recurring.generator.SCHEDULER_EMAIL). The
# automatic day-end consumption is authored by it, never by the human who approved the leave.
SYSTEM_ACTOR_EMAIL = "scheduler@cfs.system"


# --- the module switch and small helpers ---


def enabled() -> bool:
    """LEAVE_REQUESTS_ENABLED, failing CLOSED: only a real True switches the module on."""
    return getattr(settings, "LEAVE_REQUESTS_ENABLED", False) is True


def require_enabled() -> None:
    if not enabled():
        raise LeaveRequestsDisabled()


def _perm_parts(code: str) -> tuple[str, str]:
    app, _, name = code.partition(".")
    return app, name


def holds(user, code: str) -> bool:
    """The user holds the permission through a group or directly. The superuser flag is NOT
    honoured here: reviewer and request authority must be explicitly granted."""
    if user is None or not getattr(user, "is_active", False) or not user.pk:
        return False
    app, name = _perm_parts(code)
    return (
        user.groups.filter(
            permissions__codename=name, permissions__content_type__app_label=app
        ).exists()
        or user.user_permissions.filter(codename=name, content_type__app_label=app).exists()
    )


def users_holding(code: str):
    """Active users who hold the permission (explicitly, through a group or directly)."""
    app, name = _perm_parts(code)
    user_model = get_user_model()
    condition = Q(
        groups__permissions__codename=name, groups__permissions__content_type__app_label=app
    ) | Q(user_permissions__codename=name, user_permissions__content_type__app_label=app)
    return user_model.objects.filter(is_active=True).filter(condition).distinct()


def _text(value, field: str, message: str, *, required=True, limit=MAX_TEXT) -> str:
    value = (value or "").strip() if isinstance(value, str) else ""
    if required and not value:
        raise FieldValidationError(fields={field: [message]})
    if len(value) > limit:
        raise FieldValidationError(fields={field: [f"Use at most {limit} characters."]})
    return value


def _group_names(user) -> set:
    if user is None:
        return set()
    return set(user.groups.values_list("name", flat=True))


def _hr_department(employee) -> bool:
    department = getattr(employee, "department", None) if employee is not None else None
    return department is not None and department.code == HR_DEPARTMENT_CODE


def category_for_employee(employee):
    """(category, flags) of an applicant: Boss > Admin > HR > Regular. HR when the department
    code is HR OR the explicit HR role is held; a disagreement is flagged, never ignored."""
    names = _group_names(employee.user)
    return rq.category_of(
        is_boss=roles.BOSS in names,
        is_admin=roles.ADMIN in names,
        hr_group=roles.HR in names,
        hr_department=_hr_department(employee),
    )


def category_for_user(user):
    names = _group_names(user)
    employee = getattr(user, "employee", None)
    return rq.category_of(
        is_boss=roles.BOSS in names,
        is_admin=roles.ADMIN in names,
        hr_group=roles.HR in names,
        hr_department=_hr_department(employee),
    )


def system_actor():
    """The system identity that authors automatic postings. It is never created here: if it is
    missing the automatic posting fails visibly (the job reports an error) instead of being
    attributed to a person."""
    user = get_user_model().objects.filter(email=SYSTEM_ACTOR_EMAIL).first()
    if user is None:
        raise RuntimeError(
            f"The system identity {SYSTEM_ACTOR_EMAIL} does not exist, so automatic leave "
            "consumption cannot be recorded truthfully."
        )
    return user


def _own_employee(actor):
    employee = getattr(actor, "employee", None)
    if employee is None or not employee.is_active:
        raise LeavePermissionDenied()
    return employee


def _snapshot(row: LeaveRequest) -> dict:
    return {
        "request": row.pk,
        "employee": row.employee_id,
        "leave_type": row.leave_type_id,
        "status": row.status,
        "version": row.version,
        "first_date": row.first_date.isoformat(),
        "last_date": row.last_date.isoformat(),
        "total_days": str(row.total_days),
        "charged_days": str(row.charged_days),
        "notice_class": row.notice_class,
        "applicant_category": row.applicant_category,
        "decided_by": row.decided_by_id,
    }


def _event(
    row, event_type, *, actor=None, from_status="", to_status="", reason="", detail=None, key=""
):
    """One append-only event; with a key it is written once per request (idempotent)."""
    values = {
        "event_type": event_type,
        "from_status": from_status,
        "to_status": to_status,
        "actor": actor,
        "reason": reason,
        "detail": detail or {},
    }
    if key:
        return LeaveRequestEvent.objects.get_or_create(request=row, event_key=key, defaults=values)[
            0
        ]
    return LeaveRequestEvent.objects.create(request=row, event_key="", **values)


def _refusing(attempted: str):
    """Write one audit row of its own after a refused decision (it rolled the rest back)."""

    def decorate(fn):
        @functools.wraps(fn)
        def wrapper(*, actor, **kwargs):
            try:
                return fn(actor=actor, **kwargs)
            except (LeavePermissionDenied, RequestSelfReview, RequestReviewerNotEligible) as error:
                if actor is not None and getattr(actor, "is_authenticated", False):
                    record(
                        action=REFUSED,
                        entity_type=REQUEST_ENTITY,
                        entity_id=kwargs.get("request_id") or "",
                        actor=actor,
                        new={"attempted": attempted, "refused": True, "reason": error.code},
                    )
                raise

        return wrapper

    return decorate


# --- in-app notifications (never email) ---


def _signal(user_ids, request_id) -> None:
    """Queue one ids-only realtime signal per user for AFTER the commit; never raises."""
    for user_id in sorted(set(user_ids)):
        transaction.on_commit(lambda uid=user_id: _publish(uid, request_id))


def _publish(user_id, request_id) -> None:
    try:
        publish_to_user(user_id, EVENT_UPDATED, {"request": request_id})
    except Exception:  # the committed change stands; polling is the fallback
        logger.warning("Leave request realtime signal was not published.", exc_info=True)


def _notify(users, kind, title, body, request, key_of) -> int:
    """Write one in-app notification per user inside the caller's transaction (so a rolled-back
    decision notifies nobody), deduplicated by a unique key. Returns how many were NEW."""
    users = [u for u in users if u is not None and u.is_active]
    keys = {u.pk: key_of(u) for u in users}
    if not users:
        return 0
    before = set(
        Notification.objects.filter(dedup_key__in=keys.values()).values_list("dedup_key", flat=True)
    )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=u,
                kind=kind,
                title=title[:200],
                body=body,
                dedup_key=keys[u.pk],
                leave_request=request,
            )
            for u in users
        ],
        ignore_conflicts=True,
    )
    fresh = [u.pk for u in users if keys[u.pk] not in before]
    _signal(fresh, request.pk)
    return len(fresh)


def _who(row) -> str:
    return row.employee.full_name


def _span(row) -> str:
    first, last = row.first_date.isoformat(), row.last_date.isoformat()
    return first if first == last else f"{first} to {last}"


# --- reviewers and escalation ---


def _required_category(row) -> str:
    """The stricter of the stored and the CURRENT applicant category (a role change after
    submission can raise the review required, never lower it)."""
    current, _ = category_for_employee(row.employee)
    return rq.stricter(row.applicant_category, current)


def reviewer_problem_for(row, user, *, category=None):
    category = category or _required_category(row)
    needed = f"leave.{rq.REVIEW_PERMISSION[category]}"
    reviewer_category, _ = category_for_user(user)
    return rq.reviewer_problem(
        applicant_category=category,
        applicant_user_id=row.employee.user_id,
        reviewer_user_id=user.pk,
        reviewer_category=reviewer_category,
        holds_permission=holds(user, needed),
        reviewer_active=user.is_active and _employee_active(user),
    )


def _employee_active(user) -> bool:
    employee = getattr(user, "employee", None)
    return employee is None or employee.is_active


def eligible_reviewers(row) -> list:
    """Every active user who may review this request right now."""
    category = _required_category(row)
    needed = f"leave.{rq.REVIEW_PERMISSION[category]}"
    return [
        user
        for user in users_holding(needed)
        if reviewer_problem_for(row, user, category=category) is None
    ]


def _authorise_reviewer(row, actor) -> None:
    """Backend authority for a decision. Order: independence, permission, eligibility."""
    if row.employee.user_id is not None and actor.pk == row.employee.user_id:
        raise RequestSelfReview()
    category = _required_category(row)
    if not holds(actor, f"leave.{rq.REVIEW_PERMISSION[category]}"):
        raise LeavePermissionDenied()
    if reviewer_problem_for(row, actor, category=category) is not None:
        raise RequestReviewerNotEligible()


def designated_escalation_holders(row=None) -> list:
    """The users who hold the escalation-viewing permission (nobody is designated by this code)."""
    holders = list(users_holding(perms.VIEW_ESCALATIONS))
    if row is not None:
        holders = [u for u in holders if u.pk != row.employee.user_id]
    return holders


def open_escalation(row, now, *, actor=None) -> LeaveEscalation | None:
    """Record that a pending request has no eligible reviewer (once while one stays open)."""
    if LeaveEscalation.objects.filter(request=row, status=EscalationStatus.OPEN).exists():
        return None
    escalation = LeaveEscalation.objects.create(request=row, opened_at=now)
    _event(
        row,
        rq.EVENT_ESCALATED,
        actor=actor,
        detail={"escalation": escalation.pk, "reason": escalation.reason_code},
    )
    record(
        action="leave.escalation_opened",
        entity_type=ESCALATION_ENTITY,
        entity_id=escalation.pk,
        actor=actor,
        new={"request": row.pk, "reason": escalation.reason_code},
    )
    holders = designated_escalation_holders(row)
    _notify(
        holders,
        NotificationKind.LEAVE_ESCALATE,
        f"Leave request {row.pk} has no eligible reviewer",
        f"{_who(row)}'s {row.leave_type.code} request for {_span(row)} cannot be reviewed because "
        "no eligible reviewer is configured. Resolving this does not approve the request.",
        row,
        lambda u: f"leave:{row.pk}:esc:{escalation.pk}:{u.pk}",
    )
    return escalation


def _close_escalations(row, now, resolution, *, actor=None, note="") -> int:
    closed = 0
    for escalation in LeaveEscalation.objects.select_for_update().filter(
        request=row, status=EscalationStatus.OPEN
    ):
        escalation.status = EscalationStatus.RESOLVED
        escalation.resolved_at = now
        escalation.resolved_by = actor
        escalation.resolution = resolution
        escalation.resolution_note = note
        escalation.save()
        _event(
            row,
            rq.EVENT_ESCALATION_RESOLVED,
            actor=actor,
            reason=note,
            detail={"escalation": escalation.pk, "resolution": resolution},
        )
        closed += 1
    return closed


def _alert_reviewers(row, reviewers, *, again=False) -> int:
    flag = {"SHORT_NOTICE": "Short-notice", "RETROSPECTIVE": "Retrospective"}.get(row.notice_class)
    head = f"{flag} leave request" if flag else "Leave request"
    beyond = rq.beyond_leaving_date([row.last_date], row.employee.date_of_leaving)
    warning = (
        " WARNING: a requested date is after the employee's last working day, so this request "
        "cannot be approved; the employee must withdraw it and submit a valid one."
        if beyond
        else ""
    )
    return _notify(
        reviewers,
        NotificationKind.LEAVE_REQUEST,
        f"{head} awaiting your review: {_who(row)}",
        f"{_who(row)} asks for {row.leave_type.code} leave, {_span(row)} "
        f"({row.total_days} day(s)). "
        f"Class: {row.get_notice_class_display()}.{warning}",
        row,
        lambda u: f"leave:{row.pk}:review:{u.pk}",
    )


@transaction.atomic
def resolve_escalation(*, actor, escalation_id, note) -> LeaveEscalation:
    """Record an escalation as resolved. This never approves, rejects or changes the request and
    gives the resolver no review authority. If the request is still pending with no eligible
    reviewer, the daily sweep opens a new escalation."""
    require_enabled()
    if not holds(actor, perms.RESOLVE_ESCALATIONS):
        raise LeavePermissionDenied()
    note = _text(note, "note", "Say what was done to resolve this.")
    escalation = (
        LeaveEscalation.objects.select_for_update(of=("self",))
        .select_related("request", "request__employee")
        .filter(pk=escalation_id)
        .first()
    )
    if escalation is None:
        raise LeaveNotFound()
    if escalation.request.employee.user_id == actor.pk:
        raise RequestSelfReview()
    if escalation.status != EscalationStatus.OPEN:
        raise LeaveStateError("This escalation is already resolved.")
    now = timezone.now()
    escalation.status = EscalationStatus.RESOLVED
    escalation.resolved_by = actor
    escalation.resolved_at = now
    escalation.resolution = "MANUAL"
    escalation.resolution_note = note
    escalation.save()
    _event(
        escalation.request,
        rq.EVENT_ESCALATION_RESOLVED,
        actor=actor,
        reason=note,
        detail={"escalation": escalation.pk, "resolution": "MANUAL"},
    )
    record(
        action="leave.escalation_resolved",
        entity_type=ESCALATION_ENTITY,
        entity_id=escalation.pk,
        actor=actor,
        new={"request": escalation.request_id, "resolution": "MANUAL", "note": note},
    )
    return escalation


def sweep_escalations(now=None) -> dict:
    """Daily/frequent, idempotent: pending requests without an eligible reviewer get (or keep) one
    open escalation; one that now has an eligible reviewer is closed and the reviewers alerted."""
    if not enabled():
        return {"disabled": True}
    now = now or timezone.now()
    opened = closed = alerted = 0
    for row_id in list(
        LeaveRequest.objects.filter(status=rq.SUBMITTED).order_by("id").values_list("id", flat=True)
    ):
        with transaction.atomic():
            base._advisory_lock(f"leave_req:{row_id}")
            row = (
                LeaveRequest.objects.select_for_update(of=("self",))
                .select_related("employee", "employee__user", "employee__department", "leave_type")
                .get(pk=row_id)
            )
            if row.status != rq.SUBMITTED:
                continue
            reviewers = eligible_reviewers(row)
            if not reviewers:
                opened += 1 if open_escalation(row, now) is not None else 0
            else:
                closed += _close_escalations(row, now, "AUTO_REVIEWER_AVAILABLE")
                alerted += _alert_reviewers(row, reviewers)
    return {"opened": opened, "closed": closed, "alerted": alerted}


# --- submission ---


def _iso(value, field):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    parsed = base._date(value, field)
    if parsed is None:
        raise FieldValidationError(fields={field: ["Give a date."]})
    return parsed


def _pairs_from(days) -> list:
    pairs = []
    for item in days or []:
        slot = item.get("slot") or rq.FULL
        pairs.append((_iso(item.get("date"), "days"), slot))
    return pairs


@contextmanager
def _rules():
    """Turn a rule refusal into the project's field validation error (stable code, field)."""
    try:
        yield
    except rq.RequestRuleError as error:
        raise FieldValidationError(
            error.message, code=error.code, fields={error.field: [error.message]}
        ) from error


def _same_submission(existing: LeaveRequest, leave_type, pairs, reason, evidence) -> bool:
    stored = sorted((d.leave_date, d.slot) for d in existing.days.all())
    return (
        existing.leave_type_id == leave_type.pk
        and stored == sorted(pairs)
        and existing.reason == reason
        and existing.evidence == evidence
    )


def _balance_check(employee, leave_type, plans) -> None:
    """Advisory (nothing is reserved): a paid request needs an actual CREDIT in the ledger and
    enough available balance in each leave-year bucket. Verified entitlement or read-time monthly
    accrual alone is not a usable balance."""
    if not leave_type.generates_balance:
        return
    need: dict = {}
    for plan in plans:
        if plan.charge > 0:
            need[plan.year_start] = need.get(plan.year_start, Decimal("0")) + plan.charge
    for year_start, amount in sorted(need.items()):
        balance = lsvc.balance_of(employee.pk, leave_type.pk, year_start)
        if balance.credited <= 0:
            raise FieldValidationError(
                "No leave balance has been credited to the ledger yet.",
                code="leave_no_ledger_credit",
                fields={
                    "leave_type": [
                        f"There is no posted {leave_type.code} balance for the leave year starting "
                        f"{year_start.isoformat()}. A verified entitlement must be credited to the "
                        "ledger first (monthly accrual cannot be used yet)."
                    ]
                },
            )
        if balance.available < amount:
            raise LedgerInsufficientBalance(
                f"Only {balance.available} day(s) of {leave_type.code} are available in the leave "
                f"year starting {year_start.isoformat()}; {amount} were asked for."
            )


def _plan_days(employee, leave_type, pairs, today, facts):
    """Validate every requested date and build its plan: calendar class (must be eligible), the
    policy of THAT leave date, the leave-year bucket and the days it charges."""
    plans, policies = [], {}
    for day, slot in pairs:
        kind = facts.classify(day)
        rq.check_eligible_kind(day, kind)
        resolution = base.resolve_policy(leave_type.code, day)
        if not resolution.configured:
            raise FieldValidationError(
                resolution.message,
                code="leave_policy_not_configured",
                fields={"days": [f"{day.isoformat()}: {resolution.message}"]},
            )
        year = base.resolve_year(day)
        if not year.configured:
            raise FieldValidationError(
                year.message,
                code="leave_year_not_configured",
                fields={"days": [f"{day.isoformat()}: {year.message}"]},
            )
        try:
            first, last = rq.bucket_of(year.version, day)
        except lg.LedgerError as error:
            raise FieldValidationError(error.message, fields={"days": [error.message]}) from error
        policy_row = resolution.version
        charge = rq.charged_days(
            generates_balance=leave_type.generates_balance,
            kind=kind,
            special_setting=policy_row.special_working_day_consumption,
            days=rq.slot_days(slot),
        )
        policies[day] = policy_row
        plans.append(rq.DayPlan(day, slot, rq.slot_days(slot), kind, charge, first, last))
    return plans, policies


def submit_request(
    *, actor, leave_type_code, days, client_key, reason="", evidence="", now=None
) -> LeaveRequest:
    """Submit a leave request for the signed-in employee. Reserves nothing."""
    require_enabled()
    if actor is None or not getattr(actor, "is_authenticated", False):
        raise LeavePermissionDenied()
    if not holds(actor, perms.SUBMIT_REQUEST):
        record(
            action=REFUSED,
            entity_type=REQUEST_ENTITY,
            entity_id="",
            actor=actor,
            new={"attempted": "submit", "refused": True, "permission": perms.SUBMIT_REQUEST},
        )
        raise LeavePermissionDenied()
    employee = _own_employee(actor)
    now = now or timezone.now()
    today = rq.ist_date(now)
    client_key = _text(client_key, "client_key", "Give the request key.", limit=64)
    reason = _text(reason, "reason", "", required=False)
    evidence = _text(evidence, "evidence", "", required=False, limit=300)
    leave_type = LeaveType.objects.filter(code=leave_type_code, is_active=True).first()
    if leave_type is None:
        raise FieldValidationError(fields={"leave_type": ["Choose a leave type."]})
    with _rules():
        pairs = rq.normalise_days(_pairs_from(days))
        dates = sorted({d for d, _ in pairs})
        if (dates[-1] - dates[0]).days + 1 > 400:
            raise rq.RequestRuleError(
                "days", "The dates of one request span at most 400 days.", "leave_span"
            )
        if rq.submission_after_leaving(today, employee.date_of_leaving):
            raise rq.RequestRuleError(
                "days",
                "The last working day has passed, so no new leave request can be submitted.",
                "leave_submission_after_leaving",
            )
        problem = rq.employment_problem(dates, employee.date_of_joining)
        if problem is not None:
            raise rq.RequestRuleError("days", problem[0], problem[1])

    existing = (
        LeaveRequest.objects.filter(employee=employee, client_key=client_key)
        .prefetch_related("days")
        .first()
    )
    if existing is not None:
        if _same_submission(existing, leave_type, pairs, reason, evidence):
            return existing
        raise RequestDuplicate()

    # the notice settings come from the policy in force on the SUBMISSION date (G6)
    notice = base.resolve_policy(leave_type.code, today)
    if not notice.configured:
        raise FieldValidationError(
            notice.message,
            code="leave_policy_not_configured",
            fields={"leave_type": [notice.message]},
        )
    notice_row = notice.version
    with _rules():
        notice_class = rq.classify_notice(
            today, dates, notice_row.notice_days, notice_row.emergency_window_days
        )
        if rq.reason_needed(notice_class) and not reason:
            raise rq.RequestRuleError(
                "reason",
                "A short-notice or retrospective request must say why.",
                "leave_reason_required",
            )
    try:
        facts = base.load_calendar_facts()
    except Exception as error:  # no company calendar configured
        raise FieldValidationError(
            "The company calendar is not configured.",
            code="leave_calendar_missing",
            fields={"days": ["The company calendar is not configured."]},
        ) from error
    with _rules():
        plans, policies = _plan_days(employee, leave_type, pairs, today, facts)
    _balance_check(employee, leave_type, plans)
    category, flags = category_for_employee(employee)
    total = sum((p.days for p in plans), Decimal("0"))
    charged = sum((p.charge for p in plans), Decimal("0"))

    try:
        with transaction.atomic():
            base._advisory_lock(f"leave_req_emp:{employee.pk}")
            # the same submission may have been saved while this one waited for the lock
            earlier = LeaveRequest.objects.filter(employee=employee, client_key=client_key).first()
            if earlier is not None:
                if _same_submission(earlier, leave_type, pairs, reason, evidence):
                    return earlier
                raise RequestDuplicate()
            clash = _overlap_with_existing(employee, plans)
            if clash:
                raise RequestOverlap()
            row = LeaveRequest.objects.create(
                employee=employee,
                leave_type=leave_type,
                status=rq.SUBMITTED,
                client_key=client_key,
                reason=reason,
                evidence=evidence,
                first_date=dates[0],
                last_date=dates[-1],
                total_days=total,
                charged_days=charged,
                notice_class=notice_class,
                applicant_category=category,
                category_flags=flags,
                notice_policy_version=notice_row,
                notice_policy_digest=notice_row.params_digest,
                notice_settings={
                    "notice_days": notice_row.notice_days,
                    "emergency_window_days": notice_row.emergency_window_days,
                    "policy_version": notice_row.version,
                    "resolved_on": today.isoformat(),
                },
                submitted_by=actor,
                submitted_at=now,
            )
            snapshot = base._calendar_snapshot(facts, dates[0], dates[-1], actor)
            for plan in plans:
                policy_row = policies[plan.leave_date]
                LeaveRequestDay.objects.create(
                    request=row,
                    employee=employee,
                    leave_date=plan.leave_date,
                    slot=plan.slot,
                    days=plan.days,
                    day_kind=plan.kind,
                    charge_days=plan.charge,
                    year_start=plan.year_start,
                    year_end=plan.year_end,
                    policy_version=policy_row,
                    policy_digest=policy_row.params_digest,
                    policy_settings=policy.policy_payload(policy_row, leave_type.code),
                    calendar_snapshot=snapshot,
                    status=rq.REQUESTED,
                )
            _event(
                row,
                rq.EVENT_SUBMITTED,
                actor=actor,
                to_status=rq.SUBMITTED,
                reason=reason,
                detail={"notice_class": notice_class, "category": category, "days": str(total)},
            )
            if rq.beyond_leaving_date(dates, employee.date_of_leaving):
                _event(
                    row,
                    rq.EVENT_LEAVING_FLAG,
                    actor=actor,
                    detail={"date_of_leaving": employee.date_of_leaving.isoformat()},
                )
            if "hr_source_mismatch" in flags or "admin_in_hr_department" in flags:
                _event(row, rq.EVENT_CATEGORY_MISMATCH, actor=actor, detail={"flags": flags})
            record(
                action="leave.request_submitted",
                entity_type=REQUEST_ENTITY,
                entity_id=row.pk,
                actor=actor,
                new=_snapshot(row),
            )
            row = LeaveRequest.objects.select_related(
                "employee", "employee__user", "employee__department", "leave_type"
            ).get(pk=row.pk)
            _notify(
                [actor],
                NotificationKind.LEAVE_REQUEST,
                f"Your leave request {row.pk} was submitted",
                f"{row.leave_type.code}, {_span(row)} ({row.total_days} day(s)). "
                f"It is waiting for review.",
                row,
                lambda u: f"leave:{row.pk}:submitted:{u.pk}",
            )
            reviewers = eligible_reviewers(row)
            if reviewers:
                _alert_reviewers(row, reviewers)
            else:
                open_escalation(row, now, actor=None)
    except IntegrityError as error:
        name = base._violated_constraint(error)
        if name == CLIENT_KEY_CONSTRAINT:
            winner = LeaveRequest.objects.filter(employee=employee, client_key=client_key).first()
            if winner is not None and _same_submission(winner, leave_type, pairs, reason, evidence):
                return winner
            raise RequestDuplicate() from error
        if OVERLAP_TEXT in str(error):
            raise RequestOverlap() from error
        raise
    return row


def _overlap_with_existing(employee, plans) -> bool:
    dates = [p.leave_date for p in plans]
    held = LeaveRequestDay.objects.filter(
        employee=employee, leave_date__in=dates, status__in=rq.OCCUPYING
    ).values_list("leave_date", "slot")
    by_date: dict = {}
    for day, slot in held:
        by_date.setdefault(day, []).append(slot)
    return any(
        rq.slots_conflict(plan.slot, other)
        for plan in plans
        for other in by_date.get(plan.leave_date, [])
    )


# --- locking and decisions ---


def _lock(request_id) -> LeaveRequest:
    base._advisory_lock(f"leave_req:{request_id}")
    row = (
        LeaveRequest.objects.select_for_update(of=("self",))
        .select_related("employee", "employee__user", "employee__department", "leave_type")
        .filter(pk=request_id)
        .first()
    )
    if row is None:
        raise LeaveNotFound()
    return row


def _check_version(row, version) -> None:
    if version is not None and row.version != version:
        raise RequestStale()


def _days_of(row) -> list:
    return list(row.days.select_for_update().order_by("leave_date", "slot", "id"))


def _lock_buckets(row, days) -> None:
    """Ledger buckets are locked in ASCENDING leave-year order, so two multi-year postings can
    never wait on each other."""
    for year_start in sorted({d.year_start for d in days if d.charge_days > 0}):
        base._advisory_lock(lsvc.bucket_key(row.employee_id, row.leave_type_id, year_start))


def _consume_day(day, row, *, actor, now, automatic=False) -> None:
    """RESERVED -> TAKEN for one ended day: consume its reservation (once) and record it."""
    if day.charge_days > 0:
        entry = lsvc.consume(
            actor=actor,
            reservation_id=day.reserve_entry_id,
            days=day.charge_days,
            source_id=row.pk,
            idempotency_key=rq.ledger_key(row.pk, day.pk, "consume"),
        )
        day.consume_entry = entry
    day.status = rq.TAKEN
    day.taken_at = now
    day.save()
    _event(
        row,
        rq.EVENT_DAY_TAKEN,
        actor=None if automatic else actor,
        detail={
            "day": day.pk,
            "date": day.leave_date.isoformat(),
            "slot": day.slot,
            "consume_entry": day.consume_entry_id,
            "automatic": automatic,
        },
        key=f"taken:{day.pk}",
    )


def _finish_status(row, days, *, actor, now, event_type=None, reason="", detail=None) -> None:
    """Set the request status the days imply (APPROVED, PARTIALLY_REVOKED, REVOKED, COMPLETED)."""
    previous = row.status
    new = rq.derive_status([d.status for d in days])
    row.status = new
    row.version += 1
    row.save()
    if event_type:
        _event(
            row,
            event_type,
            actor=actor,
            from_status=previous,
            to_status=new,
            reason=reason,
            detail=detail,
        )
    if new == rq.COMPLETED and previous != rq.COMPLETED:
        _event(row, rq.EVENT_COMPLETED, actor=None, from_status=previous, to_status=new)


@_refusing("approve")
def approve_request(*, actor, request_id, version=None, note="", now=None) -> LeaveRequest:
    """Approve: recheck the authoritative balance and reserve EVERY charged day through the Phase 3
    ledger, in one transaction with the status change. Past dates are reserved and consumed at
    once. If any day fails nothing is kept and the request stays SUBMITTED."""
    require_enabled()
    note = _text(note, "note", "", required=False)
    now = now or timezone.now()
    with transaction.atomic():
        row = _lock(request_id)
        if row.status != rq.SUBMITTED:
            raise LeaveStateError("Only a submitted request can be approved.")
        _check_version(row, version)
        _authorise_reviewer(row, actor)
        employee = type(row.employee).objects.select_for_update().get(pk=row.employee_id)
        days = _days_of(row)
        if rq.beyond_leaving_date([d.leave_date for d in days], employee.date_of_leaving):
            raise RequestBeyondLeavingDate()
        _lock_buckets(row, days)
        entries = []
        try:
            for day in days:
                if day.charge_days > 0:
                    reserve = lsvc.reserve(
                        actor=actor,
                        employee_id=row.employee_id,
                        leave_type_code=row.leave_type.code,
                        leave_date=day.leave_date,
                        days=day.charge_days,
                        source_id=row.pk,
                        idempotency_key=rq.ledger_key(row.pk, day.pk, "reserve"),
                    )
                    day.reserve_entry = reserve
                    entries.append(reserve.pk)
                day.status = rq.RESERVED
                day.save()
                if rq.day_ended(day.leave_date, now):
                    _consume_day(day, row, actor=actor, now=now)
                    if day.consume_entry_id:
                        entries.append(day.consume_entry_id)
        except LedgerInsufficientBalance as error:
            raise RequestBalanceChanged() from error
        row.decided_by = actor
        row.decided_at = now
        row.reviewer_note = note
        _finish_status(
            row,
            days,
            actor=actor,
            now=now,
            event_type=rq.EVENT_APPROVED,
            reason=note,
            detail={"ledger_entries": entries},
        )
        _close_escalations(row, now, "AUTO_DECIDED", actor=None)
        record(
            action="leave.request_approved",
            entity_type=REQUEST_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old={"status": rq.SUBMITTED},
            new={**_snapshot(row), "ledger_entries": entries},
        )
        _notify(
            [row.employee.user],
            NotificationKind.LEAVE_DECISION,
            f"Your leave request {row.pk} was approved",
            f"{row.leave_type.code}, {_span(row)} ({row.total_days} day(s)).",
            row,
            lambda u: f"leave:{row.pk}:approved:{u.pk}",
        )
    return row


@_refusing("reject")
def reject_request(*, actor, request_id, reason, version=None, note="", now=None) -> LeaveRequest:
    require_enabled()
    reason = _text(reason, "reason", "Give the reason for rejecting this request.")
    note = _text(note, "note", "", required=False)
    now = now or timezone.now()
    with transaction.atomic():
        row = _lock(request_id)
        if row.status != rq.SUBMITTED:
            raise LeaveStateError("Only a submitted request can be rejected.")
        _check_version(row, version)
        _authorise_reviewer(row, actor)
        for day in _days_of(row):
            day.status = rq.DAY_REJECTED
            day.save()
        row.status = rq.REJECTED
        row.decided_by = actor
        row.decided_at = now
        row.decision_reason = reason
        row.reviewer_note = note
        row.version += 1
        row.save()
        _event(
            row,
            rq.EVENT_REJECTED,
            actor=actor,
            from_status=rq.SUBMITTED,
            to_status=rq.REJECTED,
            reason=reason,
        )
        _close_escalations(row, now, "AUTO_DECIDED")
        record(
            action="leave.request_rejected",
            entity_type=REQUEST_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old={"status": rq.SUBMITTED},
            new={**_snapshot(row), "reason": reason},
        )
        _notify(
            [row.employee.user],
            NotificationKind.LEAVE_DECISION,
            f"Your leave request {row.pk} was rejected",
            f"{row.leave_type.code}, {_span(row)}. Reason: {reason}",
            row,
            lambda u: f"leave:{row.pk}:rejected:{u.pk}",
        )
    return row


def withdraw_request(*, actor, request_id, version=None, now=None) -> LeaveRequest:
    """The employee withdraws their OWN submitted request. Nothing was reserved."""
    require_enabled()
    now = now or timezone.now()
    with transaction.atomic():
        row = _lock(request_id)
        if actor is None or row.employee.user_id != actor.pk:
            raise LeaveNotFound()  # never reveal another employee's request
        if row.status != rq.SUBMITTED:
            raise LeaveStateError("Only a submitted request can be withdrawn.")
        _check_version(row, version)
        for day in _days_of(row):
            day.status = rq.DAY_WITHDRAWN
            day.save()
        row.status = rq.WITHDRAWN
        row.withdrawn_at = now
        row.version += 1
        row.save()
        _event(
            row,
            rq.EVENT_WITHDRAWN,
            actor=actor,
            from_status=rq.SUBMITTED,
            to_status=rq.WITHDRAWN,
        )
        _close_escalations(row, now, "AUTO_DECIDED")
        record(
            action="leave.request_withdrawn",
            entity_type=REQUEST_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old={"status": rq.SUBMITTED},
            new=_snapshot(row),
        )
    return row


@_refusing("revoke")
def revoke_days(
    *, actor, request_id, reason, evidence, day_ids=None, version=None, now=None
) -> LeaveRequest:
    """Revoke approved, UNTAKEN days (all of them, or the chosen ones). Each revoked day's
    reservation is released through the ledger; taken days are never touched."""
    require_enabled()
    reason = _text(reason, "reason", "Give the reason for revoking this leave.")
    evidence = _text(evidence, "evidence", "Give the supporting evidence or reference.", limit=300)
    now = now or timezone.now()
    with transaction.atomic():
        row = _lock(request_id)
        if not holds(actor, perms.REVOKE_REQUEST):
            raise LeavePermissionDenied()
        if row.employee.user_id == actor.pk:
            raise RequestSelfReview()
        if row.status not in (rq.APPROVED, rq.PARTIALLY_REVOKED):
            raise LeaveStateError("Only approved leave can be revoked.")
        _check_version(row, version)
        days = _days_of(row)
        chosen = set(day_ids) if day_ids else None
        if chosen is not None and not chosen <= {d.pk for d in days}:
            raise FieldValidationError(fields={"days": ["Choose days of this request."]})
        targets = [
            d
            for d in days
            if (chosen is None or d.pk in chosen) and rq.revocable(d.status, d.leave_date, now)
        ]
        if chosen is not None and len(targets) != len(chosen):
            raise FieldValidationError(
                "Some chosen days cannot be revoked.",
                code="leave_day_not_revocable",
                fields={"days": ["Only approved days that have not been taken can be revoked."]},
            )
        if not targets:
            raise RequestNothingToRevoke()
        _lock_buckets(row, targets)
        released = []
        for day in targets:
            if day.charge_days > 0:
                entry = lsvc.release(
                    actor=actor,
                    reservation_id=day.reserve_entry_id,
                    days=day.charge_days,
                    source_id=row.pk,
                    idempotency_key=rq.ledger_key(row.pk, day.pk, "release"),
                )
                day.release_entry = entry
                released.append(entry.pk)
            day.status = rq.RELEASED
            day.released_by = actor
            day.released_at = now
            day.release_reason = reason
            day.release_evidence = evidence
            day.save()
        previous = row.status
        derived = rq.derive_status([d.status for d in days])
        event_type = rq.EVENT_REVOKED if derived == rq.REVOKED else rq.EVENT_PARTIALLY_REVOKED
        _finish_status(
            row,
            days,
            actor=actor,
            now=now,
            event_type=event_type,
            reason=reason,
            detail={"days": [d.pk for d in targets], "release_entries": released},
        )
        record(
            action="leave.request_revoked",
            entity_type=REQUEST_ENTITY,
            entity_id=row.pk,
            actor=actor,
            old={"status": previous},
            new={**_snapshot(row), "days": [d.pk for d in targets], "release_entries": released},
            extra={"evidence": evidence},
        )
        revoke_tag = hashlib.sha1(
            "-".join(str(d.pk) for d in targets).encode(), usedforsecurity=False
        ).hexdigest()[:16]
        _notify(
            [row.employee.user],
            NotificationKind.LEAVE_DECISION,
            f"Approved leave on request {row.pk} was revoked",
            f"{len(targets)} day(s) of {row.leave_type.code}, {_span(row)}, were revoked. "
            f"Reason: {reason}",
            row,
            lambda u: f"leave:{row.pk}:revoked:{revoke_tag}:{u.pk}",
        )
    return row


# --- the day-end sweep ---


def consume_request_days(request_id, now=None) -> int:
    """Consume every ended, still-reserved day of one request (idempotent). Returns how many."""
    now = now or timezone.now()
    taken = 0
    with transaction.atomic():
        row = _lock(request_id)
        if row.status not in (rq.APPROVED, rq.PARTIALLY_REVOKED):
            return 0
        days = _days_of(row)
        due = [d for d in days if d.status == rq.RESERVED and rq.day_ended(d.leave_date, now)]
        if not due:
            return 0
        _lock_buckets(row, due)
        author = system_actor()  # an automatic posting is the system's, not the approver's
        for day in due:
            _consume_day(day, row, actor=author, now=now, automatic=True)
            taken += 1
        derived = rq.derive_status([d.status for d in days])
        if derived != row.status:
            _finish_status(row, days, actor=None, now=now)
        record(
            action="leave.request_days_taken",
            entity_type=REQUEST_ENTITY,
            entity_id=row.pk,
            actor=None,
            use_request_user=False,
            new={"request": row.pk, "days": [d.pk for d in due], "status": row.status},
        )
    return taken


def consume_ended_days(now=None) -> dict:
    """The day-end consumption sweep with catch-up: every reserved day whose IST day has ended is
    consumed exactly once, whenever the sweep runs. A failing request is logged and retried at the
    next run; it never blocks the others."""
    if not enabled():
        return {"disabled": True}
    now = now or timezone.now()
    today = rq.ist_date(now)
    request_ids = list(
        LeaveRequestDay.objects.filter(status=rq.RESERVED, leave_date__lt=today)
        .order_by("request_id")
        .values_list("request_id", flat=True)
        .distinct()
    )
    days = failed = 0
    for request_id in request_ids:
        try:
            days += consume_request_days(request_id, now)
        except Exception:
            failed += 1
            logger.exception("Leave day-end consumption failed for request %s", request_id)
    return {"requests": len(request_ids), "days": days, "error": failed}


# --- reminders and the reminder calendar ---


def reminder_mode() -> str:
    row = LeaveRequestSettings.objects.filter(pk=1).first()
    return row.reminder_mode if row is not None else rq.ALL_DAYS


@transaction.atomic
def set_reminder_mode(*, actor, mode) -> LeaveRequestSettings:
    require_enabled()
    if not holds(actor, perms.CONFIGURE_REMINDERS):
        record(
            action=REFUSED,
            entity_type="leave_request_settings",
            entity_id=1,
            actor=actor,
            new={"attempted": "set_reminder_mode", "refused": True},
        )
        raise LeavePermissionDenied()
    if mode not in rq.REMINDER_MODES:
        raise FieldValidationError(fields={"reminder_mode": ["Use ALL_DAYS or WORKING_DAYS."]})
    LeaveRequestSettings.objects.get_or_create(pk=1)
    row = LeaveRequestSettings.objects.select_for_update().get(pk=1)
    old = row.reminder_mode
    row.reminder_mode = mode
    row.updated_by = actor
    row.save()
    record(
        action="leave.reminder_mode_changed",
        entity_type="leave_request_settings",
        entity_id=1,
        actor=actor,
        old={"reminder_mode": old},
        new={"reminder_mode": mode},
    )
    return row


def send_reminders(now=None) -> dict:
    """One in-app reminder per pending request, per recipient, per IST day, at or after 10:00 IST
    on a day the configured reminder calendar allows. Idempotent: the unique key makes a retry or a
    second run write nothing new. A resolved or withdrawn request is never reminded."""
    if not enabled():
        return {"disabled": True}
    now = now or timezone.now()
    today = rq.ist_date(now)
    mode = reminder_mode()
    working = True
    if mode == rq.WORKING_DAYS:
        try:
            working = base.load_calendar_facts().is_working_day(today)
        except Exception:
            logger.warning("Leave reminders: the company calendar is not configured.")
            return {"due": False, "calendar_missing": True}
    if not rq.reminder_due(now, mode, working):
        return {"due": False, "mode": mode}
    sent = pending = 0
    for row_id in list(
        LeaveRequest.objects.filter(status=rq.SUBMITTED).order_by("id").values_list("id", flat=True)
    ):
        with transaction.atomic():
            row = (
                LeaveRequest.objects.select_related(
                    "employee", "employee__user", "employee__department", "leave_type"
                )
                .filter(pk=row_id, status=rq.SUBMITTED)
                .first()
            )
            if row is None:
                continue
            pending += 1
            recipients = eligible_reviewers(row) or designated_escalation_holders(row)
            sent += _notify(
                recipients,
                NotificationKind.LEAVE_REMINDER,
                f"Leave request {row.pk} is still pending: {_who(row)}",
                f"{row.leave_type.code}, {_span(row)}. Please review it.",
                row,
                lambda u, row=row: rq.reminder_key(row.pk, today, u.pk),
            )
            _event(
                row,
                rq.EVENT_REMINDER,
                detail={"date": today.isoformat()},
                key=rq.event_key_reminder(today),
            )
    return {"due": True, "mode": mode, "pending": pending, "sent": sent}


# --- reads for the API ---


def my_requests(user):
    employee = getattr(user, "employee", None)
    if employee is None:
        return LeaveRequest.objects.none()
    return LeaveRequest.objects.filter(employee=employee).select_related("leave_type")


def reviewable_requests(user, *, limit=500) -> list:
    """Submitted requests THIS user may review now (the queue of an authorised reviewer)."""
    categories = []
    if holds(user, perms.REVIEW_REQUEST):
        categories.append(rq.REGULAR)
    if holds(user, perms.REVIEW_HR_REQUEST):
        categories.append(rq.HR)
    if holds(user, perms.REVIEW_ADMIN_BOSS_REQUEST):
        categories += [rq.ADMIN, rq.BOSS]
    if not categories:
        return []
    rows = (
        LeaveRequest.objects.filter(status=rq.SUBMITTED, applicant_category__in=categories)
        .select_related("employee", "employee__user", "employee__department", "leave_type")
        .order_by("submitted_at", "id")[:limit]
    )
    return [r for r in rows if reviewer_problem_for(r, user) is None]


def all_requests_for_viewer(user):
    """The read-only queue of everyone holding view_leave_requests."""
    if not holds(user, perms.VIEW_REQUESTS):
        return LeaveRequest.objects.none()
    return LeaveRequest.objects.select_related("employee", "leave_type")
