"""Read scoping for clients. Admin/Boss/MIS (view_all_clients) see every client; an RM sees only
the clients currently assigned to them (active or deactivated, read-only when deactivated)."""

from django.db.models import Q

from . import confidentiality, perms
from .models import Client


def visible_clients(user):
    qs = Client.objects.select_related("assigned_rm", "client_type", "potential")
    # RM-internal clients first: no role below (Admin, Operations, RM) gives a Digital
    # Marketing holder access to them.
    qs = confidentiality.hide(qs, user, "pk")
    if user.has_perm(perms.VIEW_ALL_CLIENTS):
        return qs
    from apps.org import department_access

    if department_access.verifies_kyc(user):  # N4: the Operations Team verifies KYC (masked)
        return qs
    employee = getattr(user, "employee", None)
    if employee is None or not user.has_perm(perms.WORK_OWN_CLIENTS):
        return qs.none()
    return qs.filter(assigned_rm=employee)


def is_department_only_reader(user) -> bool:
    """P5 (27 Oct 2026): a reader who sees clients ONLY because their department verifies KYC
    (Operations) - not an RM, MIS, Boss or Admin. They get the minimum their KYC duty needs:
    identity (code, name, city), KYC status and masked contact data; no portfolio, review or
    remarks, and no search by mobile number or e-mail."""
    if user.has_perm(perms.VIEW_ALL_CLIENTS) or user.has_perm(perms.WORK_OWN_CLIENTS):
        return False
    from apps.org import department_access

    return department_access.verifies_kyc(user)


def is_assigned_rm(user, client) -> bool:
    employee = getattr(user, "employee", None)
    return employee is not None and client.assigned_rm_id == employee.pk


def can_record_kyc(user, client=None) -> bool:
    """K1 (28 Oct 2026, owner approval): ONLY the server-side department verification rule
    (apps/verification/rules.py via org.department_access.verifies_kyc: an active Operations
    employee - MIS filed under Operations included - who is not a business originator or a KRA
    reviewer) may record KYC. No role permission (clients.update_kyc included, whether held by a
    role or granted directly) authorizes it, and nobody records the KYC of a client assigned to
    them."""
    from apps.org import department_access

    if not department_access.verifies_kyc(user):
        return False
    return client is None or not is_assigned_rm(user, client)


def can_edit(user, client) -> bool:
    if user.has_perm(perms.MANAGE_ALL_CLIENTS):
        return True
    return (
        client.is_active and user.has_perm(perms.WORK_OWN_CLIENTS) and is_assigned_rm(user, client)
    )


def search(qs, params, *, minimal=False):
    q = (params.get("q") or params.get("search") or "").strip()
    if q:
        digits = "".join(c for c in q if c.isdigit())
        cond = Q(client_code__icontains=q) | Q(name__icontains=q) | Q(city__icontains=q)
        if not minimal:  # P5: no lookup by contact data for department-only readers
            cond |= Q(email__icontains=q)
            if len(digits) >= 4:
                cond |= Q(mobile_normalized__contains=digits)
        qs = qs.filter(cond)
    active = params.get("is_active")
    if active in ("true", "1"):
        qs = qs.filter(is_active=True)
    elif active in ("false", "0"):
        qs = qs.filter(is_active=False)
    for key in ("client_type", "potential"):
        if params.get(key):
            qs = qs.filter(**{f"{key}__code": params[key]})
    if params.get("kyc_status"):
        qs = qs.filter(kyc_status=params["kyc_status"])
    if params.get("assigned_rm"):
        qs = qs.filter(assigned_rm_id=params["assigned_rm"])
    return qs


# --- RM review schedule (31 Oct 2026): which clients are due / overdue for a portfolio review ---

REVIEW_SCHEDULE_STATES = ("due", "overdue", "in_progress", "submitted")


