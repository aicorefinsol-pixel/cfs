"""Insurance renewal management (3 Nov 2026): one renewal case per policy TERM.

Finalised rules (master prompt, implemented exactly):
- Workflow start: 30 days before the term's expiry date (IST) the scheduler opens ONE case for the
  term, assigns it to the policy's responsible employee at that moment, creates one task
  (Insurance department, category "Insurance renewal") and notifies the assignee. That assignment
  notification is also the 30-day reminder, so no second notification is sent that day.
- Reminders: 60 (advance notice, to the policy's responsible employee), 30, 15, 7, 1 and 0 days
  before expiry (to the case assignee). Ledger RenewalReminder(term, milestone) is unique, so a
  milestone is never sent twice. Missed runs are recovered: only the LATEST reached milestone is
  sent, earlier ones are recorded as SKIPPED.
- No responsible employee (or one who is inactive or has no Insurance access): the case is opened
  unassigned and every Insurance Manager is notified to assign it.
- Outcomes are always manual, with a reason: DECLINED / LOST (assignee or manager),
  NOT_APPLICABLE (manager only, excluded from KPIs). RENEWED only through renew_policy (which
  records the new term), CANCELLED only through the policy's cancel action.
- Overdue is a flag (overdue_at, set once by the scheduler; is_overdue live), never a status.
- Assigned-only (owner decision, Nov 2026): a user sees and changes only the cases in their scope
  (apps.insurance.scope.cases): the assignee, or the employee responsible for the policy or its
  client. Only the assignee, an Insurance Manager (inside the same scope) or the owner of a case
  nobody is assigned to changes a case. No team-wide view.

Lock order everywhere: policy row, then case row, then task row.
"""

from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Exists, Min, OuterRef, Q
from django.utils import timezone

from apps.accounts import roles
from apps.audit.services import record
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST, to_ist
from apps.notifications.models import Notification, NotificationKind

from . import renewal_dates, scope
from .access import INSURANCE_DEPARTMENT_CODE, has_insurance_access, is_insurance_manager
from .errors import (
    InsuranceAccessDenied,
    InsuranceRecordVersionConflict,
    InsuranceStateConflict,
    RenewalCaseNotFound,
    RenewalFollowUpNotFound,
)
from .models import (
    ClientResponse,
    InsurancePolicy,
    InsurancePolicyEvent,
    RenewalCase,
    RenewalCaseEvent,
    RenewalCaseStatus,
    RenewalFollowUp,
    RenewalFollowUpStatus,
    RenewalReminder,
)
from .ownership import refuse_verifier_self_ownership
from .premium import parse_premium

S = RenewalCaseStatus
CASE_START_DAYS = 30
MILESTONES = (60, 30, 15, 7, 1, 0)
ADVANCE_MILESTONE = 60
# Recovery windows for missed scheduler runs (documented, see the report):
CASE_CATCH_UP_DAYS = 90  # open a missed case for a term that expired up to 90 days ago
REMINDER_GRACE_DAYS = 7  # send a missed reminder up to 7 days after expiry
OPEN = (S.PENDING, S.CONTACTED, S.QUOTATION_SENT, S.AWAITING_CLIENT)
CLOSED = (S.RENEWED, S.DECLINED, S.LOST, S.NOT_APPLICABLE, S.CANCELLED)
EXCLUDED = (S.NOT_APPLICABLE, S.CANCELLED)  # the only statuses outside the KPI denominator
MANUAL_OUTCOMES = (S.DECLINED, S.LOST, S.NOT_APPLICABLE)
# Progress between open statuses (validated here; RENEWED / closed outcomes have own actions).
TRANSITIONS = {
    S.PENDING: {S.CONTACTED, S.QUOTATION_SENT, S.AWAITING_CLIENT},
    S.CONTACTED: {S.QUOTATION_SENT, S.AWAITING_CLIENT},
    S.QUOTATION_SENT: {S.CONTACTED, S.AWAITING_CLIENT},
    S.AWAITING_CLIENT: {S.CONTACTED, S.QUOTATION_SENT},
}
TASK_CATEGORY_CODE = "INSURANCE_RENEWAL"
MAX_TEXT = 2000
ENTITY = "insurance_renewal_case"
_LIVE_POLICY = (InsurancePolicy.Status.ACTIVE, InsurancePolicy.Status.LAPSED)


# --- access ---------------------------------------------------------------------------------


def is_renewal_manager(user) -> bool:
    """Exact Insurance access AND the Insurance Manager role carrying manage_renewals (see
    apps.insurance.access.is_insurance_manager). It never widens what the manager may see."""
    return is_insurance_manager(user)


def _require_access(actor) -> None:
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()


def _require_manager(actor) -> None:
    if not is_renewal_manager(actor):
        raise InsuranceAccessDenied("Only an Insurance Manager can do this.")


def _is_assignee(actor, case) -> bool:
    return case.assigned_to_id is not None and case.assigned_to.user_id == actor.pk


def _owns_unassigned(actor, case) -> bool:
    """A case nobody is assigned to may be worked by the employee responsible for its policy or
    client (they can already see it)."""
    if case.assigned_to_id is not None:
        return False
    me = scope.acting_employee(actor)
    return me is not None and (
        case.policy.responsible_employee_id == me.pk
        or case.policy.client.responsible_employee_id == me.pk
    )


def can_work(actor, case) -> bool:
    return _is_assignee(actor, case) or is_renewal_manager(actor) or _owns_unassigned(actor, case)


def _require_work(actor, case) -> None:
    if not can_work(actor, case):
        raise InsuranceAccessDenied(
            "Only the employee assigned to this renewal or an Insurance Manager can change it."
        )


def assignee_problem(employee) -> str | None:
    """Why an employee cannot own a renewal case (None = can)."""
    if employee is None:
        return "No responsible employee on the policy."
    if not employee.is_active:
        return "The responsible employee is inactive."
    user = employee.user
    if user is None or not user.is_active or not has_insurance_access(user):
        return "The responsible employee has no Insurance access."
    return None


