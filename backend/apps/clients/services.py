"""Client management: details, reassignment, (de)activation, KYC, option lists.

Scope (Stage B section 2): the assigned RM edits their own ACTIVE clients' details except
mobile and PAN; Admin (manage_all_clients) edits everything; only Admin reassigns and
(de)activates; KYC is recorded only by the Operations department verifiers (K1, 28 Oct 2026:
selectors.can_record_kyc). Every change writes a masked ClientEvent and an
audit row; nothing is ever deleted.
"""

from django.db import transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.core.errors import FieldValidationError
from apps.core.masking import mask_email, mask_mobile, mask_pan
from apps.org.models import Employee

from . import confidentiality, field_history, perms, selectors
from .conversion import _email, _lock, _text, choice, normalize_mobile, normalize_pan
from .errors import (
    ClientInactive,
    ClientNotAllowed,
    ClientNotFound,
    ClientVersionConflict,
    DuplicateClientMobile,
    DuplicateClientPan,
)
from .models import ChoiceKind, Client, ClientAssignment, ClientChoice, ClientEvent, KycStatus

RM_EDITABLE = ("name", "email", "city", "client_type", "potential", "remarks")
ADMIN_ONLY = ("mobile", "pan")
REASON_MIN = 5


def _reason(text, field="reason"):
    text = (text or "").strip()
    if len(text) < REASON_MIN:
        raise FieldValidationError(
            fields={field: [f"Give a reason of at least {REASON_MIN} characters."]}
        )
    return text


def _locked(actor, client_id) -> Client:
    client = selectors.visible_clients(actor).filter(pk=client_id).first()
    if client is None:
        raise ClientNotFound()
    return Client.objects.select_for_update().get(pk=client.pk)


def _check_version(client: Client, version: int | None) -> None:
    """N3 (27 Oct 2026): API writes carry the version the user saw; a stale one is refused (409)
    instead of silently overwriting a newer change. None = an internal caller (no screen)."""
    if version is not None and client.version != version:
        raise ClientVersionConflict()


def _masked_view(field, value):
    if field == "mobile":
        return mask_mobile(value)
    if field == "pan":
        return mask_pan(value)
    if field == "email":
        return mask_email(value)
    if field in ("client_type", "potential"):
        return value.code if value else None
    return value


def _event(client, action, actor, reason="", changes=None):
    return ClientEvent.objects.create(
        client=client, action=action, actor=actor, reason=reason, changes=changes or {}
    )


@transaction.atomic
def update_client(*, actor, client_id: int, version: int, data: dict) -> Client:
    client = _locked(actor, client_id)
    if not selectors.can_edit(actor, client):
        raise ClientNotAllowed()
    if client.version != version:
        raise ClientVersionConflict()
    presence_before = field_history.presence(client)  # R16 field-presence history
    admin = actor.has_perm(perms.MANAGE_ALL_CLIENTS)
    if not admin and any(f in data for f in ADMIN_ONLY):
        raise ClientNotAllowed("Only Admin can change a client's mobile or PAN.")
    if not client.is_active and not admin:
        raise ClientInactive()
    new = {}
    if "name" in data:
        new["name"] = _text(data, "name", 150, required=True, label="Client name")
    if "email" in data:
        new["email"] = _email(_text(data, "email", 254))
    if "city" in data:
        new["city"] = _text(data, "city", 100)
    if "remarks" in data:
        new["remarks"] = (data.get("remarks") or "").strip()[:4000]
    if "client_type" in data:
        new["client_type"] = choice(ChoiceKind.CLIENT_TYPE, data.get("client_type"), "client_type")
    if "potential" in data:
        new["potential"] = choice(ChoiceKind.POTENTIAL, data.get("potential"), "potential")
    lock_keys = []
    if "mobile" in data:
        raw = _text(data, "mobile", 32, required=True, label="Mobile")
        key = normalize_mobile(raw)
        new["mobile_raw"], new["mobile_normalized"] = raw, key
        lock_keys.append(f"m:{key}")
    if "pan" in data:
        new["pan"] = normalize_pan(data.get("pan"))
        if new["pan"]:
            lock_keys.append(f"p:{new['pan']}")
    reason = (data.get("reason") or "").strip()
    if "mobile" in data or "pan" in data:
        reason = _reason(reason)
    # A NEW mobile or PAN is checked against every client. A Digital Marketing holder is refused
    # here, before that check. Values equal to this client's own current ones are not a change.
    if (
        new.get("mobile_normalized", client.mobile_normalized) != client.mobile_normalized
        or new.get("pan", client.pan) != client.pan
    ):
        confidentiality.require_unrestricted(actor)
    _lock(lock_keys)
    if new.get("mobile_normalized") and new["mobile_normalized"] != client.mobile_normalized:
        if (
            Client.objects.filter(mobile_normalized=new["mobile_normalized"])
            .exclude(pk=client.pk)
            .exists()
        ):
            raise DuplicateClientMobile()
        new["mobile_override"] = False
    if new.get("pan") and new["pan"] != client.pan:
        if Client.objects.filter(pan=new["pan"]).exclude(pk=client.pk).exists():
            raise DuplicateClientPan()
    changes = {}
    if "mobile_normalized" in new and new["mobile_normalized"] != client.mobile_normalized:
        changes["mobile"] = {
            "old": mask_mobile(client.mobile_normalized),
            "new": mask_mobile(new["mobile_normalized"]),
        }
    for field, value in new.items():
        if (
            field not in ("mobile_raw", "mobile_normalized", "mobile_override")
            and getattr(client, field) != value
        ):
            changes[field] = {
                "old": _masked_view(field, getattr(client, field)),
                "new": _masked_view(field, value),
            }
    if "mobile" in changes or new.get("mobile_raw", client.mobile_raw) != client.mobile_raw:
        changes.setdefault(
            "mobile",
            {
                "old": mask_mobile(client.mobile_normalized),
                "new": mask_mobile(new["mobile_normalized"]),
            },
        )
    for field, value in new.items():
        setattr(client, field, value)
    if not changes:
        return client
    client.version += 1
    client.save()
    field_history.record_changes(
        client, presence_before, actor=actor, source=field_history.SOURCE_UPDATE
    )
    _event(client, "client.updated", actor, reason=reason, changes=changes)
    audit.record(
        action="client.updated",
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        new={"changes": changes, "reason": reason},
    )
    return client


