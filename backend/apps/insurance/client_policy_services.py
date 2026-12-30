"""Insurance Client Master, insurers, policies and renewal terms (2 Nov 2026).

Separate from the CFS Client Master (apps.clients): nothing here reads or writes apps.clients.

Every public function:
- re-checks the exact Insurance access rule (has_insurance_access), after the view's
  HasInsuranceAccess, AND the assigned-only scope (apps.insurance.scope): a record the caller may
  not see answers exactly like one that does not exist;
- runs in one database transaction, locks the rows it changes and checks the record version
  (409 version_conflict on a stale form);
- writes an append-only history row (InsuranceClientEvent / InsurancePolicyEvent, protected by
  database triggers from migration 0008) with the previous and new values, and a general audit row.
  General audit rows carry no personal data (field names only); they are also hidden from users
  without Insurance access (apps.audit.selectors). Insurers have no history table, so their changes
  are recorded through audit.record only (approved D-D).

Policy numbers (approved Q2, D4 revised):
- one normalisation rule: keep ASCII letters and digits, upper-case
  (Python: _NUMBER_STRIP; SQL: _number_key_sql(), the same pattern);
- a number may repeat across the terms of the SAME policy, but no number, current or historical,
  may belong to a DIFFERENT policy;
- every write of a policy number goes through reserve_policy_numbers(): transaction-scoped
  advisory locks on every number involved, taken in sorted order, THEN the check of current and
  historical numbers, inside the same transaction as the write. A second transaction for the same
  number waits for the first to commit and then sees its rows (PostgreSQL READ COMMITTED).
  The unique policy_number_key column (migration 0007) remains as a backstop for current numbers.
"""

import re
import zlib
from datetime import date
from urllib.parse import urlsplit

from django.db import IntegrityError, connection, transaction
from django.db.models import F, Func, Max, OuterRef, Q, Subquery, Value
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Concat
from django.utils import timezone

from apps.audit.services import record
from apps.clients import confidentiality
from apps.core.errors import FieldValidationError
from apps.leads.phone import PhoneError, normalize_phone

from . import business_link, renewal_dates, renewal_services, scope
from .access import INSURANCE_DEPARTMENT_CODE, has_insurance_access, is_insurance_manager
from .errors import (
    DuplicateInsuranceClientFound,
    InsuranceAccessDenied,
    InsuranceBusinessReceiptNotFound,
    InsuranceClientNotFound,
    InsuranceCompanyNotFound,
    InsurancePolicyNotFound,
    InsuranceRecordVersionConflict,
    InsuranceStateConflict,
    InsurerNameInUse,
    PolicyNumberInUse,
)
from .models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientEvent,
    InsuranceCompany,
    InsuranceOption,
    InsurancePolicy,
    InsurancePolicyEvent,
    InsurancePolicyTerm,
    OptionKind,
    Prospect,
    ProspectStatus,
    RenewalCase,
)
from .ownership import refuse_verifier_self_ownership
from .premium import parse_premium
from .services import _responsible, name_key

_POLICY_NUMBER_LOCK = 7202  # pg_advisory_xact_lock(namespace, key); prospects use 7201
_CLIENT_DUPLICATE_LOCK = 7203
_NUMBER_STRIP = re.compile(r"[^A-Za-z0-9]")
_NUMBER_ALLOWED = re.compile(r"^[A-Za-z0-9 ./\-]+$")
_NUMBER_SQL_PATTERN = "[^A-Za-z0-9]"  # must stay identical to _NUMBER_STRIP
MAX_TEXT = 2000
DUPLICATES_SHOWN = 10
BUCKETS = ("overdue", "grace", "today", "days_1_7", "days_8_15", "days_16_30", "days_30_plus")

# Renewal OUTCOME of the current term (3 Nov 2026), kept apart from the policy LIFECYCLE status:
# - RENEWED: a new term was added (renew_policy); it then becomes the current term.
# - DECLINED: the client refused; recorded as an append-only policy event on the current term
#   with a mandatory reason, the actor and the time. No term is created.
# - PENDING: neither. A RENEWAL_REOPENED event (mandatory reason) undoes a decline.
# No new column: the latest RENEWAL_DECLINED / RENEWAL_REOPENED event of the current term decides.
RENEWAL_DECLINED = "RENEWAL_DECLINED"
RENEWAL_REOPENED = "RENEWAL_REOPENED"
RENEWAL_DECISIONS = {"decline": RENEWAL_DECLINED, "reopen": RENEWAL_REOPENED}
RENEWAL_FILTERS = ("pending", "declined", "renewed")
MAX_REASON = 1000


# --- shared helpers ---------------------------------------------------------------------------


def _require_access(actor) -> None:
    if not has_insurance_access(actor):
        raise InsuranceAccessDenied()


def _text(data, key, max_len, *, required=False, label="This field") -> str:
    value = data.get(key)
    value = "" if value is None else str(value).strip()
    if required and not value:
        raise FieldValidationError(fields={key: [f"{label} is required."]})
    if len(value) > max_len:
        raise FieldValidationError(fields={key: [f"At most {max_len} characters."]})
    return value


def _https(raw) -> str:
    """Portal URL: blank, or an https:// address. Never credentials (approved decision 1)."""
    value = "" if raw is None else str(raw).strip()
    if not value:
        return ""
    if len(value) > 500:
        raise FieldValidationError(fields={"portal_url": ["At most 500 characters."]})
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError:
        parts = None
    if parts is None or parts.scheme.lower() != "https" or not parts.hostname:
        raise FieldValidationError(
            fields={"portal_url": ["Enter a valid address starting with https://."]}
        )
    if parts.username or parts.password:
        raise FieldValidationError(
            fields={"portal_url": ["Do not put a username or password in the address."]}
        )

    return value


def _amount(raw, field, *, required) -> tuple:
    """Rupee amount through the shared premium parser, errors reported on `field`."""
    try:
        amount, text = parse_premium(raw)
    except FieldValidationError as exc:
        raise FieldValidationError(
            fields={field: exc.fields.get("estimated_premium", [])}
        ) from None
    if amount is None and required:
        raise FieldValidationError(fields={field: ["This field is required."]})
    return amount, text


def _person(user):
    return None if user is None else (user.get_full_name() or user.email)


def _employee_name(employee):
    return None if employee is None else employee.full_name


def _diff(before: dict, after: dict) -> dict:
    return {k: {"old": before[k], "new": after[k]} for k in after if before[k] != after[k]}


# --- insurers -------------------------------------------------------------------------------


def _company_values(company) -> dict:
    return {
        "name": company.name,
        "portal_name": company.portal_name,
        "portal_url": company.portal_url,
        "is_active": company.is_active,
    }


def _company_name(data) -> tuple[str, str]:
    name = _text(data, "name", 160, required=True, label="Insurer name")
    key = name_key(name)
    if not key or len(key) > 160:
        raise FieldValidationError(fields={"name": ["Enter a valid insurer name."]})
    return name, key


def _insurer_name_free(key, exclude_id=None) -> None:
    qs = InsuranceCompany.objects.filter(name_key=key)
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    if qs.exists():
        raise InsurerNameInUse(fields={"name": ["An insurer with this name already exists."]})


def _save_company(company) -> None:
    try:
        with transaction.atomic():  # savepoint: a lost race on name_key becomes a 409
            company.save()
    except IntegrityError:
        raise InsurerNameInUse(
            fields={"name": ["An insurer with this name already exists."]}
        ) from None


@transaction.atomic
def create_company(*, actor, data: dict) -> InsuranceCompany:
    _require_access(actor)
    name, key = _company_name(data)
    portal_name = _text(data, "portal_name", 120)
    portal_url = _https(data.get("portal_url"))
    _insurer_name_free(key)
    company = InsuranceCompany(
        name=name,
        name_key=key,
        portal_name=portal_name,
        portal_url=portal_url,
        created_by=actor,
    )
    _save_company(company)
    record(
        action="insurance.company_created",
        entity_type="insurance_company",
        entity_id=company.pk,
        actor=actor,
        new=_company_values(company),
    )
    return company


