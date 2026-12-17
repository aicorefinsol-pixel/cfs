from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.hr_hiring import services
from apps.org.tests.factories import EmployeeFactory
from apps.sourcing.models import (
    LeadStageSla,
    SlaOverdueReason,
    SlaOverdueReview,
    SlaOverdueReviewLog,
    SourcedProspect,
)

from .conftest import _dept, ist, pdf

pytestmark = pytest.mark.django_db
BASE = "/api/v1/hr-hiring/"
RC = "/api/v1/reason-review/"


@pytest.fixture
def lead_case(make_user):
    """An overdue lead stage with a submitted reason, for a given product."""

    def make(product, name="Lead A"):
        proc = _dept("OPS", "Operations")
        user = make_user(
            roles.RELATIONSHIP_MANAGER, email=f"rc-{product}-{name}@example.com".replace(" ", "")
        )
        emp = EmployeeFactory(
            user=user, email=user.email, department=proc, full_name=f"Emp {product}"
        )
        p = SourcedProspect.objects.create(
            product=product,
            name=name,
            name_key=name.lower(),
            processing_department=proc,
            processing_employee=emp,
            created_by=user,
        )
        due = timezone.now() - timedelta(days=2)
        sla = LeadStageSla.objects.create(
            prospect=p,
            stage="INS_FIRST_TOUCH",
            started_at=due - timedelta(hours=4),
            due_at=due,
            seconds=14400,
            clock="WALL",
            employee=emp,
            overdue_at=due + timedelta(minutes=1),
        )
        SlaOverdueReason.objects.create(sla=sla, reason="Client unreachable", submitted_by=user)
        SlaOverdueReview.objects.create(sla=sla)
        return sla, user

    return make


@pytest.fixture
def overdue_req(req, freeze, hr):
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="Candidates unavailable")
    return req


# --- the four sources in one queue ----------------------------------------------------------------
def test_queue_shows_all_four_sources_with_the_required_columns(
    client_for, admin, lead_case, overdue_req
):
    for product in ("SIP", "INSURANCE", "LOAN"):
        lead_case(product, f"Lead {product}")
    data = client_for(admin).get(RC).json()
    assert {r["source"] for r in data["results"]} == {
        "CFS_LEADS",
        "INSURANCE_LEADS",
        "LOAN_LEADS",
        "HR_HIRING",
    }
    row = next(r for r in data["results"] if r["source"] == "HR_HIRING")
    for col in (
        "employee",
        "related",
        "stage_label",
        "original_due_at",
        "completed_at",
        "overdue_seconds",
        "reason",
        "reason_submitted_at",
        "review_status",
        "reviewed_by",
        "reviewed_at",
        "admin_comment",
    ):
        assert col in row
    assert (
        row["employee"]["department"]
        and row["review_status"] == "PENDING_REVIEW"
        and data["can_review"] is True
    )
    only = client_for(admin).get(RC, {"source": "LOAN_LEADS"}).json()
    assert [r["source"] for r in only["results"]] == ["LOAN_LEADS"]
    assert client_for(admin).get(RC, {"status": "ACCEPTED"}).json()["count"] == 0
    page = client_for(admin).get(RC, {"page_size": 2}).json()
    assert len(page["results"]) == 2 and page["count"] == 4


def test_admin_reviews_every_source_through_its_own_service(
    client_for, admin, lead_case, overdue_req
):
    sla, _ = lead_case("INSURANCE")
    c = client_for(admin)
    r = c.post(
        f"{RC}LEAD_SLA:{sla.pk}/review/",
        {"decision": "REJECT", "comment": "Not enough"},
        format="json",
    )
    assert r.status_code == 200 and r.json()["review_status"] == "REJECTED"
    assert (
        SlaOverdueReviewLog.objects.filter(review__sla=sla).count() == 1
    )  # the lead stack's own append-only log
    r = c.post(f"{RC}HIRING:{overdue_req.pk}/review/", {"decision": "ACCEPT"}, format="json")
    assert (
        r.status_code == 200
        and r.json()["review_status"] == "ACCEPTED"
        and len(r.json()["log"]) == 2
    )
    overdue_req.refresh_from_db()
    assert overdue_req.status == "ACTIVE" and overdue_req.original_due_at == ist(2026, 12, 22)


def test_boss_reads_everything_but_cannot_write_in_the_new_center(
    client_for, boss, lead_case, overdue_req
):
    sla, _ = lead_case("LOAN")
    c = client_for(boss)
    assert c.get(RC).json()["read_only"] is True and c.get(RC).json()["count"] == 2
    assert c.get(f"{RC}HIRING:{overdue_req.pk}/").status_code == 200
    for ref in (f"LEAD_SLA:{sla.pk}", f"HIRING:{overdue_req.pk}"):
        assert (
            c.post(f"{RC}{ref}/review/", {"decision": "ACCEPT"}, format="json").status_code == 403
        )
    assert SlaOverdueReview.objects.get(sla=sla).status == "PENDING_REVIEW"


def test_legacy_lead_review_route_still_allows_boss(client_for, boss, lead_case):
    sla, _ = lead_case("INSURANCE")
    r = client_for(boss).post(
        f"/api/v1/lead-management/sla/{sla.pk}/review/", {"decision": "ACCEPT"}, format="json"
    )
    assert r.status_code == 200  # existing permission preserved: this change did not touch it


