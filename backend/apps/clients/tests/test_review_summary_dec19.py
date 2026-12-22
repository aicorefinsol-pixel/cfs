# ruff: noqa: E501, F811
# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""19 Dec 2026: Portfolio Review Summary. The RM gives Date - As of, Reason and Attachment (no
official values). Admin accepts or returns (reason mandatory); only an accepted genuine change
creates ONE Operations task; Nothing Changes never does; history is kept."""

from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.clients.models import PortfolioReview, PortfolioReviewSummary
from apps.clients.tests.test_portfolio_review_workflow import (
    API,
    TODAY,
    _decide,
    _detail,
    _open,
    api,
    client_obj,
)
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.tasks.models import Task

pytestmark = pytest.mark.django_db


def _file(name="statement.pdf", data=b"%PDF-1.4 test"):
    return SimpleUploadedFile(name, data, content_type="application/pdf")


def _submit_summary(c, review, **kw):
    body = {
        "version": review["version"],
        "as_of_date": TODAY.isoformat(),
        "reason": "Client added a new SIP",
        "attachment": _file(),
    }
    body.update({k: v for k, v in kw.items() if v is not ...})
    body = {k: v for k, v in body.items() if v is not None}
    for k, v in kw.items():
        if v is None:
            body.pop(k, None)
    return c.post(f"{API}/reviews/{review['id']}/submit-summary/", body, format="multipart")


@pytest.fixture
def ops(make_user):
    from apps.accounts import roles

    dept = Department.objects.get(code="OPS")
    user = make_user(roles.EMPLOYEE, email="ops.one@example.com")
    return EmployeeFactory(user=user, email=user.email, department=dept, full_name="Ops One")


def _ready(api, client_obj):
    review = _open(api["rm"], client_obj)
    return review


@pytest.mark.parametrize("missing", ["as_of_date", "reason", "attachment"])
def test_each_of_the_three_fields_is_mandatory_for_a_change(api, client_obj, missing):
    review = _ready(api, client_obj)
    r = _submit_summary(api["rm"], review, **{missing: None})
    assert r.status_code == 400, r.content
    assert missing in r.json()["fields"]
    assert PortfolioReviewSummary.objects.count() == 0


@pytest.mark.parametrize("missing", ["as_of_date", "reason", "attachment"])
def test_each_of_the_three_fields_is_mandatory_for_nothing_changes(api, client_obj, missing):
    review = _ready(api, client_obj)
    r = _submit_summary(api["rm"], review, nothing_changes="true", **{missing: None})
    assert r.status_code == 400 and missing in r.json()["fields"]


def test_a_future_as_of_date_is_refused(api, client_obj):
    review = _ready(api, client_obj)
    r = _submit_summary(api["rm"], review, as_of_date=(TODAY + timedelta(days=2)).isoformat())
    assert r.status_code == 400 and "as_of_date" in r.json()["fields"]


def test_an_unsupported_file_type_is_refused(api, client_obj):
    review = _ready(api, client_obj)
    r = _submit_summary(api["rm"], review, attachment=_file("run.exe"))
    assert r.status_code == 400 and "attachment" in r.json()["fields"]


def test_accepting_a_change_creates_exactly_one_ops_task_and_never_a_second(api, client_obj, ops):
    review = _ready(api, client_obj)
    sub = _submit_summary(api["rm"], review)
    assert sub.status_code == 200, sub.content
    detail = _detail(api["rm"], review["id"])
    assert Task.objects.count() == 0  # nothing before the Admin decides
    done = _decide(api["admin"], detail, "APPROVED", "Verified")
    assert done.status_code == 200, done.content
    tasks = Task.objects.all()
    assert tasks.count() == 1
    task = tasks.get()
    assert task.assigned_to.department.code == "OPS" and task.department.code == "OPS"
    assert f"review #{review['id']}" in task.title
    assert "Client added a new SIP" in task.description
    assert "statement.pdf" in task.description and "portfolio-review-" in task.description
    summary = PortfolioReviewSummary.objects.get()
    assert summary.ops_task_id == task.pk
    # idempotent: running the creator again adds nothing
    from apps.clients import portfolio

    portfolio.ensure_ops_task(
        actor=summary.created_by, review=PortfolioReview.objects.get(pk=review["id"])
    )
    assert Task.objects.count() == 1


def test_nothing_changes_never_creates_a_task_and_completes_the_review(api, client_obj, ops):
    review = _ready(api, client_obj)
    assert _submit_summary(api["rm"], review, nothing_changes="true").status_code == 200
    detail = _detail(api["rm"], review["id"])
    done = _decide(api["admin"], detail, "APPROVED", "Confirmed")
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    assert Task.objects.count() == 0
    assert PortfolioReviewSummary.objects.get().ops_task_id is None


def test_a_return_needs_a_reason_goes_back_to_the_rm_and_can_be_resubmitted(api, client_obj, ops):
    review = _ready(api, client_obj)
    assert _submit_summary(api["rm"], review).status_code == 200
    detail = _detail(api["rm"], review["id"])
    blank = api["admin"].post(
        f"{API}/reviews/{review['id']}/return/",
        {"version": detail["version"], "reason": ""},
        format="json",
    )
    assert blank.status_code == 400
    ok = api["admin"].post(
        f"{API}/reviews/{review['id']}/return/",
        {"version": detail["version"], "reason": "Statement is old"},
        format="json",
    )
    assert ok.status_code == 200, ok.content
    assert Task.objects.count() == 0
    again = _detail(api["rm"], review["id"])
    assert again["status"] == "RETURNED"
    rev = api["rm"].post(
        f"{API}/reviews/{review['id']}/revise/", {"version": again["version"]}, format="json"
    )
    assert rev.status_code in (200, 201), rev.content
    fresh = _detail(api["rm"], review["id"])
    second = _submit_summary(api["rm"], fresh, reason="Newer statement attached")
    assert second.status_code == 200, second.content
    final = _detail(api["rm"], review["id"])
    rounds = final["revisions"]
    assert len(rounds) == 2 and all(r["summary"] for r in rounds)  # the first round is kept
    assert any(
        d["action"] == "RETURN" and d["comment"] == "Statement is old" for d in final["decisions"]
    )
    assert _decide(api["admin"], final, "APPROVED", "Good").status_code == 200
    assert Task.objects.count() == 1


def test_no_task_is_created_when_the_proposal_is_not_approved(api, client_obj, ops):
    review = _ready(api, client_obj)
    assert _submit_summary(api["rm"], review).status_code == 200
    assert Task.objects.count() == 0
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"


def test_approval_stands_when_operations_has_nobody_and_the_task_is_created_later(
    api, client_obj, ops
):
    from apps.org.models import Employee

    Employee.objects.filter(department__code="OPS").update(is_active=False)
    review = _ready(api, client_obj)
    assert _submit_summary(api["rm"], review).status_code == 200
    detail = _detail(api["rm"], review["id"])
    assert _decide(api["admin"], detail, "APPROVED", "Verified").status_code == 200
    summary = PortfolioReviewSummary.objects.get()
    assert summary.ops_task_id is None and summary.ops_task_note
    assert Task.objects.count() == 0
    Employee.objects.filter(pk=ops.pk).update(is_active=True)
    from apps.clients import portfolio

    task = portfolio.ensure_ops_task(
        actor=summary.created_by, review=PortfolioReview.objects.get(pk=review["id"])
    )
    assert task is not None and task.assigned_to_id == ops.pk and Task.objects.count() == 1


def test_the_attachment_downloads_for_the_rm_but_not_for_a_stranger(api, client_obj, make_user):
    review = _ready(api, client_obj)
    assert _submit_summary(api["rm"], review).status_code == 200
    summary = PortfolioReviewSummary.objects.get()
    url = f"{API}/reviews/{review['id']}/summaries/{summary.pk}/attachment/"
    assert api["rm"].get(url).status_code == 200
    from rest_framework.test import APIClient

    from apps.accounts import roles

    stranger = APIClient()
    stranger.force_authenticate(make_user(roles.EMPLOYEE, email="stranger@example.com"))
    assert stranger.get(url).status_code == 404