@transaction.atomic
def update_company(*, actor, company_id: int, data: dict) -> InsuranceCompany:
    """Name, portal details and is_active (deactivate / reactivate). Never deleted.
    InsuranceCompany has no version column (no migration allowed): the row is locked and every
    change is audited with its previous and new values."""
    _require_access(actor)
    company = InsuranceCompany.objects.select_for_update().filter(pk=company_id).first()
    if company is None:
        raise InsuranceCompanyNotFound()
    before = _company_values(company)
    if "name" in data:
        company.name, company.name_key = _company_name(data)
        _insurer_name_free(company.name_key, exclude_id=company.pk)
    if "portal_name" in data:
        company.portal_name = _text(data, "portal_name", 120)
    if "portal_url" in data:
        company.portal_url = _https(data["portal_url"])
    if "is_active" in data:
        company.is_active = bool(data["is_active"])
    changes = _diff(before, _company_values(company))
    if not changes:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    _save_company(company)
    action = "insurance.company_updated"
    if set(changes) == {"is_active"}:
        action = (
            "insurance.company_reactivated"
            if company.is_active
            else "insurance.company_deactivated"
        )
    record(
        action=action,
        entity_type="insurance_company",
        entity_id=company.pk,
        actor=actor,
        old={k: v["old"] for k, v in changes.items()},
        new={k: v["new"] for k, v in changes.items()},
    )
    return company


# --- clients ------------------------------------------------------------------------------


def _client_values(client) -> dict:
    """What the client's history records (access-controlled Insurance event table only)."""
    prospect = client.source_prospect
    return {
        "name": client.name,
        "mobile": client.mobile,
        "email": client.email,
        "address": client.address,
        "remarks": client.remarks,
        "responsible_employee": _employee_name(client.responsible_employee),
        "source_prospect": None if prospect is None else prospect.serial,
        "is_active": client.is_active,
    }


def _mobile(data) -> tuple[str, str]:
    raw = _text(data, "mobile", 24, required=True, label="Mobile number")
    try:
        return raw, normalize_phone(raw)
    except PhoneError as exc:
        raise FieldValidationError(fields={"mobile": [str(exc)]}) from None


def _client_name(data) -> tuple[str, str]:
    name = _text(data, "name", 150, required=True, label="Client name")
    key = name_key(name)
    if not key or len(key) > 150:
        raise FieldValidationError(fields={"name": ["Enter a valid client name."]})
    return name, key


def _lock_client_keys(name_key_value: str, mobile_key: str) -> None:
    """Serialise duplicate review for the same name or the same mobile (sorted order)."""
    keys = sorted({f"n:{name_key_value}", f"m:{mobile_key}"})
    with connection.cursor() as cursor:
        for key in keys:
            digest = zlib.crc32(key.encode()) - 2**31
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [_CLIENT_DUPLICATE_LOCK, digest])


def _client_duplicates(actor, name_key_value, mobile_key, exclude_id=None) -> list[dict]:
    """Only clients the caller may see: another user's clients are never revealed."""
    qs = scope.clients(actor).filter(Q(name_key=name_key_value) | Q(mobile_key=mobile_key))
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    rows = qs.order_by("id")[:DUPLICATES_SHOWN]
    return [
        {
            "id": c.pk,
            "name": c.name,
            "mobile": c.mobile,
            "is_active": c.is_active,
            "matched_on": [
                label
                for label, hit in (
                    ("name", c.name_key == name_key_value),
                    ("mobile", c.mobile_key == mobile_key),
                )
                if hit
            ],
        }
        for c in rows
    ]


def _review_client_duplicates(actor, name_key_value, mobile_key, *, confirmed, exclude_id=None):
    """Approved decision 3 / D-E: warn and require explicit confirmation; never a hard block."""
    _lock_client_keys(name_key_value, mobile_key)
    matches = _client_duplicates(actor, name_key_value, mobile_key, exclude_id=exclude_id)
    if matches and not confirmed:
        raise DuplicateInsuranceClientFound(fields={"duplicates": matches})
    return [m["id"] for m in matches]


def _converted_prospect(actor, raw, field: str):
    """Only a CONVERTED prospect the caller may see can be linked (several clients may share one).
    The row is locked against a concurrent status change; it is never modified."""
    try:
        prospect_id = int(raw)
    except (TypeError, ValueError):
        raise FieldValidationError(fields={field: ["Choose a prospect."]}) from None
    prospect = (
        Prospect.objects.select_for_update(no_key=True, of=("self",))
        .filter(pk=prospect_id, pk__in=scope.prospects(actor).values("pk"))
        .first()
    )
    if prospect is None:
        raise FieldValidationError(fields={field: ["Prospect not found."]})
    if prospect.status != ProspectStatus.CONVERTED:
        raise FieldValidationError(fields={field: ["Only a converted prospect can be linked."]})
    return prospect


def _audit_client(action, client, actor, fields=None, extra=None) -> None:
    """General audit row without personal data: ids and changed field names only."""
    record(
        action=action,
        entity_type="insurance_client",
        entity_id=client.pk,
        actor=actor,
        new={"fields": sorted(fields)} if fields else None,
        extra=extra,
    )


def _lock_client(actor, client_id, version=None, *, queue=False):
    """Lock a client the caller may see. queue=True also admits the manager's unassigned-client
    queue (used only by assign_client)."""
    visible = scope.clients_for_assignment(actor) if queue else scope.clients(actor)
    client = (
        InsuranceClient.objects.select_for_update(of=("self",))
        .select_related("responsible_employee", "source_prospect")
        .filter(pk=client_id, pk__in=visible.values("pk"))
        .first()
    )
    if client is None:
        raise InsuranceClientNotFound()
    if version is not None and client.version != version:
        raise InsuranceRecordVersionConflict()
    return client


@transaction.atomic
def create_client(*, actor, data: dict) -> InsuranceClient:
    _require_access(actor)
    confidentiality.require_unrestricted(actor)  # a manual client has no verified CRM link
    name, key = _client_name(data)
    mobile, mobile_key = _mobile(data)
    email = _text(data, "email", 254)
    address = _text(data, "address", MAX_TEXT)
    remarks = _text(data, "remarks", MAX_TEXT)
    responsible = _responsible(actor, data.get("responsible_employee"), create=True)
    prospect = None
    if data.get("source_prospect") not in (None, ""):
        prospect = _converted_prospect(actor, data["source_prospect"], "source_prospect")
    matched = _review_client_duplicates(
        actor, key, mobile_key, confirmed=bool(data.get("confirm_duplicate"))
    )
    client = InsuranceClient.objects.create(
        name=name,
        name_key=key,
        mobile=mobile,
        mobile_key=mobile_key,
        email=email,
        address=address,
        remarks=remarks,
        responsible_employee=responsible,
        source_prospect=prospect,
        created_by=actor,
        updated_by=actor,
    )
    changes = {"values": _client_values(client)}
    if matched:
        changes["duplicate_confirmed"] = matched
    InsuranceClientEvent.objects.create(
        client=client, event_type="CREATED", changes=changes, actor=actor
    )
    _audit_client(
        "insurance.client_created",
        client,
        actor,
        extra={"duplicate_confirmed": matched} if matched else None,
    )
    return client


CLIENT_EDITABLE = ("name", "mobile", "email", "address", "remarks", "responsible_employee")


@transaction.atomic
def update_client(*, actor, client_id: int, version: int, data: dict) -> InsuranceClient:
    """Edit details. Prospect links change only through link_prospect / unlink_prospect, and
    activation only through set_client_active."""
    _require_access(actor)
    unknown = sorted(set(data) - set(CLIENT_EDITABLE) - {"confirm_duplicate"})
    if unknown:
        raise FieldValidationError(
            fields={k: ["This field cannot be changed here."] for k in unknown}
        )
    client = _lock_client(actor, client_id, version)
    before = _client_values(client)
    if "name" in data:
        client.name, client.name_key = _client_name(data)
    if "mobile" in data:
        client.mobile, client.mobile_key = _mobile(data)
    for key, limit in (("email", 254), ("address", MAX_TEXT), ("remarks", MAX_TEXT)):
        if key in data:
            setattr(client, key, _text(data, key, limit))
    if "responsible_employee" in data:
        owner = _responsible(
            actor, data["responsible_employee"], current_id=client.responsible_employee_id
        )
        refuse_verifier_self_ownership(actor, owner, client.pk)
        client.responsible_employee = owner
    changes = _diff(before, _client_values(client))
    if not changes:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    matched = []
    if "name" in changes or "mobile" in changes:
        matched = _review_client_duplicates(
            actor,
            client.name_key,
            client.mobile_key,
            confirmed=bool(data.get("confirm_duplicate")),
            exclude_id=client.pk,
        )
    client.version += 1
    client.updated_by = actor
    client.save()
    event = {"fields": changes}
    if matched:
        event["duplicate_confirmed"] = matched
    InsuranceClientEvent.objects.create(
        client=client, event_type="UPDATED", changes=event, actor=actor
    )
    _audit_client(
        "insurance.client_updated",
        client,
        actor,
        fields=changes,
        extra={"duplicate_confirmed": matched} if matched else None,
    )
    return client