def renewal_managers():
    from apps.accounts.models import User

    app_label, codename = roles.PERM_MANAGE_INSURANCE_RENEWALS.split(".")
    users = User.objects.filter(
        is_active=True,
        groups__name=roles.INSURANCE_MANAGER,
        groups__permissions__content_type__app_label=app_label,
        groups__permissions__codename=codename,
    ).distinct()
    return [u for u in users if has_insurance_access(u)]


# --- shared helpers -------------------------------------------------------------------------


def _today(now=None):
    return to_ist(now or timezone.now()).date()


def _text(raw, field, *, required=False, max_len=MAX_TEXT) -> str:
    text = "" if raw is None else str(raw).strip()
    if required and not text:
        raise FieldValidationError(fields={field: ["This field is required."]})
    if len(text) > max_len:
        raise FieldValidationError(fields={field: [f"At most {max_len} characters."]})
    return text


def _date(raw, field, *, required=False):
    from datetime import date

    if raw in (None, ""):
        if required:
            raise FieldValidationError(fields={field: ["This field is required."]})
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    try:
        return date.fromisoformat(str(raw).strip())
    except ValueError:
        raise FieldValidationError(fields={field: ["Use the format YYYY-MM-DD."]}) from None


def _amount(raw, field):
    try:
        return parse_premium(raw)
    except FieldValidationError as exc:
        raise FieldValidationError(
            fields={field: exc.fields.get("estimated_premium", [])}
        ) from None


def _employee_ref(employee):
    return None if employee is None else {"id": employee.pk, "name": employee.full_name}


def _values(case) -> dict:
    return {
        "status": case.status,
        "assigned_to": _employee_ref(case.assigned_to),
        "client_response": case.client_response,
        "quotation_amount": None if case.quotation_amount is None else str(case.quotation_amount),
        "next_follow_up_on": case.next_follow_up_on.isoformat() if case.next_follow_up_on else None,
        "remarks": case.remarks,
    }


def _diff(before: dict, after: dict) -> dict:
    return {k: {"old": before[k], "new": after[k]} for k in after if before[k] != after[k]}


def _event(case, event_type, actor, changes=None, *, fields=None) -> RenewalCaseEvent:
    """Append-only case history (with values) + a general audit row (field names only)."""
    event = RenewalCaseEvent.objects.create(
        case=case, event_type=event_type, actor=actor, changes=changes or {}
    )
    record(
        action=f"insurance.renewal_{event_type.lower()}",
        entity_type=ENTITY,
        entity_id=case.pk,
        actor=actor,
        new={"fields": sorted(fields)} if fields else None,
        extra={"policy_id": case.policy_id, "term_id": case.term_id, "event_id": event.pk},
    )
    return event


def _save(case, fields) -> None:
    case.version += 1
    case.save(update_fields=[*fields, "version", "updated_at"])


def _lock_case(actor, case_id, version=None):
    """Policy row first, then the case row (the order renew_policy and the scheduler use). Only a
    case in the caller's scope; any other id is a plain 404."""
    policy_id = scope.cases(actor).filter(pk=case_id).values_list("policy_id", flat=True).first()
    if policy_id is None:
        raise RenewalCaseNotFound()
    InsurancePolicy.objects.select_for_update(of=("self",)).filter(pk=policy_id).first()
    case = (
        RenewalCase.objects.select_for_update(of=("self",))
        .select_related("policy", "term", "assigned_to", "assigned_to__user", "policy__client")
        .filter(pk=case_id)
        .first()
    )
    if case is None:
        raise RenewalCaseNotFound()
    if version is not None:
        try:
            version = int(version)
        except (TypeError, ValueError):
            raise FieldValidationError(fields={"version": ["Send the record version."]}) from None
        if case.version != version:
            raise InsuranceRecordVersionConflict()
    return case


def _require_open(case) -> None:
    if case.status not in OPEN:
        raise InsuranceStateConflict("This renewal case is closed.")


def _refresh_next_follow_up(case) -> list[str]:
    nxt = case.follow_ups.filter(status=RenewalFollowUpStatus.SCHEDULED).aggregate(
        d=Min("scheduled_on")
    )["d"]
    if nxt != case.next_follow_up_on:
        case.next_follow_up_on = nxt
        return ["next_follow_up_on"]
    return []


def _cancel_follow_ups(case, actor, reason) -> int:
    now = timezone.now()
    return case.follow_ups.filter(status=RenewalFollowUpStatus.SCHEDULED).update(
        status=RenewalFollowUpStatus.CANCELLED, outcome=reason, closed_by=actor, closed_at=now
    )


def _notify(recipient, kind, title, body, dedup_key, task=None) -> bool:
    before = Notification.objects.filter(dedup_key=dedup_key).exists()
    Notification.objects.bulk_create(
        [
            Notification(
                recipient=recipient,
                kind=kind,
                title=title[:200],
                body=body,
                dedup_key=dedup_key[:120],
                task=task,
            )
        ],
        ignore_conflicts=True,
    )
    return not before


def _describe(case_or_policy_term) -> str:
    policy, term = case_or_policy_term
    insurer = policy.company.name if policy.company_id else ""
    kind = policy.insurance_type.label if policy.insurance_type_id else ""
    return f"{policy.client.name} · {insurer} {kind} · policy {term.policy_number}".strip()


def _days_text(days: int, expiry) -> str:
    when = expiry.strftime("%d %b %Y")
    if days > 1:
        return f"expires in {days} days ({when})"
    if days == 1:
        return f"expires tomorrow ({when})"
    if days == 0:
        return f"expires today ({when})"
    return f"expired {-days} day{'s' if days != -1 else ''} ago ({when})"


# --- case creation, task, notifications -----------------------------------------------------


def _legacy_decline(term_id):
    """A decline recorded on the policy (Patch 1) before renewal cases existed."""
    from .client_policy_services import RENEWAL_DECISIONS, RENEWAL_DECLINED

    event = (
        InsurancePolicyEvent.objects.filter(
            term_id=term_id, event_type__in=tuple(RENEWAL_DECISIONS.values())
        )
        .order_by("-id")
        .first()
    )
    return event if event is not None and event.event_type == RENEWAL_DECLINED else None