def review_schedule(user, params) -> list[dict]:
    """The caller's ACTIVE clients with their portfolio-review position, oldest due first.

    Scope is `visible_clients` (an RM sees only the clients currently assigned to them); an
    Admin (manage_all_clients) may narrow to one RM with `rm`. One query: the last approved
    review dates and the open review are annotated, so there is no per-client query.

    `due_on` is the existing portfolio.review_due_date from the latest APPROVED review.
    `counts_in_current_r13_month` follows R13 exactly (metrics.rm.r13_review_coverage): the due
    date is taken from the last approved review dated BEFORE the month, so a client reviewed
    this month still counts (`reviewed_this_month`). Filter `state` (all predicates, not
    exclusive): due = due this month, not yet overdue; overdue = due date passed; in_progress =
    open DRAFT / RETURNED; submitted = open SUBMITTED / RECOMMENDED."""
    import calendar

    from django.db.models import Max, OuterRef, Q, Subquery
    from django.utils import timezone

    from . import portfolio
    from .models import OPEN_REVIEW_STATUSES, PortfolioReview, ReviewStatus

    today = timezone.localdate()
    month_start = today.replace(day=1)
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    qs = visible_clients(user).filter(is_active=True)
    if user.has_perm(perms.MANAGE_ALL_CLIENTS) and params.get("rm"):
        qs = qs.filter(assigned_rm_id=params["rm"])
    open_review = PortfolioReview.objects.filter(
        client=OuterRef("pk"), status__in=OPEN_REVIEW_STATUSES
    ).order_by("-id")
    approved = Q(reviews__status=ReviewStatus.APPROVED)
    qs = qs.annotate(
        last_approved=Max("reviews__review_date", filter=approved),
        last_before_month=Max(
            "reviews__review_date", filter=approved & Q(reviews__review_date__lt=month_start)
        ),
        reviewed_in_month=Max(
            "reviews__review_date",
            filter=approved
            & Q(reviews__review_date__gte=month_start, reviews__review_date__lte=month_end),
        ),
        open_review_id=Subquery(open_review.values("id")[:1]),
        open_review_status=Subquery(open_review.values("status")[:1]),
    ).order_by("id")
    wanted = params.get("state") or ""
    is_boss = _is_boss(user)  # once: it is a query, not a per-client check
    rows = []
    for client in qs:
        due_on = portfolio.review_due_date(client, client.last_approved)
        r13_due_on = portfolio.review_due_date(client, client.last_before_month)
        status = client.open_review_status or ""
        if status in (ReviewStatus.SUBMITTED, ReviewStatus.RECOMMENDED):
            state = "submitted"
        elif status in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
            state = "in_progress"
        elif due_on < today:
            state = "overdue"
        elif due_on <= month_end:
            state = "due"
        else:
            state = "not_due"
        flags = {
            "due": today <= due_on <= month_end,
            "overdue": due_on < today,
            "in_progress": state == "in_progress",
            "submitted": state == "submitted",
        }
        if wanted and not flags[wanted]:
            continue
        if status in (ReviewStatus.DRAFT, ReviewStatus.RETURNED) and is_assigned_rm(user, client):
            action = "resume"
        elif not status and can_edit(user, client) and not is_boss:
            action = "start"
        else:
            action = "view"
        rows.append(
            {
                "client": client.pk,
                "client_code": client.client_code,
                "client_name": client.name,
                "assigned_rm": client.assigned_rm_id,
                "assigned_rm_name": client.assigned_rm.full_name if client.assigned_rm_id else "",
                "last_approved_review_date": client.last_approved,
                "due_on": due_on,
                "days_overdue": max(0, (today - due_on).days),
                "state": state,
                "open_review": client.open_review_id,
                "open_review_status": status,
                "counts_in_current_r13_month": (
                    r13_due_on <= month_end and timezone.localdate(client.onboarded_at) <= month_end
                ),
                "reviewed_this_month": client.reviewed_in_month is not None,
                "allowed_action": action,
            }
        )
    rows.sort(key=lambda r: (r["due_on"], r["client"]))
    return rows


def _is_boss(user) -> bool:
    from apps.accounts.services import is_boss

    return is_boss(user)
