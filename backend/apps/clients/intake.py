"""RM Add Client: a Relationship Manager adds ONE new client of their own, with no Admin
approval.

One transaction: an internal-entry lead is created and assigned to the acting RM, then converted
by the normal Lead -> client conversion (same validation, duplicate protection, Client ID,
assignment history, field presence, events and audit), and the confidential intake record is
written. The database (clients 0009) refuses the commit unless all of that happened together.

Rules:
- the RM is the signed-in user's own ACTIVE employee; nothing about the RM, the status, the
  source, KYC, PAN, the Client ID, dates or an override can be sent;
- the mobile must match NO lead (open, converted, closed, do-not-contact or internal) and NO
  client. Every match or conflict gets the same refusal, which names no record and no reason;
- how the client was acquired, the referral name and the remarks stay on the intake record only;
- nothing is sent or scheduled, and do-not-contact is never set or copied;
- a retry with the same idempotency key and the same values returns the same client."""

import hashlib
import hmac
import json
import uuid
import zlib

from django.conf import settings
from django.db import IntegrityError, connection, transaction

from apps.accounts import roles as role_defs
from apps.audit import services as audit
from apps.core.errors import FieldValidationError
from apps.core.masking import mask_mobile
from apps.leads import perms as lead_perms
from apps.leads import services as lead_services
from apps.leads.models import Lead
from apps.org.models import Employee

from . import confidentiality, conversion, perms
from .errors import ClientIntakeRefused, ClientNotAllowed, DuplicateClientMobile, IntakeKeyReused
from .models import AcquisitionSource, Client, ClientIntake

REQUEST_LOCK_NAMESPACE = 7103  # leads use 7101, client keys 7102
MAX_REMARKS = 2000
FIELDS = (
    "name",
    "mobile",
    "email",
    "city",
    "acquisition_source",
    "referral_name",
    "remarks",
    "idempotency_key",
)
_MOBILE_CONSTRAINT = "clients_mobile_unique_unless_override"


