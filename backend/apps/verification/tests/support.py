"""Test helpers for the department-bounded verification of P1/P2 (27 Oct 2026).

After accounts 0016 no role verifies every KPI bucket and the KYC gate blocks verifying business
of a client whose KYC is not COMPLETED. Tests that are about something else use these helpers to
set up a REAL verifier of the right department and a client whose KYC is done - they never
relax the rules themselves."""

from django.contrib.auth.models import Group
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

BUCKET_DEPARTMENT = {
    "SIP": "OPS",
    "LUMPSUM": "OPS",
    "NONE": "OPS",
    "INSURANCE": "INS",
    "LOAN": "LOAN",
}


def department_verifier(code: str, *, role=roles.EMPLOYEE):
    """A new active login + employee record in the department (a plain Employee by default)."""
    user = UserFactory()
    user.groups.set(Group.objects.filter(name=role))
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code=code))
    return user


def verifier_for(transaction_or_category, cache: dict | None = None):
    """A verifier of the department that owns the transaction's (or product code's) bucket.
    Pass a dict to reuse one verifier per department within a test."""
    from apps.crm.models import ProductCategory

    category = getattr(transaction_or_category, "product_category", None)
    if category is None:
        category = ProductCategory.objects.get(code=transaction_or_category)
    code = BUCKET_DEPARTMENT[category.kpi_bucket]
    if cache is None:
        return department_verifier(code)
    if code not in cache:
        cache[code] = department_verifier(code)
    return cache[code]


def complete_kyc(client, on=None):
    """Mark the client's KYC COMPLETED (test setup for business that must pass the KYC gate).
    R16 (29 Oct 2026): like set_kyc it also records the field-presence change, so the history
    a metric reads is the one production would have written (the version is left unchanged, as
    before)."""
    from apps.clients import field_history
    from apps.clients.models import Client, KycStatus

    before = field_history.presence(Client.objects.get(pk=client.pk))
    Client.objects.filter(pk=client.pk).update(
        kyc_status=KycStatus.COMPLETED, kyc_completed_on=on or timezone.localdate()
    )
    client.refresh_from_db()
    field_history.record_changes(client, before, actor=None, source=field_history.SOURCE_KYC)
    return client


def complete_client_details(admin, client, *, pan="ABCDE1234F", kyc_status="PENDING"):
    """R16 (29 Oct 2026): fill every default R16 field through the real services - Admin's
    update_client (PAN, e-mail, city, client type) and an Operations verifier's set_kyc - so the
    field-presence history records it exactly as in production. Run it under time travel."""
    from apps.clients import services as client_services

    client.refresh_from_db()
    client = client_services.update_client(
        actor=admin,
        client_id=client.pk,
        version=client.version,
        data={
            "pan": pan,
            "email": "c@example.com",
            "city": "Jaipur",
            "client_type": "HNI",
            "reason": "Details completed for the test",
        },
    )
    return client_services.set_kyc(
        actor=department_verifier("OPS"),
        client_id=client.pk,
        status=kyc_status,
        version=client.version,
    )