def open_case(policy, term, *, actor, source: str):
    """Get or create the case of `term` (caller holds the policy lock). Returns (case, created).
    Assigned to the policy's responsible employee when eligible, otherwise unassigned.
    A Patch 1 decline already recorded for the term is carried over as a DECLINED case."""
    existing = RenewalCase.objects.select_for_update(of=("self",)).filter(term=term).first()
    if existing is not None:
        return existing, False
    employee = policy.responsible_employee
    problem = assignee_problem(employee)
    case = RenewalCase(
        policy=policy,
        term=term,
        due_date=term.effective_renewal_date,
        assigned_to=None if problem else employee,
    )
    legacy = _legacy_decline(term.pk)
    if legacy is not None:
        case.status = S.DECLINED
        case.closed_at = legacy.created_at
        case.closed_by_id = legacy.actor_id
        case.close_reason = str((legacy.changes or {}).get("reason", ""))
        case.outcome_owner = case.assigned_to
    try:
        with transaction.atomic():
            case.save()
    except IntegrityError:  # a concurrent run created it first (unique term)
        return RenewalCase.objects.select_for_update(of=("self",)).get(term=term), False
    _event(
        case,
        "CREATED",
        actor,
        {
            "source": source,
            "due_date": case.due_date.isoformat(),
            "status": case.status,
            "assigned_to": _employee_ref(case.assigned_to),
            "unassigned_reason": problem if case.assigned_to_id is None else None,
            "carried_over_decline_event_id": legacy.pk if legacy else None,
        },
    )
    return case, True


def _create_task(case, actor):
    """One task per case through the existing task module (department INS, category Insurance
    renewal). The title carries no client data; details stay behind the Insurance access rule.
    Completing the task never renews the policy."""
    from apps.org.models import Department
    from apps.tasks.models import TaskCategory, TaskPriority, TaskType
    from apps.tasks.services import _create_task_record

    if case.task_id is not None or case.assigned_to_id is None:
        return None
    department = (
        Department.objects.filter(code=INSURANCE_DEPARTMENT_CODE).first()
        or case.assigned_to.department
    )
    category = TaskCategory.objects.filter(code=TASK_CATEGORY_CODE, is_active=True).first()
    task = _create_task_record(
        actor=actor,
        fields={
            "title": f"Insurance renewal case #{case.pk} — expires {case.due_date:%d %b %Y}",
            "description": (
                "Follow up this policy renewal. Client and policy details are in Insurance > "
                "Renewals. Completing this task does NOT renew the policy: record the renewal "
                "on the policy (new term) to close the case."
            ),
            "task_type": TaskType.ADHOC,
            "priority": TaskPriority.MEDIUM,
            "department": department,
            "category": category,
            "assigned_to": case.assigned_to,
            "received_at": None,
            "received_at_source": None,
            "acknowledgment_required": False,
            "verification_required": False,
            "template": None,
            "trigger_at": None,
        },
        audit_extra={"source": "insurance_renewal", "renewal_case_id": case.pk},
    )
    case.task = task
    case.save(update_fields=["task", "updated_at"])
    _event(case, "TASK_CREATED", actor, {"task_id": task.pk})
    return task


def _notify_assignee(case, event, *, today) -> bool:
    employee = case.assigned_to
    user = employee.user if employee else None
    if assignee_problem(employee):
        return False
    days = (case.due_date - today).days
    return _notify(
        user,
        NotificationKind.INS_RENEWAL_CASE,
        f"Renewal case assigned: {case.policy.client.name}",
        f"Renewal of {_describe((case.policy, case.term))} {_days_text(days, case.due_date)}. "
        "Open Insurance > Renewals to follow it up.",
        f"ins-renewal-assign:{event.pk}",
        task=case.task,
    )


def _flag_unassigned(case, event) -> int:
    """Tell every Insurance Manager. Client details appear only when the client itself is in the
    manager's unassigned queue; otherwise the notice carries the case number only."""
    sent = 0
    queue = case.policy.client.responsible_employee_id is None
    for user in renewal_managers():
        if queue:
            title = f"Renewal needs an owner: {case.policy.client.name}"
            body = (
                f"Renewal case #{case.pk} ({_describe((case.policy, case.term))}, due "
                f"{case.due_date:%d %b %Y}) has no eligible responsible employee. Assign the "
                "client in Insurance > Unassigned clients."
            )
        else:
            title = f"Renewal case #{case.pk} needs an owner"
            body = f"Renewal case #{case.pk} has no eligible responsible employee."
        sent += _notify(
            user,
            NotificationKind.INS_RENEWAL_FLAG,
            title,
            body,
            f"ins-renewal-flag:{event.pk}:{user.pk}",
        )
    return sent


def _record_milestones(term, today, *, sent_with_case, recipient) -> None:
    """At workflow start: the case notification covers the latest reached milestone; earlier
    unsent ones are recorded as SKIPPED. Nothing is sent from here."""
    days = (term.effective_renewal_date - today).days
    reached = [m for m in MILESTONES if days <= m]
    if not reached:
        return
    latest = min(reached)
    done = set(term.renewal_reminders.values_list("milestone", flat=True))
    for milestone in reached:
        if milestone in done:
            continue
        if milestone == latest and sent_with_case:
            row = {
                "outcome": "SENT",
                "detail": "Sent with the case assignment notification.",
                "recipient": recipient,
            }
        elif milestone == latest:
            continue  # left for the reminder pass (it records why it cannot send)
        else:
            row = {"outcome": "SKIPPED", "detail": "Scheduler catch-up: a later reminder was due."}
        try:
            with transaction.atomic():
                RenewalReminder.objects.create(term=term, milestone=milestone, **row)
        except IntegrityError:
            pass


def start_workflow(case, actor, *, today, event) -> dict:
    """Task + assignment notification, or the manager flag when unassigned."""
    if case.assigned_to_id is None:
        return {"flagged": _flag_unassigned(case, event)}
    _create_task(case, actor)
    notified = _notify_assignee(case, event, today=today)
    _record_milestones(
        case.term,
        today,
        sent_with_case=notified,
        recipient=case.assigned_to.user if notified else None,
    )
    return {"notified": int(notified)}