@transaction.atomic
def set_client_active(*, actor, client_id: int, version: int, active: bool) -> InsuranceClient:
    _require_access(actor)
    if not isinstance(active, bool):
        raise FieldValidationError(fields={"active": ["Must be true or false."]})
    client = _lock_client(actor, client_id, version)
    if client.is_active == active:
        raise InsuranceStateConflict(
            "This client is already active." if active else "This client is already inactive."
        )
    if not active and client.policies.filter(status=InsurancePolicy.Status.ACTIVE).exists():
        raise InsuranceStateConflict("A client with active policies cannot be deactivated.")
    client.is_active = active
    client.version += 1
    client.updated_by = actor
    client.save(update_fields=["is_active", "version", "updated_by", "updated_at"])
    event_type = "ACTIVATED" if active else "DEACTIVATED"
    InsuranceClientEvent.objects.create(
        client=client,
        event_type=event_type,
        actor=actor,
        changes={"fields": {"is_active": {"old": not active, "new": active}}},
    )
    _audit_client(f"insurance.client_{event_type.lower()}", client, actor, fields={"is_active"})
    return client


def _prospect_ref(prospect):
    return (
        None
        if prospect is None
        else {"id": prospect.pk, "serial": prospect.serial, "name": prospect.name}
    )


@transaction.atomic
def link_prospect(*, actor, client_id: int, version: int, prospect_id) -> InsuranceClient:
    """Link a CONVERTED prospect. The prospect is never changed and gets no event."""
    _require_access(actor)
    client = _lock_client(actor, client_id, version)
    prospect = _converted_prospect(actor, prospect_id, "prospect")
    if client.source_prospect_id == prospect.pk:
        raise InsuranceStateConflict("This prospect is already linked to the client.")
    old = client.source_prospect
    client.source_prospect = prospect
    client.version += 1
    client.updated_by = actor
    client.save(update_fields=["source_prospect", "version", "updated_by", "updated_at"])
    InsuranceClientEvent.objects.create(
        client=client,
        event_type="PROSPECT_LINKED",
        actor=actor,
        changes={
            "fields": {
                "source_prospect": {"old": _prospect_ref(old), "new": _prospect_ref(prospect)}
            }
        },
    )
    _audit_client("insurance.client_prospect_linked", client, actor, fields={"source_prospect"})
    return client


@transaction.atomic
def unlink_prospect(*, actor, client_id: int, version: int) -> InsuranceClient:
    _require_access(actor)
    client = _lock_client(actor, client_id, version)
    if client.source_prospect_id is None:
        raise InsuranceStateConflict("No prospect is linked to this client.")
    old = client.source_prospect
    client.source_prospect = None
    client.version += 1
    client.updated_by = actor
    client.save(update_fields=["source_prospect", "version", "updated_by", "updated_at"])
    InsuranceClientEvent.objects.create(
        client=client,
        event_type="PROSPECT_UNLINKED",
        actor=actor,
        changes={"fields": {"source_prospect": {"old": _prospect_ref(old), "new": None}}},
    )
    _audit_client("insurance.client_prospect_unlinked", client, actor, fields={"source_prospect"})
    return client


# --- policy numbers -----------------------------------------------------------------------


def normalize_policy_number(raw) -> tuple[str, str]:
    """Returns (number as entered, trimmed; normalised key). Letters, digits, spaces, '.', '/'
    and '-' only, so the Python and SQL normalisations cannot disagree."""
    display = "" if raw is None else str(raw).strip()
    if not display:
        raise FieldValidationError(fields={"policy_number": ["Policy number is required."]})
    if len(display) > 100:
        raise FieldValidationError(fields={"policy_number": ["At most 100 characters."]})
    if not _NUMBER_ALLOWED.match(display):
        raise FieldValidationError(
            fields={"policy_number": ["Use letters, digits, spaces, '.', '/' and '-' only."]}
        )
    key = _NUMBER_STRIP.sub("", display).upper()
    if not key:
        raise FieldValidationError(fields={"policy_number": ["Enter a valid policy number."]})
    return display, key


def _number_key_sql(field="policy_number"):
    """The SQL twin of normalize_policy_number's key (for stored historical numbers)."""
    return Func(
        Func(
            F(field), Value(_NUMBER_SQL_PATTERN), Value(""), Value("g"), function="regexp_replace"
        ),
        function="upper",
    )


def _lock_policy_number(key: str) -> None:
    digest = zlib.crc32(key.encode("ascii")) - 2**31  # signed 32-bit; collisions only serialise
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [_POLICY_NUMBER_LOCK, digest])


def reserve_policy_numbers(*, keys, policy_id=None, actor=None) -> list[str]:
    """THE shared reservation step for every policy-number write (create, renew).
    Must run inside the transaction that then writes the number. Locks all keys in sorted order,
    then refuses any key used - currently or in any historical term - by a DIFFERENT policy."""
    if not connection.in_atomic_block:
        raise RuntimeError("reserve_policy_numbers must run inside a transaction")
    ordered = sorted(set(keys))
    for key in ordered:  # sorted: two transactions needing the same keys cannot deadlock
        _lock_policy_number(key)
    for key in ordered:
        current = InsurancePolicy.objects.filter(policy_number_key=key)
        historical = InsurancePolicyTerm.objects.annotate(number_key=_number_key_sql()).filter(
            number_key=key
        )
        if policy_id is not None:
            current = current.exclude(pk=policy_id)
            historical = historical.exclude(policy_id=policy_id)
        owner_id = (
            current.values_list("pk", flat=True).first()
            or historical.values_list("policy_id", flat=True).first()
        )
        if owner_id is not None:
            # The other policy's identity is shown only to someone who may see it; otherwise the
            # answer carries no id (a policy number is unique across the whole module).
            if actor is not None and scope.can_see_policy(actor, owner_id):
                raise PolicyNumberInUse(
                    fields={
                        "policy_number": [
                            f"This policy number is already used by another policy (#{owner_id})."
                        ],
                        "conflicting_policy": [str(owner_id)],
                    }
                )
            raise PolicyNumberInUse(
                fields={"policy_number": ["This policy number is already used by another policy."]}
            )
    return ordered


# --- policies -----------------------------------------------------------------------------


def _insurance_type(raw):
    try:
        option = InsuranceOption.objects.filter(
            pk=int(raw), kind=OptionKind.INSURANCE_TYPE, is_active=True
        ).first()
    except (TypeError, ValueError):
        option = None
    if option is None:
        raise FieldValidationError(fields={"insurance_type": ["Choose an insurance type."]})
    return option


def _type_details(option, data, field="insurance_type_details") -> str:
    """Requirement 3: custom text is mandatory for a type that requires details ("Other") and
    not accepted for the predefined types, whose standard value is the option itself."""
    value = _text(data, field, 200)
    if option is not None and option.requires_details and not value:
        raise FieldValidationError(
            fields={field: [f'Enter the custom type: "{option.label}" needs it.']}
        )
    if (option is None or not option.requires_details) and value:
        raise FieldValidationError(fields={field: ['Only needed when the type is "Other".']})
    return value


def _active_company(raw):
    try:
        company = InsuranceCompany.objects.filter(pk=int(raw), is_active=True).first()
    except (TypeError, ValueError):
        company = None
    if company is None:
        raise FieldValidationError(fields={"company": ["Choose an active insurer."]})
    return company


def _term_values(term) -> dict:
    return {
        "sequence": term.sequence,
        "policy_number": term.policy_number,
        "premium_amount": str(term.premium_amount),
        "premium_frequency": term.premium_frequency,
        "sum_insured": None if term.sum_insured is None else str(term.sum_insured),
        "start_date": term.start_date.isoformat(),
        "expiry_date": term.expiry_date.isoformat(),
        "renewal_date": term.renewal_date.isoformat() if term.renewal_date else None,
    }


def _renewal_date_input(raw, start):
    """Optional Renewal Date (a separate anchor date). Blank = not recorded. It may not precede the
    term's start date; it is otherwise free (it is NOT the expiry date)."""
    if raw in (None, ""):
        return None
    if not isinstance(raw, date):
        try:
            raw = date.fromisoformat(str(raw).strip())
        except ValueError:
            raise FieldValidationError(
                fields={"renewal_date": ["Use the format YYYY-MM-DD."]}
            ) from None
    if isinstance(start, date) and raw < start:
        raise FieldValidationError(
            fields={"renewal_date": ["The renewal date cannot be before the start date."]}
        )
    return raw


