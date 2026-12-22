import pytest

from apps.accounts import roles
from apps.insurance.models import InsuranceOption, OptionKind
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory


@pytest.fixture
def member(make_user):
    """A login + employee in a department (code)."""
    counter = iter(range(1, 1000))

    def _make(dept="RM", *, held=(roles.EMPLOYEE,), name=None):
        n = next(counter)
        user = make_user(*held, email=f"u{n}.{dept.lower()}@example.com")
        EmployeeFactory(
            user=user,
            email=user.email,
            department=Department.objects.get(code=dept),
            full_name=name or f"{dept} person {n}",
        )
        return user

    return _make


@pytest.fixture
def ins_type(db):
    return InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="TERM_LIFE", label="Term Life", sort_order=10
    )


@pytest.fixture
def submit_payload(ins_type):
    def _p(product="LOAN", **kw):
        body = {
            "product": product,
            "name": "Meera Kapoor",
            "organization_name": "Kapoor Textiles",
            "mobile": "98290 11122",
            "estimated_value": "2500000",
            "details": "Home loan, salaried",
        }
        if product == "INSURANCE":
            body["insurance_type"] = ins_type.pk
        body.update(kw)
        return body

    return _p


SUBMIT = "/api/v1/sourcing/prospects/"
TARGETS = "/api/v1/sourcing/targets/"


def issue_payload(company_id, **kw):
    """Convert-to-client body: the policy has been ISSUED."""
    body = {
        "confirm_policy_issued": True,
        "client": {"mobile": "98290 11122", "email": "meera@example.com"},
        "policy": {
            "company": company_id,
            "policy_number": "TL/2026/0042",
            "premium_amount": "42,000",
            "premium_frequency": "ANNUAL",
            "sum_insured": "1,00,00,000",
            "start_date": "2026-11-01",
            "expiry_date": "2027-10-31",
            "renewal_date": "2027-10-15",
            "policy_issued_on": "2026-11-02",
        },
    }
    body.update(kw)
    return body


LM = "/api/v1/lead-management/"


def finish_p4(api, pid, *, items=("PAN", "Salary slips")):
    """Loan P4 (7 Dec 2026): the Loan Manager sends the checklist, the client supplies everything
    and
    the file is confirmed complete, so P6 (login, sanction, disbursement) is open. Used by the older
    Loan tests that go straight to login/disbursement."""

    def version():
        return api.get(f"{SUBMIT}{pid}/workspace/").json()["version"]

    for path, body in (
        ("checklist", {"checklist": list(items), "channel": "CALL"}),
        ("chase", {"channel": "CALL", "client_responded": True, "received": list(items)}),
        ("complete", {"channel": "CALL"}),
    ):
        r = api.post(f"{LM}{pid}/loan/{path}/", {"version": version(), **body}, format="json")
        assert r.status_code == 200, (path, r.status_code, r.content)


def quote_pdf(name="quotation.pdf"):
    """A minimal real PDF upload for the mandatory quotation attachment."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    return SimpleUploadedFile(
        name, b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n", content_type="application/pdf"
    )