# --- scheduler ------------------------------------------------------------------------------


def _generate_cases(now, today, actor) -> dict:
    horizon = today + timedelta(days=CASE_START_DAYS)
    floor = today - timedelta(days=CASE_CATCH_UP_DAYS)
    candidates = (
        InsurancePolicy.objects.filter(
            status__in=_LIVE_POLICY,
            current_term__isnull=False,
            current_term__renewal_due__lte=horizon,
            current_term__renewal_due__gte=floor,
        )
        .filter(~Exists(RenewalCase.objects.filter(term_id=OuterRef("current_term_id"))))
        .order_by("current_term__renewal_due", "id")
        .values_list("id", flat=True)
    )
    created = flagged = notified = 0
    for policy_id in list(candidates):
        with transaction.atomic():
            policy = (
                InsurancePolicy.objects.select_for_update(of=("self",))
                .select_related(
                    "current_term",
                    "responsible_employee__user",
                    "client",
                    "company",
                    "insurance_type",
                )
                .filter(pk=policy_id)
                .first()
            )
            term = policy.current_term if policy else None
            if (
                policy is None
                or term is None
                or policy.status not in _LIVE_POLICY
                or not floor <= term.effective_renewal_date <= horizon
            ):
                continue
            case, new = open_case(policy, term, actor=actor, source="scheduler")
            if not new:
                continue
            created += 1
            if case.status in OPEN:
                event = case.events.order_by("id").first()
                result = start_workflow(case, actor, today=today, event=event)
                flagged += bool(result.get("flagged") is not None)
                notified += result.get("notified", 0)
    return {"cases_created": created, "cases_unassigned": flagged, "assignees_notified": notified}


def _latest_milestone(days: int):
    reached = [m for m in MILESTONES if days <= m]
    return min(reached) if reached else None


def _milestone_window(milestone, today):
    """Expiry dates for which `milestone` is the latest reached one."""
    lower = {60: 31, 30: 16, 15: 8, 7: 2, 1: 1}
    if milestone == 0:
        return today - timedelta(days=REMINDER_GRACE_DAYS), today
    return today + timedelta(days=lower[milestone]), today + timedelta(days=milestone)


def _send_reminders(now, today) -> dict:
    due = Q()
    for milestone in MILESTONES:
        start, end = _milestone_window(milestone, today)
        due |= Q(current_term__renewal_due__gte=start, current_term__renewal_due__lte=end) & ~Q(
            Exists(
                RenewalReminder.objects.filter(
                    term_id=OuterRef("current_term_id"), milestone=milestone
                )
            )
        )
    closed = RenewalCase.objects.filter(term_id=OuterRef("current_term_id"), status__in=CLOSED)
    ids = list(
        InsurancePolicy.objects.filter(status__in=_LIVE_POLICY, current_term__isnull=False)
        .filter(due)
        .filter(~Exists(closed))
        .order_by("current_term__renewal_due", "id")
        .values_list("id", flat=True)
    )
    sent = skipped = 0
    for policy_id in ids:
        with transaction.atomic():
            policy = (
                InsurancePolicy.objects.select_for_update(of=("self",))
                .select_related(
                    "current_term",
                    "responsible_employee__user",
                    "client",
                    "company",
                    "insurance_type",
                )
                .filter(pk=policy_id)
                .first()
            )
            term = policy.current_term if policy else None
            if policy is None or term is None or policy.status not in _LIVE_POLICY:
                continue
            days = (term.effective_renewal_date - today).days
            latest = _latest_milestone(days)
            if latest is None or days < -REMINDER_GRACE_DAYS:
                continue
            case = (
                RenewalCase.objects.select_related("assigned_to__user", "task")
                .filter(term=term)
                .first()
            )
            if case is not None and case.status in CLOSED:
                continue
            done = set(term.renewal_reminders.values_list("milestone", flat=True))
            for milestone in (m for m in MILESTONES if days <= m and m != latest):
                if milestone not in done:
                    _ledger(
                        term, milestone, "SKIPPED", "Scheduler catch-up: a later reminder was due."
                    )
            if latest in done:
                continue
            outcome = _remind(policy, term, case, latest, days)
            sent += outcome == "SENT"
            skipped += outcome == "SKIPPED"
    return {"reminders_sent": sent, "reminders_skipped": skipped}


def _ledger(term, milestone, outcome, detail, recipient=None) -> bool:
    try:
        with transaction.atomic():
            RenewalReminder.objects.create(
                term=term,
                milestone=milestone,
                outcome=outcome,
                detail=detail[:200],
                recipient=recipient,
            )
        return True
    except IntegrityError:  # another run recorded it first
        return False


def _remind(policy, term, case, milestone, days) -> str | None:
    if milestone == ADVANCE_MILESTONE:
        employee = policy.responsible_employee
    elif case is None:
        return "SKIPPED" if _ledger(term, milestone, "SKIPPED", "No renewal case.") else None
    else:
        employee = case.assigned_to
    problem = assignee_problem(employee)
    if problem:
        detail = (
            "Case not assigned."
            if (case and case.assigned_to_id is None and milestone != ADVANCE_MILESTONE)
            else problem
        )
        return "SKIPPED" if _ledger(term, milestone, "SKIPPED", detail) else None
    user = employee.user
    if not _ledger(term, milestone, "SENT", f"{milestone}-day reminder.", recipient=user):
        return None
    advance = "Advance notice: " if milestone == ADVANCE_MILESTONE else ""
    _notify(
        user,
        NotificationKind.INS_RENEWAL_DUE,
        f"{advance}Renewal {_days_text(days, term.effective_renewal_date)}: {policy.client.name}",
        f"Renewal of {_describe((policy, term))} {_days_text(days, term.effective_renewal_date)}."
        + ("" if milestone == ADVANCE_MILESTONE else " Open Insurance > Renewals."),
        f"ins-renewal-due:{term.pk}:{milestone}",
        task=case.task if case is not None else None,
    )
    return "SENT"