def require_renewal_date_for_new_recurring_policy(data) -> None:
    """Dec 2026, enforced where a person CREATES a policy by hand (the API form): a new monthly,
    quarterly, half-yearly or annual policy must carry the original contractual due date its cycles
    are anchored on (31 Jan -> 28 Feb -> 31 Mar ...). A single-premium policy has no recurring
    cycle. Policies converted from a prospect / business record and every legacy record keep
    working without one: a date is never guessed for them."""
    if data.get("premium_frequency") in (None, "", InsurancePolicyTerm.Frequency.SINGLE):
        return  # a missing / invalid frequency is reported by the normal validation
    if data.get("renewal_date") in (None, ""):
        raise FieldValidationError(
            fields={
                "renewal_date": [
                    "Enter the renewal date: monthly, quarterly, half-yearly and annual "
                    "policies need the original contractual due date."
                ]
            }
        )


def _term_input(data, *, number_default=None) -> dict:
    """Validated term values (annual total premium, frequency, optional sum insured, dates)."""
    raw_number = data.get("policy_number")
    if raw_number in (None, "") and number_default is not None:
        raw_number = number_default
    display, key = normalize_policy_number(raw_number)
    premium, premium_input = _amount(data.get("premium_amount"), "premium_amount", required=True)
    sum_insured, sum_input = _amount(data.get("sum_insured"), "sum_insured", required=False)
    frequency = data.get("premium_frequency")
    if frequency not in InsurancePolicyTerm.Frequency.values:
        raise FieldValidationError(fields={"premium_frequency": ["Choose a premium frequency."]})
    start, expiry = data.get("start_date"), data.get("expiry_date")
    errors = {}
    if not isinstance(start, date):
        errors["start_date"] = ["Enter the start date."]
    if not isinstance(expiry, date):
        errors["expiry_date"] = ["Enter the expiry date."]
    if not errors and expiry < start:
        errors["expiry_date"] = ["The expiry date cannot be before the start date."]
    if errors:
        raise FieldValidationError(fields=errors)
    renewal = _renewal_date_input(data.get("renewal_date"), start)
    return {
        "renewal_date": renewal,
        "renewal_anchor_day": renewal.day if renewal else None,
        "renewal_date_basis": renewal_dates.BASIS_ENTERED if renewal else "",
        "policy_number": display,
        "key": key,
        "premium_amount": premium,
        "premium_input": premium_input,
        "premium_frequency": frequency,
        "sum_insured": sum_insured,
        "sum_insured_input": sum_input,
        "start_date": start,
        "expiry_date": expiry,
    }


def _policy_values(policy) -> dict:
    return {
        "responsible_employee": _employee_name(policy.responsible_employee),
        "portal_name": policy.portal_name,
        "portal_url": policy.portal_url,
        "status": policy.status,
    }


def _audit_policy(action, policy, actor, fields=None, extra=None) -> None:
    record(
        action=action,
        entity_type="insurance_policy",
        entity_id=policy.pk,
        actor=actor,
        new={"fields": sorted(fields)} if fields else None,
        extra=extra,
    )


def _lock_policy(actor, policy_id, version=None):
    policy = (
        InsurancePolicy.objects.select_for_update(of=("self",))
        .select_related("current_term", "responsible_employee", "client")
        .filter(pk=policy_id, pk__in=scope.policies(actor).values("pk"))
        .first()
    )
    if policy is None:
        raise InsurancePolicyNotFound()
    if version is not None and policy.version != version:
        raise InsuranceRecordVersionConflict()
    return policy


def _save_policy(policy, **kwargs) -> None:
    try:
        with transaction.atomic():  # savepoint: the unique policy_number_key backstop -> 409
            policy.save(**kwargs)
    except IntegrityError:
        raise PolicyNumberInUse(
            fields={"policy_number": ["This policy number is already used by another policy."]}
        ) from None


@transaction.atomic
def create_policy(*, actor, data: dict) -> InsurancePolicy:
    """A policy and its first term. Client, insurer and type are fixed afterwards (D-C)."""
    _require_access(actor)
    confidentiality.require_unrestricted(actor)  # a new number is checked against every policy
    term_data = _term_input(data)
    company = _active_company(data.get("company"))
    insurance_type = _insurance_type(data.get("insurance_type"))
    type_details = _type_details(insurance_type, data)
    responsible = _responsible(actor, data.get("responsible_employee"), create=True)
    portal_name = _text(data, "portal_name", 120)
    portal_url = _https(data.get("portal_url"))
    try:
        client_id = int(data.get("client"))
    except (TypeError, ValueError):
        raise FieldValidationError(fields={"client": ["Choose a client."]}) from None
    # Lock the client against a concurrent deactivation (set_client_active locks it too).
    client = (
        InsuranceClient.objects.select_for_update(no_key=True, of=("self",))
        .filter(pk=client_id, pk__in=scope.clients(actor).values("pk"))
        .first()
    )
    if client is None:
        raise FieldValidationError(fields={"client": ["Client not found."]})
    if not client.is_active:
        raise InsuranceStateConflict("A policy cannot be added to an inactive client.")
    refuse_verifier_self_ownership(actor, responsible, client.pk)
    reserve_policy_numbers(keys=[term_data["key"]], actor=actor)
    policy = InsurancePolicy(
        client=client,
        company=company,
        insurance_type=insurance_type,
        insurance_type_details=type_details,
        responsible_employee=responsible,
        portal_name=portal_name,
        portal_url=portal_url,
        policy_number_key=term_data["key"],
        created_by=actor,
        updated_by=actor,
    )
    _save_policy(policy)
    term = InsurancePolicyTerm.objects.create(
        policy=policy,
        sequence=1,
        created_by=actor,
        **{k: v for k, v in term_data.items() if k != "key"},
    )
    from .premium_installments import ensure_term_schedule

    ensure_term_schedule(term, actor=actor)
    policy.current_term = term
    policy.save(update_fields=["current_term"])
    InsurancePolicyEvent.objects.create(
        policy=policy,
        term=term,
        event_type="CREATED",
        actor=actor,
        changes={
            "values": {
                "client_id": client.pk,
                "company": company.name,
                "insurance_type": insurance_type.label,
                "insurance_type_details": type_details,
                **_policy_values(policy),
                "term": _term_values(term),
            }
        },
    )
    _audit_policy("insurance.policy_created", policy, actor)
    return policy


POLICY_EDITABLE = ("responsible_employee", "portal_name", "portal_url")


@transaction.atomic
def update_policy(*, actor, policy_id: int, version: int, data: dict) -> InsurancePolicy:
    """Only the responsible employee and the portal details change after creation (D-C)."""
    _require_access(actor)
    unknown = sorted(set(data) - set(POLICY_EDITABLE))
    if unknown:
        raise FieldValidationError(fields={k: ["This field cannot be changed."] for k in unknown})
    policy = _lock_policy(actor, policy_id, version)
    before = _policy_values(policy)
    if "responsible_employee" in data:
        owner = _responsible(
            actor, data["responsible_employee"], current_id=policy.responsible_employee_id
        )
        if owner is not None and owner.pk != policy.responsible_employee_id:
            refuse_verifier_self_ownership(actor, owner, policy.client_id)
        policy.responsible_employee = owner
    if "portal_name" in data:
        policy.portal_name = _text(data, "portal_name", 120)
    if "portal_url" in data:
        policy.portal_url = _https(data["portal_url"])
    changes = _diff(before, _policy_values(policy))
    if not changes:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    policy.version += 1
    policy.updated_by = actor
    policy.save(
        update_fields=[
            "responsible_employee",
            "portal_name",
            "portal_url",
            "version",
            "updated_by",
            "updated_at",
        ]
    )
    InsurancePolicyEvent.objects.create(
        policy=policy,
        term=policy.current_term,
        event_type="UPDATED",
        actor=actor,
        changes={"fields": changes},
    )
    _audit_policy("insurance.policy_updated", policy, actor, fields=changes)
    return policy


