"""RM-internal client confidentiality (owner decision, Dec 2026): anyone with Digital Marketing
access must not see personal details of a client added through RM Add Client, whatever else they
hold (Admin role or permissions included). This is the ONE rule for client data; every module
that lists, shows, searches or changes client records uses it.

- WHO is restricted: apps.leads.internal.holds_marketing_access - the Digital Marketing
  Executive role, or any permission only that role grants, however held (a superuser reports
  every permission and is restricted too). Everyone else keeps their existing access.
- WHICH clients: those whose source lead is an internal entry, or that have an intake record.
- HOW: a restricted client does not exist for that user - left out of querysets (so counts,
  pages and searches never include it), and a direct id answers exactly like a missing one,
  before any state or version check.
- AGGREGATES: a total, score, percentage or summary calculated over data which may include such
  a client cannot generally be separated from it, so a restricted user gets one generic "not
  available" answer instead - never zero, never a recalculated figure. The generic answer for
  blocked paths depends only on WHO asks, never on whether an RM-internal client exists.
- APPROVED SELF-KRA EXCEPTION (2 Jan 2027): a user in the Digital Marketing Executive role may
  read only their OWN monthly headline KRA score (10-point scaled score), band and month state
  through /performance/my/kra-scores/. This intentionally discloses that one combined official
  monthly result even where hidden-client activity may have contributed to it. It does NOT grant
  KPI or component breakdowns, annual totals, team reports, client/task details, or access to
  anyone else's result. Every other restricted aggregate remains unavailable.

KRA calculations never use this module: official figures are the same for every other reader,
and nothing here changes a calculation, a stored result or a snapshot."""

import re

from django.db.models import CharField, Q
from django.db.models.functions import Cast
from rest_framework import status
from rest_framework.permissions import BasePermission

from apps.core.errors import AppError
from apps.leads import internal

from .models import Client, ClientIntake

CLIENT_CODE_RE = re.compile(r"CFS-\d{5,}")


def is_restricted_viewer(user) -> bool:
    return internal.holds_marketing_access(user)


def internal_client_ids():
    """A subquery of the ids of RM-internal clients."""
    return Client.objects.filter(
        internal.internal_q("source_lead_id") | Q(pk__in=ClientIntake.objects.values("client_id"))
    ).values("pk")


def hide(queryset, user, field: str = "client_id"):
    """`queryset` without the rows whose `field` is a client this user may not see. Rows with no
    client stay. A user without Digital Marketing access gets the queryset unchanged."""
    if not is_restricted_viewer(user):
        return queryset
    return queryset.exclude(**{f"{field}__in": internal_client_ids()})


def hidden_from(user, client_id) -> bool:
    if client_id is None or not is_restricted_viewer(user):
        return False
    return internal_client_ids().filter(pk=client_id).exists()


def hidden_ids(user, client_ids) -> set[int]:
    """Which of `client_ids` this user may not see (empty for an unrestricted user)."""
    wanted = [i for i in client_ids if i is not None]
    if not wanted or not is_restricted_viewer(user):
        return set()
    return set(internal_client_ids().filter(pk__in=wanted).values_list("pk", flat=True))


# --- aggregates -------------------------------------------------------------------------------


class AggregateUnavailable(AppError):
    """The one answer for a withheld summary. It names no reason, record, count or person."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "summary_unavailable"
    message = "This summary is not available."


class OperationUnavailable(AppError):
    """The one answer for a blocked action. It never says whether anything matched."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "operation_unavailable"
    message = "This action is not available."


def require_unrestricted(user) -> None:
    """Refuse an action whose outcome could depend on a value held by a hidden record (a
    uniqueness check), or that would create a record the user could not see. Call it BEFORE any
    lookup, so a restricted user's answer is the same whatever exists. The uniqueness rules
    themselves are unchanged."""
    if is_restricted_viewer(user):
        raise OperationUnavailable()


def require_aggregate_access(user) -> None:
    if is_restricted_viewer(user):
        raise AggregateUnavailable()


class AggregateAccess(BasePermission):
    """List it AFTER a view's ordinary permission classes: a user without the role keeps the
    ordinary refusal. It runs before the handler, so a refused write changes nothing."""

    def has_permission(self, request, view):
        require_aggregate_access(request.user)
        return True


# --- tasks of an RM-internal client ------------------------------------------------------------


