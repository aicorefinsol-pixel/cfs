"""API coverage for HR Hiring and the Reason Review Center: list filters and paging, the action
endpoints, the hold endpoints, the matrix endpoint and the review centre filters and cases."""

import pytest

from apps.hr_hiring import services
from apps.hr_hiring.models import Hold

from .conftest import do_stage, ist, pdf

pytestmark = pytest.mark.django_db
BASE = "/api/v1/hr-hiring/"
RC = "/api/v1/reason-review/"


@pytest.fixture
def second(req, admin, hr_two, ops):
    return services.create_requirement(
        actor=admin,
        title="Back office clerk",
        department_id=ops.pk,
        vacancies=1,
        jd_details="",
        hr_owner_id=hr_two.employee.pk,
    )


@pytest.fixture
def overdue_req(req, freeze, hr):
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    services.submit_overdue_reason(actor=hr, req_id=req.pk, reason="Candidates unavailable")
    return req


# ---- list filters --------------------------------------------------------------------------------
def test_list_filters_for_admin(client_for, admin, req, second, hr, hr_two, ops):
    c = client_for(admin)

    def titles(query=""):
        return [r["title"] for r in c.get(f"{BASE}requirements/{query}").json()["results"]]

    assert titles() == ["Back office clerk", "Senior RM"]
    assert titles(f"?hr_owner={hr.employee.pk}") == ["Senior RM"]
    assert titles(f"?department={ops.pk}") == ["Back office clerk", "Senior RM"]
    assert titles("?department=abc") == ["Back office clerk", "Senior RM"]
    assert titles("?q=clerk") == ["Back office clerk"]
    assert titles("?status=CANCELLED") == []
    assert titles("?status=BOGUS") == ["Back office clerk", "Senior RM"]
    assert titles("?overdue=1") == []
    assert titles("?hold=pending") == []
    services.request_hold(actor=hr, req_id=req.pk, reason="Budget not approved")
    assert titles("?hold=pending") == ["Senior RM"]


def test_list_paging_and_bad_paging(client_for, admin, req, second):
    c = client_for(admin)
    body = c.get(f"{BASE}requirements/?page=2&page_size=1").json()
    assert (body["count"], body["page"], body["page_size"]) == (2, 2, 1)
    assert [r["title"] for r in body["results"]] == ["Senior RM"]
    body = c.get(f"{BASE}requirements/?page=x&page_size=y").json()
    assert (body["page"], body["page_size"], len(body["results"])) == (1, 25, 2)
    body = c.get(f"{BASE}requirements/?page_size=1000").json()
    assert body["page_size"] == 100


def test_overdue_filter_and_detail_shows_reason(client_for, admin, overdue_req):
    c = client_for(admin)
    rows = c.get(f"{BASE}requirements/?overdue=1").json()["results"]
    assert [r["id"] for r in rows] == [overdue_req.pk]
    d = c.get(f"{BASE}requirements/{overdue_req.pk}/").json()
    assert d["sla"]["state"] == "OVERDUE"
    assert d["overdue_reason"]["reason"] == "Candidates unavailable"
    assert d["overdue_reason"]["review_status"] == "PENDING_REVIEW"
    assert [e["kind"] for e in d["overdue_reason"]["log"]] == ["SUBMITTED"]
    assert d["abilities"] == {"can_work": False, "can_manage": True}
    assert any(e["kind"] == "OVERDUE" and e["actor"] == "System" for e in d["events"])


def test_create_through_api_returns_detail(client_for, admin, hr, ops, freeze):
    r = client_for(admin).post(
        f"{BASE}requirements/",
        {
            "title": "Wealth analyst",
            "department": ops.pk,
            "vacancies": 3,
            "jd_details": "CFA",
            "hr_owner": hr.employee.pk,
        },
        format="json",
    )
    assert r.status_code == 201
    d = r.json()
    assert d["title"] == "Wealth analyst" and d["vacancies"] == 3 and d["jd_details"] == "CFA"
    assert d["current_stage"] == "JD" and [s["stage"] for s in d["stages"]] == [
        "JD",
        "INTERVIEW",
        "CLOSE",
    ]
    assert d["hr_owner"]["name"] == "Hema HR"


def test_create_through_api_validation_envelope(client_for, admin, hr, ops, freeze):
    r = client_for(admin).post(
        f"{BASE}requirements/",
        {"title": "Wealth analyst", "department": ops.pk, "vacancies": 0, "hr_owner": 1},
        format="json",
    )
    assert r.status_code == 400
    assert r.json() == {
        "code": "validation_error",
        "message": "Some fields are not valid.",
        "fields": {"vacancies": ["Enter the number of vacancies (1 or more)."]},
    }


