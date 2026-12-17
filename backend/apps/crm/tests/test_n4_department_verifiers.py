"""N4 (27 Oct 2026): department-wide verifiers. Every active member of Operations, Insurance and
Loan may verify the transactions of their department's KPI buckets (Operations: SIP, lumpsum and
other; Insurance: insurance; Loan: loans), and Operations members verify KYC - enforced in the
API and the services, never across departments, never by a business originator, and never on
one's own submission. P1 (27 Oct 2026): no role verifies across departments any more (MIS
included); the KYC gate requires a completed KYC before a verification."""

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()
TXNS = "/api/v1/crm/transactions/"


@pytest.fixture
def member(make_user):
    """An active employee (plain Employee role) of the given department."""

    def _make(code, *, email, roles_=(roles.EMPLOYEE,), **emp):
        user = make_user(*roles_, email=email)
        EmployeeFactory(user=user, department=Department.objects.get(code=code), **emp)
        return user

    return _make


@pytest.fixture
def txns(client_obj, rm_emp):
    complete_kyc(client_obj)  # P1 (27 Oct 2026): the KYC gate at verification

    def _txn(code, ref):
        return BusinessTransaction.objects.create(
            client=client_obj,
            rm=rm_emp,
            submitted_by=rm_emp.user,
            product_category=ProductCategory.objects.get(code=code),
            transaction_date=TODAY,
            amount=1000,
            annualized_amount=1000,
            frequency="ONE_TIME",
            external_ref=ref,
        )

    return {
        "SIP": _txn("SIP", "S-1"),
        "LUMPSUM": _txn("PMS", "P-1"),
        "NONE": _txn("OTHER", "O-1"),
        "INSURANCE": _txn("HEALTH_INS", "H-1"),
        "LOAN": _txn("LOAN", "L-1"),
    }


def _verify(api, txn):
    return api.post(
        f"{TXNS}{txn.pk}/decide/",
        {"version": txn.version, "decision": "VERIFIED", "evidence_ref": "Statement 27-Oct"},
        format="json",
    )


@pytest.mark.parametrize(
    "dept, allowed",
    [
        ("OPS", {"SIP", "LUMPSUM", "NONE"}),
        ("INS", {"INSURANCE"}),
        ("LOAN", {"LOAN"}),
    ],
)
def test_each_department_sees_and_verifies_only_its_own_buckets(
    dept, allowed, member, txns, client_for
):
    api = client_for(member(dept, email=f"{dept.lower()}@example.com"))
    listed = {row["kpi_bucket"] for row in api.get(TXNS).json()["results"]}
    assert listed == allowed
    for bucket, txn in txns.items():
        response = _verify(api, txn)
        if bucket in allowed:
            assert response.status_code == 200, (bucket, response.content)
            assert response.json()["status"] == "VERIFIED"
        else:
            assert response.status_code == 403, bucket
            assert BusinessTransaction.objects.get(pk=txn.pk).status == "SUBMITTED"


def test_reversal_and_commission_follow_the_same_department_rule(member, txns, client_for):
    ops = client_for(member("OPS", email="ops@example.com"))
    ins = client_for(member("INS", email="ins@example.com"))
    sip = txns["SIP"]
    assert _verify(ops, sip).status_code == 200
    sip.refresh_from_db()
    assert (
        ins.post(
            f"{TXNS}{sip.pk}/commission/", {"version": sip.version, "credited": "10"}, format="json"
        ).status_code
        == 403
    )
    assert (
        ins.post(
            f"{TXNS}{sip.pk}/reversal/",
            {"version": sip.version, "reason": "Bounced"},
            format="json",
        ).status_code
        == 403
    )
    assert (
        ops.post(
            f"{TXNS}{sip.pk}/reversal/",
            {"version": sip.version, "reason": "Bounced"},
            format="json",
        ).status_code
        == 200
    )
    audit = AuditLog.objects.filter(entity_type="crm_transaction", entity_id=str(sip.pk))
    assert set(audit.values_list("action", flat=True)) >= {
        "crm.transaction_verified",
        "crm.transaction_reversed",
    }


@pytest.mark.parametrize(
    "case",
    [
        "other_department",
        "inactive_employee",
        "inactive_login",
        "business_originator",
        "no_employee",
        "hr_in_ops",
        "dme_in_ops",
        "boss_in_ops",
    ],
)
def test_no_department_access_outside_the_rule(case, member, make_user, txns, client_for):
    if case == "other_department":
        user = member("HR", email="hr-staff@example.com")
    elif case == "inactive_employee":
        user = member("OPS", email="left@example.com", is_active=False)
    elif case == "inactive_login":
        user = member("OPS", email="locked@example.com")
        user.is_active = False
        user.save(update_fields=["is_active"])
    elif case == "business_originator":  # an RM filed under Operations still never verifies
        user = member("OPS", email="rm-in-ops@example.com", roles_=(roles.RELATIONSHIP_MANAGER,))
    elif case in ("hr_in_ops", "dme_in_ops", "boss_in_ops"):  # N4-4: role separation kept
        role = {
            "hr_in_ops": roles.HR,
            "dme_in_ops": roles.DIGITAL_MARKETING_EXECUTIVE,
            "boss_in_ops": roles.BOSS,
        }[case]
        user = member("OPS", email=f"{case}@example.com", roles_=(role,))
    else:
        user = make_user(roles.EMPLOYEE, email="no-employee@example.com")
    api = client_for(user)
    assert _verify(api, txns["SIP"]).status_code in (401, 403)
    assert BusinessTransaction.objects.get(pk=txns["SIP"].pk).status == "SUBMITTED"
    if case not in ("business_originator", "boss_in_ops"):  # Boss reads CRM by role
        assert api.get(TXNS).status_code in (401, 403)
    me = api.get("/api/v1/auth/me/")
    if me.status_code == 200:  # an inactive login cannot sign in at all
        assert me.json()["department_capabilities"] == []


