"""Shared helpers for the deferred-check intake, Insurance work and RM-internal privacy tests.
Test-only. Digital Marketing access is granted by writing the group / permission directly,
because the services refuse to create the RM + Digital Marketing role combination: existing and
hand-granted combinations are exactly what the application must still treat as restricted."""

import uuid

from django.contrib.auth.models import Group, Permission
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.models import User
from apps.clients.models import Client
from apps.crm import services as crm_services
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification.tests.support import complete_kyc

TXNS = "/api/v1/crm/transactions/"
MINE = "/api/v1/crm/transaction-intakes/mine/"
REVIEW = "/api/v1/crm/transaction-intakes/review/"
STAFFING = "/api/v1/crm/transaction-intakes/staffing/"
RESTRICTION_KINDS = ("role", "group", "direct")


def decide_url(intake_id) -> str:
    return f"/api/v1/crm/transaction-intakes/{intake_id}/decide/"


def fresh(user) -> User:
    """A re-read user: Django caches permissions on the instance."""
    return User.objects.get(pk=user.pk)


def _lead_permission(codename: str) -> Permission:
    return Permission.objects.get(content_type__app_label="leads", codename=codename)


def restrict(user, how: str = "direct", codename: str = "import_leads") -> User:
    """Give `user` Digital Marketing access by role, by another group, by a direct grant, or as
    a superuser."""
    if how == "role":
        user.groups.add(Group.objects.get(name=roles.DIGITAL_MARKETING_EXECUTIVE))
    elif how == "group":
        group, _ = Group.objects.get_or_create(name="Test campaign helpers")
        group.permissions.add(_lead_permission(codename))
        user.groups.add(group)
    elif how == "direct":
        user.user_permissions.add(_lead_permission(codename))
    elif how == "superuser":
        User.objects.filter(pk=user.pk).update(is_superuser=True)
    else:
        raise AssertionError(how)
    return fresh(user)


def department_member(make_user, code: str, email: str, *held) -> User:
    user = make_user(*(held or (roles.EMPLOYEE,)), email=email)
    EmployeeFactory(
        user=user,
        email=email,
        full_name=email.split("@")[0],
        department=Department.objects.get(code=code),
    )
    return fresh(user)


def kyc_done(client: Client) -> Client:
    return complete_kyc(client)


def intake_body(client, **overrides) -> dict:
    body = {
        "client": client.pk,
        "product_category": "LUMPSUM_MF",
        "transaction_date": timezone.localdate().isoformat(),
        "amount": "25000.00",
        "frequency": "ONE_TIME",
        "external_ref": "FOLIO-1001",
        "description": "",
        "idempotency_key": str(uuid.uuid4()),
    }
    body.update(overrides)
    return body


def ordinary_submit(rm_user, client, ref: str, product: str = "LUMPSUM_MF", amount="25000.00"):
    """The unrestricted service path (the RM must not hold Digital Marketing access)."""
    return crm_services.submit_transaction(
        actor=fresh(rm_user),
        client_id=client.pk,
        product_category=product,
        transaction_date=timezone.localdate(),
        amount=amount,
        external_ref=ref,
    )


def crm_verify(verifier, txn, evidence="RTA statement"):
    txn.refresh_from_db()
    return crm_services.decide_transaction(
        actor=fresh(verifier),
        txn_id=txn.pk,
        version=txn.version,
        decision="VERIFIED",
        evidence_ref=evidence,
    )
