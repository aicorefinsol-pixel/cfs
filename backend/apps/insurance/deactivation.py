"""Release the Insurance records of an employee who stops being active (R3, Nov 2026).

Why: Insurance visibility is assigned-only (apps.insurance.scope). A record owned by an employee
who is later deactivated would be seen by nobody, not even a manager. The deactivation services
(accounts.services.update_user for the login, org.services.update_employee for the employee) call
`release_on_deactivation` INSIDE their own atomic transaction, so the release and the
deactivation commit or roll back together. There is no separate path.

What is released (nothing is ever deleted; every change leaves history and an audit row that names
the previous owner, the deactivating actor and the reason):
- clients owned by the employee -> responsible_employee NULL: the established unassigned-client
  queue (manager only). `assign_client` later hands the client, its ownerless policies and their
  ownerless open renewal cases to a new employee in one step.
- policies whose responsible employee is the employee -> NULL (an ownerless policy follows its
  client, exactly as `assign_client` assumes).
- OPEN renewal cases assigned to the employee -> assigned_to NULL and their scheduled follow-ups
  are unassigned. Closed cases keep their assignee (outcome history / KPI attribution). The case
  task is left as it is: `reassign_case` / `assign_unowned_cases` move it to the next owner.
- Insurance Managers are notified once each (existing kind INS_RENEWAL_FLAG, counts only).
Prospects are NOT released: a prospect has no unassigned queue (an ownerless prospect is visible
only to its creator), so inventing one is outside this change; the count is reported instead.

Idempotent: a second call finds nothing owned and writes nothing.
"""

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.notifications.models import NotificationKind

from . import renewal_services
from .models import (
    InsuranceClient,
    InsuranceClientEvent,
    InsurancePolicy,
    InsurancePolicyEvent,
    Prospect,
    RenewalCase,
    RenewalFollowUpStatus,
)

EVENT_TYPE = "RELEASED_ON_DEACTIVATION"
DEFAULT_REASON = "Employee deactivated"


def _ref(employee) -> dict:
    return {"id": employee.pk, "name": employee.full_name}


def _owns_anything(employee) -> bool:
    return (
        InsuranceClient.objects.filter(responsible_employee=employee).exists()
        or InsurancePolicy.objects.filter(responsible_employee=employee).exists()
        or RenewalCase.objects.filter(
            assigned_to=employee, status__in=renewal_services.OPEN
        ).exists()
    )


def release_on_deactivation(
    *, actor, user=None, employee=None, trigger: str, reason: str = DEFAULT_REASON
) -> dict:
    """Release what the employee owns (see the module docstring). Pass the `employee`, or the
    `user` whose linked employee is looked up. Call it after the deactivation has been saved and
    inside the caller's transaction. Returns the counts (all zero = nothing to do)."""
    from apps.org.models import Employee

    if employee is None and user is not None:
        employee = Employee.objects.filter(user_id=user.pk).first()
    result = {"clients": 0, "policies": 0, "cases": 0, "prospects_not_released": 0}
    if employee is None or not _owns_anything(employee):
        return result
    # Same actor rule as the history tables (actor is required): a system deactivation falls back
    # to the deactivated login itself, and the audit extra still says who really acted (nobody).
    actor_user = actor or employee.user
    if actor_user is None:
        return result  # no login at all: nothing could have been owned through the app
    extra = {
        "previous_owner_employee_id": employee.pk,
        "deactivated_by_user_id": actor.pk if actor is not None else None,
        "trigger": trigger,
        "reason": reason,
    }
    with transaction.atomic():
        result["clients"] = _release_clients(employee, actor_user, extra, reason)
        result["policies"] = _release_policies(employee, actor_user, extra, reason)
        result["cases"] = _release_cases(employee, actor_user, extra, reason)
        result["prospects_not_released"] = Prospect.objects.filter(
            responsible_employee=employee
        ).count()
        _notify_managers(employee, result)
    return result


