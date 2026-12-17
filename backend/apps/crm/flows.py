"""Inflow-only portfolio intelligence (Phase 3, 31 Oct 2026): READ-ONLY transaction reporting.

What this is: recorded, VERIFIED business transactions (crm.BusinessTransaction) reported by the
approved classification below. What it is not: total portfolio valuation, AUM, or proof of actual
portfolio movement. Nothing here writes, and nothing here feeds a KRA metric (R01-R16 and R13 have
their own code and are untouched).

Classification (authoritative, by product category code):
- LUMPSUM_MF, PMS, AIF, BONDS  -> verified INVESTMENT INFLOW (the transaction `amount`);
- SIP                           -> SIP monthly RUN-RATE (the monthly instalment registered; NOT
                                   cash received - no instalment receipt is recorded);
- HEALTH_INS, LIFE_INS          -> insurance business BOOKED (premium `amount` and its
                                   `annualized_amount`);
- LOAN                          -> loan business BOOKED (disbursement `amount`);
- OTHER (and any category not listed above) -> UNCLASSIFIED business.
These sections are never combined.

Outflows: no redemption / outflow workflow exists. They are reported as NOT RECORDED and Net Flow
as UNAVAILABLE - never as zero. A REVERSED transaction is a correction of a wrong entry, not a
redemption, and a REJECTED one never counted.

Package 4 (redemption outflows): while the module switch REDEMPTIONS_ENABLED is on, `outflows` and
`net_flow` are built from the verified-execution ledger (the redemptions outflows module) with a
recording-coverage status; with the switch off both stay exactly as described above. Nothing in the
inflow sections or their calculations changes in either case.

Eligibility: status VERIFIED, `transaction_date` inside the period (a plain date; the project's
calendar days are IST dates), the RM stored on the transaction at submission (never the client's
current RM). As-of reporting reconstructs the knowledge at a cutoff from the existing columns:
verified_at <= cutoff and not reversed on or before it (reversed_at is NULL or > cutoff). A
REJECTED row also carries verified_at (the decision time) but its status excludes it. Scope is
exactly crm.selectors.transactions: an RM sees the transactions credited to them, CRM readers
see all, department verifiers see their buckets; a client-supplied `rm` or `client` only narrows.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.core.timeutils import IST

from . import selectors
from .models import TransactionStatus

INVESTMENT_CATEGORIES = ("LUMPSUM_MF", "PMS", "AIF", "BONDS")
SIP_CATEGORIES = ("SIP",)
INSURANCE_CATEGORIES = ("HEALTH_INS", "LIFE_INS")
LOAN_CATEGORIES = ("LOAN",)

INVESTMENT, SIP, INSURANCE, LOAN, UNCLASSIFIED = (
    "investment_inflows",
    "sip_run_rate",
    "insurance_booked",
    "loan_booked",
    "unclassified_business",
)
SECTIONS = (INVESTMENT, SIP, INSURANCE, LOAN, UNCLASSIFIED)
SECTION_INFO = {
    INVESTMENT: (
        "Verified investment inflows",
        "Verified lumpsum mutual fund, PMS, AIF and bond transactions (the transaction amount).",
    ),
    SIP: (
        "SIP monthly run-rate",
        "Monthly SIP instalments registered. Not cash received: no instalment receipt is recorded.",
    ),
    INSURANCE: (
        "Insurance business booked",
        "Premium of verified health and life insurance transactions. Not a portfolio "
        "investment inflow.",
    ),
    LOAN: (
        "Loan business booked",
        "Verified loan disbursements. Not a portfolio investment inflow.",
    ),
    UNCLASSIFIED: (
        "Unclassified business",
        "Verified transactions of the OTHER category (or a category with no "
        "reporting policy). Not classified until a policy defines it.",
    ),
}
NOTICE = (
    "These figures represent recorded business transactions. They are not total portfolio "
    "valuation or proof of actual portfolio movement."
)
OUTFLOWS = {
    "status": "NOT_RECORDED",
    "label": "Not recorded",
    "total": None,
    "note": "No redemption or outflow workflow exists, so outflows are not recorded - "
    "this is not zero.",
}
NET_FLOW = {
    "status": "UNAVAILABLE",
    "label": "Unavailable — outflow data not recorded",
    "value": None,
}

MAX_PERIOD_DAYS = 3660
MAX_BUCKETS = 60
TRANSACTION_LIST_LIMIT = 500


def section_of(category_code: str) -> str:
    if category_code in INVESTMENT_CATEGORIES:
        return INVESTMENT
    if category_code in SIP_CATEGORIES:
        return SIP
    if category_code in INSURANCE_CATEGORIES:
        return INSURANCE
    if category_code in LOAN_CATEGORIES:
        return LOAN
    return UNCLASSIFIED


def as_of_cutoff(value) -> datetime | None:
    """A date means the END of that IST day (inclusive); a datetime is taken as given (naive:
    IST). The cutoff is never in the future."""
    if value is None:
        return None
    if isinstance(value, datetime):
        cutoff = value if value.tzinfo else value.replace(tzinfo=IST)
    else:
        cutoff = datetime.combine(value, time.max, tzinfo=IST)
    return min(cutoff, timezone.now())


def current_month(today: date) -> tuple[date, date]:
    first = today.replace(day=1)
    nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    return first, nxt - timedelta(days=1)


def _bucket(day: date, group_by: str) -> tuple[int, int]:
    return (day.year, day.month if group_by == "month" else (day.month - 1) // 3 + 1)


def _bucket_bounds(key: tuple[int, int], group_by: str) -> tuple[date, date]:
    year, n = key
    first_month = n if group_by == "month" else (n - 1) * 3 + 1
    last_month = first_month if group_by == "month" else first_month + 2
    start = date(year, first_month, 1)
    end = date(year + (last_month == 12), last_month % 12 + 1, 1) - timedelta(days=1)
    return start, end


def _bucket_label(key: tuple[int, int], group_by: str) -> str:
    year, n = key
    if group_by == "month":
        return date(year, n, 1).strftime("%b %Y")
    start, end = _bucket_bounds(key, group_by)
    return f"Q{n} {year} ({start.strftime('%b')}–{end.strftime('%b')})"


def _next_key(key: tuple[int, int], group_by: str) -> tuple[int, int]:
    year, n = key
    limit = 12 if group_by == "month" else 4
    return (year + 1, 1) if n == limit else (year, n + 1)


def _s(value) -> str:
    return str(value)


def _group(rows, key_of, build):
    groups = {}
    for row in rows:
        key = key_of(row)
        entry = groups.get(key)
        if entry is None:
            entry = groups[key] = {**build(row), "total": Decimal("0"), "count": 0}
        entry["total"] += row["amount"]
        entry["count"] += 1
    return groups


def _public(groups):
    return [
        {**{k: v for k, v in g.items() if k != "total"}, "total": _s(g["total"])}
        for g in groups.values()
    ]


def _row(r) -> dict:
    verified = r["verified_at"]
    lag = (timezone.localtime(verified).date() - r["transaction_date"]).days if verified else None
    return {
        "id": r["id"],
        "client": r["client_id"],
        "client_code": r["client__client_code"],
        "rm": r["rm_id"],
        "rm_name": r["rm__full_name"],
        "category": r["product_category__code"],
        "category_name": r["product_category__name"],
        "transaction_date": r["transaction_date"].isoformat(),
        "amount": _s(r["amount"]),
        "annualized_amount": _s(r["annualized_amount"]),
        "external_ref": r["external_ref"],
        "verified_at": verified.isoformat() if verified else None,
        "reversed_at": r["reversed_at"].isoformat() if r["reversed_at"] else None,
        "verification_lag_days": lag,  # informational only; never changes attribution
    }


def _section(name: str, rows: list[dict]) -> dict:
    label, definition = SECTION_INFO[name]
    section = {
        "label": label,
        "definition": definition,
        "total": _s(sum((r["amount"] for r in rows), Decimal("0"))),
        "count": len(rows),
        "by_category": _public(
            _group(
                rows,
                lambda r: r["product_category__code"],
                lambda r: {
                    "category": r["product_category__code"],
                    "category_name": r["product_category__name"],
                },
            )
        ),
        "by_client": _public(
            _group(
                rows,
                lambda r: r["client_id"],
                lambda r: {
                    "client": r["client_id"],
                    "client_code": r["client__client_code"],
                    "client_name": r["client__name"],
                },
            )
        ),
        "by_rm": _public(
            _group(
                rows,
                lambda r: r["rm_id"],
                lambda r: {"rm": r["rm_id"], "rm_name": r["rm__full_name"]},
            )
        ),
        "transactions": [_row(r) for r in rows[:TRANSACTION_LIST_LIMIT]],
        "transactions_truncated": len(rows) > TRANSACTION_LIST_LIMIT,
    }
    if name == INSURANCE:
        section["premium_total"] = section["total"]
        section["annualized_premium_total"] = _s(
            sum((r["annualized_amount"] for r in rows), Decimal("0"))
        )
    if name == SIP:
        section["monthly_run_rate_total"] = section["total"]
    return section


def eligible_rows(
    user, *, start_date, end_date, client=None, rm=None, category=None, as_of=None
) -> list[dict]:
    """The eligible transactions of the period as plain dict rows (ONE query)."""
    params = {}
    if client:
        params["client"] = client
    if rm:
        params["rm"] = rm
    qs = selectors.transactions(user, params).filter(
        transaction_date__gte=start_date, transaction_date__lte=end_date
    )
    if category:
        qs = qs.filter(product_category__code=category)
    cutoff = as_of_cutoff(as_of)
    if cutoff is None:
        qs = qs.filter(status=TransactionStatus.VERIFIED)
    else:  # what was known at the cutoff, from verified_at / reversed_at; nothing is mutated
        qs = qs.filter(
            status__in=(TransactionStatus.VERIFIED, TransactionStatus.REVERSED),
            verified_at__lte=cutoff,
        ).filter(Q(reversed_at__isnull=True) | Q(reversed_at__gt=cutoff))
    return list(
        qs.order_by("transaction_date", "id").values(
            "id",
            "client_id",
            "client__client_code",
            "client__name",
            "rm_id",
            "rm__full_name",
            "product_category__code",
            "product_category__name",
            "transaction_date",
            "amount",
            "annualized_amount",
            "external_ref",
            "verified_at",
            "reversed_at",
        )
    )


def report(
    user,
    *,
    start_date=None,
    end_date=None,
    client=None,
    rm=None,
    category=None,
    as_of=None,
    group_by=None,
) -> dict:
    today = timezone.localdate()
    if start_date is None and end_date is None:
        start_date, end_date = current_month(today)
    rows = eligible_rows(
        user,
        start_date=start_date,
        end_date=end_date,
        client=client,
        rm=rm,
        category=category,
        as_of=as_of,
    )
    by_section = {name: [] for name in SECTIONS}
    for row in rows:
        by_section[section_of(row["product_category__code"])].append(row)
    cutoff = as_of_cutoff(as_of)
    outflows, net_flow, extra = OUTFLOWS, NET_FLOW, None
    if getattr(settings, "REDEMPTIONS_ENABLED", False):
        from apps.redemptions import outflows as ledger  # Package 4: the verified-outflow ledger

        outflows, net_flow, ledger_rows = ledger.build(
            user,
            start_date=start_date,
            end_date=end_date,
            inflow_rows=by_section[INVESTMENT],
            client=client,
            rm=rm,
            category=category,
            as_of=as_of,
        )

        def extra(first, final):
            return ledger.period_figures(ledger_rows, by_section[INVESTMENT], first, final)

    result = {
        "scope": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "as_of": cutoff.isoformat() if cutoff else None,
            "client": client,
            "rm": rm,
            "category": category or None,
            "group_by": group_by or None,
            "basis": "transaction_date; status VERIFIED"
            if cutoff is None
            else "transaction_date; verified on or before the cutoff and not reversed by it",
            "rm_attribution": "the RM stored on each transaction at submission",
        },
        "notice": NOTICE,
        **{name: _section(name, by_section[name]) for name in SECTIONS},
        "outflows": outflows,
        "net_flow": net_flow,
    }
    if group_by:
        result["periods"] = _periods(rows, start_date, end_date, group_by, extra)
    return result


def _periods(rows, start_date, end_date, group_by, extra=None) -> list[dict]:
    key = _bucket(start_date, group_by)
    last = _bucket(end_date, group_by)
    keys = []
    while key <= last:
        keys.append(key)
        key = _next_key(key, group_by)
    totals = {k: {name: [Decimal("0"), 0] for name in SECTIONS} for k in keys}
    for row in rows:
        entry = totals[_bucket(row["transaction_date"], group_by)][
            section_of(row["product_category__code"])
        ]
        entry[0] += row["amount"]
        entry[1] += 1
    out = []
    for k in keys:
        first, final = _bucket_bounds(k, group_by)
        out.append(
            {
                "label": _bucket_label(k, group_by),
                "start_date": max(first, start_date).isoformat(),
                "end_date": min(final, end_date).isoformat(),
                **{
                    name: {"total": _s(totals[k][name][0]), "count": totals[k][name][1]}
                    for name in SECTIONS
                },
                **(extra(max(first, start_date), min(final, end_date)) if extra else {}),
            }
        )
    return out
