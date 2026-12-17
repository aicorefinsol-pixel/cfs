"""Constants shared by the Insurance Client Master / policy tests (2 Nov 2026)."""

from datetime import date

CLIENTS = "/api/v1/insurance/clients/"
COMPANIES = "/api/v1/insurance/companies/"
POLICIES = "/api/v1/insurance/policies/"
SUMMARY = "/api/v1/insurance/renewals/summary/"
PROSPECTS = "/api/v1/insurance/prospects/"
AUDIT = "/api/v1/audit-log/"

TODAY = date(2026, 11, 10)  # every policy test runs "on" Tuesday 10 Nov 2026, IST


def client_reached(policy_id, *, actor=None):
    """Test setup: the client was actually reached on this policy's renewal (a documented contact),
    which is now required before a renewal may be marked declined. Opens the case if needed and
    sets last_contact_at WITHOUT touching the case version, so existing version-based flows hold."""
    from django.utils import timezone

    from apps.insurance import renewal_services as rs
    from apps.insurance.models import InsurancePolicy, RenewalCase

    policy = InsurancePolicy.objects.get(pk=policy_id)
    term = policy.current_term
    case = RenewalCase.objects.filter(term=term).first()
    if case is None:
        from apps.accounts.models import User

        case, _ = rs.open_case(
            policy,
            term,
            actor=actor or User.objects.order_by("id").first(),
            source="test_reached",
        )
    RenewalCase.objects.filter(pk=case.pk).update(last_contact_at=timezone.now())
    return case