def internal_task_ids():
    """Generic tasks that exist only because of a hidden Insurance client (apps.insurance.scope):
    its renewal tasks."""
    from apps.insurance.models import RenewalCase
    from apps.insurance.scope import hidden_insurance_client_pks

    return RenewalCase.objects.filter(
        task_id__isnull=False, policy__client_id__in=hidden_insurance_client_pks()
    ).values("task_id")


# --- audit rows -------------------------------------------------------------------------------

# Audit entity types whose stored values are KPI, daily-progress or incentive figures.
AGGREGATE_AUDIT_ENTITIES = (
    "monthly_performance",
    "daily_progress",
    "daily_progress_record",
    "daily_progress_remark",
    "incentive_statement",
    "manual_task_override",  # a KRA component adjustment: a task, and why it was left out
)

# Keys of Insurance audit / history payloads that list ids of OTHER Insurance clients.
OTHER_INSURANCE_CLIENT_KEYS = ("possible_duplicates", "duplicate_confirmed")


def hidden_insurance_client_ids(user) -> set[int]:
    """Insurance clients this user may not see (empty for an unrestricted user)."""
    if not is_restricted_viewer(user):
        return set()
    from apps.insurance.scope import hidden_insurance_client_pks

    return {row["pk"] for row in hidden_insurance_client_pks()}


def without_hidden_clients(payload, hidden: set):
    """A stored Insurance payload without the ids of hidden clients in the lists that name other
    clients. The stored row is not changed; only what is returned."""
    if not hidden or not isinstance(payload, dict):
        return payload
    cleaned = dict(payload)
    for key in OTHER_INSURANCE_CLIENT_KEYS:
        if isinstance(cleaned.get(key), list):
            cleaned[key] = [i for i in cleaned[key] if i not in hidden]
    return cleaned


def _audit_rows(entity_type: str, queryset):
    keys = queryset.annotate(_audit_key=Cast("pk", CharField())).values("_audit_key")
    return Q(entity_type=entity_type, entity_id__in=keys)


def audit_q() -> Q:
    """Audit rows about an RM-internal client or a record that belongs to one, and every row
    carrying KPI, daily-progress or incentive figures. Used only for a restricted viewer.
    Insurance rows are not listed: the audit log already limits them to the reader's Insurance
    scope, which applies this rule (apps.insurance.scope)."""
    from apps.crm.models import BusinessTransaction, Opportunity, RmActivity, RmAppointment
    from apps.overdue.models import OverdueCase
    from apps.portfolio_changes.models import ProductChangeTask
    from apps.portfolio_holdings.models import BaselineSnapshot
    from apps.tasks.models import Task

    clients = internal_client_ids()
    rows = _audit_rows("client", Client.objects.filter(pk__in=clients))
    rows |= _audit_rows("task", Task.objects.filter(pk__in=internal_task_ids()))
    # an overdue case of such a task keeps the typed reason and review text
    rows |= _audit_rows("overdue_case", OverdueCase.objects.filter(task_id__in=internal_task_ids()))
    rows |= Q(entity_type__in=AGGREGATE_AUDIT_ENTITIES)
    # Deferred-check intake rows record the review outcome, including why something was not
    # accepted (apps.crm.transaction_intake): none of them is for a restricted reader.
    rows |= Q(entity_type="crm_transaction_intake")
    # Insurance work history names reviewers' decisions (apps.insurance.work).
    rows |= Q(entity_type="insurance_work_item")
    for entity_type, model, field in (
        ("crm_activity", RmActivity, "client_id"),
        ("crm_opportunity", Opportunity, "client_id"),
        ("crm_transaction", BusinessTransaction, "client_id"),
        ("crm_appointment", RmAppointment, "client_id"),
        ("portfolio_task", ProductChangeTask, "client_id"),
        ("portfolio_baseline_snapshot", BaselineSnapshot, "client_id"),
    ):
        rows |= _audit_rows(entity_type, model.objects.filter(**{f"{field}__in": clients}))
    for hook in _AUDIT_HOOKS:  # records owned by other apps
        rows |= hook(clients)
    return rows


# --- stored notification text -----------------------------------------------------------------