# ---- action endpoints ----------------------------------------------------------------------------
def test_hr_actions_through_the_api(client_for, hr, req, private_media):
    c = client_for(hr)
    r = c.post(f"{BASE}requirements/{req.pk}/evidence/", {}, format="multipart")
    assert r.status_code == 400 and r.json()["fields"] == {"file": ["Choose a file."]}
    do_stage(hr, req, "JD", "jd.pdf", b"1")
    r = c.post(f"{BASE}requirements/{req.pk}/progress/", {"note": "Two shortlisted"}, format="json")
    assert r.status_code == 200
    assert any(e["kind"] == "INTERVIEW_PROGRESS" for e in r.json()["events"])
    do_stage(hr, req, "INTERVIEW", "iv.pdf", b"2")
    c.post(
        f"{BASE}requirements/{req.pk}/evidence/",
        {"file": pdf("offer.pdf", b"3")},
        format="multipart",
    )
    r = c.post(f"{BASE}requirements/{req.pk}/close/", {"count": 1, "note": "first"}, format="json")
    assert r.status_code == 200 and r.json()["positions_closed"] == 1
    assert r.json()["status"] == "ACTIVE"
    r = c.post(f"{BASE}requirements/{req.pk}/close/", {"count": 5}, format="json")
    assert r.status_code == 400 and r.json()["fields"] == {"count": ["Enter 1 to 1 positions."]}
    r = c.post(f"{BASE}requirements/{req.pk}/close/", {"count": 1}, format="json")
    assert r.json()["status"] == "COMPLETED" and r.json()["sla"]["state"] == "DONE"


def test_stage_complete_out_of_order_is_conflict(client_for, hr, req):
    r = client_for(hr).post(
        f"{BASE}requirements/{req.pk}/stages/INTERVIEW/complete/", {}, format="json"
    )
    assert r.status_code == 409 and r.json()["code"] == "conflict"


def test_admin_reassign_and_cancel_through_api(client_for, admin, hr, hr_two, req):
    c = client_for(admin)
    r = c.post(
        f"{BASE}requirements/{req.pk}/reassign/",
        {"hr_owner": hr_two.employee.pk, "reason": "Balance the load"},
        format="json",
    )
    assert r.status_code == 200 and r.json()["hr_owner"]["name"] == "Hari HR"
    r = c.post(f"{BASE}requirements/{req.pk}/cancel/", {"reason": "Role frozen"}, format="json")
    assert r.status_code == 200
    assert r.json()["status"] == "CANCELLED" and r.json()["cancel_reason"] == "Role frozen"
    assert r.json()["sla"]["state"] == "CANCELLED"


def test_reason_and_response_through_api(client_for, admin, hr, overdue_req):
    services.review_reason(
        actor=admin, req_id=overdue_req.pk, decision="REQUEST_CLARIFICATION", comment="Details?"
    )
    r = client_for(hr).post(
        f"{BASE}requirements/{overdue_req.pk}/review-response/",
        {"response": "Three offers declined"},
        format="json",
    )
    assert r.status_code == 200
    assert r.json()["overdue_reason"]["review_status"] == "PENDING_REVIEW"
    r = client_for(hr).post(
        f"{BASE}requirements/{overdue_req.pk}/overdue-reason/",
        {"reason": "Second reason"},
        format="json",
    )
    assert r.status_code == 409


def test_hold_end_endpoint_and_list(client_for, admin, hr, req, freeze):
    hold = services.request_hold(actor=hr, req_id=req.pk, reason="Waiting on budget")
    rows = client_for(admin).get(f"{BASE}holds/").json()
    assert rows[0]["ref"] == req.ref and rows[0]["requested_by"] == "Hema HR"
    assert rows[0]["reason"] == "Waiting on budget"
    services.decide_hold(actor=admin, hold_id=hold.pk, decision="APPROVE")
    assert client_for(admin).get(f"{BASE}holds/").json() == []
    freeze(ist(2026, 12, 15, 10))
    r = client_for(admin).post(f"{BASE}holds/{hold.pk}/end/", {}, format="json")
    assert r.status_code == 200
    h = r.json()["holds"][0]
    assert h["status"] == "ENDED" and h["extended_by_seconds"] == 9 * 3600
    assert Hold.objects.get(pk=hold.pk).ended_by == admin
    r = client_for(admin).post(f"{BASE}holds/{hold.pk}/end/", {}, format="json")
    assert r.status_code == 409