def _flag_overdue(now, today, actor) -> int:
    # Dec 2026: a Life renewal is overdue 30 days after its renewal date, Health after 15; others
    # the day after (renewal_dates.grace_days_for). The flag is set once, as before.
    past = renewal_dates.past_grace_q(today, "due_date", "policy__insurance_type")
    ids = list(
        RenewalCase.objects.filter(status__in=OPEN, overdue_at__isnull=True)
        .filter(past)
        .values_list("id", flat=True)
    )
    flagged = 0
    for case_id in ids:
        with transaction.atomic():
            case = (
                RenewalCase.objects.select_for_update(of=("self",))
                .filter(pk=case_id, status__in=OPEN, overdue_at__isnull=True)
                .filter(past)
                .first()
            )
            if case is None:
                continue
            case.overdue_at = now  # flag only: status and version are left to the user
            case.save(update_fields=["overdue_at", "updated_at"])
            _event(
                case,
                "OVERDUE_FLAGGED",
                actor,
                {
                    "due_date": case.due_date.isoformat(),
                    "responsible": _employee_ref(case.assigned_to),
                },
            )
            flagged += 1
    return flagged


def run_renewal_schedule(now=None) -> dict:
    """Idempotent; safe to rerun and to run concurrently. Order: cases (workflow start), then
    reminders (so the 30-day reminder is the case notification), then overdue flags."""
    from apps.recurring.generator import scheduler_user

    now = now or timezone.now()
    today = _today(now)
    actor = scheduler_user()
    result = {"as_of": today.isoformat()}
    result.update(_generate_cases(now, today, actor))
    result.update(_send_reminders(now, today))
    result["overdue_flagged"] = _flag_overdue(now, today, actor)
    return result


# --- employee actions -----------------------------------------------------------------------


def _contacted_at(raw, now):
    if raw in (None, ""):
        return now
    try:
        value = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        raise FieldValidationError(
            fields={"contacted_at": ["Enter a valid date and time."]}
        ) from None
    if timezone.is_naive(value):
        value = value.replace(tzinfo=IST)
    if value > now:
        raise FieldValidationError(fields={"contacted_at": ["Cannot be in the future."]})
    return value


def _status_change(case, new_status, *, quotation_after) -> None:
    if new_status not in OPEN:
        raise FieldValidationError(
            fields={
                "status": [
                    "Use the outcome action for Declined / Lost / Not applicable; Renewed is "
                    "recorded on the policy."
                ]
            }
        )
    if new_status == case.status:
        return
    if new_status not in TRANSITIONS[case.status]:
        raise InsuranceStateConflict(
            f"A case cannot move from {case.get_status_display()} to "
            f"{RenewalCaseStatus(new_status).label}."
        )
    if new_status == S.QUOTATION_SENT and quotation_after is None:
        raise FieldValidationError(
            fields={
                "quotation_amount": [
                    "Enter the quotation amount before marking the quotation sent."
                ]
            }
        )


@transaction.atomic
def record_contact(*, actor, case_id, version, data: dict) -> RenewalCase:
    """A client contact: when, the client's response, an optional note and optional new status.
    Without a status, a PENDING case moves to CONTACTED (the first contact)."""
    _require_access(actor)
    case = _lock_case(actor, case_id, version)
    _require_work(actor, case)
    _require_open(case)
    now = timezone.now()
    response = data.get("client_response")
    if response not in ClientResponse.values:
        raise FieldValidationError(fields={"client_response": ["Choose the client's response."]})
    contacted_at = _contacted_at(data.get("contacted_at"), now)
    note = _text(data.get("note"), "note")
    before = _values(case)
    new_status = data.get("status") or (S.CONTACTED if case.status == S.PENDING else case.status)
    _status_change(case, new_status, quotation_after=case.quotation_amount)
    case.status = new_status
    case.client_response = response
    if case.last_contact_at is None or contacted_at >= case.last_contact_at:
        case.last_contact_at = contacted_at
    _save(case, ["status", "client_response", "last_contact_at"])
    changes = _diff(before, _values(case))
    _event(
        case,
        "CONTACT_RECORDED",
        actor,
        {
            "contacted_at": contacted_at.isoformat(),
            "client_response": response,
            "note": note,
            "fields": changes,
        },
        fields={"client_response", "last_contact_at", *changes},
    )
    return case


CASE_EDITABLE = ("status", "client_response", "quotation_amount", "remarks")


@transaction.atomic
def update_case(*, actor, case_id, version, data: dict) -> RenewalCase:
    _require_access(actor)
    unknown = sorted(set(data) - set(CASE_EDITABLE))
    if unknown:
        raise FieldValidationError(
            fields={k: ["This field cannot be changed here."] for k in unknown}
        )
    case = _lock_case(actor, case_id, version)
    _require_work(actor, case)
    _require_open(case)
    before = _values(case)
    if "quotation_amount" in data:
        amount, text = _amount(data["quotation_amount"], "quotation_amount")
        case.quotation_amount, case.quotation_input = amount, text
    if "client_response" in data:
        response = data["client_response"] or ""
        if response and response not in ClientResponse.values:
            raise FieldValidationError(fields={"client_response": ["Unknown response."]})
        case.client_response = response
    if "remarks" in data:
        case.remarks = _text(data["remarks"], "remarks")
    if "status" in data:
        _status_change(case, data["status"], quotation_after=case.quotation_amount)
        case.status = data["status"]
    if case.status == S.QUOTATION_SENT and case.quotation_amount is None:
        raise FieldValidationError(
            fields={
                "quotation_amount": ["A case with a quotation sent needs the quotation amount."]
            }
        )
    changes = _diff(before, _values(case))
    if not changes:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    _save(case, ["status", "client_response", "quotation_amount", "quotation_input", "remarks"])
    if "quotation_amount" in changes:
        _event(
            case,
            "QUOTATION_RECORDED",
            actor,
            {"fields": {"quotation_amount": changes["quotation_amount"]}},
            fields={"quotation_amount"},
        )
    if "status" in changes:
        _event(
            case,
            "STATUS_CHANGED",
            actor,
            {"fields": {"status": changes["status"]}},
            fields={"status"},
        )
    rest = {k: v for k, v in changes.items() if k not in ("quotation_amount", "status")}
    if rest:
        _event(case, "UPDATED", actor, {"fields": rest}, fields=set(rest))
    return case