@transaction.atomic
def renew_policy(*, actor, policy_id: int, version: int, data: dict) -> InsurancePolicy:
    """A renewal ADDS a term; the previous term is kept unchanged (only superseded_at is set).
    The policy number may stay, return to one of this policy's own earlier numbers, or change
    to a number no other policy has ever used."""
    _require_access(actor)
    policy = _lock_policy(actor, policy_id, version)
    if policy.status == InsurancePolicy.Status.CANCELLED:
        raise InsuranceStateConflict("A cancelled policy cannot be renewed.")
    if policy.status == InsurancePolicy.Status.LAPSED:
        raise InsuranceStateConflict("Reinstate the lapsed policy before renewing it.")
    old = policy.current_term
    if old is None:
        raise InsuranceStateConflict("This policy has no current term.")
    if _term_decision(old.pk) == RENEWAL_DECLINED:
        raise InsuranceStateConflict(
            "This renewal was marked declined. Reopen it (with a reason) before renewing."
        )
    # Renewal management (3 Nov 2026): the term's renewal case must be open, and only its
    # assignee or an Insurance Manager completes a case that has an assignee.
    case = renewal_services.case_before_renewal(actor=actor, term=old)
    renewed_on = _renewed_on(data.get("renewed_on"), old)
    term_data = _term_input(data, number_default=old.policy_number)
    if term_data["start_date"] <= old.start_date:  # D-A: no backdated chain
        raise FieldValidationError(
            fields={
                "start_date": [
                    f"The renewal must start after the current term's start date "
                    f"({old.start_date.isoformat()})."
                ]
            }
        )
    if term_data["key"] != policy.policy_number_key:
        # Another number is checked against every policy, hidden ones included. Renewing with
        # the policy's own current number stays available.
        confidentiality.require_unrestricted(actor)
    if term_data["renewal_date"] is None and old.renewal_date is not None:
        # No renewal date entered: roll the previous anchor forward by the policy's cycle
        # (annual 12 months, monthly 1, ...), on the same anchor day. SINGLE has no next cycle.
        # A legacy term whose renewal date was never recorded stays unrecorded (never invented).
        rolled = renewal_dates.next_renewal_date(
            old.renewal_date,
            term_data["premium_frequency"],
            old.renewal_anchor_day or old.renewal_date.day,
        )
        if rolled is not None and rolled >= term_data["start_date"]:
            term_data.update(
                renewal_date=rolled,
                renewal_anchor_day=old.renewal_anchor_day or old.renewal_date.day,
                renewal_date_basis=renewal_dates.BASIS_ROLLED,
            )
    reserve_policy_numbers(
        keys=[term_data["key"], policy.policy_number_key], policy_id=policy.pk, actor=actor
    )
    old.superseded_at = timezone.now()
    old.save(update_fields=["superseded_at"])
    sequence = (policy.terms.aggregate(m=Max("sequence"))["m"] or 0) + 1
    term = InsurancePolicyTerm.objects.create(
        policy=policy,
        sequence=sequence,
        renewed_from=old,
        renewed_on=renewed_on,
        created_by=actor,
        **{k: v for k, v in term_data.items() if k != "key"},
    )
    from .premium_installments import ensure_term_schedule

    ensure_term_schedule(term, actor=actor)
    policy.current_term = term
    policy.policy_number_key = term_data["key"]
    policy.version += 1
    policy.updated_by = actor
    _save_policy(
        policy,
        update_fields=["current_term", "policy_number_key", "version", "updated_by", "updated_at"],
    )
    InsurancePolicyEvent.objects.create(
        policy=policy,
        term=term,
        event_type="RENEWED",
        actor=actor,
        changes={
            "old": _term_values(old),
            "new": _term_values(term),
            "renewed_on": term.renewed_on.isoformat(),
        },
    )
    renewal_services.complete_renewal(
        actor=actor, policy=policy, old_term=old, new_term=term, renewed_on=renewed_on, case=case
    )
    _audit_policy("insurance.policy_renewed", policy, actor)
    return policy


def _renewed_on(raw, old_term) -> date:
    """Actual renewal completion date (default: today, IST). Not in the future and not before
    the expiring term's start date."""
    today = timezone.localdate()
    if raw in (None, ""):
        return today
    if not isinstance(raw, date):
        try:
            raw = date.fromisoformat(str(raw).strip())
        except ValueError:
            raise FieldValidationError(
                fields={"renewed_on": ["Use the format YYYY-MM-DD."]}
            ) from None
    if raw > today:
        raise FieldValidationError(fields={"renewed_on": ["Cannot be in the future."]})
    if raw < old_term.start_date:
        raise FieldValidationError(
            fields={"renewed_on": ["Cannot be before the expiring term's start date."]}
        )
    return raw


@transaction.atomic
def set_renewal_date(
    *, actor, policy_id: int, version: int, renewal_date, reason: str = ""
) -> InsurancePolicy:
    """Record or correct the Renewal Date of the CURRENT term (Dec 2026).

    Start and expiry dates are never touched. The previous value stays in the append-only policy
    history. An OPEN renewal case of the term follows the new date (its due date; an overdue flag
    that no longer applies is cleared), a closed case is left alone (history is not rewritten).
    Reminder milestones already ledgered stay ledgered (unique per term and milestone), so
    changing the date can never send a reminder twice."""
    _require_access(actor)
    policy = _lock_policy(actor, policy_id, version)
    term = policy.current_term
    if term is None:
        raise InsuranceStateConflict("This policy has no current term.")
    if policy.status == InsurancePolicy.Status.CANCELLED:
        raise InsuranceStateConflict("A cancelled policy has no renewal.")
    new = _renewal_date_input(renewal_date, term.start_date)
    if new is None:
        raise FieldValidationError(fields={"renewal_date": ["Enter the renewal date."]})
    reason = _text({"reason": reason}, "reason", MAX_REASON)
    case = renewal_services.case_for_term_locked(term)
    if case is not None and case.status in renewal_services.CLOSED:
        raise InsuranceStateConflict(
            "The renewal of this term is already closed; its date can no longer change."
        )
    old = term.renewal_date
    if old == new:
        raise FieldValidationError(fields={"renewal_date": ["The renewal date is unchanged."]})
    term.renewal_date = new
    term.renewal_anchor_day = new.day
    term.renewal_date_basis = renewal_dates.BASIS_ENTERED
    term.save(update_fields=["renewal_date", "renewal_anchor_day", "renewal_date_basis"])
    from .premium_installments import ensure_term_schedule

    ensure_term_schedule(term, actor=actor)
    policy.version += 1
    policy.updated_by = actor
    policy.save(update_fields=["version", "updated_by", "updated_at"])
    InsurancePolicyEvent.objects.create(
        policy=policy,
        term=term,
        event_type="RENEWAL_DATE_SET",
        actor=actor,
        changes={
            "old_renewal_date": old.isoformat() if old else None,
            "new_renewal_date": new.isoformat(),
            "start_date": term.start_date.isoformat(),
            "expiry_date": term.expiry_date.isoformat(),
            "reason": reason,
        },
    )
    if case is not None:
        renewal_services.follow_renewal_date(case, new, actor=actor, old=old)
    _audit_policy("insurance.policy_renewal_date_set", policy, actor, fields={"renewal_date"})
    return policy


POLICY_ACTIONS = ("lapse", "cancel", "reinstate")


@transaction.atomic
def policy_action(*, actor, policy_id: int, version: int, action: str) -> InsurancePolicy:
    """Manual lifecycle (never automatic):
    - lapse: ACTIVE and the current term has expired (expiry date before today, IST);
    - cancel: ACTIVE and not yet expired (an expired policy is lapsed instead; D-B);
    - reinstate: LAPSED only (CANCELLED is final; Q1)."""
    _require_access(actor)
    if action not in POLICY_ACTIONS:
        raise FieldValidationError(fields={"action": ["Unknown action."]})
    policy = _lock_policy(actor, policy_id, version)
    today = timezone.localdate()
    term = policy.current_term
    old_status = policy.status
    if action == "lapse":
        if (
            policy.status != InsurancePolicy.Status.ACTIVE
            or term is None
            or term.expiry_date >= today
        ):
            raise InsuranceStateConflict(
                "Only an active policy whose term has expired can be marked lapsed."
            )
        policy.status = InsurancePolicy.Status.LAPSED
    elif action == "cancel":
        if (
            policy.status != InsurancePolicy.Status.ACTIVE
            or term is None
            or term.expiry_date < today
        ):
            raise InsuranceStateConflict(
                "Only an active policy that has not expired can be cancelled."
            )
        policy.status = InsurancePolicy.Status.CANCELLED
    else:
        if policy.status != InsurancePolicy.Status.LAPSED:
            raise InsuranceStateConflict("Only a lapsed policy can be reinstated.")
        policy.status = InsurancePolicy.Status.ACTIVE
    policy.version += 1
    policy.updated_by = actor
    policy.save(update_fields=["status", "version", "updated_by", "updated_at"])
    if action == "cancel":
        renewal_services.on_policy_cancelled(actor=actor, policy=policy, term=term)
    event_type = {"lapse": "LAPSED", "cancel": "CANCELLED", "reinstate": "REINSTATED"}[action]
    InsurancePolicyEvent.objects.create(
        policy=policy,
        term=term,
        event_type=event_type,
        actor=actor,
        changes={"fields": {"status": {"old": old_status, "new": policy.status}}},
    )
    _audit_policy(f"insurance.policy_{event_type.lower()}", policy, actor, fields={"status"})
    return policy


