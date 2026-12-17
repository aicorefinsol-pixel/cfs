"""The verified-holdings READ MODEL (Package 2). Read-only: it never writes, and it reads ONLY the
holdings tables written by the baseline posting - never the official financial-metric tables
(clients_portfolio_value / clients_portfolio_change), never an unverified snapshot.

Exactly three states (approved):

  VERIFIED_HOLDINGS  a baseline has been verified AND posted: rows are the CURRENT opening entries
                     (an opening entry that a later rebaseline reversed is not current).
  VERIFIED_ZERO      the verified baseline carries the Maker's no-holdings declaration: rows == [].
  BASELINE_PENDING   no verified, posted baseline exists: rows is None. A missing baseline is never
                     zero and an unverified snapshot is never a current holding.

Product level only (no units, no lots). An amount is OPTIONAL: a missing amount is None and is never
shown or summed as zero. Amounts are exact decimals; an
investment total and a liability total are separate; insurance cover is a row-level fact and is not
added to either; SIP contributions are listed under `sip_mandates` and are never part of a total."""

from decimal import Decimal

from .models import HoldingsPosting, LedgerEntry, SipMandate

VERIFIED_HOLDINGS = "VERIFIED_HOLDINGS"
VERIFIED_ZERO = "VERIFIED_ZERO"
BASELINE_PENDING = "BASELINE_PENDING"
STATES = (VERIFIED_HOLDINGS, VERIFIED_ZERO, BASELINE_PENDING)

_ORDER = {"INVESTMENT": 0, "INSURANCE": 1, "LIABILITY": 2}


def _money(value) -> str:
    return f"{Decimal(value).quantize(Decimal('0.01'))}"


def _baseline(posting) -> dict:
    snapshot = posting.snapshot
    return {
        "snapshot_id": snapshot.pk,
        "number": snapshot.number,
        "kind": snapshot.kind,
        "as_of_date": snapshot.source_as_of_date,
        "verified_at": snapshot.verified_at,
        "provenance": posting.provenance,
    }


def product_summary(position) -> dict:
    """The product of a position. A product the RM entered by name has no Product Master record:
    id None, no code, no provider."""
    product = position.product
    if product is None:
        return {
            "id": None,
            "code": "",
            "name": position.manual_product_name,
            "provider": "",
            "plan": "",
            "option": "",
        }
    return {
        "id": product.pk,
        "code": product.code,
        "name": product.name,
        "provider": product.provider,
        "plan": product.plan,
        "option": product.option,
    }


def current_entries(client):
    """The CURRENT state entries of a client: openings and executions that were neither reversed by
    a rebaseline, nor replaced by a later execution, nor closed (fully switched out)."""
    return LedgerEntry.objects.filter(
        client=client,
        entry_type__in=("OPENING", "EXECUTION"),
        reversed_by__isnull=True,
        superseded_by__isnull=True,
        closed=False,
    )


def _is(entry, asset_class, kind=None) -> bool:
    return entry.asset_class == asset_class and (kind is None or entry.value_kind == kind)


def _row(entry) -> dict:
    position = entry.position
    return {
        "entry_id": entry.pk,
        "entry_type": entry.entry_type,
        "position_id": position.pk,
        "asset_class": entry.asset_class,
        "product": product_summary(position),
        "identifier_kind": position.identifier_kind,
        "identifier_value": position.identifier_value,
        "value_kind": entry.value_kind,
        "value": entry.value,
        "provenance": entry.provenance,
        "evidence": entry.evidence,
    }


def _sip_mandates(client) -> list:
    current = []
    for mandate in (
        SipMandate.objects.filter(client=client).select_related("product").order_by("id")
    ):
        last = mandate.movements.order_by("-id").first()
        if last is None or last.movement_type != "OPENING":
            continue  # closed by a later rebaseline
        current.append(
            {
                "id": mandate.pk,
                "product": {
                    "id": mandate.product.pk,
                    "code": mandate.product.code,
                    "name": mandate.product.name,
                    "provider": mandate.product.provider,
                },
                "provider_key": mandate.provider_key,
                "mandate_reference": mandate.mandate_reference,
                "monthly_amount": last.amount,
                "frequency_code": last.frequency_code,
                "frequency_label": last.frequency_label,
                "start_date": last.start_date,
                "end_date": last.end_date,
                "source_status": last.source_status,
            }
        )
    return current


def _canonical_product_key(product, manual_name):
    """One identity per product: the Product Master id, or the typed name (lower case, trimmed)."""
    if product is not None:
        return ("P", product.pk)
    return ("M", (manual_name or "").strip().lower())


def _stopped_commitments(client, baseline) -> set:
    """(source, id) of every SIP commitment STOPPED by a successfully executed SIP Stop task after
    the
    current baseline was verified. A stop ends future monthly contributions only: it posts nothing
    and
    reduces no accumulated holding."""
    from apps.portfolio_changes.models import ProductChangeTask

    return {
        (line.stop_source, line.stop_id)
        for line in (
            task.line
            for task in ProductChangeTask.objects.filter(
                client=client,
                status="EXECUTED",
                line__action="SIP_STOP",
                executed_at__gte=baseline.verified_at,
            ).select_related("line")
        )
    }


def current_sip_monthly(client):
    """The active cumulative monthly SIPs of a client with a verified baseline, else None."""
    posting = (
        HoldingsPosting.objects.filter(client=client, snapshot__status="VERIFIED")
        .select_related("snapshot")
        .order_by("-id")
        .first()
    )
    if posting is None:
        return None
    return _sip_monthly(client, posting.snapshot, _sip_mandates(client))


