"""RM Add Client: which leads are internal entries, and who may see them. This is the ONE shared
rule; every Marketing / Admin surface that can show a lead uses it.

A lead is internal when its original source is RM_INTERNAL_ENTRY or an intake record names it
(either is enough, so a gap in one never exposes the lead).

Only an active Admin who holds NO Digital Marketing access may see internal-entry lead details.
Digital Marketing access means the Digital Marketing Executive role OR any permission that only
that role grants, however it is held (role, another group, or granted directly to the user). A
superuser reports every permission and is therefore refused too (fail closed).

Marketing duplicate checks never see internal leads, whoever runs them (services.duplicates_of):
Marketing is not told that one exists."""

from django.apps import apps
from django.db.models import CharField, Q
from django.db.models.functions import Cast

from apps.accounts import roles

from . import perms
from .models import LeadOriginalSource, LeadSource

# Lead permissions the role seed gives to Digital Marketing only. view_all_leads and
# view_lead_source are not listed: Admin holds them too.
MARKETING_ONLY_PERMS = (
    perms.CREATE_LEAD,
    perms.EDIT_LEAD_DETAILS,
    perms.OVERRIDE_DUPLICATE,
    perms.ASSIGN_LEAD,
    perms.DECIDE_CLOSURE,
    perms.IMPORT_LEADS,
)


def holds_marketing_access_directly(user) -> bool:
    """Marketing access that does NOT come from any group: a superuser, or a lead permission
    granted to the account itself. It survives a change of the account's groups."""
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    codenames = [code.split(".")[1] for code in MARKETING_ONLY_PERMS]
    return user.user_permissions.filter(
        content_type__app_label=MARKETING_ONLY_PERMS[0].split(".")[0], codename__in=codenames
    ).exists()


def holds_marketing_access(user) -> bool:
    if user is None or not user.is_authenticated:
        return False
    if user.groups.filter(name=roles.DIGITAL_MARKETING_EXECUTIVE).exists():
        return True
    return any(user.has_perm(code) for code in MARKETING_ONLY_PERMS)


def can_see_internal_leads(user) -> bool:
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    if not user.groups.filter(name=roles.ADMIN).exists():
        return False
    return not holds_marketing_access(user)


def _by_source():
    return LeadOriginalSource.objects.filter(source_code=LeadSource.RM_INTERNAL_ENTRY).values(
        "lead_id"
    )


def _by_intake():
    return apps.get_model("clients", "ClientIntake").objects.values("lead_id")


def internal_q(field: str = "pk") -> Q:
    """A filter matching rows whose `field` holds the id of an internal-entry lead."""
    return Q(**{f"{field}__in": _by_source()}) | Q(**{f"{field}__in": _by_intake()})


def is_internal(lead_id) -> bool:
    return (
        _by_source().filter(lead_id=lead_id).exists()
        or _by_intake().filter(lead_id=lead_id).exists()
    )


def hidden_from(user, lead_id) -> bool:
    return is_internal(lead_id) and not can_see_internal_leads(user)


# --- audit rows -------------------------------------------------------------------------------


def _text_ids(queryset, field):
    return queryset.annotate(_audit_key=Cast(field, CharField())).values("_audit_key")


def hidden_audit_q() -> Q:
    """Audit rows that carry internal-entry lead data, for readers who may not see it: every
    row of an internal lead, the conversion row of its client (it names the lead and holds the
    entered details), and every intake / intake-refusal row."""
    Client = apps.get_model("clients", "Client")
    lead_ids = (
        _text_ids(_by_source(), "lead_id"),
        _text_ids(_by_intake(), "lead_id"),
    )
    converted_clients = Client.objects.filter(
        Q(source_lead_id__in=_by_source()) | Q(source_lead_id__in=_by_intake())
    )
    return (
        Q(entity_type="lead", entity_id__in=lead_ids[0])
        | Q(entity_type="lead", entity_id__in=lead_ids[1])
        | Q(
            entity_type="client",
            action="client.converted",
            entity_id__in=_text_ids(converted_clients, "pk"),
        )
        | Q(entity_type__startswith="client_intake")
    )
