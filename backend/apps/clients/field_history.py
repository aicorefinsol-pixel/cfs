"""R16 field-presence history (29 Oct 2026).

R16 (client data completeness) must judge each required field as it was AT THE MONTH'S CUTOFF,
not as it is when the month is recalculated. Client fields have no value history (events hold
masked values only), so this module keeps an append-only record of whether each R16 field was
PRESENT or MISSING, and when that changed:

- what is stored: client, field key, present (true / false), the state the writer saw just before
  (`was_present`), source, actor and the server time (`recorded_at`, timezone.now() - never a
  date the user typed). NEVER the value itself: no PAN, mobile, e-mail or name is copied here;
- who writes it: conversion (every field, once), clients.services.update_client and set_kyc (only
  the fields whose presence changed, in the same transaction as the client row); the
  clients 0005 migration wrote one BASELINE row per field of every client that existed then, at
  the migration time (not back-dated: earlier states are unknown);
- rows are append-only (database trigger, clients 0005).

state_at(): the state of each (client, field) before an EXCLUSIVE cutoff (`recorded_at < cutoff`,
the convention of metrics.rm._clients_held_at). It is UNKNOWN - never guessed - when there is no
row before the cutoff (e.g. a month before the baseline), or when the history shows a change it
did not record: the next row's `was_present` disagrees with the state before the cutoff, or no
later row exists and the client's current presence disagrees (a write that bypassed the services).
"""

from django.db import models

PRESENT_SEMANTICS = {
    # field key -> the client attribute it reads; presence = truthy (exact R16 semantics)
    "name": "name",
    "mobile": "mobile_normalized",
    "pan": "pan",
    "email": "email",
    "city": "city",
    "client_type": "client_type_id",
    "potential": "potential_id",
    "kyc_status": "kyc_status",  # recorded = any status other than UNKNOWN (PENDING counts)
}
TRACKED_FIELDS = tuple(PRESENT_SEMANTICS)

SOURCE_BASELINE = "BASELINE"
SOURCE_CONVERSION = "CONVERSION"
SOURCE_UPDATE = "UPDATE"
SOURCE_KYC = "KYC"

UNKNOWN_NO_RECORD = "NO_RECORD_BEFORE_CUTOFF"
UNKNOWN_UNTRACKED = "UNTRACKED_CHANGE"


def presence(client) -> dict:
    """{field key: True / False} for every tracked field of the client's CURRENT row."""
    values = {key: getattr(client, attr) for key, attr in PRESENT_SEMANTICS.items()}
    values["kyc_status"] = values["kyc_status"] if values["kyc_status"] != "UNKNOWN" else None
    return {key: bool(value) for key, value in values.items()}


def record_initial(client, *, actor, source=SOURCE_CONVERSION):
    """One row per tracked field: the full state of a client that has just been created."""
    from .models import ClientFieldPresence

    return ClientFieldPresence.objects.bulk_create(
        [
            ClientFieldPresence(
                client=client,
                field=key,
                present=value,
                was_present=None,
                source=source,
                actor=actor,
            )
            for key, value in presence(client).items()
        ]
    )


def record_changes(client, before: dict, *, actor, source):
    """Rows for the fields whose presence differs from `before` (presence() taken before the
    change). Call inside the transaction that saves the client; nothing for a no-op."""
    from .models import ClientFieldPresence

    after = presence(client)
    rows = [
        ClientFieldPresence(
            client=client,
            field=key,
            present=after[key],
            was_present=before[key],
            source=source,
            actor=actor,
        )
        for key in TRACKED_FIELDS
        if before[key] != after[key]
    ]
    return ClientFieldPresence.objects.bulk_create(rows) if rows else []


def state_at(clients, fields, cutoff) -> dict:
    """{(client id, field): (present: bool | None, unknown reason | None)} as of the exclusive
    `cutoff`, for the given Client instances (their current rows are used ONLY to detect an
    unrecorded change, never as the historical state). Two queries for any number of clients."""
    from .models import ClientFieldPresence

    clients = list(clients)
    ids = [c.pk for c in clients]
    fields = list(fields)
    if not ids or not fields:
        return {}
    rows = ClientFieldPresence.objects.filter(client_id__in=ids, field__in=fields)
    before = {
        (r.client_id, r.field): r
        for r in rows.filter(recorded_at__lt=cutoff)
        .order_by("client_id", "field", "-recorded_at", "-id")
        .distinct("client_id", "field")
    }
    after = {
        (r.client_id, r.field): r
        for r in rows.filter(recorded_at__gte=cutoff)
        .order_by("client_id", "field", "recorded_at", "id")
        .distinct("client_id", "field")
    }
    current = {c.pk: presence(c) for c in clients}
    result = {}
    for client_id in ids:
        for field in fields:
            last = before.get((client_id, field))
            if last is None:
                result[(client_id, field)] = (None, UNKNOWN_NO_RECORD)
                continue
            nxt = after.get((client_id, field))
            if nxt is None:
                consistent = current[client_id][field] == last.present
            elif nxt.was_present is None:
                consistent = nxt.present == last.present
            else:
                consistent = nxt.was_present == last.present
            result[(client_id, field)] = (
                (last.present, None) if consistent else (None, UNKNOWN_UNTRACKED)
            )
    return result


class ClientField(models.TextChoices):
    NAME = "name", "Name"
    MOBILE = "mobile", "Mobile"
    PAN = "pan", "PAN"
    EMAIL = "email", "E-mail"
    CITY = "city", "City"
    CLIENT_TYPE = "client_type", "Client type"
    POTENTIAL = "potential", "Potential"
    KYC_STATUS = "kyc_status", "KYC status recorded"


class PresenceSource(models.TextChoices):
    BASELINE = SOURCE_BASELINE, "Baseline at tracking start (clients 0005)"
    CONVERSION = SOURCE_CONVERSION, "Client created by conversion"
    UPDATE = SOURCE_UPDATE, "Client details updated"
    KYC = SOURCE_KYC, "KYC status recorded"
