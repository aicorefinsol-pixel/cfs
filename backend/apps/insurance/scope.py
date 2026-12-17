"""WHO MAY SEE WHICH INSURANCE RECORD: the one place (owner decision, Nov 2026).

An Insurance user sees ONLY records assigned to them. Every selector, view helper, report and
mutating service gets its queryset from here, so a list, a direct id, a search, a count, a report
and a history endpoint can never disagree. An id outside the caller's scope is treated exactly like
an id that does not exist (the callers answer the same 404).

"Me" is the user's own active org.Employee. Without the Insurance role, an active
login and an active employee, every function returns an EMPTY queryset (fail closed).

Rules (the contract in INTEGRATION_DESIGN.md):
- client:  client.responsible_employee == me, OR one of its policies has responsible == me, OR one
           of its renewal cases is assigned to me.
- policy (+ terms, policy events): client.responsible == me, OR policy.responsible == me, OR one of
           its renewal cases is assigned to me.
- renewal case (+ follow-ups, case events, reminders): assigned_to == me, OR policy.responsible ==
           me, OR policy.client.responsible == me.
- receipt / client history event: the client is visible AND client.responsible == me.
- call log entry: the client is visible AND (client.responsible == me OR called_by == me).
- prospect (+ contacts, follow-ups, events): responsible == me, or (responsible is empty AND
           created_by == me).
- insurers and option lists: lookup data, any user with Insurance access (not scoped here).
- UNASSIGNED clients (responsible_employee is NULL, e.g. ones created automatically from CRM
  business before the identity verification rule): invisible to ordinary users. Only an
  Insurance Manager sees that queue (see `unassigned_clients`) and may assign such a client to
  an active Insurance-department employee.
  The manager role grants NO team-wide visibility: a manager's ordinary scope is the same
  assigned-only rule as everyone else's.
"""

from django.db.models import Exists, OuterRef, Q

from apps.clients import confidentiality

from . import business_link
from .access import has_insurance_access, is_insurance_manager
from .models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientCall,
    InsuranceClientEvent,
    InsuranceContact,
    InsuranceFollowUp,
    InsurancePolicy,
    InsurancePolicyEvent,
    InsurancePolicyTerm,
    Prospect,
    ProspectEvent,
    RenewalCase,
    RenewalCaseEvent,
    RenewalFollowUp,
    RenewalReminder,
)


def acting_employee(user):
    """The caller's active employee record, or None (also None without Insurance access)."""
    from apps.org.models import Employee

    if not has_insurance_access(user):
        return None
    return Employee.objects.filter(user_id=user.pk, is_active=True).first()


# --- RM-internal client confidentiality (apps.clients.confidentiality) -----------------------


def _verified_client_ids():
    """Insurance clients with a relationship to a CRM client that a reviewer explicitly
    verified (apps.insurance.business_link)."""
    return business_link.verified_receipts().values("client_id")


def _unverified_linked_ids():
    """Insurance clients holding ANY CRM receipt nobody verified (for example one linked
    automatically before the verification rule)."""
    return business_link.unverified_receipts().values("client_id")


def _internal_linked_ids():
    """Any receipt of an RM-internal client, verified or not."""
    internal = confidentiality.internal_client_ids()
    return InsuranceBusinessReceipt.objects.filter(
        Q(source_transaction__client_id__in=internal) | Q(crm_link__cfs_client_id__in=internal)
    ).values("client_id")


def hidden_insurance_client_pks():
    """What a Digital Marketing holder may not see: every Insurance client WITHOUT an
    explicitly verified CRM relationship (manual records cannot be told apart from an
    RM-internal client, and are never matched by name, mobile or PAN), every client that also
    holds an unverified CRM receipt, and every client linked to an RM-internal one."""
    return InsuranceClient.objects.filter(
        ~Q(pk__in=_verified_client_ids())
        | Q(pk__in=_unverified_linked_ids())
        | Q(pk__in=_internal_linked_ids())
    ).values("pk")


def _confidential(queryset, user, field: str):
    if not confidentiality.is_restricted_viewer(user):
        return queryset
    return (
        queryset.filter(**{f"{field}__in": _verified_client_ids()})
        .exclude(**{f"{field}__in": _unverified_linked_ids()})
        .exclude(**{f"{field}__in": _internal_linked_ids()})
    )


# --- prospects ------------------------------------------------------------------------------


def prospects(user):
    me = acting_employee(user)
    if me is None:
        return Prospect.objects.none()
    if confidentiality.is_restricted_viewer(user):
        # A prospect has no CRM relationship at all. Its contacts, follow-ups and history read
        # through this function, so they are hidden with it.
        return Prospect.objects.none()
    return Prospect.objects.filter(
        Q(responsible_employee=me) | Q(responsible_employee__isnull=True, created_by_id=user.pk)
    )