# --- renewal outcome: declined / reopened (3 Nov 2026) -------------------------------------


def _decisions_of(term_ref):
    return InsurancePolicyEvent.objects.filter(
        term_id=term_ref, event_type__in=tuple(RENEWAL_DECISIONS.values())
    ).order_by("-id")


def _term_decision(term_id) -> str | None:
    return _decisions_of(term_id).values_list("event_type", flat=True).first()


def with_renewal_decision(qs):
    """Annotates each policy with its current term's latest renewal decision (event type, reason,
    time, actor). Pure reads of the append-only event table; nothing is stored on the policy."""
    latest = _decisions_of(OuterRef("current_term_id"))
    case = RenewalCase.objects.filter(term_id=OuterRef("current_term_id"))
    return qs.annotate(
        renewal_case_id=Subquery(case.values("id")[:1]),
        renewal_case_status=Subquery(case.values("status")[:1]),
        renewal_decision=Subquery(latest.values("event_type")[:1]),
        renewal_decision_reason=Subquery(
            latest.annotate(r=KeyTextTransform("reason", "changes")).values("r")[:1]
        ),
        renewal_decision_at=Subquery(latest.values("created_at")[:1]),
        renewal_decision_actor_id=Subquery(latest.values("actor_id")[:1]),
        renewal_decision_actor_name=Subquery(
            latest.annotate(n=Concat("actor__first_name", Value(" "), "actor__last_name")).values(
                "n"
            )[:1]
        ),
        renewal_decision_actor_email=Subquery(latest.values("actor__email")[:1]),
    )


def declined_filter() -> Q:
    """Current term declined; a cancelled policy is closed and never counted."""
    return Q(renewal_decision=RENEWAL_DECLINED) & ~Q(status=InsurancePolicy.Status.CANCELLED)


def pending_filter(today: date | None = None) -> Q:
    """Renewal DUE now (fixed 3 Nov 2026; it used to include every active policy, whatever its
    expiry): active, current term not declined, and either an open renewal case for the term or
    (no case yet) expiry within the 30-day workflow window, overdue included."""
    from datetime import timedelta

    today = today or timezone.localdate()
    no_case_due = Q(renewal_case_status__isnull=True) & Q(
        current_term__renewal_due__lte=today + timedelta(days=renewal_services.CASE_START_DAYS)
    )
    return (
        Q(status=InsurancePolicy.Status.ACTIVE, current_term__isnull=False)
        & (Q(renewal_decision__isnull=True) | Q(renewal_decision=RENEWAL_REOPENED))
        & (Q(renewal_case_status__in=renewal_services.OPEN) | no_case_due)
    )


def renewed_filter(start: date, end: date) -> Q:
    """Policies with a renewal COMPLETED (renewal term's renewed_on, the actual completion date)
    in [start, end). Changed 3 Nov 2026 from the new term's start month (Q3), which counted a
    renewal in the month its new cover began rather than when it was done."""
    from django.db.models import Exists

    return Q(
        Exists(
            InsurancePolicyTerm.objects.filter(
                policy_id=OuterRef("pk"),
                renewed_from__isnull=False,
                renewed_on__gte=start,
                renewed_on__lt=end,
            )
        )
    )


def renewal_status(policy, today: date | None = None) -> str:
    """Renewal status of the CURRENT term (never the lifecycle status):
    - the term's renewal case status when a case exists (PENDING, CONTACTED, QUOTATION_SENT,
      AWAITING_CLIENT, DECLINED, LOST, NOT_APPLICABLE; a case closed by cancellation shows
      NOT_APPLICABLE);
    - no case: DECLINED for a decline recorded before cases existed; otherwise by expiry:
      PENDING within 30 days (overdue included); beyond that RENEWED when the current term came
      from a completed renewal, else UPCOMING within 90 days and NOT_DUE beyond;
    - NOT_APPLICABLE for a cancelled policy."""
    if policy.status == InsurancePolicy.Status.CANCELLED or policy.current_term_id is None:
        return "NOT_APPLICABLE"
    if hasattr(policy, "renewal_case_status"):
        case_status = policy.renewal_case_status
    else:
        case_status = (
            RenewalCase.objects.filter(term_id=policy.current_term_id)
            .values_list("status", flat=True)
            .first()
        )
    if case_status:
        return "NOT_APPLICABLE" if case_status == "CANCELLED" else case_status
    decision = getattr(policy, "renewal_decision", None)
    if decision is None and not hasattr(policy, "renewal_decision"):
        decision = _term_decision(policy.current_term_id)
    if decision == RENEWAL_DECLINED:
        return "DECLINED"
    days = (policy.current_term.effective_renewal_date - (today or timezone.localdate())).days
    if days <= renewal_services.CASE_START_DAYS:
        return "PENDING"
    if policy.current_term.renewed_from_id is not None:
        # 4 Nov 2026: the current term came from a completed renewal and the next one is not
        # due yet, so the outcome shown is the actual one (RENEWED), never Pending.
        return "RENEWED"
    return "UPCOMING" if days <= 90 else "NOT_DUE"


@transaction.atomic
def record_renewal_decision(
    *, actor, policy_id: int, version: int, decision: str, reason
) -> InsurancePolicy:
    """decline: the client refused renewal of the current term (reason mandatory). No term is
    created and nothing is marked renewed. reopen: undo a decline (reason mandatory).
    Allowed on ACTIVE and LAPSED policies (the outcome is separate from the lifecycle status)."""
    _require_access(actor)
    if decision not in RENEWAL_DECISIONS:
        raise FieldValidationError(fields={"decision": ["Unknown renewal decision."]})
    text = "" if reason is None else str(reason).strip()
    if not text:
        raise FieldValidationError(fields={"reason": ["Enter the reason."]})
    if len(text) > MAX_REASON:
        raise FieldValidationError(fields={"reason": [f"At most {MAX_REASON} characters."]})
    policy = _lock_policy(actor, policy_id, version)
    term = policy.current_term
    if policy.status == InsurancePolicy.Status.CANCELLED or term is None:
        raise InsuranceStateConflict("A cancelled policy has no renewal to decide.")
    current = _term_decision(term.pk)
    if decision == "decline" and current == RENEWAL_DECLINED:
        raise InsuranceStateConflict("This renewal is already marked declined.")
    if decision == "reopen" and current != RENEWAL_DECLINED:
        raise InsuranceStateConflict("Only a declined renewal can be reopened.")
    # The term's renewal case follows the decision (opened if needed; same permission rule).
    renewal_services.on_policy_decision(
        actor=actor, policy=policy, term=term, decision=decision, reason=text
    )
    write_renewal_decision(policy=policy, term=term, actor=actor, decision=decision, reason=text)
    return policy


def write_renewal_decision(*, policy, term, actor, decision, reason) -> None:
    """The policy-side record of a decline / reopen (caller holds the policy lock and has done
    the checks): policy version bump, append-only history event, field-only audit row."""
    event_type = RENEWAL_DECISIONS[decision]
    text = reason
    old, new = ("PENDING", "DECLINED") if decision == "decline" else ("DECLINED", "PENDING")
    policy.version += 1
    policy.updated_by = actor
    policy.save(update_fields=["version", "updated_by", "updated_at"])
    InsurancePolicyEvent.objects.create(
        policy=policy,
        term=term,
        event_type=event_type,
        actor=actor,
        changes={
            "fields": {"renewal_outcome": {"old": old, "new": new}},
            "reason": text,
            "term": {"sequence": term.sequence, "expiry_date": term.expiry_date.isoformat()},
        },
    )
    # The general audit log gets the field name only; the reason stays in Insurance history.
    _audit_policy(
        f"insurance.policy_{event_type.lower()}", policy, actor, fields={"renewal_outcome"}
    )


# --- renewal dashboard --------------------------------------------------------------------


