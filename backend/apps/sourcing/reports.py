"""Admin dashboard for Business Sourcing. Admin only: it shows every prospect, every employee's
contribution and the clients created. Filters apply to both the table and the summary."""

from datetime import date

from django.db.models import Count, Q, Sum
from django.utils import timezone

from . import access, quarters, services
from .errors import SourcingDenied
from .models import (
    CreditState,
    FollowUpStatus,
    SourcedProspect,
    SourcingCredit,
    SourcingEvidence,
    SourcingFollowUp,
    SourcingStatus,
)

_FILTERS = {
    "product": "product",
    "department": "processing_department__code",
    "source_employee": "source_employee_id",
    "processing_employee": "processing_employee_id",
    "rm": "client_owner_id",
    "stage": "stage",
    "status": "status",
}


def require_admin(user):
    if not access.is_admin(user):
        raise SourcingDenied()


def filtered(user, params):
    require_admin(user)
    qs = SourcedProspect.objects.select_related(
        "source_employee",
        "processing_employee",
        "processing_department",
        "client_owner",
        "credit",
        "crm_client",
        "loan_client",
    ).exclude(workflow="RM_FIRST")  # the canonical RM lead carries no business: its requests do
    for key, field in _FILTERS.items():
        value = params.get(key)
        if value not in (None, ""):
            qs = qs.filter(**{field: value})
    if params.get("date_from"):
        qs = qs.filter(created_at__date__gte=params["date_from"])
    if params.get("date_to"):
        qs = qs.filter(created_at__date__lte=params["date_to"])
    if params.get("search"):
        qs = qs.filter(name_key__contains=services.name_key(params["search"]))
    if params.get("completion") == "completed":
        qs = qs.filter(status=SourcingStatus.COMPLETED)
    elif params.get("completion") == "open":
        qs = qs.filter(status__in=["SUBMITTED", "ASSIGNED", "IN_PROGRESS"])
    elif params.get("completion") == "closed":
        qs = qs.filter(status__in=["NOT_INTERESTED", "FAILED", "CANCELLED"])
    return qs


def _q_start(params):
    raw = params.get("quarter")
    if raw:
        try:
            return quarters.quarter_start(date.fromisoformat(raw))
        except ValueError:
            pass
    return quarters.quarter_start(timezone.localdate())


def dashboard(user, params) -> dict:
    qs = filtered(user, params)
    ids = qs.values("pk")
    now = timezone.now()
    fu = SourcingFollowUp.objects.filter(prospect__in=ids, status=FollowUpStatus.PENDING)
    qstart = _q_start(params)
    credits = SourcingCredit.objects.filter(prospect__in=ids, state=CreditState.CREDITED)
    quarter_credits = credits.filter(quarter_start=qstart)

    by_status = {r["status"]: r["n"] for r in qs.values("status").annotate(n=Count("pk"))}
    by_product = [
        {"product": r["product"], "total": r["n"], "completed": r["done"]}
        for r in qs.values("product")
        .annotate(n=Count("pk"), done=Count("pk", filter=Q(status=SourcingStatus.COMPLETED)))
        .order_by("product")
    ]
    by_dept = [
        {
            "department": r["processing_department__code"],
            "total": r["n"],
            "open": r["open"],
            "completed": r["done"],
        }
        for r in qs.values("processing_department__code")
        .annotate(
            n=Count("pk"),
            open=Count("pk", filter=Q(status__in=["SUBMITTED", "ASSIGNED", "IN_PROGRESS"])),
            done=Count("pk", filter=Q(status=SourcingStatus.COMPLETED)),
        )
        .order_by("processing_department__code")
    ]
    employees = []
    contrib = {}
    for r in qs.values("source_employee_id", "source_employee__full_name").annotate(
        submitted=Count("pk"),
        completed=Count("pk", filter=Q(status=SourcingStatus.COMPLETED)),
        not_interested=Count("pk", filter=Q(status=SourcingStatus.NOT_INTERESTED)),
    ):
        contrib[r["source_employee_id"]] = {
            # a lead an Admin without an employee record created has no source employee: shown,
            # never credited
            "employee": {
                "id": r["source_employee_id"],
                "full_name": r["source_employee__full_name"]
                or "Admin-created (no sourcing credit)",
            },
            "submitted": r["submitted"],
            "completed": r["completed"],
            "not_interested": r["not_interested"],
            "credit_by_product": {},
        }
    for r in credits.values("source_employee_id", "product").annotate(
        total=Sum("amount"), n=Count("pk")
    ):
        contrib[r["source_employee_id"]]["credit_by_product"][r["product"]] = {
            "amount": str(r["total"]),
            "count": r["n"],
        }
    employees = sorted(contrib.values(), key=lambda e: -e["completed"])

    targets = []
    for code, product in (
        ("I15", "INSURANCE"),
        ("I16", "SIP"),
        ("I17", "LOAN"),
        ("I18", "LUMPSUM"),
    ):
        t = services.target_for(code, qstart)
        rows = []
        for r in (
            quarter_credits.filter(product=product)
            .values("source_employee_id", "source_employee__full_name")
            .annotate(total=Sum("amount"), n=Count("pk"))
        ):
            achieved = r["n"] if code == "I17" else r["total"]
            rows.append(
                {
                    "employee": {
                        "id": r["source_employee_id"],
                        "full_name": r["source_employee__full_name"],
                    },
                    "achieved": str(achieved),
                    "pct": None
                    if t is None
                    else str(round(float(achieved) / float(t.target_value) * 100, 1)),
                }
            )
        targets.append(
            {
                "code": code,
                "product": product,
                "target": None if t is None else str(t.target_value),
                "min_average_ticket": None
                if t is None or t.min_average_ticket is None
                else str(t.min_average_ticket),
                "employees": rows,
            }
        )

    return {
        "quarter_start": qstart,
        "quarter_label": quarters.label(qstart),
        "totals": {
            "prospects": qs.count(),
            "by_status": by_status,
            "not_interested": by_status.get("NOT_INTERESTED", 0),
            "failed_or_cancelled": by_status.get("FAILED", 0) + by_status.get("CANCELLED", 0),
            "evidence_submissions": SourcingEvidence.objects.filter(prospect__in=ids).count(),
            "auto_verified": SourcingEvidence.objects.filter(
                prospect__in=ids, voided_at__isnull=True
            ).count(),
            "clients_created": qs.filter(
                Q(crm_client__isnull=False)
                | Q(loan_client__isnull=False)
                | Q(status=SourcingStatus.COMPLETED, product="INSURANCE")
            ).count(),
            "pending_followups": fu.count(),
            "overdue_followups": fu.filter(due_at__lt=now).count(),
            "credited_total": str(credits.aggregate(t=Sum("amount"))["t"] or 0),
        },
        "by_product": by_product,
        "by_department": by_dept,
        "employees": employees,
        "targets": targets,
    }