def test_a_verifier_never_verifies_what_they_submitted(member, client_obj, rm_emp, client_for):
    ops_user = member("OPS", email="ops-submitter@example.com")
    txn = BusinessTransaction.objects.create(  # the submitter column is immutable once written
        client=client_obj,
        rm=rm_emp,
        submitted_by=ops_user,
        product_category=ProductCategory.objects.get(code="SIP"),
        transaction_date=TODAY,
        amount=1000,
        annualized_amount=1000,
        frequency="ONE_TIME",
        external_ref="S-SELF",
    )
    response = _verify(client_for(ops_user), txn)
    assert response.status_code == 403 and "you submitted" in response.json()["message"]


def test_the_mis_role_verifies_only_through_its_department(mis, make_user, txns, client_for):
    """P1 (27 Oct 2026, accounts 0016): the MIS role no longer covers every bucket. The test
    MIS Executive is filed under Operations, so it verifies the Operations buckets only; an MIS
    Executive with no employee record verifies nothing (it still READS the list)."""
    api = client_for(mis)
    assert len(api.get(TXNS).json()["results"]) == 5  # read access (view_all_activities) kept
    for bucket, txn in txns.items():
        expected = 200 if bucket in ("SIP", "LUMPSUM", "NONE") else 403
        assert _verify(api, txn).status_code == expected, bucket
    floating = client_for(make_user(roles.MIS_EXECUTIVE, email="mis-nowhere@example.com"))
    assert _verify(floating, txns["INSURANCE"]).status_code == 403
    assert BusinessTransaction.objects.get(pk=txns["INSURANCE"].pk).status == "SUBMITTED"


@override_settings(
    DEPARTMENT_TRANSACTION_VERIFIER_BUCKETS={"OPS": ["SIP"]}, DEPARTMENT_KYC_VERIFIERS=[]
)
def test_the_mapping_is_configuration(member, txns, client_for, client_obj):
    api = client_for(member("OPS", email="ops-config@example.com"))
    assert _verify(api, txns["LUMPSUM"]).status_code == 403
    assert _verify(api, txns["SIP"]).status_code == 200
    assert (
        api.post(
            f"/api/v1/clients/{client_obj.pk}/kyc/",
            {"version": client_obj.version, "status": "PENDING"},
            format="json",
        ).status_code
        == 403
    )


def test_operations_verifies_kyc_and_reads_clients_masked(member, client_obj, client_for):
    ops = client_for(member("OPS", email="ops-kyc@example.com"))
    ins = client_for(member("INS", email="ins-kyc@example.com"))
    listed = ops.get("/api/v1/clients/").json()["results"]
    assert [c["id"] for c in listed] == [client_obj.pk]
    assert listed[0]["mobile"].startswith("X")  # masked, like MIS
    detail = ops.get(f"/api/v1/clients/{client_obj.pk}/").json()
    assert "record_kyc" in detail["allowed_actions"]
    assert "edit" not in detail["allowed_actions"] and "reassign" not in detail["allowed_actions"]
    assert ins.get(f"/api/v1/clients/{client_obj.pk}/").status_code in (403, 404)
    assert (
        ins.post(
            f"/api/v1/clients/{client_obj.pk}/kyc/",
            {"version": client_obj.version, "status": "COMPLETED", "completed_on": "2026-10-01"},
            format="json",
        ).status_code
        == 403
    )
    ok = ops.post(
        f"/api/v1/clients/{client_obj.pk}/kyc/",
        {"version": client_obj.version, "status": "COMPLETED", "completed_on": "2026-10-01"},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["kyc_status"] == "COMPLETED"
    assert Client.objects.get(pk=client_obj.pk).kyc_status == "COMPLETED"
    # read-only otherwise: no portfolio change, no edit
    assert ops.patch(
        f"/api/v1/clients/{client_obj.pk}/",
        {"version": ok.json()["version"], "city": "X"},
        format="json",
    ).status_code in (403, 404)


def test_me_reports_department_capabilities(member, mis, client_for):
    ops = client_for(member("OPS", email="ops-me@example.com")).get("/api/v1/auth/me/").json()
    assert ops["department_capabilities"] == [
        "department.verify_transactions",
        "department.verify_kyc",
    ]
    assert ops["transaction_verify_buckets"] == ["LUMPSUM", "NONE", "SIP"]
    loan = client_for(member("LOAN", email="loan-me@example.com")).get("/api/v1/auth/me/").json()
    assert loan["department_capabilities"] == ["department.verify_transactions"]
    assert loan["transaction_verify_buckets"] == ["LOAN"]
    role = client_for(mis).get("/api/v1/auth/me/").json()  # P1: MIS filed under Operations
    assert role["department_capabilities"] == [
        "department.verify_transactions",
        "department.verify_kyc",
    ]
    assert role["transaction_verify_buckets"] == ["LUMPSUM", "NONE", "SIP"]