class _Matched(Exception):
    """A duplicate found inside the transaction: roll back, then record and refuse."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


def _active_employee(actor):
    employee = getattr(actor, "employee", None)
    if employee is None:
        return None
    return Employee.objects.filter(pk=employee.pk, user_id=actor.pk, is_active=True).first()


def _authorised_employee(actor):
    """Fail closed: the Relationship Manager role AND the dedicated permission AND the two
    own-work permissions AND an active login linked to an active employee AND no Digital
    Marketing access (such a user may not see an RM-internal client, so may not create one).
    A permission without the role, or the role without the permission, is not enough.
    Returns that employee, else None."""
    if actor is None or not actor.is_authenticated or not actor.is_active:
        return None
    if confidentiality.is_restricted_viewer(actor):
        return None
    if not actor.groups.filter(name=role_defs.RELATIONSHIP_MANAGER).exists():
        return None
    needed = (perms.ADD_OWN_CLIENT, perms.WORK_OWN_CLIENTS, lead_perms.WORK_OWN_LEADS)
    if not all(actor.has_perm(code) for code in needed):
        return None
    return _active_employee(actor)


def can_add_client(actor) -> bool:
    return _authorised_employee(actor) is not None


def _clean(data) -> tuple[uuid.UUID, dict]:
    if not isinstance(data, dict):
        raise FieldValidationError(fields={"non_field_errors": ["Send the form fields."]})
    unknown = sorted(str(k) for k in data if k not in FIELDS)
    if unknown:
        raise FieldValidationError(fields={k: ["This field cannot be set here."] for k in unknown})
    for key, value in data.items():
        if value is not None and not isinstance(value, str):
            raise FieldValidationError(fields={key: ["Enter text."]})
    try:
        request_key = uuid.UUID((data.get("idempotency_key") or "").strip())
    except ValueError:
        raise FieldValidationError(
            fields={"idempotency_key": ["Reload the form and try again."]}
        ) from None

    text = conversion._text  # the same required / length rules as a normal conversion
    cleaned = {
        "name": text(data, "name", 150, required=True, label="Client name"),
        "mobile": text(data, "mobile", 32, required=True, label="Mobile"),
        "email": conversion._email(text(data, "email", 254)),
        "city": text(data, "city", 100),
        "acquisition_source": text(data, "acquisition_source", 16, required=True, label="Source"),
        "referral_name": text(data, "referral_name", 150),
        "remarks": text(data, "remarks", MAX_REMARKS),
    }
    if cleaned["acquisition_source"] not in AcquisitionSource.values:
        raise FieldValidationError(fields={"acquisition_source": ["Choose a valid source."]})
    if cleaned["referral_name"] and cleaned["acquisition_source"] != AcquisitionSource.REFERRAL:
        raise FieldValidationError(
            fields={"referral_name": ["A referral name goes only with Referral."]}
        )
    return request_key, cleaned


def _digest(cleaned: dict) -> str:
    """Keyed hash: the stored digest cannot be used to guess the entered mobile."""
    body = json.dumps(cleaned, sort_keys=True, ensure_ascii=False)
    return hmac.new(
        settings.SECRET_KEY.encode(), f"client-intake:{body}".encode(), hashlib.sha256
    ).hexdigest()


def _lock_request(actor_id: int, request_key: uuid.UUID):
    key = zlib.crc32(f"{actor_id}:{request_key}".encode()) - 2**31
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", [REQUEST_LOCK_NAMESPACE, key])


def _refuse(actor, mobile_key: str, kind: str):
    """After the rollback: one masked audit row (hidden from anyone who may not see internal
    leads) and the single generic refusal. `kind` never says do-not-contact."""
    with transaction.atomic():
        audit.record(
            action="client.intake_refused",
            entity_type="client_intake_refusal",
            entity_id=actor.pk,
            actor=actor,
            new={"mobile": mask_mobile(mobile_key), "matched": kind},
        )
    raise ClientIntakeRefused()


def add_own_client(*, actor, data) -> tuple[Client, bool]:
    """Returns (client, created). created is False for an exact retry."""
    employee = _authorised_employee(actor)
    if employee is None:
        raise ClientNotAllowed()
    request_key, cleaned = _clean(data)
    mobile_key = conversion.normalize_mobile(cleaned["mobile"])
    digest = _digest(cleaned)
    try:
        with transaction.atomic():
            _lock_request(actor.pk, request_key)
            done = (
                ClientIntake.objects.select_related("client")
                .filter(actor=actor, idempotency_key=request_key)
                .first()
            )
            if done is not None:
                if not hmac.compare_digest(done.request_digest, digest):
                    raise IntakeKeyReused()
                return done.client, False

            lead_services._lock_phone(mobile_key)  # serialises with every lead create / edit
            if Lead.objects.filter(phone_normalized=mobile_key).exists():
                raise _Matched("lead")
            if Client.objects.filter(mobile_normalized=mobile_key).exists():
                raise _Matched("client")

            lead, assignment = lead_services.record_internal_entry(
                actor=actor,
                rm=employee,
                name=cleaned["name"],
                phone_raw=cleaned["mobile"],
                phone_key=mobile_key,
                email=cleaned["email"],
                city=cleaned["city"],
            )
            client = conversion.convert(
                actor=actor,
                lead_id=lead.pk,
                version=lead.version,
                data={k: cleaned[k] for k in ("name", "mobile", "email", "city")},
            )
            intake = ClientIntake.objects.create(
                lead=lead,
                assignment=assignment,
                client=client,
                rm=employee,
                actor=actor,
                acquisition_source=cleaned["acquisition_source"],
                referral_name=cleaned["referral_name"],
                remarks=cleaned["remarks"],
                idempotency_key=request_key,
                request_digest=digest,
            )
            audit.record(
                action="client.intake_added",
                entity_type="client_intake",
                entity_id=intake.pk,
                actor=actor,
                new={"client": client.client_code},
            )
        # The deferred database checks of clients 0009 ran at the commit above.
        return client, True
    except _Matched as found:
        _refuse(actor, mobile_key, found.kind)
    except DuplicateClientMobile:  # a client with this number appeared during the transaction
        _refuse(actor, mobile_key, "client")
    except IntegrityError as exc:
        if _MOBILE_CONSTRAINT not in str(exc):
            raise  # anything else is a fault, never disguised as a duplicate
        _refuse(actor, mobile_key, "client")
