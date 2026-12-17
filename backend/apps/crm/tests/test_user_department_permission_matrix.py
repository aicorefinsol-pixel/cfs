"""User Management departments x permissions (27 Oct 2026, with N4).

End to end: an Admin creates the Operations / Insurance / Loan members through the users API with
a department, and what each login may then verify is derived from that PERSISTED department only.
The matrix covers Operations, Insurance, Loan, HR, MIS, Admin and Boss: Insurance never reaches
Loan work and Loan never reaches Insurance work; HR and Boss verify nothing; only Admin manages
users. K1 (28 Oct 2026): Admin no longer records KYC - only the Operations department does.
P1 (27 Oct 2026): the MIS role verifies nothing by itself - an MIS Executive verifies only
through the department it is filed in (MIS_OPS, MIS_INS).
"""

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.models import User
from apps.clients.models import Client
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()
TXNS = "/api/v1/crm/transactions/"
BUCKET_PRODUCTS = {
    "SIP": "SIP",
    "LUMPSUM": "PMS",
    "NONE": "OTHER",
    "INSURANCE": "HEALTH_INS",
    "LOAN": "LOAN",
}
ALL = set(BUCKET_PRODUCTS)

# role -> (buckets it may verify, may it record KYC, may it manage users)
MATRIX = {
    "OPS": ({"SIP", "LUMPSUM", "NONE"}, True, False),
    "INS": ({"INSURANCE"}, False, False),
    "LOAN": ({"LOAN"}, False, False),
    "HR": (set(), False, False),
    "MIS": (set(), False, False),  # P1: no department, no verification
    "MIS_OPS": ({"SIP", "LUMPSUM", "NONE"}, True, False),
    "MIS_INS": ({"INSURANCE"}, False, False),
    "ADMIN": (set(), False, True),  # K1 (28 Oct 2026): KYC by Operations only
    "BOSS": (set(), False, False),  # the Boss role alone; Boss logins usually also hold Admin
}


def _login(case, admin_client, make_user):
    if case in ("OPS", "INS", "LOAN"):  # created by the Admin through User Management
        email = f"{case.lower()}-member@example.com"
        made = admin_client.post(
            "/api/v1/users/",
            {
                "email": email,
                "first_name": case,
                "last_name": "Member",
                "roles": [roles.EMPLOYEE],
                "password": "Str0ng-and-l0ng-pass!",
                "department": Department.objects.get(code=case).pk,
            },
            format="json",
        )
        assert made.status_code == 201, made.content
        assert made.json()["department"]["code"] == case
        return User.objects.get(email=email)
    if case == "HR":
        user = make_user(roles.HR, email="hr-matrix@example.com")
        EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="HR"))
        return user
    if case in ("MIS_OPS", "MIS_INS"):
        user = make_user(roles.MIS_EXECUTIVE, email=f"{case.lower()}-matrix@example.com")
        EmployeeFactory(
            user=user, email=user.email, department=Department.objects.get(code=case.split("_")[1])
        )
        return user
    role = {"MIS": roles.MIS_EXECUTIVE, "ADMIN": roles.ADMIN, "BOSS": roles.BOSS}[case]
    return make_user(role, email=f"{case.lower()}-matrix@example.com")


@pytest.fixture
def txns(client_obj, rm_emp):
    complete_kyc(client_obj)  # P1 (27 Oct 2026): the KYC gate at verification
    return {
        bucket: BusinessTransaction.objects.create(
            client=client_obj,
            rm=rm_emp,
            submitted_by=rm_emp.user,
            product_category=ProductCategory.objects.get(code=code),
            transaction_date=TODAY,
            amount=1000,
            annualized_amount=1000,
            frequency="ONE_TIME",
            external_ref=f"{bucket}-1",
        )
        for bucket, code in BUCKET_PRODUCTS.items()
    }


@pytest.mark.parametrize("case", list(MATRIX))
def test_permission_matrix(case, admin_client, make_user, client_for, txns, client_obj):
    buckets, kyc, manage_users = MATRIX[case]
    api = client_for(_login(case, admin_client, make_user))

    for bucket, txn in txns.items():
        response = api.post(
            f"{TXNS}{txn.pk}/decide/",
            {"version": txn.version, "decision": "VERIFIED", "evidence_ref": "Statement"},
            format="json",
        )
        if bucket in buckets:
            assert response.status_code == 200, (case, bucket, response.content)
        else:
            assert response.status_code in (403, 404), (case, bucket, response.status_code)
            assert BusinessTransaction.objects.get(pk=txn.pk).status == "SUBMITTED"

    # KYC recording, on a client whose KYC is pending again (explicit test setup)
    Client.objects.filter(pk=client_obj.pk).update(kyc_status="PENDING", kyc_completed_on=None)
    version = Client.objects.get(pk=client_obj.pk).version
    response = api.post(
        f"/api/v1/clients/{client_obj.pk}/kyc/",
        {"version": version, "status": "COMPLETED", "completed_on": "2026-10-01"},
        format="json",
    )
    assert (response.status_code == 200) is kyc, (case, response.status_code)
    assert (Client.objects.get(pk=client_obj.pk).kyc_status == "COMPLETED") is kyc

    created = api.post(
        "/api/v1/users/",
        {
            "email": f"by-{case.lower()}@example.com",
            "roles": [],
            "password": "Str0ng-and-l0ng-pass!",
        },
        format="json",
    )
    assert (created.status_code == 201) is manage_users, (case, created.status_code)


def test_the_designation_never_grants_department_access(make_user, client_for, txns):
    """Only the persisted department counts - not a job title that names another team."""
    user = make_user(roles.EMPLOYEE, email="titled@example.com")
    EmployeeFactory(
        user=user,
        email=user.email,
        designation="Insurance verifier",
        department=Department.objects.get(code="LOAN"),
    )
    api = client_for(user)
    me = api.get("/api/v1/auth/me/").json()
    assert me["department"]["code"] == "LOAN" and me["transaction_verify_buckets"] == ["LOAN"]
    ins = txns["INSURANCE"]
    assert api.post(
        f"{TXNS}{ins.pk}/decide/",
        {"version": ins.version, "decision": "VERIFIED", "evidence_ref": "x"},
        format="json",
    ).status_code in (403, 404)


def test_moving_a_member_from_insurance_to_loan_moves_their_access(
    admin_client, make_user, client_for, txns
):
    user = _login("INS", admin_client, make_user)
    api = client_for(user)
    loan, ins = txns["LOAN"], txns["INSURANCE"]
    body = {"decision": "VERIFIED", "evidence_ref": "x"}
    assert api.post(
        f"{TXNS}{loan.pk}/decide/", {**body, "version": loan.version}, format="json"
    ).status_code in (403, 404)
    moved = admin_client.patch(
        f"/api/v1/users/{user.pk}/",
        {"department": Department.objects.get(code="LOAN").pk},
        format="json",
    )
    assert moved.status_code == 200 and moved.json()["department"]["code"] == "LOAN"
    assert api.post(
        f"{TXNS}{ins.pk}/decide/", {**body, "version": ins.version}, format="json"
    ).status_code in (403, 404)
    assert (
        api.post(
            f"{TXNS}{loan.pk}/decide/", {**body, "version": loan.version}, format="json"
        ).status_code
        == 200
    )