def _release_clients(employee, actor, extra, reason) -> int:
    clients = list(
        InsuranceClient.objects.select_for_update(of=("self",))
        .filter(responsible_employee=employee)
        .order_by("id")
    )
    for client in clients:
        client.responsible_employee = None
        client.version += 1
        client.updated_by = actor
        client.save(update_fields=["responsible_employee", "version", "updated_by", "updated_at"])
        InsuranceClientEvent.objects.create(
            client=client,
            event_type=EVENT_TYPE,
            actor=actor,
            changes={
                "fields": {"responsible_employee": {"old": employee.full_name, "new": None}},
                "previous_owner": _ref(employee),
                "reason": reason,
                "trigger": extra["trigger"],
            },
        )
        record(
            action="insurance.client_released_on_deactivation",
            entity_type="insurance_client",
            entity_id=client.pk,
            actor=actor,
            old={"responsible_employee_id": employee.pk},
            new={"responsible_employee_id": None},
            extra=extra,
        )
    return len(clients)


def _release_policies(employee, actor, extra, reason) -> int:
    ids = list(
        InsurancePolicy.objects.filter(responsible_employee=employee)
        .order_by("id")
        .values_list("id", flat=True)
    )
    for policy_id in ids:
        policy = (
            InsurancePolicy.objects.select_for_update(of=("self",))
            .select_related("current_term")
            .get(pk=policy_id)
        )
        policy.responsible_employee = None
        policy.version += 1
        policy.updated_by = actor
        policy.save(update_fields=["responsible_employee", "version", "updated_by", "updated_at"])
        InsurancePolicyEvent.objects.create(
            policy=policy,
            term=policy.current_term,
            event_type=EVENT_TYPE,
            actor=actor,
            changes={
                "fields": {"responsible_employee": {"old": employee.full_name, "new": None}},
                "previous_owner": _ref(employee),
                "reason": reason,
                "trigger": extra["trigger"],
            },
        )
        record(
            action="insurance.policy_released_on_deactivation",
            entity_type="insurance_policy",
            entity_id=policy.pk,
            actor=actor,
            old={"responsible_employee_id": employee.pk},
            new={"responsible_employee_id": None},
            extra=extra,
        )
    return len(ids)


def _release_cases(employee, actor, extra, reason) -> int:
    rows = list(
        RenewalCase.objects.filter(assigned_to=employee, status__in=renewal_services.OPEN)
        .order_by("id")
        .values_list("id", "policy_id")
    )
    for case_id, policy_id in rows:
        # Lock order everywhere: policy row, then case row.
        InsurancePolicy.objects.select_for_update(of=("self",)).filter(pk=policy_id).first()
        case = (
            RenewalCase.objects.select_for_update(of=("self",))
            .select_related("assigned_to")
            .get(pk=case_id)
        )
        if case.assigned_to_id != employee.pk or case.status not in renewal_services.OPEN:
            continue
        case.assigned_to = None
        renewal_services._save(case, ["assigned_to"])
        case.follow_ups.filter(status=RenewalFollowUpStatus.SCHEDULED).update(assigned_to=None)
        renewal_services._event(
            case,
            "RELEASED",
            actor,
            {
                "previous": _ref(employee),
                "new": None,
                "reason": reason,
                "trigger": extra["trigger"],
                "task_id": case.task_id,
            },
            fields={"assigned_to"},
        )
        record(
            action="insurance.renewal_released_on_deactivation",
            entity_type=renewal_services.ENTITY,
            entity_id=case.pk,
            actor=actor,
            old={"assigned_to_id": employee.pk},
            new={"assigned_to_id": None},
            extra=extra,
        )
    return len(rows)


def _notify_managers(employee, result) -> None:
    """One notice per manager (counts only, no client details)."""
    stamp = int(timezone.now().timestamp() * 1_000_000)
    title = f"Insurance records released: {employee.full_name}"
    body = (
        f"{employee.full_name} was deactivated. {result['clients']} client(s), "
        f"{result['policies']} policy(ies) and {result['cases']} open renewal case(s) now have no "
        "owner. Assign the clients in Insurance > Unassigned clients; their policies and open "
        "renewal cases follow the client."
    )
    if result["prospects_not_released"]:
        body += (
            f" {result['prospects_not_released']} prospect(s) still show this employee as "
            "responsible."
        )
    for manager in renewal_services.renewal_managers():
        renewal_services._notify(
            manager,
            NotificationKind.INS_RENEWAL_FLAG,
            title,
            body,
            f"ins-deact:{employee.pk}:{stamp}:{manager.pk}",
        )