def prospect_events(user):
    return ProspectEvent.objects.filter(prospect__in=prospects(user).values("pk"))


def prospect_contacts(user):
    return InsuranceContact.objects.filter(prospect__in=prospects(user).values("pk"))


def prospect_follow_ups(user):
    return InsuranceFollowUp.objects.filter(prospect__in=prospects(user).values("pk"))


# --- clients --------------------------------------------------------------------------------


def clients(user):
    me = acting_employee(user)
    if me is None:
        return InsuranceClient.objects.none()
    via_policy = InsurancePolicy.objects.filter(client_id=OuterRef("pk"), responsible_employee=me)
    via_case = RenewalCase.objects.filter(policy__client_id=OuterRef("pk"), assigned_to=me)
    mine = InsuranceClient.objects.filter(
        Q(responsible_employee=me) | Exists(via_policy) | Exists(via_case)
    )
    return _confidential(mine, user, "pk")


def unassigned_clients(user):
    """The manager's queue: clients nobody is responsible for. Empty for everyone else."""
    if not is_insurance_manager(user):
        return InsuranceClient.objects.none()
    queue = InsuranceClient.objects.filter(responsible_employee__isnull=True)
    return _confidential(queue, user, "pk")


def clients_for_assignment(user):
    """Clients a manager may assign / hand over: their own scope plus the unassigned queue."""
    if not is_insurance_manager(user):
        return InsuranceClient.objects.none()
    assignable = InsuranceClient.objects.filter(
        Q(pk__in=clients(user).values("pk")) | Q(responsible_employee__isnull=True)
    )
    return _confidential(assignable, user, "pk")


def owned_clients(user):
    """Clients the caller is the RESPONSIBLE employee of (receipts, history and every call)."""
    me = acting_employee(user)
    if me is None:
        return InsuranceClient.objects.none()
    return _confidential(InsuranceClient.objects.filter(responsible_employee=me), user, "pk")


def client_events(user):
    return InsuranceClientEvent.objects.filter(client__in=owned_clients(user).values("pk"))


def receipts(user):
    # a revoked or rejected relationship is never shown or corrected as business received
    return business_link.without_revoked(
        InsuranceBusinessReceipt.objects.filter(client__in=owned_clients(user).values("pk"))
    )


def calls(user):
    me = acting_employee(user)
    if me is None:
        return InsuranceClientCall.objects.none()
    visible = clients(user).values("pk")
    return InsuranceClientCall.objects.filter(client__in=visible).filter(
        Q(client__responsible_employee=me) | Q(called_by_id=user.pk)
    )  # `visible` already applies the confidentiality rule


# --- policies -------------------------------------------------------------------------------


def policies(user):
    me = acting_employee(user)
    if me is None:
        return InsurancePolicy.objects.none()
    via_case = RenewalCase.objects.filter(policy_id=OuterRef("pk"), assigned_to=me)
    mine = InsurancePolicy.objects.filter(
        Q(client__responsible_employee=me) | Q(responsible_employee=me) | Exists(via_case)
    )
    return _confidential(mine, user, "client_id")


def policy_terms(user):
    return InsurancePolicyTerm.objects.filter(policy__in=policies(user).values("pk"))


def policy_events(user):
    return InsurancePolicyEvent.objects.filter(policy__in=policies(user).values("pk"))


# --- renewal cases --------------------------------------------------------------------------


def cases(user):
    me = acting_employee(user)
    if me is None:
        return RenewalCase.objects.none()
    mine = RenewalCase.objects.filter(
        Q(assigned_to=me)
        | Q(policy__responsible_employee=me)
        | Q(policy__client__responsible_employee=me)
    )
    return _confidential(mine, user, "policy__client_id")


def case_events(user):
    return RenewalCaseEvent.objects.filter(case__in=cases(user).values("pk"))


def case_follow_ups(user):
    return RenewalFollowUp.objects.filter(case__in=cases(user).values("pk"))


def case_reminders(user):
    return RenewalReminder.objects.filter(term__in=policy_terms(user).values("pk"))


# --- can_see helpers (existence checks that never reveal why) ---------------------------------


def can_see_prospect(user, prospect_id) -> bool:
    return prospects(user).filter(pk=prospect_id).exists()


def can_see_client(user, client_id) -> bool:
    return clients(user).filter(pk=client_id).exists()


def can_see_policy(user, policy_id) -> bool:
    return policies(user).filter(pk=policy_id).exists()


def can_see_case(user, case_id) -> bool:
    return cases(user).filter(pk=case_id).exists()


def can_see_employee_case(employee, case) -> bool:
    """Whether `employee` (an org.Employee) could see `case` under the case rule: used before a
    renewal case or its task is handed to them (the new assignee must be able to see it)."""
    return (
        case.assigned_to_id == employee.pk
        or case.policy.responsible_employee_id == employee.pk
        or case.policy.client.responsible_employee_id == employee.pk
    )