def _sip_monthly(client, baseline, mandates) -> list:
    """The cumulative MONTHLY SIP of each product, one row per canonical product.

    Source of truth, counted ONCE each:
      * the current SIP Mandate Master commitments of the verified baseline (`mandates`: each is the
        latest OPENING movement of one mandate; a mandate closed by a rebaseline is not current),
        and
      * Operations tasks of the SIP (Monthly) area that were SUCCESSFULLY EXECUTED after that
      baseline
        was verified (an earlier execution belongs to the superseded history, and a later baseline
        already lists whatever became a registered mandate - so nothing is counted twice).
    Recommended, submitted, pending or unexecuted SIPs never count. Different products are never
    combined and a SIP is never added to a holding value. If any counted commitment has no amount
    the
    product's total is None (unavailable) - never a partial sum."""
    from apps.portfolio_changes.models import ProductChangeTask

    stopped = _stopped_commitments(client, baseline)
    groups: dict = {}
    for mandate in mandates:
        if ("BASELINE_MANDATE", mandate["id"]) in stopped:
            continue  # stopped: no future contribution
        key = ("P", mandate["product"]["id"])
        group = groups.setdefault(key, {"product": mandate["product"], "commitments": []})
        group["commitments"].append(
            {
                "source": "BASELINE_MANDATE",
                "id": mandate["id"],
                "amount": mandate["monthly_amount"],
                "reference": mandate["mandate_reference"],
            }
        )
    seen = set()
    tasks = (
        ProductChangeTask.objects.filter(
            client=client,
            status="EXECUTED",
            line__area="SIP_MONTHLY",
            line__action="",  # a stop is not a commitment
            executed_at__gte=baseline.verified_at,
        )
        .select_related("line__product")
        .order_by("id")
    )
    for task in tasks:
        if task.pk in seen or ("EXECUTED_TASK", task.pk) in stopped:
            continue  # one task is one commitment, whatever replays it; a stopped one is excluded
        seen.add(task.pk)
        line = task.line
        key = _canonical_product_key(line.product, line.manual_product_name)
        product = (
            {
                "id": line.product.pk,
                "code": line.product.code,
                "name": line.product.name,
                "provider": line.product.provider,
                "plan": line.product.plan,
                "option": line.product.option,
            }
            if line.product_id
            else {
                "id": None,
                "code": "",
                "name": line.manual_product_name.strip(),
                "provider": "",
                "plan": "",
                "option": "",
            }
        )
        group = groups.setdefault(key, {"product": product, "commitments": []})
        group["commitments"].append(
            {
                "source": "EXECUTED_TASK",
                "id": task.pk,
                "amount": task.executed_amount,  # never the recommended amount: nothing is invented
                "reference": task.identifier_value,
            }
        )
    result = []
    for group in groups.values():
        amounts = [c["amount"] for c in group["commitments"]]
        total = None if any(a is None for a in amounts) else sum(amounts, Decimal("0"))
        result.append(
            {
                "product": group["product"],
                "monthly_amount": total,
                "commitments": group["commitments"],
            }
        )
    result.sort(key=lambda r: (r["product"]["name"].lower(), r["product"]["id"] or 0))
    return result


def holdings_for_client(client) -> dict:
    """The response of the holdings endpoint for one client (the caller has already checked
    access)."""
    posting = (
        HoldingsPosting.objects.filter(client=client, snapshot__status="VERIFIED")
        .select_related("snapshot")
        .order_by("-id")
        .first()
    )
    if posting is None:
        return {
            "state": BASELINE_PENDING,
            "rows": None,
            "baseline": None,
            "sip_mandates": None,
            "sip_monthly": None,
            "totals": None,
        }
    baseline = _baseline(posting)
    entries = list(
        current_entries(client).select_related("position__product").order_by("position_id", "id")
    )
    mandates = _sip_mandates(client)
    sip_monthly = _sip_monthly(client, posting.snapshot, mandates)
    if posting.declared_zero and not entries and not sip_monthly:
        return {
            "state": VERIFIED_ZERO,
            "rows": [],
            "baseline": baseline,
            "sip_mandates": [],
            "sip_monthly": [],
            "totals": {
                "investments": "0.00",
                "liabilities": "0.00",
                "loans_sanctioned": "0.00",
                "investments_without_amount": 0,
                "liabilities_without_amount": 0,
                "loans_sanctioned_without_amount": 0,
            },
        }
    entries.sort(key=lambda e: (_ORDER[e.asset_class], e.position_id, e.pk))

    def known(cls, kind=None):
        return [e.value for e in entries if _is(e, cls, kind) and e.value is not None]

    def missing(cls, kind=None):
        return sum(1 for e in entries if _is(e, cls, kind) and e.value is None)

    investments = sum(known("INVESTMENT"), Decimal("0"))
    liabilities = sum(known("LIABILITY", "LOAN_OUTSTANDING"), Decimal("0"))  # outstanding only
    sanctioned = sum(known("LIABILITY", "LOAN_SANCTIONED"), Decimal("0"))  # never mixed with it
    return {
        "state": VERIFIED_HOLDINGS,
        "rows": [_row(e) for e in entries],
        "baseline": baseline,
        "sip_mandates": mandates,  # the underlying baseline records, unchanged
        "sip_monthly": sip_monthly,  # the cumulative monthly SIP per product (never in a total)
        # totals add only amounts that exist; the count says how many products have none
        "totals": {
            "investments": _money(investments),
            "liabilities": _money(liabilities),
            "loans_sanctioned": _money(sanctioned),
            "investments_without_amount": missing("INVESTMENT"),
            "liabilities_without_amount": missing("LIABILITY", "LOAN_OUTSTANDING"),
            "loans_sanctioned_without_amount": missing("LIABILITY", "LOAN_SANCTIONED"),
        },
    }
