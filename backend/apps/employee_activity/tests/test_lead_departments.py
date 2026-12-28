"""Loan, Insurance and Operations: records made through the real lead workflow, read back through
the activity endpoints. The person who did the work gets it; the source and the RM do not."""
# ruff: noqa: F811  (fixtures are imported from the sourcing tests, then requested by name)

import pytest

from apps.crm.models import BusinessTransaction
from apps.sourcing.models import SourcedProspect
from apps.sourcing.tests.conftest import (  # noqa: F401
    SUBMIT,
    ins_type,
    member,
    quote_pdf,
)
from apps.sourcing.tests.test_goal_kyc_rm_documents import ops_request, post
from apps.sourcing.tests.test_loan_p4 import ITEMS, claim, lm, new_loan
from apps.sourcing.tests.test_workflow import _insurance_started, earlier, people, ws  # noqa: F401

from .support import around, cells, detail, kinds, kpi, records, today

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)


def test_a_loan_case_belongs_to_the_loan_employee_not_to_its_source(people, client_for, admin_api):
    loan = client_for(people["loan"])
    row = new_loan(client_for, people)
    claim(loan, row)
    lm(loan, row["id"], "checklist", {"checklist": ITEMS, "channel": "WHATSAPP"})
    lata = people["loan"].employee

    body = detail(admin_api, lata, **around())
    assert (body["role"], body["employee"]["full_name"]) == ("LOAN", "Lata Loan")
    assert [t["key"] for t in body["tabs"]] == [
        "duties",
        "leads",
        "cases",
        "communications",
        "pending",
    ]
    assert kpi(body, "assigned") == 1
    # the checklist went to the client and to the RM; the RM's own referral is not this person's
    assert kpi(body, "contacts") == 2
    (lead,) = cells(admin_api, lata, "leads", "leads", **around())
    assert lead["title"] == "Meera Kapoor"
    assert len(cells(admin_api, lata, "communications", "log", **around())) == 2
    assert kinds(admin_api, lata) == ["Lead step"]

    for other in ("loan2", "ops"):
        idle = detail(admin_api, people[other].employee, **around())
        assert idle["pending"] == {"open": 0, "overdue": 0}
        assert all(k["value"] == 0 for k in idle["kpis"])


def test_an_insurance_quotation_is_listed_with_its_protected_file(
    people, client_for, member, ins_type, admin_api
):
    pid, api, _, manager = _insurance_started(client_for, member, people, ins_type)
    r = api.post(
        f"{SUBMIT}{pid}/contacts/",
        {"contacted_at": earlier(0.01), "outcome": "INTERESTED", "notes": "Wants term cover"},
        format="json",
    )
    assert r.status_code == 201, r.content
    r = api.post(
        f"/api/v1/lead-management/{pid}/quotations/",
        {
            "version": ws(api, pid)["version"],
            "insurer": "HDFC Life",
            "premium": "42000",
            "file": quote_pdf("hdfc.pdf"),
        },
        format="multipart",
    )
    assert r.status_code in (200, 201), r.content
    processor = SourcedProspect.objects.get(pk=pid).processing_employee

    body = detail(admin_api, processor, **around())
    assert body["role"] == "INSURANCE"
    assert (kpi(body, "assigned"), kpi(body, "contacts"), kpi(body, "quotations")) == (1, 1, 1)
    (quote,) = cells(admin_api, processor, "policies", "quotations", **around())
    assert (quote["insurer"], quote["premium"]) == ("HDFC Life", 42000)
    (file,) = quote["files"]
    assert file["name"] == "hdfc.pdf"
    # the link is the lead page's own checked download: the Admin may open it, an outsider may not
    assert admin_api.get(file["url"]).status_code == 200
    assert client_for(people["loan"]).get(file["url"]).status_code == 404
    # the manager only assigned it, the source only referred it
    for other in (manager.employee, people["source"].employee):
        assert all(k["value"] == 0 for k in detail(admin_api, other, **around())["kpis"])


def test_operations_get_their_requests_kyc_and_document_requests(people, client_for, admin_api):
    rid, ops = ops_request(client_for, people)
    omkar, ravi = people["ops"].employee, people["rm"].employee
    post(ops, rid, "ops/kyc", {"status": "NO"})
    r = ops.post(
        f"{SUBMIT}{rid}/documents/", {"title": "PAN card", "reference": "pan.pdf"}, format="json"
    )
    assert r.status_code == 201, r.content
    post(ops, rid, "ops/collect-from-rm", {"required_documents": "Aadhaar"})

    body = detail(admin_api, omkar, **around())
    assert body["role"] == "OPERATIONS"
    assert (kpi(body, "assigned"), kpi(body, "documents"), kpi(body, "transactions")) == (1, 1, 0)
    filed = {r["title"]: r for r in cells(admin_api, omkar, "documents", "documents", **around())}
    assert set(filed) == {"PAN card", "KYC status"}
    assert filed["KYC status"]["status"] == "KYC not done"
    (asked,) = cells(admin_api, omkar, "documents", "rm-requests", **around())
    assert (asked["rm"], asked["status"]) == (ravi.full_name, "Waiting for the RM")
    assert "Waiting for RM documents" in kinds(admin_api, omkar)
    # the request the RM opened is Operations' work, not another Operations employee's
    assert detail(admin_api, people["ops2"].employee, **around())["pending"]["open"] == 0


def test_a_transaction_counts_for_its_verifier_and_names_the_rm(people, client_for, admin_api):
    from decimal import Decimal

    from django.utils import timezone

    from apps.clients.models import Client
    from apps.crm.models import ProductCategory

    omkar, other, ravi = (people[k].employee for k in ("ops", "ops2", "rm"))
    client = Client.objects.create(
        client_code="CFS-90001",
        name="Synthetic Client",
        mobile_raw="9800000001",
        mobile_normalized="+919800000001",
        assigned_rm=ravi,
        onboarded_at=timezone.now(),
        created_by=people["rm"],
    )

    def transaction(ref, **facts):
        return BusinessTransaction.objects.create(
            client=client,
            evidence_ref="RTA statement",
            rm=ravi,
            submitted_by=people["rm"],
            product_category=ProductCategory.objects.first(),
            transaction_date=today(),
            amount=Decimal("25000"),
            annualized_amount=Decimal("25000"),
            external_ref=ref,
            **facts,
        )

    now = timezone.now()
    transaction("FOLIO-1", status="VERIFIED", verified_by=people["ops"], verified_at=now)
    transaction(
        "FOLIO-2",
        status="REVERSED",
        verified_by=people["ops"],
        verified_at=now,
        reversed_by=people["ops2"],
        reversed_at=now,
        reversal_reason="Entered twice",
    )
    transaction("FOLIO-3", status="SUBMITTED")

    mine = cells(admin_api, omkar, "transactions", "transactions")
    assert {(r["reference"], r["status"]) for r in mine} == {
        ("FOLIO-1", "Verified"),
        ("FOLIO-2", "Verified"),
    }
    assert {r["rm"] for r in mine} == {"Ravi RM"}
    (undone,) = cells(admin_api, other, "transactions", "transactions")
    assert (undone["reference"], undone["status"], undone["notes"]) == (
        "FOLIO-2",
        "Reversed",
        "Entered twice",
    )
    assert kpi(detail(admin_api, omkar), "transactions") == 2
    assert records(admin_api, omkar, "transactions", "transactions", state="CLOSED")["count"] == 0
    # nothing of an older day leaks into today
    old = {"date_from": "2026-01-05", "date_to": "2026-01-06"}
    assert cells(admin_api, omkar, "transactions", "transactions", **old) == []
