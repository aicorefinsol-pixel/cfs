"""What of the Redemption module a Digital Marketing holder may not see.

The Clients app owns the rule (who is restricted, which clients are RM-internal) and offers two
plug-in points in apps.clients.confidentiality; this module, which owns the Redemption models,
registers its lookups there when the app starts (RedemptionsConfig.ready). The Clients app
therefore needs no knowledge of this module. The answers are exactly those the Clients app
computed itself before: audit rows of an RM-internal client's requests, executions and
portfolio updates, and notices whose dedup key names such a record, even when the text does not
carry the Client ID."""

from django.db.models import CharField, Q
from django.db.models.functions import Cast

from .models import (
    PortfolioUpdateEvent,
    PortfolioUpdateObligation,
    RedemptionExecution,
    RedemptionExecutionEvent,
    RedemptionRequest,
    RedemptionRequestEvent,
)


def _audit_rows(entity_type: str, queryset) -> Q:
    keys = queryset.annotate(_audit_key=Cast("pk", CharField())).values("_audit_key")
    return Q(entity_type=entity_type, entity_id__in=keys)


def audit_rows(clients) -> Q:
    """Audit rows about the Redemption records of the given (RM-internal) clients."""
    rows = Q()
    for entity_type, model, field in (
        ("redemption_request", RedemptionRequest, "client_id"),
        ("redemption_execution", RedemptionExecution, "request__client_id"),
        ("redemption_portfolio_update", PortfolioUpdateObligation, "client_id"),
    ):
        rows |= _audit_rows(entity_type, model.objects.filter(**{f"{field}__in": clients}))
    return rows


def hidden_notice_ids(notes, clients) -> set[int]:
    """Redemption and portfolio-update notices, matched by the record in their dedup key as well
    as by their text, so a notice worded without the Client ID is still recognised. Keys:
    rq:<request event>:<user>, ex:<execution event>:<user>, pu:<update event>:<user>, and the
    reminder form pu:<obligation>:<stage...>:<user> (four parts or more). `notes` are
    (pk, title, body, dedup_key) rows; `clients` are the RM-internal clients."""
    found: dict[str, dict[int, list[int]]] = {}
    for pk, _title, _body, key in notes:
        parts = key.split(":")
        if len(parts) < 3 or parts[0] not in ("rq", "ex", "pu") or not parts[1].isdigit():
            continue
        kind = parts[0]
        if kind == "pu" and len(parts) > 3:
            kind = "obligation"
        found.setdefault(kind, {}).setdefault(int(parts[1]), []).append(pk)
    if not found:
        return set()
    hidden = set()
    for kind, model, path in (
        ("rq", RedemptionRequestEvent, "request__client_id"),
        ("ex", RedemptionExecutionEvent, "request__client_id"),
        ("pu", PortfolioUpdateEvent, "obligation__client_id"),
        ("obligation", PortfolioUpdateObligation, "client_id"),
    ):
        records = found.get(kind)
        if not records:
            continue
        for key in model.objects.filter(pk__in=records, **{f"{path}__in": clients}).values_list(
            "pk", flat=True
        ):
            hidden.update(records[key])
    return hidden