def _close(case, outcome, *, actor, reason, now=None, owner="assignee") -> None:
    now = now or timezone.now()
    before = _values(case)
    case.status = outcome
    case.closed_at = now
    case.closed_by = actor
    case.close_reason = reason
    case.outcome_owner = case.assigned_to if owner == "assignee" else None
    _cancel_follow_ups(case, actor, f"Case closed: {RenewalCaseStatus(outcome).label}.")
    _refresh_next_follow_up(case)
    _save(
        case,
        [
            "status",
            "closed_at",
            "closed_by",
            "close_reason",
            "outcome_owner",
            "next_follow_up_on",
            "renewed_on",
            "renewal_term",
        ],
    )
    event_type = {S.RENEWED: "RENEWED", S.CANCELLED: "CANCELLED"}.get(outcome, "CLOSED")
    _event(
        case,
        event_type,
        actor,
        {
            "fields": _diff(before, _values(case)),
            "reason": reason,
            "outcome_owner": _employee_ref(case.outcome_owner),
            "renewed_on": case.renewed_on.isoformat() if case.renewed_on else None,
            "renewal_term_id": case.renewal_term_id,
        },
        fields={"status"},
    )


def _require_documented_contact(case) -> None:
    """A client decline is only believed when the client was actually reached: at least one
    recorded contact (or a completed follow-up) on the case. Otherwise the case stays open and
    the employee's missed deadline stays on their record."""
    if case.last_contact_at is not None:
        return
    if case.follow_ups.filter(status="COMPLETED").exists():
        return
    raise FieldValidationError(
        fields={
            "outcome": [
                "Record a contact with the client first. A renewal cannot be marked declined "
                "without a documented contact."
            ]
        }
    )


@transaction.atomic
def record_missed_reason(*, actor, case_id, reason) -> RenewalCase:
    """The employee who missed the renewal deadline says why. Append-only history; it never
    clears the missed fact (overdue_at / the OVERDUE_FLAGGED event) and a later renewal does not
    erase it: the case closes as renewed LATE, with the miss and the reason still on record."""
    _require_access(actor)
    case = _lock_case(actor, case_id)
    if case.overdue_at is None:
        raise InsuranceStateConflict("This renewal has not missed its deadline.")
    if not (
        _is_assignee(actor, case) or is_renewal_manager(actor) or _owns_unassigned(actor, case)
    ):
        raise InsuranceStateConflict(
            "Only the responsible employee or a manager can give the reason."
        )
    if case.events.filter(event_type="MISS_REASON").exists():
        raise InsuranceStateConflict("A reason has already been recorded for this missed renewal.")
    text = _text(reason, "reason", required=True)
    _event(
        case,
        "MISS_REASON",
        actor,
        {
            "reason": text,
            "responsible": _employee_ref(case.assigned_to),
            "missed_deadline": case.due_date.isoformat(),
            "flagged_at": case.overdue_at.isoformat(),
        },
    )
    return case


@transaction.atomic
def close_case(*, actor, case_id, version, outcome, reason) -> RenewalCase:
    """Manual outcome with a reason. DECLINED also records the decline on the policy (the same
    RENEWAL_DECLINED history event as before), so the policy and the case always agree."""
    _require_access(actor)
    if outcome not in MANUAL_OUTCOMES:
        raise FieldValidationError(
            fields={
                "outcome": [
                    "Choose Declined, Lost or Not applicable. Renewed is recorded on the policy."
                ]
            }
        )
    text = _text(reason, "reason", required=True)
    case = _lock_case(actor, case_id, version)
    if outcome == S.NOT_APPLICABLE:
        _require_manager(actor)
    else:
        _require_work(actor, case)
    _require_open(case)
    if outcome == S.DECLINED:
        _require_documented_contact(case)
        from .client_policy_services import write_renewal_decision

        write_renewal_decision(
            policy=case.policy, term=case.term, actor=actor, decision="decline", reason=text
        )
    _close(case, outcome, actor=actor, reason=text)
    return case


def _reopen(case, *, actor, reason) -> None:
    before = _values(case)
    old_status = case.status
    case.status = S.PENDING
    case.closed_at = None
    case.closed_by = None
    case.close_reason = ""
    case.outcome_owner = None
    _save(case, ["status", "closed_at", "closed_by", "close_reason", "outcome_owner"])
    _event(
        case,
        "REOPENED",
        actor,
        {"fields": _diff(before, _values(case)), "previous_outcome": old_status, "reason": reason},
        fields={"status"},
    )


@transaction.atomic
def reopen_case(*, actor, case_id, version, reason) -> RenewalCase:
    _require_access(actor)
    text = _text(reason, "reason", required=True)
    case = _lock_case(actor, case_id, version)
    if case.status not in MANUAL_OUTCOMES:
        raise InsuranceStateConflict(
            "Only a declined, lost or not-applicable case can be reopened."
        )
    if case.status == S.NOT_APPLICABLE:
        _require_manager(actor)
    else:
        _require_work(actor, case)
    policy = case.policy
    if policy.status == InsurancePolicy.Status.CANCELLED or policy.current_term_id != case.term_id:
        raise InsuranceStateConflict("This renewal can no longer be reopened.")
    if case.status == S.DECLINED:
        from .client_policy_services import (
            RENEWAL_DECLINED,
            _term_decision,
            write_renewal_decision,
        )

        if _term_decision(case.term_id) == RENEWAL_DECLINED:
            write_renewal_decision(
                policy=policy, term=case.term, actor=actor, decision="reopen", reason=text
            )
    _reopen(case, actor=actor, reason=text)
    if case.task_id is None and case.assigned_to_id is not None:
        _create_task(case, actor)
    return case


