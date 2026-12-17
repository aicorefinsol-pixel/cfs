from django.db.models import Q

from apps.clients import confidentiality

from . import perms
from .models import BusinessTransaction, IapEngagement, Opportunity, RmActivity


def _scoped(user, qs, rm_field="rm"):
    if user.has_perm(perms.VIEW_ALL_ACTIVITIES) or user.has_perm(perms.VERIFY_TRANSACTION):
        return qs
    employee = getattr(user, "employee", None)
    if employee is None or not user.has_perm(perms.WORK_OWN_ACTIVITIES):
        return qs.none()
    return qs.filter(**{rm_field: employee})


def activities(user, params):
    # corrected_by is a reverse one-to-one read by the serializers (`corrected`): select it,
    # or every row costs one more query.
    qs = _scoped(user, RmActivity.objects.select_related("kind", "client", "rm", "corrected_by"))
    qs = confidentiality.hide(qs, user)
    if params.get("client"):
        qs = qs.filter(client_id=params["client"])
    if params.get("rm"):
        qs = qs.filter(rm_id=params["rm"])
    return qs


def opportunities(user, params):
    qs = _scoped(
        user, Opportunity.objects.select_related("product_category", "client", "lead", "rm")
    )
    qs = confidentiality.hide(qs, user)
    if params.get("stage"):
        qs = qs.filter(stage=params["stage"])
    if params.get("client"):
        qs = qs.filter(client_id=params["client"])
    return qs


def iaps(user, params):
    return _scoped(user, IapEngagement.objects.select_related("rm").prefetch_related("sessions"))


def transactions(user, params):
    base = BusinessTransaction.objects.select_related(
        "client", "rm", "product_category", "insurance_work"
    )
    from .verifiers import verify_buckets

    if (
        not user.has_perm(perms.VIEW_ALL_ACTIVITIES)
        and not user.has_perm(perms.VERIFY_TRANSACTION)
        and verify_buckets(user)
    ):
        # N4: a department-wide verifier sees the transactions of its department's buckets.
        qs = base.filter(product_category__kpi_bucket__in=verify_buckets(user))
    else:
        qs = _scoped(user, base)
    qs = confidentiality.hide(qs, user)  # covers the flow report too (it reads through here)
    if params.get("status"):
        qs = qs.filter(status=params["status"])
    if params.get("client"):
        qs = qs.filter(client_id=params["client"])
    if params.get("rm"):
        qs = qs.filter(rm_id=params["rm"])
    if params.get("q"):
        q = params["q"].strip()
        qs = qs.filter(
            Q(external_ref__icontains=q)
            | Q(client__client_code__icontains=q)
            | Q(client__name__icontains=q)
        )
    return qs