def _insurance_renewal_ids(notes) -> set[int]:
    """Renewal notifications name the Insurance client, not a CFS code: resolve the record in
    their dedup key and hide those whose Insurance client came from an RM-internal client."""
    from apps.insurance.models import InsurancePolicyTerm, RenewalCaseEvent
    from apps.insurance.scope import hidden_insurance_client_pks

    by_event, by_term = {}, {}
    for pk, _title, _body, key in notes:
        parts = key.split(":")
        if len(parts) < 2 or not parts[1].isdigit():
            continue
        if parts[0] in ("ins-renewal-assign", "ins-renewal-flag"):
            by_event.setdefault(int(parts[1]), []).append(pk)
        elif parts[0] == "ins-renewal-due":
            by_term.setdefault(int(parts[1]), []).append(pk)
    hidden_clients = hidden_insurance_client_pks()
    hidden = set()
    for model, found, path in (
        (RenewalCaseEvent, by_event, "case__policy__client_id"),
        (InsurancePolicyTerm, by_term, "policy__client_id"),
    ):
        if not found:
            continue
        for key in model.objects.filter(
            pk__in=found, **{f"{path}__in": hidden_clients}
        ).values_list("pk", flat=True):
            hidden.update(found[key])
    return hidden


# Other apps own the lookups for records only they know about. They register at start-up
# (their AppConfig.ready), so this module imports none of them:
#   audit hook:  clients (queryset of RM-internal clients) -> Q of audit rows to hide
#   notice hook: (notes, clients) -> ids of the notices to hide; notes are
#                (pk, title, body, dedup_key)
_AUDIT_HOOKS: list = []
_NOTICE_HOOKS: list = []


def register_audit_hook(hook) -> None:
    if hook not in _AUDIT_HOOKS:
        _AUDIT_HOOKS.append(hook)


def register_notice_hook(hook) -> None:
    if hook not in _NOTICE_HOOKS:
        _NOTICE_HOOKS.append(hook)


# Notices whose text is itself a count of Insurance records (the release on deactivation).
# ... and Insurance verification work notices, which are only ever for unrestricted people.
AGGREGATE_NOTICE_PREFIXES = ("ins-deact:", "ins-work:")


# --- who may be told: live signals and e-mail --------------------------------------------------


def users_allowed_for_client(users, client_id) -> list:
    """`users` without anyone who may not see this client (unchanged for any other client)."""
    people = [u for u in users if u is not None]
    if client_id is None or not internal_client_ids().filter(pk=client_id).exists():
        return people
    return [u for u in people if not is_restricted_viewer(u)]


def task_hidden_from(user, task_id) -> bool:
    if task_id is None or not is_restricted_viewer(user):
        return False
    return internal_task_ids().filter(task_id=task_id).exists()


def user_ids_allowed_for_task(user_ids, task_id) -> list[int]:
    ids = list(user_ids)
    if task_id is None or not internal_task_ids().filter(task_id=task_id).exists():
        return ids
    from django.contrib.auth import get_user_model

    people = get_user_model().objects.filter(pk__in=ids)
    return [u.pk for u in people if not is_restricted_viewer(u)]


def visible_notifications(queryset, user):
    """The user's notifications without those whose stored text is about an RM-internal client:
    text naming its Client ID, a notice another app recognises by its record (notice hooks), or
    an Insurance renewal notice of an Insurance client that came from one."""
    if not is_restricted_viewer(user):
        return queryset
    queryset = queryset.exclude(task_id__in=internal_task_ids())  # SLA / overdue notices
    notes = list(queryset.values_list("pk", "title", "body", "dedup_key"))
    codes = {pk: set(CLIENT_CODE_RE.findall(f"{title} {body}")) for pk, title, body, _ in notes}
    wanted = set().union(*codes.values()) if codes else set()
    secret = set()
    if wanted:
        named = Client.objects.filter(pk__in=internal_client_ids(), client_code__in=wanted)
        secret = set(named.values_list("client_code", flat=True))
    hidden = {pk for pk, found in codes.items() if found & secret}
    hidden |= _insurance_renewal_ids(notes)
    if _NOTICE_HOOKS:
        internal = internal_client_ids()
        for hook in _NOTICE_HOOKS:
            hidden |= hook(notes, internal)
    hidden |= {pk for pk, _t, _b, key in notes if key.startswith(AGGREGATE_NOTICE_PREFIXES)}
    return queryset.exclude(pk__in=hidden) if hidden else queryset