def test_hr_sees_only_own_hiring_reasons_and_cannot_review(
    client_for, hr, hr_two, lead_case, overdue_req
):
    lead_case("SIP")
    mine = client_for(hr).get(RC).json()
    assert [r["source"] for r in mine["results"]] == ["HR_HIRING"] and mine["can_review"] is False
    assert client_for(hr_two).get(RC).json()["count"] == 0
    assert client_for(hr_two).get(f"{RC}HIRING:{overdue_req.pk}/").status_code == 404
    assert (
        client_for(hr)
        .post(f"{RC}HIRING:{overdue_req.pk}/review/", {"decision": "ACCEPT"}, format="json")
        .status_code
        == 403
    )


def test_other_roles_are_refused(client_for, make_user):
    rm = make_user(roles.RELATIONSHIP_MANAGER, email="rc-rm-nope@example.com")
    assert client_for(rm).get(RC).status_code == 403
    assert client_for(rm).get(f"{BASE}requirements/").status_code == 403


# --- hiring API permissions -----------------------------------------------------------------------
def test_api_roles_for_requirements_matrix_and_holds(client_for, admin, boss, hr, hr_two, req):
    assert client_for(hr).get(f"{BASE}requirements/").json()["count"] == 1
    assert client_for(hr_two).get(f"{BASE}requirements/").json()["count"] == 0
    assert client_for(hr_two).get(f"{BASE}requirements/{req.pk}/").status_code == 404
    assert client_for(boss).get(f"{BASE}requirements/{req.pk}/").status_code == 200
    body = {
        "jd_weight": "0.2",
        "interview_weight": "0.3",
        "close_weight": "0.25",
        "effective_from": "2026-12-20",
    }
    assert client_for(hr).post(f"{BASE}matrix/", body, format="json").status_code == 403
    assert client_for(boss).post(f"{BASE}matrix/", body, format="json").status_code == 403
    assert client_for(boss).get(f"{BASE}matrix/").json()["can_edit"] is False
    assert client_for(admin).post(f"{BASE}matrix/", body, format="json").status_code == 201
    assert (
        client_for(hr).post(f"{BASE}requirements/", {"title": "x"}, format="json").status_code
        == 403
    )
    assert (
        client_for(boss)
        .post(f"{BASE}requirements/{req.pk}/cancel/", {"reason": "boss"}, format="json")
        .status_code
        == 403
    )


def test_access_endpoint_exposes_configured_values_not_hardcoded_ones(client_for, hr):
    d = client_for(hr).get(f"{BASE}access/").json()
    assert (
        d["hr_kra_maximum"] == "10.00"
        and d["sla_working_days"] == 7
        and d["matrix"]["total"] == "0.750"
    )


def test_hr_works_a_requirement_through_the_api_and_downloads_evidence(
    client_for, hr, hr_two, boss, req
):
    c = client_for(hr)
    up = c.post(f"{BASE}requirements/{req.pk}/evidence/", {"file": pdf()}, format="multipart")
    assert up.status_code == 201
    ev = up.json()["evidence"][0]["id"]
    done = c.post(
        f"{BASE}requirements/{req.pk}/stages/JD/complete/", {"note": "JD ready"}, format="json"
    )
    assert done.status_code == 200 and done.json()["stages"][0]["completed_by"]["name"] == "Hema HR"
    assert client_for(boss).get(f"{BASE}evidence/{ev}/download/").status_code == 200
    assert client_for(hr_two).get(f"{BASE}evidence/{ev}/download/").status_code == 404


def test_hold_endpoints(client_for, admin, hr, req):
    h = client_for(hr).post(
        f"{BASE}requirements/{req.pk}/hold-request/", {"reason": "Waiting on budget"}, format="json"
    )
    assert h.status_code == 200
    hid = h.json()["holds"][0]["id"]
    assert (
        client_for(hr)
        .post(f"{BASE}holds/{hid}/decide/", {"decision": "APPROVE"}, format="json")
        .status_code
        == 403
    )
    assert client_for(admin).get(f"{BASE}holds/").json()[0]["id"] == hid
    assert (
        client_for(admin)
        .post(f"{BASE}holds/{hid}/decide/", {"decision": "APPROVE"}, format="json")
        .status_code
        == 200
    )
    assert (
        client_for(admin)
        .post(f"{BASE}holds/{hid}/decide/", {"decision": "APPROVE"}, format="json")
        .status_code
        == 409
    )


def test_unauthenticated_is_refused(api_client):
    assert api_client.get(f"{BASE}requirements/").status_code in (401, 403)
    assert api_client.get(RC).status_code in (401, 403)


def test_options_for_admin_and_boss_only(client_for, admin, boss, hr, req):
    d = client_for(admin).get(f"{BASE}options/").json()
    assert any(e["name"] == "Hema HR" for e in d["hr_employees"]) and d["departments"]
    assert client_for(boss).get(f"{BASE}options/").status_code == 200
    assert client_for(hr).get(f"{BASE}options/").status_code == 403
