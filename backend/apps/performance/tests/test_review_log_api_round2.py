"""P-21 (18 Oct, round 2): the month Review Log and the employee acknowledgement through the API
the screens use (policy s11: the reviewer records the discussion and any corrective action with
an owner and a due date; "both sign" = the employee acknowledges the FINALIZED month).

- GET/POST /api/v1/performance/months/<id>/review-notes/   reviewers (HR, Boss for HR months)
- POST     /api/v1/performance/my/kra-months/<id>/acknowledge/   the employee, own month only
- GET      /api/v1/performance/my/kra-months/<id>/   now carries acknowledged_at (FINALIZED)
"""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance.models import KPIWeightVersion, MonthlyPerformance

pytestmark = pytest.mark.django_db
NOTES = "/api/v1/performance/months/{}/review-notes/"
ACK = "/api/v1/performance/my/kra-months/{}/acknowledge/"
MINE = "/api/v1/performance/my/kra-months/{}/"


@pytest.fixture
def rm(make_user):
    return EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, roles.EMPLOYEE, email="rm-log@example.com"),
        department=Department.objects.get(code="RM"),
        full_name="Ravi RM",
    )


def _month(employee, status):
    return MonthlyPerformance.objects.create(
        employee=employee,
        year=2026,
        month=12,
        period_start=date(2026, 12, 1),
        period_end=date(2026, 12, 31),
        status=status,
        calculation_model="KRA_POINTS",
        weight_version=KPIWeightVersion.objects.get(configuration="RM_KRA", version=1),
        final_total="7.80",
        max_points_applicable="10.00",
    )


def test_the_reviewer_writes_and_reads_the_review_log(rm, make_user, client_for):
    month = _month(rm, "UNDER_REVIEW")
    hr = client_for(make_user(roles.HR, email="hr-log@example.com"))
    missing = hr.post(NOTES.format(month.pk), {"discussion": ""}, format="json")
    assert missing.status_code == 400 and "discussion" in missing.json()["fields"]
    no_owner = hr.post(
        NOTES.format(month.pk),
        {"discussion": "Discussed calls", "corrective_action": "Fill PANs"},
        format="json",
    )
    assert no_owner.status_code == 400 and "action_owner" in no_owner.json()["fields"]
    created = hr.post(
        NOTES.format(month.pk),
        {
            "discussion": "Discussed client data gaps",
            "corrective_action": "Fill missing PANs",
            "action_owner": rm.pk,
            "due_date": "2027-01-15",
        },
        format="json",
    )
    assert created.status_code == 201, created.content
    listed = hr.get(NOTES.format(month.pk))
    assert listed.status_code == 200
    assert [(n["discussion"], n["action_owner"], n["due_date"]) for n in listed.json()] == [
        ("Discussed client data gaps", rm.pk, "2027-01-15")
    ]
    assert AuditLog.objects.filter(action="performance.review_note_added").count() == 1


def test_the_employee_cannot_read_or_write_the_review_log(rm, client_for):
    month = _month(rm, "UNDER_REVIEW")
    own = client_for(rm.user)
    assert own.get(NOTES.format(month.pk)).status_code == 403
    assert own.post(NOTES.format(month.pk), {"discussion": "x"}, format="json").status_code == 403


def test_the_employee_acknowledges_their_finalized_month_once(rm, client_for):
    month = _month(rm, "FINALIZED")
    own = client_for(rm.user)
    before = own.get(MINE.format(month.pk))
    assert before.status_code == 200 and before.json()["acknowledged_at"] is None
    first = own.post(ACK.format(month.pk))
    assert first.status_code == 200 and first.json()["employee_acknowledged_at"]
    again = own.post(ACK.format(month.pk))  # idempotent: the first time is kept
    assert again.json()["employee_acknowledged_at"] == first.json()["employee_acknowledged_at"]
    assert own.get(MINE.format(month.pk)).json()["acknowledged_at"] is not None
    assert AuditLog.objects.filter(action="performance.month_acknowledged").count() == 1
    month.refresh_from_db()
    assert month.status == "FINALIZED" and month.final_total == Decimal(
        "7.80"
    )  # nothing else moves


def test_only_finalized_and_only_own_months_can_be_acknowledged(rm, make_user, client_for):
    month = _month(rm, "UNDER_REVIEW")
    refused = client_for(rm.user).post(ACK.format(month.pk))
    assert refused.status_code == 409 and refused.json()["code"] == "month_not_finalized"
    month.status = "FINALIZED"
    month.save(update_fields=["status"])
    other = EmployeeFactory(user=make_user(roles.EMPLOYEE, email="other@example.com"))
    assert client_for(other.user).post(ACK.format(month.pk)).status_code == 404
    hr = client_for(make_user(roles.HR, email="hr-ack@example.com"))
    assert hr.post(ACK.format(month.pk)).status_code == 404  # never on someone's behalf
    month.refresh_from_db()
    assert month.employee_acknowledged_at is None