def bucket_filter(bucket: str, today: date) -> Q:
    """Non-overlapping renewal buckets on the CURRENT term's expiry date (IST today).
    Applied to PENDING renewals only (active, current term not declined); lapsed and declined
    are counted separately, cancelled never. The queryset must use with_renewal_decision()."""
    from datetime import timedelta

    expiry = "current_term__renewal_due"
    ranges = {
        # Dec 2026: overdue only after the type's grace (Life 30 days, Health 15); a renewal past
        # its date but inside the grace sits in its own "grace" bucket, so no pending renewal is
        # left out of the counts.
        "overdue": renewal_dates.past_grace_q(today, expiry, "insurance_type"),
        "grace": renewal_dates.in_grace_q(today, expiry, "insurance_type"),
        "today": Q(**{expiry: today}),
        "days_1_7": Q(
            **{
                f"{expiry}__gte": today + timedelta(days=1),
                f"{expiry}__lte": today + timedelta(days=7),
            }
        ),
        "days_8_15": Q(
            **{
                f"{expiry}__gte": today + timedelta(days=8),
                f"{expiry}__lte": today + timedelta(days=15),
            }
        ),
        "days_16_30": Q(
            **{
                f"{expiry}__gte": today + timedelta(days=16),
                f"{expiry}__lte": today + timedelta(days=30),
            }
        ),
        "days_30_plus": Q(**{f"{expiry}__gt": today + timedelta(days=30)}),
    }
    if bucket not in ranges:
        raise FieldValidationError(fields={"bucket": ["Unknown renewal bucket."]})
    return pending_filter(today) & ranges[bucket]


_MONTH = re.compile(r"^(\d{4})-(\d{2})$")


def parse_month(raw, today: date) -> tuple[date, date, str]:
    """`YYYY-MM` (default: the current IST month) -> [first day, first day of next month)."""
    value = (raw or "").strip() or today.strftime("%Y-%m")
    match = _MONTH.match(value)
    if not match or not 1 <= int(match.group(2)) <= 12 or int(match.group(1)) < 1900:
        raise FieldValidationError(fields={"month": ["Use the format YYYY-MM."]})
    year, month = int(match.group(1)), int(match.group(2))
    start = date(year, month, 1)
    end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return start, end, value


def renewal_summary(*, actor, month=None) -> dict:
    """Counts from the database (never stored). renewed_count: renewal terms only
    (renewed_from set, i.e. not the first term of a new policy) whose renewal was completed
    (renewed_on) in the selected month (changed 3 Nov 2026 from the new term's start date)."""
    _require_access(actor)
    from django.db.models import Count

    today = timezone.localdate()
    start, end, label = parse_month(month, today)
    visible = scope.policies(actor)
    counts = with_renewal_decision(visible).aggregate(
        **{name: Count("pk", filter=bucket_filter(name, today)) for name in BUCKETS},
        lapsed=Count("pk", filter=Q(status=InsurancePolicy.Status.LAPSED)),
        declined=Count("pk", filter=declined_filter()),
    )
    renewed = (
        scope.policy_terms(actor)
        .filter(renewed_from__isnull=False, renewed_on__gte=start, renewed_on__lt=end)
        .count()
    )
    return {
        "as_of": today,
        "month": label,
        "buckets": {name: counts[name] for name in BUCKETS},
        "pending_count": sum(counts[name] for name in BUCKETS),
        "lapsed_count": counts["lapsed"],
        "declined_count": counts["declined"],
        "renewed_count": renewed,
    }


# --- Business RM onboarding (Requirement 4, 3 Nov 2026) ---------------------------------------
# Business received from an RM (InsuranceBusinessReceipt) is recorded separately from the
# Insurance client and from any policy: onboarding NEVER creates a policy. The RM's existing CRM
# business record (crm.BusinessTransaction, Insurance KPI bucket) can be linked; it is only read.

RECEIPT_EDITABLE = (
    "referring_rm",
    "received_on",
    "company",
    "insurance_type",
    "insurance_type_details",
    "policy_details",
)
_QUEUE_STATUSES = ("SUBMITTED", "VERIFIED")


def insurance_business_records():
    """The CRM business records an Insurance user may onboard: Insurance KPI bucket only,
    submitted or verified (rejected and reversed records are not business received)."""
    from apps.crm.models import BusinessTransaction, KpiBucket

    return BusinessTransaction.objects.filter(
        product_category__kpi_bucket=KpiBucket.INSURANCE, status__in=_QUEUE_STATUSES
    )


def rm_business_queue(*, actor, q=None, onboarded=None):
    """Read-only list for the Insurance team, with the Insurance client each record was
    onboarded to (if any). Never changes CRM data."""
    _require_access(actor)
    # CRM business records belong to the CFS clients of the RMs, not to Insurance clients. An
    # ordinary Insurance user therefore sees only records already onboarded to a client they own
    # (their receipts); the whole queue, including records not yet onboarded, is for an Insurance
    # Manager only.
    manager = is_insurance_manager(actor)
    # a revoked or rejected receipt does not count; a replacement is found through its link
    receipts = (
        business_link.valid_receipts()
        .filter(
            Q(source_transaction_id=OuterRef("pk"))
            | Q(crm_link__business_transaction_id=OuterRef("pk"))
        )
        .order_by("-id")
    )
    qs = (
        insurance_business_records()
        .select_related("client", "rm", "product_category")
        .annotate(
            receipt_id=Subquery(receipts.values("pk")[:1]),
            receipt_client_id=Subquery(receipts.values("client_id")[:1]),
            receipt_client_name=Subquery(receipts.values("client__name")[:1]),
        )
    )
    if not manager:
        mine = scope.receipts(actor)
        qs = qs.filter(
            Q(pk__in=mine.filter(source_transaction__isnull=False).values("source_transaction_id"))
            | Q(
                pk__in=mine.filter(crm_link__isnull=False).values(
                    "crm_link__business_transaction_id"
                )
            )
        )
    qs = confidentiality.hide(qs, actor)  # RM-internal clients: not listed, counted or searched
    if confidentiality.is_restricted_viewer(actor):
        # nor a record already onboarded to an Insurance client the user may not see: its
        # name would come with the row
        # first receipts by their CRM column, replacement receipts through their link
        hidden = InsuranceBusinessReceipt.objects.filter(
            client_id__in=scope.hidden_insurance_client_pks()
        )
        qs = qs.exclude(
            pk__in=hidden.filter(source_transaction__isnull=False).values("source_transaction_id")
        ).exclude(
            pk__in=hidden.filter(crm_link__isnull=False).values("crm_link__business_transaction_id")
        )
    if onboarded is True:
        qs = qs.filter(receipt_id__isnull=False)
    elif onboarded is False:
        qs = qs.filter(receipt_id__isnull=True)
    text = (q or "").strip()[:100]
    if text:
        condition = (
            Q(client__name__icontains=text)
            | Q(rm__full_name__icontains=text)
            | Q(external_ref__icontains=text)
        )
        digits = "".join(ch for ch in text if ch.isdigit())
        if len(digits) >= 4:
            condition |= Q(client__mobile_normalized__contains=digits)
        qs = qs.filter(condition)
    return qs.order_by("-transaction_date", "-id")


def _referring_rm(raw, *, current_id=None):
    from apps.org.models import Employee

    if raw in (None, ""):
        raise FieldValidationError(fields={"referring_rm": ["Choose the Business RM."]})
    try:
        employee_id = int(raw)
    except (TypeError, ValueError):
        raise FieldValidationError(fields={"referring_rm": ["Choose the Business RM."]}) from None
    if current_id is not None and employee_id == current_id:
        return Employee.objects.get(pk=employee_id)
    employee = Employee.objects.filter(pk=employee_id, is_active=True).first()
    if employee is None:
        raise FieldValidationError(fields={"referring_rm": ["Choose an active employee."]})
    return employee


def _received_on(raw) -> date:
    if not isinstance(raw, date):
        raise FieldValidationError(
            fields={"received_on": ["Enter the date the business was received."]}
        )
    if raw > timezone.localdate():
        raise FieldValidationError(fields={"received_on": ["The date cannot be in the future."]})
    return raw


def _optional_company(raw, *, current=None):
    if raw in (None, ""):
        return None
    if current is not None and str(raw) == str(current.pk):
        return current  # keep an insurer deactivated since
    return _active_company(raw)


def _optional_type(raw, *, current=None):
    if raw in (None, ""):
        return None
    if current is not None and str(raw) == str(current.pk):
        return current
    return _insurance_type(raw)


def _receipt_values(receipt) -> dict:
    rm = receipt.referring_rm
    return {
        "referring_rm": {"id": rm.pk, "name": rm.full_name},
        "received_on": receipt.received_on.isoformat(),
        "source_transaction": receipt.source_transaction_id,
        "company": None if receipt.company is None else receipt.company.name,
        "insurance_type": None if receipt.insurance_type is None else receipt.insurance_type.label,
        "insurance_type_details": receipt.insurance_type_details,
        "policy_details": receipt.policy_details,
    }


def _same_id(raw, value_id) -> bool:
    try:
        return int(raw) == value_id
    except (TypeError, ValueError):
        return False