@transaction.atomic
def reassign(
    *, actor, client_id: int, rm_id: int, reason: str, version: int | None = None
) -> Client:
    if not actor.has_perm(perms.REASSIGN_CLIENT):
        raise ClientNotAllowed()
    reason = _reason(reason)
    client = _locked(actor, client_id)
    _check_version(client, version)
    from apps.leads import perms as lead_perms

    rm = Employee.objects.select_related("user").filter(pk=rm_id, is_active=True).first()
    if (
        rm is None
        or rm.user is None
        or not rm.user.is_active
        or not rm.user.has_perm(lead_perms.WORK_OWN_LEADS)
    ):
        raise FieldValidationError(fields={"rm": ["Choose an active Relationship Manager."]})
    if rm.pk == client.assigned_rm_id:
        raise FieldValidationError(fields={"rm": ["The client is already assigned to this RM."]})
    now = timezone.now()
    ClientAssignment.objects.filter(client=client, ended_at__isnull=True).update(ended_at=now)
    ClientAssignment.objects.create(client=client, rm=rm, assigned_by=actor, reason=reason)
    old = client.assigned_rm_id
    client.assigned_rm = rm
    client.version += 1
    client.save(update_fields=["assigned_rm", "version", "updated_at"])
    _event(
        client,
        "client.reassigned",
        actor,
        reason=reason,
        changes={"rm": {"old": old, "new": rm.pk}},
    )
    from . import portfolio  # open reviews are flagged for the new RM (no review is changed)

    portfolio.record_handover_pending(actor=actor, client=client, old_rm_id=old, new_rm_id=rm.pk)
    from apps.redemptions import portfolio_updates  # Phase 5: the CURRENT responsible RM moves

    portfolio_updates.on_client_reassigned(
        actor=actor, client=client, old_rm_id=old, new_rm_id=rm.pk
    )
    audit.record(
        action="client.reassigned",
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        old={"rm": old},
        new={"rm": rm.pk, "reason": reason},
    )
    return client


@transaction.atomic
def set_active(
    *, actor, client_id: int, active: bool, reason: str, version: int | None = None
) -> Client:
    if not actor.has_perm(perms.DEACTIVATE_CLIENT):
        raise ClientNotAllowed()
    reason = _reason(reason)
    client = _locked(actor, client_id)
    _check_version(client, version)
    if client.is_active == active:
        raise FieldValidationError(
            fields={
                "is_active": [
                    "The client is already active."
                    if active
                    else "The client is already deactivated."
                ]
            }
        )
    client.is_active = active
    client.version += 1
    client.save(update_fields=["is_active", "version", "updated_at"])
    action = "client.reactivated" if active else "client.deactivated"
    _event(client, action, actor, reason=reason)
    audit.record(
        action=action,
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        new={"is_active": active, "reason": reason},
    )
    return client


