"""One business-contribution view for the company-wide Leads system.

Target:    the existing versioned common quarterly target of the product (I15 Insurance, I16 SIP,
           I17 Loan, I18 Lumpsum; Admin sets versions in the existing Config screen). Nothing is
           hard-coded here, and a product without a configured target shows `target: null`.
Achieved:  ONLY CREDITED SourcingCredit rows of the quarter. A credit exists once per completed
           business row, created by the same evidence that creates the CRM transaction link / the
           Insurance receipt, so adding those would count one sale twice: this report never sums
           BusinessTransaction, InsuranceBusinessReceipt or target-achievement rows.
Pending:   open business rows (Operations requests, Loan, Insurance) and their expected value.
           An RM-qualification lead that has not opened a request yet is counted separately as
           `in_qualification`, never as pipeline value.
Attribution: the source employee only. RM and Operations processing are counted in work_credits
           (counts and on-time facts, no amount and no weight).
Scope:     Admin sees every employee (optionally one); anyone else sees only themselves."""

from datetime import date

from django.db.models import Count, Q, Sum
from django.utils import timezone

from . import access, quarters, services
from .models import (
    OPEN_STATUSES,
    CreditState,
    LeadWorkCredit,
    SourcedProspect,
    SourcingCredit,
    SourcingStatus,
)

CODE_OF = {"INSURANCE": "I15", "SIP": "I16", "LOAN": "I17", "LUMPSUM": "I18"}
CLOSED_FAIL = (SourcingStatus.FAILED, SourcingStatus.CANCELLED, SourcingStatus.NOT_INTERESTED)


def _quarter(params):
    raw = params.get("quarter")
    if raw:
        try:
            return quarters.quarter_start(date.fromisoformat(raw))
        except ValueError:
            pass
    return quarters.quarter_start(timezone.localdate())


def _emp(e_id, name):
    return {"id": e_id, "full_name": name}


def report(user, params) -> dict:
    me = access.employee_of(user)
    admin = access.is_admin(user)
    qstart = _quarter(params)
    qend = quarters.quarter_end(qstart)
    base = SourcedProspect.objects.exclude(workflow="RM_FIRST")  # business rows only
    leads = SourcedProspect.objects.filter(workflow="RM_FIRST")
    credits = SourcingCredit.objects.filter(state=CreditState.CREDITED, quarter_start=qstart)
    if admin:
        want = params.get("employee")
        if want:
            base, leads = (
                base.filter(source_employee_id=want),
                leads.filter(source_employee_id=want),
            )
            credits = credits.filter(source_employee_id=want)
    else:
        if me is None:
            return {
                "quarter_start": qstart,
                "quarter_end": qend,
                "products": [],
                "employees": [],
                "departments": [],
            }
        base, leads = base.filter(source_employee=me), leads.filter(source_employee=me)
        credits = credits.filter(source_employee=me)
    created_in = Q(created_at__date__gte=qstart, created_at__date__lte=qend)
    products = []
    for product, code in CODE_OF.items():
        t = services.target_for(code, qstart)
        c = credits.filter(product=product)
        achieved_amount = c.aggregate(t=Sum("amount"))["t"] or 0
        converted = c.count()
        rows = base.filter(product=product)
        pending = rows.filter(status__in=OPEN_STATUSES)
        pending_value = pending.aggregate(t=Sum("estimated_value"))["t"] or 0
        failed = rows.filter(created_in, status__in=CLOSED_FAIL).count()
        achieved = converted if code == "I17" else achieved_amount  # Loan target counts disbursals
        target = None if t is None else t.target_value
        remaining = None if target is None else max(target - achieved, 0)
        products.append(
            {
                "product": product,
                "code": code,
                "unit": "count" if code == "I17" else "amount",
                "target": None if target is None else str(target),
                "min_average_ticket": None
                if t is None or t.min_average_ticket is None
                else str(t.min_average_ticket),
                "achieved": str(achieved),
                "achieved_amount": str(achieved_amount),
                "converted": converted,
                "pending_count": pending.count(),
                "pending_value": str(pending_value),
                "remaining": None if remaining is None else str(remaining),
                "pct": None if not target else str(round(float(achieved) / float(target) * 100, 1)),
                "failed": failed,
                "in_qualification": leads.filter(status__in=OPEN_STATUSES).count()
                if product in ("SIP", "LUMPSUM")
                else 0,
            }
        )
    employees = {}
    for r in credits.values("source_employee_id", "source_employee__full_name", "product").annotate(
        total=Sum("amount"), n=Count("pk")
    ):
        e = employees.setdefault(
            r["source_employee_id"],
            {
                "employee": _emp(r["source_employee_id"], r["source_employee__full_name"]),
                "by_product": {},
            },
        )
        e["by_product"][r["product"]] = {"amount": str(r["total"]), "converted": r["n"]}
    dep = {}
    for r in credits.values("prospect__processing_department__code").annotate(
        n=Count("pk"), t=Sum("amount")
    ):
        dep[r["prospect__processing_department__code"]] = {
            "converted": r["n"],
            "amount": str(r["t"] or 0),
        }
    departments = [{"department": k, **v} for k, v in sorted(dep.items())]
    wc = LeadWorkCredit.objects.filter(occurred_at__date__gte=qstart, occurred_at__date__lte=qend)
    if not admin:
        wc = wc.filter(employee=me)
    work = [
        {
            "employee": _emp(r["employee_id"], r["employee__full_name"]),
            "role": r["role"],
            "done": r["n"],
            "on_time": r["on"],
            "late": r["late"],
        }
        for r in wc.values("employee_id", "employee__full_name", "role")
        .annotate(
            n=Count("pk"),
            on=Count("pk", filter=Q(sla_met=True)),
            late=Count("pk", filter=Q(sla_met=False)),
        )
        .order_by("employee__full_name", "role")
    ]
    return {
        "quarter_start": qstart,
        "quarter_end": qend,
        "quarter_label": quarters.label(qstart),
        "scope": "all" if admin else "self",
        "products": products,
        "employees": list(employees.values()),
        "departments": departments,
        "work_credits": work,
        "note": (
            "Achieved = credited source-employee business only; RM "
            "and Operations work is shown as counts."
        ),
    }