@transaction.atomic
def onboard_business(*, actor, data: dict) -> InsuranceBusinessReceipt:
    """Records business received from a Business RM that is NOT a CRM record, against a new or
    existing Insurance client. A new client goes through the normal duplicate review (warning +
    explicit confirmation). No policy is created and no CRM relationship."""
    _require_access(actor)
    if data.get("source_transaction") not in (None, ""):
        # CRM business reaches Insurance only as a work item (apps.insurance.work), which the
        # system creates and assigns. This path records business NOT in the CRM.
        raise FieldValidationError(
            fields={
                "source_transaction": [
                    "CRM business is handled through Insurance work, not recorded here."
                ]
            }
        )
    rm = _referring_rm(data.get("referring_rm"))
    received_on = _received_on(data.get("received_on"))
    company = _optional_company(data.get("company"))
    insurance_type = _optional_type(data.get("insurance_type"))
    type_details = _type_details(insurance_type, data)
    policy_details = _text(data, "policy_details", MAX_TEXT)

    existing_id, new_client = data.get("client"), data.get("new_client")
    if (existing_id in (None, "")) == (not new_client):
        raise FieldValidationError(
            fields={"client": ["Choose an existing Insurance client or enter a new one."]}
        )
    if new_client:
        if not isinstance(new_client, dict):
            raise FieldValidationError(fields={"new_client": ["Enter the client's details."]})
        client = create_client(actor=actor, data=new_client)  # duplicate warning applies
        created = True
    else:
        try:
            client = _lock_client(actor, int(existing_id))
        except (TypeError, ValueError):
            raise FieldValidationError(fields={"client": ["Choose a client."]}) from None
        if not client.is_active:
            raise InsuranceStateConflict(
                "Reactivate the client before recording new business for it."
            )
        created = False
    try:
        with transaction.atomic():  # savepoint: the one-receipt-per-CRM-record backstop
            receipt = InsuranceBusinessReceipt.objects.create(
                client=client,
                referring_rm=rm,
                received_on=received_on,
                company=company,
                insurance_type=insurance_type,
                insurance_type_details=type_details,
                policy_details=policy_details,
                created_by=actor,
                updated_by=actor,
            )
    except IntegrityError:
        raise InsuranceStateConflict("This business record was already onboarded.") from None
    InsuranceClientEvent.objects.create(
        client=client,
        event_type="BUSINESS_RECEIVED",
        actor=actor,
        changes={
            "receipt_id": receipt.pk,
            "client_created": created,
            "values": _receipt_values(receipt),
        },
    )
    record(
        action="insurance.business_received",
        entity_type="insurance_client",
        entity_id=client.pk,
        actor=actor,
        new={"fields": ["business_receipt"], "receipt_id": receipt.pk},
    )
    return receipt


@transaction.atomic
def correct_business_receipt(*, actor, receipt_id: int, version: int, data: dict):
    """Correct the RM, date, insurer, type or policy details of business received. The reason is
    mandatory; old and new values go to the client's append-only history (the original RM is
    therefore always recoverable)."""
    _require_access(actor)
    unknown = sorted(set(data) - set(RECEIPT_EDITABLE) - {"reason"})
    if unknown:
        raise FieldValidationError(fields={k: ["This field cannot be changed."] for k in unknown})
    reason = _text(data, "reason", MAX_REASON, required=True, label="The reason")
    receipt = (
        InsuranceBusinessReceipt.objects.select_for_update(of=("self",))
        .select_related("referring_rm", "company", "insurance_type", "client")
        .filter(pk=receipt_id, pk__in=scope.receipts(actor).values("pk"))
        .first()
    )
    if receipt is None:
        raise InsuranceBusinessReceiptNotFound()
    if receipt.version != version:
        raise InsuranceRecordVersionConflict()
    before = _receipt_values(receipt)
    if "referring_rm" in data:
        receipt.referring_rm = _referring_rm(
            data["referring_rm"], current_id=receipt.referring_rm_id
        )
    if "received_on" in data:
        receipt.received_on = _received_on(data["received_on"])
    if "company" in data:
        receipt.company = _optional_company(data["company"], current=receipt.company)
    old_type = receipt.insurance_type
    if "insurance_type" in data:
        receipt.insurance_type = _optional_type(data["insurance_type"], current=old_type)
    if "insurance_type" in data or "insurance_type_details" in data:
        details = data.get("insurance_type_details")
        if "insurance_type_details" not in data:
            same = receipt.insurance_type == old_type
            details = receipt.insurance_type_details if same else ""
        receipt.insurance_type_details = _type_details(
            receipt.insurance_type, {"insurance_type_details": details}
        )
    if "policy_details" in data:
        receipt.policy_details = _text(data, "policy_details", MAX_TEXT)
    changes = _diff(before, _receipt_values(receipt))
    if not changes:
        raise FieldValidationError(fields={"non_field_errors": ["Nothing was changed."]})
    receipt.version += 1
    receipt.updated_by = actor
    receipt.save()
    attribution = {"referring_rm", "received_on"} & set(changes)
    InsuranceClientEvent.objects.create(
        client=receipt.client,
        event_type="RM_ATTRIBUTION_CORRECTED" if attribution else "BUSINESS_RECEIPT_UPDATED",
        actor=actor,
        changes={"receipt_id": receipt.pk, "fields": changes, "reason": reason},
    )
    record(
        action="insurance.business_receipt_corrected",
        entity_type="insurance_client",
        entity_id=receipt.client_id,
        actor=actor,
        new={"fields": sorted(changes), "receipt_id": receipt.pk},
    )
    return receipt


# --- assigning a client (Insurance Manager only) ------------------------------------------------


@transaction.atomic
def assign_client(*, actor, client_id: int, version: int, employee_id) -> InsuranceClient:
    """Insurance Manager only. Assigns (or hands over) a client the manager may act on: the
    unassigned-client queue or the manager's own scope. The new responsible employee must be an
    ACTIVE Insurance-department employee who has Insurance access (so they can see the record).
    The client's policies with no responsible employee follow the client (each gets its own
    history event and audit row), and the open renewal cases of those policies that nobody owns
    are assigned to the same employee (task and notification as for any assignment). Nothing is
    deleted and no other record changes."""
    from apps.org.models import Employee

    _require_access(actor)
    if not is_insurance_manager(actor):
        raise InsuranceAccessDenied("Only an Insurance Manager can assign clients.")
    try:
        new_id = int(employee_id)
        if isinstance(employee_id, bool) or new_id < 1:
            raise ValueError
    except (TypeError, ValueError):
        raise FieldValidationError(
            fields={"responsible_employee": ["Choose an employee from the list."]}
        ) from None
    employee = (
        Employee.objects.select_related("user", "department")
        .filter(pk=new_id, is_active=True, department__code=INSURANCE_DEPARTMENT_CODE)
        .first()
    )
    if employee is None or renewal_services.assignee_problem(employee) is not None:
        raise FieldValidationError(
            fields={
                "responsible_employee": [
                    "Choose an active Insurance-department employee with Insurance access."
                ]
            }
        )
    client = _lock_client(actor, client_id, version, queue=True)
    refuse_verifier_self_ownership(actor, employee, client.pk)
    if client.responsible_employee_id == employee.pk:
        raise InsuranceStateConflict("The client is already assigned to this employee.")
    old = client.responsible_employee
    before = _client_values(client)
    client.responsible_employee = employee
    client.version += 1
    client.updated_by = actor
    client.save(update_fields=["responsible_employee", "version", "updated_by", "updated_at"])
    InsuranceClientEvent.objects.create(
        client=client,
        event_type="ASSIGNED" if old is None else "REASSIGNED",
        actor=actor,
        changes={"fields": _diff(before, _client_values(client))},
    )
    _audit_client(
        "insurance.client_assigned" if old is None else "insurance.client_reassigned",
        client,
        actor,
        fields={"responsible_employee"},
    )
    for policy_id in list(
        InsurancePolicy.objects.filter(client=client, responsible_employee__isnull=True)
        .order_by("id")
        .values_list("id", flat=True)
    ):
        policy = (
            InsurancePolicy.objects.select_for_update(of=("self",))
            .select_related("current_term", "responsible_employee", "client")
            .get(pk=policy_id)
        )
        policy.responsible_employee = employee
        policy.version += 1
        policy.updated_by = actor
        policy.save(update_fields=["responsible_employee", "version", "updated_by", "updated_at"])
        InsurancePolicyEvent.objects.create(
            policy=policy,
            term=policy.current_term,
            event_type="UPDATED",
            actor=actor,
            changes={
                "fields": {"responsible_employee": {"old": None, "new": _employee_name(employee)}}
            },
        )
        _audit_policy("insurance.policy_updated", policy, actor, fields={"responsible_employee"})
        renewal_services.assign_unowned_cases(actor=actor, policy=policy, employee=employee)
    return client