def _assign_case(case, employee, *, actor, reason, event_type=None):
    """Move an open case and its scheduled follow-ups to `employee` (who is then able to see it:
    assigned_to is part of the case scope). Returns the history event."""
    previous = case.assigned_to
    case.assigned_to = employee
    _save(case, ["assigned_to"])
    case.follow_ups.filter(status=RenewalFollowUpStatus.SCHEDULED).update(assigned_to=employee)
    return _event(
        case,
        event_type or ("ASSIGNED" if previous is None else "REASSIGNED"),
        actor,
        {
            "previous": _employee_ref(previous),
            "new": _employee_ref(employee),
            "reason": reason,
        },
        fields={"assigned_to"},
    )


def _move_case_task(case, employee, *, actor) -> None:
    """The case's task follows the case. The task reassignment goes through the tasks service's
    record writer WITHOUT the ordinary reassign permission, so it is allowed here only when ALL of
    these hold (the caller has already checked the manager role and the case scope):
    the task is the one this renewal workflow created for THIS case (case.task), it is still open,
    and the new assignee is an active Insurance-department employee with Insurance access."""
    from apps.tasks.models import Task
    from apps.tasks.policy import OPEN_STATUSES
    from apps.tasks.services import _reassign_task_record

    if case.task_id is None:
        _create_task(case, actor)
        return
    if employee.department.code != INSURANCE_DEPARTMENT_CODE or assignee_problem(employee):
        return
    task = Task.objects.select_for_update().get(pk=case.task_id)
    if task.status in OPEN_STATUSES and task.assigned_to_id != employee.pk:
        _reassign_task_record(
            actor=actor,
            task=task,
            assigned_to=employee,
            note=f"Insurance renewal case #{case.pk} reassigned.",
        )


@transaction.atomic
def reassign_case(*, actor, case_id, version, employee_id, reason) -> RenewalCase:
    """Insurance Manager only, open cases only, reason required, inside the manager's own scope
    (the case is looked up through the scoped queryset). The case, its scheduled follow-ups and
    its open task move to the new employee; nothing is duplicated."""
    from apps.org.models import Employee

    _require_access(actor)
    _require_manager(actor)
    text = _text(reason, "reason", required=True)
    try:
        employee = Employee.objects.select_related("user", "department").get(pk=int(employee_id))
    except (TypeError, ValueError, Employee.DoesNotExist):
        raise FieldValidationError(fields={"employee": ["Choose an employee."]}) from None
    problem = assignee_problem(employee)
    if problem or employee.department.code != INSURANCE_DEPARTMENT_CODE:
        # 4 Nov 2026: a renewal can only be (re)assigned to an Insurance-department employee.
        raise FieldValidationError(
            fields={
                "employee": [
                    "Choose an active Insurance-department employee with Insurance access."
                ]
            }
        )
    case = _lock_case(actor, case_id, version)
    _require_open(case)
    if case.assigned_to_id == employee.pk:
        raise FieldValidationError(fields={"employee": ["The case is already assigned to them."]})
    refuse_verifier_self_ownership(actor, employee, case.policy.client_id)
    event = _assign_case(case, employee, actor=actor, reason=text)
    _move_case_task(case, employee, actor=actor)
    _notify_assignee(case, event, today=_today())
    return case


def assign_unowned_cases(*, actor, policy, employee) -> int:
    """Called by assign_client (Insurance Manager, policy row already locked): the policy's open
    cases that nobody owns go to the newly assigned employee. Returns how many."""
    count = 0
    ids = list(
        RenewalCase.objects.filter(policy=policy, status__in=OPEN, assigned_to__isnull=True)
        .order_by("id")
        .values_list("id", flat=True)
    )
    for case_id in ids:
        case = (
            RenewalCase.objects.select_for_update(of=("self",))
            .select_related("policy", "term", "assigned_to", "policy__client")
            .get(pk=case_id)
        )
        event = _assign_case(case, employee, actor=actor, reason="Client assigned.")
        _move_case_task(case, employee, actor=actor)
        _notify_assignee(case, event, today=_today())
        count += 1
    return count


# --- follow-ups -----------------------------------------------------------------------------


@transaction.atomic
def schedule_follow_up(*, actor, case_id, version, data: dict) -> RenewalFollowUp:
    _require_access(actor)
    case = _lock_case(actor, case_id, version)
    _require_work(actor, case)
    _require_open(case)
    when = _date(data.get("scheduled_on"), "scheduled_on", required=True)
    if when < _today():
        raise FieldValidationError(fields={"scheduled_on": ["Cannot be in the past."]})
    follow_up = RenewalFollowUp.objects.create(
        case=case,
        scheduled_on=when,
        notes=_text(data.get("notes"), "notes"),
        assigned_to=case.assigned_to,
        created_by=actor,
    )
    _refresh_next_follow_up(case)
    _save(case, ["next_follow_up_on"])
    _event(
        case,
        "FOLLOW_UP_SCHEDULED",
        actor,
        {
            "follow_up_id": follow_up.pk,
            "scheduled_on": when.isoformat(),
            "notes": follow_up.notes,
        },
        fields={"next_follow_up_on"},
    )
    return follow_up


def _lock_follow_up(actor, follow_up_id):
    case_id = (
        scope.case_follow_ups(actor)
        .filter(pk=follow_up_id)
        .values_list("case_id", flat=True)
        .first()
    )
    if case_id is None:
        raise RenewalFollowUpNotFound()
    case = _lock_case(actor, case_id)
    follow_up = RenewalFollowUp.objects.select_for_update().get(pk=follow_up_id)
    return case, follow_up