@transaction.atomic
def set_kyc(
    *,
    actor,
    client_id: int,
    status: str,
    completed_on=None,
    note: str = "",
    version: int | None = None,
) -> Client:
    """KYC is recorded ONLY by the department verifiers of the persisted verification rules
    (K1, 28 Oct 2026: selectors.can_record_kyc - the Operations Team, MIS filed under Operations
    included). The clients.update_kyc permission grants nothing here, and nobody records the KYC
    of a client assigned to them. R07 counts a new client only once KYC is COMPLETED."""
    if not selectors.can_record_kyc(actor):
        raise ClientNotAllowed()
    if status not in KycStatus.values:
        raise FieldValidationError(fields={"status": ["Choose a valid KYC status."]})
    client = _locked(actor, client_id)
    if not selectors.can_record_kyc(actor, client):
        raise ClientNotAllowed("You cannot record the KYC of a client assigned to you.")
    _check_version(client, version)
    if status == KycStatus.COMPLETED:
        if completed_on is None:
            raise FieldValidationError(fields={"completed_on": ["Give the KYC completion date."]})
        if completed_on > timezone.localdate():
            raise FieldValidationError(fields={"completed_on": ["Cannot be in the future."]})
    else:
        completed_on = None
    old = {"status": client.kyc_status, "completed_on": client.kyc_completed_on}
    presence_before = field_history.presence(client)  # R16 field-presence history
    client.kyc_status, client.kyc_completed_on = status, completed_on
    client.version += 1
    client.save(update_fields=["kyc_status", "kyc_completed_on", "version", "updated_at"])
    field_history.record_changes(
        client, presence_before, actor=actor, source=field_history.SOURCE_KYC
    )
    changes = {
        "kyc_status": {"old": old["status"], "new": status},
        "kyc_completed_on": {
            "old": old["completed_on"].isoformat() if old["completed_on"] else None,
            "new": completed_on.isoformat() if completed_on else None,
        },
    }
    _event(
        client, "client.kyc_recorded", actor, reason=(note or "").strip()[:1000], changes=changes
    )
    audit.record(
        action="client.kyc_recorded",
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        new=changes,
    )
    return client


# --- option lists (D-20: seeded, Admin-editable) ---------------------------------------------


def save_choice(
    *,
    actor,
    kind: str,
    code: str = "",
    label: str,
    sort_order: int | None = None,
    is_active: bool | None = None,
    choice_id: int | None = None,
) -> ClientChoice:
    """Create (code required, then never changed) or edit a client option. On an edit, a field
    that is not sent (None) keeps its value (round 2: a partial edit used to reset sort_order to
    0 and silently reactivate a retired option). Deactivating only hides the option for NEW
    selections; clients that already carry it keep it."""
    if not actor.has_perm(perms.MANAGE_CLIENT_OPTIONS):
        raise ClientNotAllowed()
    if kind not in ChoiceKind.values:
        raise FieldValidationError(fields={"kind": ["Choose CLIENT_TYPE or POTENTIAL."]})
    label = (label or "").strip()
    if not label:
        raise FieldValidationError(fields={"label": ["This field is required."]})
    with transaction.atomic():
        if choice_id is None:
            code = (code or "").strip().upper().replace(" ", "_")
            if not code:
                raise FieldValidationError(fields={"code": ["This field is required."]})
            if ClientChoice.objects.filter(kind=kind, code=code).exists():
                raise FieldValidationError(fields={"code": ["This code already exists."]})
            item = ClientChoice.objects.create(
                kind=kind,
                code=code,
                label=label,
                sort_order=sort_order or 0,
                is_active=True if is_active is None else is_active,
            )
            old = None
        else:
            item = ClientChoice.objects.select_for_update().filter(pk=choice_id, kind=kind).first()
            if item is None:
                raise ClientNotFound()
            old = {"label": item.label, "sort_order": item.sort_order, "is_active": item.is_active}
            item.label = label
            if sort_order is not None:
                item.sort_order = sort_order
            if is_active is not None:
                item.is_active = is_active
            item.save()  # the code never changes: clients reference it
        audit.record(
            action="client.choice_saved",
            entity_type="client_choice",
            entity_id=item.pk,
            actor=actor,
            old=old,
            new={
                "kind": kind,
                "code": item.code,
                "label": item.label,
                "sort_order": item.sort_order,
                "is_active": item.is_active,
            },
        )
    return item
