"""Source journey (Dec 2026): a READ-ONLY trace of a lead from submission to its FIRST VERIFIED
BUSINESS, and funnel / business analytics by source, campaign, DM employee, RM, product and lead
cohort month.

It is a funnel and attribution view. It is NOT marketing return on investment: no spend, cost or
profit appears anywhere. It reads the write-once LeadOriginalSource and never changes it, and it is
served only to holders of leads.view_lead_source (Digital Marketing / Admin), never to an RM.

Verified business attributable to a lead (lineage, never mobile guessing):
  * VERIFIED CRM transactions of the exact client the lead was converted into
    (ClientConversion.lead -> client);
  * live company-sourcing evidence of requests opened from that lead (SourcedProspect.origin_lead)
    or that created / linked that exact client (crm_client).
An evidence row that has a linked transaction is represented by the transaction only (never twice).
A reversed transaction is not business; a voided evidence row is not business (both are counted
separately as `reversed_events`). Amounts are NEVER summed across products: each (product, basis)
pair is reported on its own, because a SIP instalment, a lumpsum booking, an annualised premium and
a loan disbursement are different units."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from apps.core.timeutils import to_ist

from .models import Lead, LeadAssignment, LeadCall, LeadClosureRequest

BASIS = {
    "SIP": "monthly instalment",
    "LUMPSUM": "booked amount",
    "INSURANCE": "annualised premium",
    "LOAN": "disbursed amount",
}


def _basis(product: str, frequency: str | None = None) -> str:
    if product == "SIP" and frequency and frequency not in ("MONTHLY",):
        return f"SIP amount ({frequency.lower().replace('_', ' ')})"
    return BASIS.get(product, "transaction amount")


def business_events(lead_ids) -> dict[int, dict]:
    """{lead id: {"events": [...] sorted by (date, id), "reversed": n, "client": code|None}} for the
    given leads, in a fixed number of queries."""
    from apps.clients.models import ClientConversion
    from apps.crm.models import BusinessTransaction, TransactionStatus
    from apps.sourcing.models import SourcingEvidence

    ids = list(lead_ids)
    out: dict[int, dict] = {
        i: {"events": [], "reversed": 0, "client": None, "client_id": None} for i in ids
    }
    if not ids:
        return out
    client_of: dict[int, int] = {}
    lead_of_client: dict[int, int] = {}
    for lead_id, client_id, code in ClientConversion.objects.filter(lead_id__in=ids).values_list(
        "lead_id", "client_id", "client__client_code"
    ):
        client_of[lead_id] = client_id
        lead_of_client[client_id] = lead_id
        out[lead_id]["client"], out[lead_id]["client_id"] = code, client_id

    seen_txn: set[int] = set()
    if lead_of_client:
        for t in (
            BusinessTransaction.objects.filter(
                client_id__in=list(lead_of_client),
                status__in=[TransactionStatus.VERIFIED, TransactionStatus.REVERSED],
            )
            .select_related("product_category")
            .order_by("transaction_date", "id")
        ):
            lead_id = lead_of_client[t.client_id]
            if t.status == TransactionStatus.REVERSED:
                out[lead_id]["reversed"] += 1
                continue
            seen_txn.add(t.pk)
            bucket = t.product_category.kpi_bucket
            product = bucket if bucket != "NONE" else t.product_category.code
            amount = t.annualized_amount if product == "INSURANCE" else t.amount
            out[lead_id]["events"].append(
                {
                    "date": t.transaction_date,
                    "product": product,
                    "amount": Decimal(amount),
                    "basis": _basis(product, t.frequency),
                    "route": "TRANSACTION",
                    "reference": t.external_ref,
                    "record_id": t.pk,
                    "sort": (t.transaction_date, 0, t.pk),
                }
            )

    from django.db.models import Q

    cond = Q(prospect__origin_lead_id__in=ids)
    if lead_of_client:
        cond |= Q(prospect__crm_client_id__in=list(lead_of_client))
    seen_ev: set[int] = set()
    for e in (
        SourcingEvidence.objects.filter(cond)
        .select_related("prospect", "transaction")
        .order_by("event_date", "id")
    ):
        p = e.prospect
        lead_id = (
            p.origin_lead_id if p.origin_lead_id in out else lead_of_client.get(p.crm_client_id)
        )
        if lead_id is None or e.pk in seen_ev:
            continue
        seen_ev.add(e.pk)
        if e.voided_at is not None:
            out[lead_id]["reversed"] += 1
            continue
        if e.transaction_id is not None:
            # Represented by its transaction: counted there when verified, never twice. A linked
            # transaction that is not verified (or belongs to no attributed client) adds nothing.
            if e.transaction_id in seen_txn or e.transaction.status != "VERIFIED":
                continue
        amount = e.instalment_amount if (e.product == "SIP" and e.instalment_amount) else e.amount
        out[lead_id]["events"].append(
            {
                "date": e.event_date,
                "product": e.product,
                "amount": Decimal(amount),
                "basis": _basis(e.product),
                "route": "SOURCING_EVIDENCE",
                "reference": e.reference,
                "record_id": e.pk,
                "sort": (e.event_date, 1, e.pk),
            }
        )
    for v in out.values():
        v["events"].sort(key=lambda x: x["sort"])
    return out


def _event_view(ev):
    return {
        "date": ev["date"],
        "product": ev["product"],
        "amount": str(ev["amount"]),
        "basis": ev["basis"],
        "route": ev["route"],
        "reference": ev["reference"],
    }


def _product_totals(events):
    acc: dict[tuple, list] = defaultdict(lambda: [0, Decimal("0")])
    for ev in events:
        a = acc[(ev["product"], ev["basis"])]
        a[0] += 1
        a[1] += ev["amount"]
    return [
        {"product": p, "basis": b, "events": n, "amount": str(total)}
        for (p, b), (n, total) in sorted(acc.items())
    ]


def journey(lead_id: int) -> dict | None:
    lead = (
        Lead.objects.select_related("created_by", "assigned_rm", "original_source")
        .filter(pk=lead_id)
        .first()
    )
    if lead is None:
        return None
    from apps.clients.models import ClientConversion
    from apps.crm.models import Opportunity
    from apps.sourcing.models import SourcedProspect

    src = getattr(lead, "original_source", None)
    steps = [
        {
            "step": "SUBMITTED",
            "at": lead.created_at,
            "by": lead.created_by.get_full_name() or lead.created_by.email,
            "detail": {
                "source": src.source_code if src else None,
                "source_detail": src.source_detail if src else "",
                "campaign": src.campaign if src else "",
                "received_at": lead.received_at,
            },
        }
    ]
    for a in LeadAssignment.objects.filter(lead=lead).select_related("rm").order_by("id"):
        steps.append(
            {
                "step": "ASSIGNED",
                "at": a.assigned_at,
                "by": None,
                "detail": {
                    "rm": a.rm.full_name,
                    "ended_at": a.ended_at,
                    "reassignment": bool(a.ended_at),
                },
            }
        )
    calls = list(
        LeadCall.objects.filter(lead=lead, correction__isnull=True).order_by("logged_at", "id")
    )
    for i, call in enumerate(calls):
        detail = {"outcome": call.outcome, "next_followup_at": call.next_followup_at}
        if i == 0:
            detail["seconds_from_submission"] = int(
                (call.logged_at - lead.created_at).total_seconds()
            )
        steps.append(
            {
                "step": "FIRST_CALL" if i == 0 else "CALL",
                "at": call.logged_at,
                "by": None,
                "detail": detail,
            }
        )
    opps = list(Opportunity.objects.filter(lead=lead).order_by("id"))
    for o in opps:
        if o.interested_at:
            steps.append(
                {
                    "step": "INTERESTED",
                    "at": o.interested_at,
                    "by": None,
                    "detail": {"opportunity": o.pk, "stage": o.stage},
                }
            )
        for ev in o.events.filter(
            kind__in=[
                "GOAL_PLANNING",
                "FOLLOWUP_SET",
                "NOT_INTERESTED_REQUESTED",
                "CLOSURE_REJECTED",
                "CONVERTED",
            ]
        ).order_by("id"):
            name = {"GOAL_PLANNING": "FINANCE_GOAL", "FOLLOWUP_SET": "FOLLOWUP_SET"}.get(
                ev.kind, ev.kind
            )
            steps.append(
                {
                    "step": name,
                    "at": ev.created_at,
                    "by": None,
                    "detail": {
                        k: v
                        for k, v in ev.detail.items()
                        if k in ("goal_name", "purpose", "target_date", "due_at")
                    },
                }
            )
        for p in o.proposals.order_by("id"):
            steps.append(
                {
                    "step": "PROPOSED",
                    "at": p.proposed_at,
                    "by": None,
                    "detail": {
                        "product": p.product,
                        "expected_amount": str(p.expected_amount or ""),
                    },
                }
            )
            if p.responded_at:
                steps.append(
                    {
                        "step": "PRODUCT_RESPONSE",
                        "at": p.responded_at,
                        "by": None,
                        "detail": {"product": p.product, "response": p.response},
                    }
                )
    for r in LeadClosureRequest.objects.filter(lead=lead).order_by("id"):
        steps.append(
            {
                "step": "NOT_INTERESTED_REQUESTED",
                "at": r.requested_at,
                "by": None,
                "detail": {"status": r.status},
            }
        )
    for p in SourcedProspect.objects.filter(origin_lead=lead).order_by("id"):
        steps.append(
            {
                "step": "REQUEST_OPENED",
                "at": p.created_at,
                "by": None,
                "detail": {"product": p.product, "status": p.status},
            }
        )
    conv = ClientConversion.objects.filter(lead=lead).select_related("client").first()
    if conv:
        steps.append(
            {
                "step": "CONVERTED",
                "at": conv.converted_at,
                "by": None,
                "detail": {"client": conv.client.client_code},
            }
        )
    biz = business_events([lead.pk])[lead.pk]
    events = biz["events"]
    first = events[0] if events else None
    if first:
        steps.append(
            {
                "step": "FIRST_VERIFIED_BUSINESS",
                "at": first["date"],
                "by": None,
                "detail": {
                    "product": first["product"],
                    "amount": str(first["amount"]),
                    "basis": first["basis"],
                    "route": first["route"],
                },
            }
        )

    def _key(s):
        at = s["at"]
        if at is None:
            return ""
        return (
            to_ist(at).date().isoformat() + to_ist(at).strftime("T%H:%M:%S")
            if hasattr(at, "hour")
            else at.isoformat() + "T00:00:00"
        )

    steps.sort(key=_key)
    return {
        "lead": lead.pk,
        "ref": lead.ref,
        "stage": lead.stage,
        "source": src.source_code if src else None,
        "campaign": src.campaign if src else "",
        "dm_employee": lead.created_by.get_full_name() or lead.created_by.email,
        "current_rm": lead.assigned_rm.full_name if lead.assigned_rm_id else None,
        "client_relationship_id": biz["client"],
        "first_verified_business": (
            {**_event_view(first), "lead_id": lead.pk, "client_relationship_id": biz["client"]}
            if first
            else None
        ),
        "verified_business": {
            "events": len(events),
            "reversed_events": biz["reversed"],
            "by_product": _product_totals(events),
            "subsequent": [_event_view(e) for e in events[1:]],
        },
        "steps": steps,
        "note": (
            "Funnel trace only. This is not marketing ROI: no spend "
            "or profit is measured here. "
            "Amounts are shown per product and basis and are never added across products."
        ),
    }


DIMENSIONS = ("source", "campaign", "dm_employee", "rm", "product", "month")
MAX_PAGE = 200


def analytics(
    dimension: str = "source",
    *,
    start: date | None = None,
    end: date | None = None,
    source: str = "",
    rm: int | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """Funnel and first-verified-business figures per `dimension` for the leads submitted in
    [start, end] (IST dates; the lead cohort). Filters: `source` code, `rm` employee id. Rows are
    paginated."""
    if dimension not in DIMENSIONS:
        raise ValueError("dimension")
    page = max(1, int(page or 1))
    page_size = min(MAX_PAGE, max(1, int(page_size or 50)))
    qs = Lead.objects.select_related("created_by", "assigned_rm", "original_source")
    if start:
        qs = qs.filter(created_at__date__gte=start)
    if end:
        qs = qs.filter(created_at__date__lte=end)
    if source:
        qs = qs.filter(original_source__source_code=source)
    if rm:
        qs = qs.filter(assigned_rm_id=rm)
    leads = list(qs)
    ids = [lead.pk for lead in leads]
    called = set(
        LeadCall.objects.filter(lead_id__in=ids, correction__isnull=True).values_list(
            "lead_id", flat=True
        )
    )
    from apps.crm.models import Opportunity, OpportunityProposal

    interested = set(
        Opportunity.objects.filter(lead_id__in=ids, interested_at__isnull=False).values_list(
            "lead_id", flat=True
        )
    )
    proposals = defaultdict(set)
    n_proposals = Counter()
    for lead_id, product in OpportunityProposal.objects.filter(
        opportunity__lead_id__in=ids
    ).values_list("opportunity__lead_id", "product"):
        proposals[lead_id].add(product)
        n_proposals[lead_id] += 1
    biz = business_events(ids)
    converted = {i for i, b in biz.items() if b["client_id"]}

    def keys(lead):
        s = getattr(lead, "original_source", None)
        if dimension == "source":
            return [s.source_code if s else "UNKNOWN"]
        if dimension == "campaign":
            return [(s.campaign if s and s.campaign else "(none)")]
        if dimension == "dm_employee":
            return [lead.created_by.get_full_name() or lead.created_by.email]
        if dimension == "rm":
            return [lead.assigned_rm.full_name if lead.assigned_rm_id else "(unassigned)"]
        if dimension == "month":
            return [to_ist(lead.created_at).strftime("%Y-%m")]
        return sorted(
            proposals.get(lead.pk, {"(no product proposed)"})
        )  # a lead may appear under several products

    rows: dict[str, dict] = {}
    for lead in leads:
        for k in keys(lead):
            r = rows.setdefault(k, {"c": Counter(), "first": [], "all": [], "days": []})
            c = r["c"]
            c["leads"] += 1
            c["assigned"] += 1 if lead.assigned_rm_id or lead.assigned_at else 0
            c["contacted"] += 1 if lead.pk in called else 0
            c["interested"] += 1 if lead.pk in interested else 0
            c["product_proposals"] += n_proposals.get(lead.pk, 0)
            c["converted"] += 1 if lead.pk in converted else 0
            events = biz[lead.pk]["events"]
            if events:
                c["first_verified_business"] += 1
                r["first"].append(events[0])
                r["all"].extend(events)
                r["days"].append((events[0]["date"] - to_ist(lead.created_at).date()).days)
                c["reversed_events"] += biz[lead.pk]["reversed"]
    out = []
    for k, r in sorted(rows.items()):
        c = r["c"]
        first_dates = sorted(e["date"] for e in r["first"])
        out.append(
            {
                "key": k,
                **{
                    f: c[f]
                    for f in (
                        "leads",
                        "assigned",
                        "contacted",
                        "interested",
                        "product_proposals",
                        "converted",
                        "first_verified_business",
                        "reversed_events",
                    )
                },
                "first_business_date_earliest": first_dates[0] if first_dates else None,
                "first_business_date_latest": first_dates[-1] if first_dates else None,
                "avg_days_lead_to_first_business": round(sum(r["days"]) / len(r["days"]), 1)
                if r["days"]
                else None,
                "first_business_by_product": _product_totals(r["first"]),
                "all_verified_by_product": _product_totals(r["all"]),
            }
        )
    total_rows = len(out)
    lo = (page - 1) * page_size
    return {
        "dimension": dimension,
        "rows": out[lo : lo + page_size],
        "total_rows": total_rows,
        "page": page,
        "page_size": page_size,
        "total_leads": len(leads),
        "filters": {"start": start, "end": end, "source": source or None, "rm": rm},
        "note": (
            "Funnel and verified-business counts by lead cohort. Not "
            "marketing ROI: no spend, cost or profit is available, "
            "and amounts are never added across products (each product basis is "
            "reported separately). 'First business' is the earliest "
            "verified business attributable to "
            "the lead; 'all verified' includes every later verified event."
        ),
    }