@transaction.atomic
def complete_follow_up(*, actor, follow_up_id, data: dict) -> RenewalFollowUp:
    _require_access(actor)
    case, follow_up = _lock_follow_up(actor, follow_up_id)
    _require_work(actor, case)
    if follow_up.status != RenewalFollowUpStatus.SCHEDULED:
        raise InsuranceStateConflict("This follow-up is not open.")
    done_on = _date(data.get("completed_on"), "completed_on") or _today()
    if done_on > _today():
        raise FieldValidationError(fields={"completed_on": ["Cannot be in the future."]})
    follow_up.status = RenewalFollowUpStatus.COMPLETED
    follow_up.completed_on = done_on
    follow_up.outcome = _text(data.get("outcome"), "outcome", required=True)
    follow_up.closed_by = actor
    follow_up.closed_at = timezone.now()
    follow_up.save()
    _refresh_next_follow_up(case)
    _save(case, ["next_follow_up_on"])
    _event(
        case,
        "FOLLOW_UP_COMPLETED",
        actor,
        {
            "follow_up_id": follow_up.pk,
            "scheduled_on": follow_up.scheduled_on.isoformat(),
            "completed_on": done_on.isoformat(),
            "outcome": follow_up.outcome,
        },
        fields={"next_follow_up_on"},
    )
    return follow_up


@transaction.atomic
def cancel_follow_up(*, actor, follow_up_id, reason) -> RenewalFollowUp:
    _require_access(actor)
    text = _text(reason, "reason", required=True)
    case, follow_up = _lock_follow_up(actor, follow_up_id)
    _require_work(actor, case)
    if follow_up.status != RenewalFollowUpStatus.SCHEDULED:
        raise InsuranceStateConflict("This follow-up is not open.")
    follow_up.status = RenewalFollowUpStatus.CANCELLED
    follow_up.outcome = text
    follow_up.closed_by = actor
    follow_up.closed_at = timezone.now()
    follow_up.save()
    _refresh_next_follow_up(case)
    _save(case, ["next_follow_up_on"])
    _event(
        case,
        "FOLLOW_UP_CANCELLED",
        actor,
        {
            "follow_up_id": follow_up.pk,
            "scheduled_on": follow_up.scheduled_on.isoformat(),
            "reason": text,
        },
        fields={"next_follow_up_on"},
    )
    return follow_up


# --- hooks used by client_policy_services (policy page actions) ------------------------------


def case_before_renewal(*, actor, term):
    """Called by renew_policy with the policy locked. Refuses a renewal of a closed case and,
    when the case belongs to someone else, a renewal by anyone but them or a manager."""
    case = (
        RenewalCase.objects.select_for_update(of=("self",))
        .select_related("assigned_to__user")
        .filter(term=term)
        .first()
    )
    if case is None:
        return None
    if case.status not in OPEN:
        raise InsuranceStateConflict(
            f"This renewal case is {case.get_status_display().lower()}. Reopen it (with a "
            "reason) before renewing."
        )
    if case.assigned_to_id is not None:
        _require_work(actor, case)
    return case


def case_for_term_locked(term):
    """The term's renewal case, locked for update (None when the workflow has not started)."""
    return RenewalCase.objects.select_for_update(of=("self",)).filter(term=term).first()


def follow_renewal_date(case, new_date, *, actor, old) -> None:
    """An open case follows a changed Renewal Date: due date moves, a no-longer-true overdue flag
    clears (the event keeps both values). The caller has checked the case is not closed."""
    old_due = case.due_date
    if old_due == new_date:
        return
    today = timezone.localdate()
    cleared = case.overdue_at is not None and not renewal_dates.is_past_grace(
        new_date, case.policy.insurance_type, today
    )
    case.due_date = new_date
    if cleared:
        case.overdue_at = None
    case.version += 1
    case.save(update_fields=["due_date", "overdue_at", "version", "updated_at"])
    _event(
        case,
        "DUE_DATE_CHANGED",
        actor,
        {
            "old_due_date": old_due.isoformat(),
            "new_due_date": new_date.isoformat(),
            "old_renewal_date": old.isoformat() if old else None,
            "overdue_flag_cleared": cleared,
        },
        fields={"due_date"},
    )


def complete_renewal(*, actor, policy, old_term, new_term, renewed_on, case) -> RenewalCase:
    """The only way a case becomes RENEWED: renew_policy created `new_term`."""
    if case is None:
        case, _ = open_case(policy, old_term, actor=actor, source="renewal")
    case.renewed_on = renewed_on
    case.renewal_term = new_term
    _close(case, S.RENEWED, actor=actor, reason="")
    RenewalCaseEvent.objects.create(
        case=case,
        event_type="TERM_CREATED",
        actor=actor,
        changes={
            "old_term_id": old_term.pk,
            "new_term_id": new_term.pk,
            "new_term": {
                "policy_number": new_term.policy_number,
                "start_date": new_term.start_date.isoformat(),
                "expiry_date": new_term.expiry_date.isoformat(),
                "renewal_date": new_term.renewal_date.isoformat()
                if new_term.renewal_date
                else None,
            },
            "renewed_on": renewed_on.isoformat(),
        },
    )
    return case


def on_policy_decision(*, actor, policy, term, decision, reason) -> RenewalCase:
    """record_renewal_decision (policy page): keeps the case in step with the decision."""
    case = (
        RenewalCase.objects.select_for_update(of=("self",))
        .select_related("assigned_to__user")
        .filter(term=term)
        .first()
    )
    if case is None:
        case, _ = open_case(policy, term, actor=actor, source=f"policy_{decision}")
    if case.assigned_to_id is not None:
        _require_work(actor, case)
    if decision == "decline":
        _require_open(case)
        _require_documented_contact(case)
        _close(case, S.DECLINED, actor=actor, reason=reason)
    else:
        if case.status != S.DECLINED:
            raise InsuranceStateConflict("Only a declined renewal can be reopened.")
        _reopen(case, actor=actor, reason=reason)
    return case


def on_policy_cancelled(*, actor, policy, term) -> None:
    """policy_action(cancel): an open case of the current term closes as CANCELLED (excluded
    from KPIs). A case already closed keeps its outcome."""
    if term is None:
        return
    case = (
        RenewalCase.objects.select_for_update(of=("self",))
        .filter(term=term, status__in=OPEN)
        .first()
    )
    if case is not None:
        _close(case, S.CANCELLED, actor=actor, reason="Policy cancelled.", owner=None)