def test_evidence_download_unknown_is_404(client_for, admin):
    r = client_for(admin).get(f"{BASE}evidence/999999/download/")
    assert r.status_code == 404 and r.json()["code"] == "not_found"


# ---- matrix --------------------------------------------------------------------------------------
def test_matrix_get_marks_versions_in_use(client_for, admin, req):
    body = client_for(admin).get(f"{BASE}matrix/").json()
    assert body["can_edit"] is True and body["current_id"] == req.matrix_id
    used = {v["id"]: v["in_use"] for v in body["versions"]}
    assert used[req.matrix_id] is True


def test_matrix_post_with_bad_date(client_for, admin, freeze):
    r = client_for(admin).post(
        f"{BASE}matrix/",
        {"jd_weight": "0.2", "interview_weight": "0.3", "close_weight": "0.25"},
        format="json",
    )
    assert r.status_code == 400 and r.json()["fields"] == {"effective_from": ["Choose a date."]}


def test_access_for_admin(client_for, admin):
    d = client_for(admin).get(f"{BASE}access/").json()
    assert d["is_admin"] is True and d["is_hr"] is False and d["can_review_center"] is True


# ---- review centre -------------------------------------------------------------------------------
def test_review_queue_filters_and_validation(client_for, admin, hr, overdue_req):
    c = client_for(admin)
    body = c.get(f"{RC}?source=HR_HIRING").json()
    assert [r["ref"] for r in body["results"]] == [f"HIRING:{overdue_req.pk}"]
    row = body["results"][0]
    assert row["review_status"] == "PENDING_REVIEW" and row["reason"] == "Candidates unavailable"
    assert row["overdue_seconds"] == 24 * 3600 and body["can_review"] is True
    assert c.get(f"{RC}?status=ACCEPTED").json()["count"] == 0
    assert c.get(f"{RC}?employee={hr.employee.pk}").json()["count"] == 1
    dept_name = row["employee"]["department"]
    assert c.get(f"{RC}?department={dept_name}").json()["count"] == 1
    assert c.get(f"{RC}?department=Nowhere").json()["count"] == 0
    assert c.get(f"{RC}?page=x").json()["page"] == 1
    r = c.get(f"{RC}?source=FAX")
    assert r.status_code == 400 and r.json()["fields"] == {"source": ["Unknown source."]}
    r = c.get(f"{RC}?status=MAYBE")
    assert r.status_code == 400 and r.json()["fields"] == {"status": ["Unknown status."]}


def test_review_queue_lead_sources_exclude_hiring(client_for, admin, overdue_req):
    body = client_for(admin).get(f"{RC}?source=LOAN_LEADS").json()
    assert body["count"] == 0


def test_review_case_and_action(client_for, admin, hr, hr_two, overdue_req):
    ref = f"HIRING:{overdue_req.pk}"
    case = client_for(hr).get(f"{RC}{ref}/").json()
    assert case["can_review"] is False and [e["kind"] for e in case["log"]] == ["SUBMITTED"]
    assert client_for(hr_two).get(f"{RC}{ref}/").status_code == 404
    assert client_for(admin).get(f"{RC}HIRING:999999/").status_code == 404
    assert client_for(admin).get(f"{RC}LEAD_SLA:999999/").status_code == 404
    assert client_for(admin).get(f"{RC}BOGUS:1/").status_code == 404
    r = client_for(admin).post(
        f"{RC}{ref}/review/", {"decision": "REJECT", "comment": "Be specific"}, format="json"
    )
    assert r.status_code == 200
    body = r.json()
    assert body["review_status"] == "REJECTED" and body["admin_comment"] == "Be specific"
    assert body["reviewed_by"] and [e["kind"] for e in body["log"]] == ["SUBMITTED", "REJECTED"]
    r = client_for(hr).post(f"{RC}{ref}/review/", {"decision": "ACCEPT"}, format="json")
    assert r.status_code == 403


def test_hiring_case_without_reason_shows_no_log(client_for, admin, req, freeze):
    freeze(ist(2026, 12, 23))
    services.flag_overdue()
    body = client_for(admin).get(f"{RC}HIRING:{req.pk}/").json()
    assert body["review_status"] == "NO_REASON" and body["log"] == [] and body["reason"] is None
