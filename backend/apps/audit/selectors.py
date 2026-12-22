from datetime import datetime, time, timedelta

from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django.utils.dateparse import parse_date, parse_datetime

from apps.core.errors import FieldValidationError
from apps.core.timeutils import ist_datetime

from .models import AuditLog


def _parse_bound(raw: str, field: str, *, end: bool) -> datetime:
    """Accepts an ISO datetime, or a date meaning that whole day in IST."""
    # Date first: on Python 3.11+ parse_datetime() also accepts a bare date (as a naive
    # midnight), which would wrongly trigger the "timezone offset" error below.
    try:
        day = parse_date(raw)
        value = None if day is not None else parse_datetime(raw)
    except ValueError:  # well-formed but impossible, e.g. 2026-13-01
        raise FieldValidationError(fields={field: ["Not a real date."]}) from None
    if day is not None:
        start = ist_datetime(day, time(0, 0))
        return start + timedelta(days=1) if end else start
    if value is None:
        raise FieldValidationError(fields={field: ["Use YYYY-MM-DD or an ISO datetime."]})
    if value.tzinfo is None:
        raise FieldValidationError(fields={field: ["Include a timezone offset."]})
    return value


# Audit rows of business records whose module the reader may not open are hidden (security
# fix A-3): holding audit.view_audit_log (HR, Admin) is not a licence to read leads, clients,
# transactions or incentives through their history. Prefix -> the permission needed.
RESTRICTED_ENTITY_PREFIXES = (
    ("lead", "leads.view_all_leads"),
    ("client", "clients.view_all_clients"),
    ("portfolio", "clients.view_all_clients"),
    ("crm_", "crm.view_all_activities"),
    ("incentive", "incentives.view_incentives"),
    # "insurance" is not listed: it follows the exact Insurance access rule (role + active login +
    # active employee), not a plain permission check - see _hides_insurance().
)


def _hides_insurance(user) -> bool:
    """Insurance audit rows are readable only with exact Insurance access. A directly granted
    permission or superuser status does not count."""
    from apps.insurance.access import has_insurance_access  # local: avoid an import cycle

    return not has_insurance_access(user)


def hidden_entity_prefixes(user) -> list[str]:
    if user is None:
        return [*(prefix for prefix, _ in RESTRICTED_ENTITY_PREFIXES), "insurance"]
    hidden = [prefix for prefix, perm in RESTRICTED_ENTITY_PREFIXES if not user.has_perm(perm)]
    if _hides_insurance(user):
        hidden.append("insurance")
    return hidden


def _insurance_scope_q(user) -> Q:
    """Insurance audit rows the reader may see: only rows whose entity is inside THEIR assigned
    scope (apps.insurance.scope; a manager's scope adds the unassigned-client queue). Anything
    that cannot be resolved to such a record (reference data, approvals, refusals recorded under
    another entity type, deleted records) matches nothing, so it stays hidden."""
    from apps.insurance import scope  # local: avoid an import cycle

    def ids(queryset):
        return queryset.annotate(_audit_key=Cast("pk", CharField())).values("_audit_key")

    visible = (
        ("insurance_prospect", scope.prospects(user)),
        ("insurance_contact", scope.prospect_contacts(user)),
        ("insurance_follow_up", scope.prospect_follow_ups(user)),
        ("insurance_client", scope.clients(user)),
        ("insurance_client", scope.unassigned_clients(user)),
        ("insurance_client_call", scope.calls(user)),
        ("insurance_policy", scope.policies(user)),
        ("insurance_renewal_case", scope.cases(user)),
    )
    allowed = Q(pk__in=[])
    for entity_type, queryset in visible:
        allowed |= Q(entity_type=entity_type, entity_id__in=ids(queryset))
    return allowed


def exclude_confidential_rows(qs, user):
    """RM Add Client. Rows carrying internal-entry LEAD data are kept only for an Admin without
    Digital Marketing access (apps.leads.internal). Rows about an RM-internal CLIENT or its
    records are removed for every Digital Marketing holder (apps.clients.confidentiality)."""
    from apps.clients import confidentiality  # local: avoid an import cycle
    from apps.leads import internal

    if not internal.can_see_internal_leads(user):
        qs = qs.exclude(internal.hidden_audit_q())
    if confidentiality.is_restricted_viewer(user):
        qs = qs.exclude(confidentiality.audit_q())
    return qs


def search(params, user=None):
    qs = AuditLog.objects.select_related("actor_user")
    for prefix in hidden_entity_prefixes(user):
        qs = qs.exclude(entity_type__startswith=prefix)
    qs = exclude_confidential_rows(qs, user)
    if _hides_insurance(user):
        qs = qs.exclude(action__startswith="insurance.")
    else:
        is_insurance_row = Q(entity_type__startswith="insurance") | Q(
            action__startswith="insurance."
        )
        qs = qs.filter(~is_insurance_row | _insurance_scope_q(user))
    if actor := params.get("actor"):
        if not str(actor).isdigit():
            raise FieldValidationError(fields={"actor": ["Must be a user id."]})
        qs = qs.filter(actor_user_id=int(actor))
    if action := params.get("action"):
        qs = qs.filter(action=action)
    if entity_type := params.get("entity_type"):
        qs = qs.filter(entity_type=entity_type)
    if entity_id := params.get("entity_id"):
        qs = qs.filter(entity_id=str(entity_id))
    if raw_from := params.get("from"):
        qs = qs.filter(occurred_at__gte=_parse_bound(raw_from, "from", end=False))
    if raw_to := params.get("to"):
        qs = qs.filter(occurred_at__lt=_parse_bound(raw_to, "to", end=True))
    return qs.order_by("-occurred_at", "-id")


LOGIN_OUTCOMES = {
    "SUCCESS": "auth.login",
    "FAILED": "auth.login_failed",
    "SIGN_OUT": "auth.logout",
}


def login_history(params):
    """Dec 2026: the sign-in trail, read from the append-only audit log (no second copy).

    One row per `auth.login` (success), `auth.login_failed`, `auth.logout`. Optional filters:
    `outcome` = SUCCESS | FAILED | SIGN_OUT, `email` = case-insensitive text in the account or the
    attempted email, `actor` = user id, `from` / `to` = IST days (or ISO datetimes). Newest first.
    A password is never stored in these rows (the audit scrubber removes it) and is never returned.
    """
    qs = AuditLog.objects.select_related("actor_user").filter(action__in=LOGIN_OUTCOMES.values())
    if outcome := (params.get("outcome") or "").strip():
        action = LOGIN_OUTCOMES.get(outcome.upper())
        if action is None:
            raise FieldValidationError(fields={"outcome": ["Use SUCCESS, FAILED or SIGN_OUT."]})
        qs = qs.filter(action=action)
    if email := (params.get("email") or "").strip():
        qs = qs.filter(
            Q(context__actor_email__icontains=email)
            | Q(context__attempted_email__icontains=email)
            | Q(actor_user__email__icontains=email)
        )
    if actor := params.get("actor"):
        if not str(actor).isdigit():
            raise FieldValidationError(fields={"actor": ["Must be a user id."]})
        qs = qs.filter(actor_user_id=int(actor))
    if raw_from := params.get("from"):
        qs = qs.filter(occurred_at__gte=_parse_bound(raw_from, "from", end=False))
    if raw_to := params.get("to"):
        qs = qs.filter(occurred_at__lt=_parse_bound(raw_to, "to", end=True))
    return qs.order_by("-occurred_at", "-id")
