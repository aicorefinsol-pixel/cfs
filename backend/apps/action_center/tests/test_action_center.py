"""N6 (27 Oct 2026): RM Daily Action Center cards. Off by default (404); when on: RM-only, own data
only, read-only, and the numbers equal the existing R10 rule and the operations monitor."""

from datetime import datetime

import pytest
import time_machine
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from apps.accounts import roles
from apps.core.timeutils import IST
from apps.leads import services as leads
from apps.leads.models import Lead, LeadAssignment, LeadCall
from apps.org.tests.factories import EmployeeFactory
from apps.performance.metrics.rm import r10_outcome
from apps.tasks import monitoring
from apps.tasks import services as tasks
from apps.tasks.models import TaskCategory

pytestmark = pytest.mark.django_db
FIRST = "/api/v1/action-center/awaiting-first-call/"
WORK = "/api/v1/action-center/my-work/"
ON = override_settings(ACTION_CENTER_ENABLED=True)


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


@pytest.fixture
def people(make_user):
    def rm(email, name):
        return EmployeeFactory(
            user=make_user(roles.RELATIONSHIP_MANAGER, email=email), full_name=name
        )

    return {
        "rm": rm("rm-ac@example.com", "Ravi RM"),
        "rm2": rm("rm2-ac@example.com", "Rina RM"),
        "dm": make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm-ac@example.com"),
    }


def _lead(people, phone, rm="rm", when=(2026, 11, 2, 10, 0)):
    with at(*when):
        lead = leads.create_lead(
            actor=people["dm"],
            data={"name": f"Lead {phone[-2:]}", "phone": phone, "source": "META_ADS"},
        )
        return leads.assign_lead(
            actor=people["dm"], lead_id=lead.pk, rm_id=people[rm].pk, version=lead.version
        )


def _get(client_for, user, url, when=(2026, 11, 2, 10, 30)):
    with at(*when):
        return client_for(user).get(url)


@pytest.mark.parametrize("url", [FIRST, WORK])
def test_off_by_default_the_endpoints_do_not_exist(url, people, client_for, admin_user):
    for user in (people["rm"].user, admin_user):
        assert _get(client_for, user, url).status_code == 404


@ON
@pytest.mark.parametrize("url", [FIRST, WORK])
def test_only_relationship_managers_with_an_employee_record(url, people, client_for, make_user):
    assert _get(client_for, people["dm"], url).status_code == 403
    admin = make_user(roles.ADMIN, email="adm-ac@example.com")
    assert _get(client_for, admin, url).status_code == 403
    assert _get(client_for, make_user(roles.HR, email="hr-ac@example.com"), url).status_code == 403
    lonely = make_user(roles.RELATIONSHIP_MANAGER, email="lonely@example.com")
    response = _get(client_for, lonely, url)
    assert response.status_code == 404 and response.json()["code"] == "no_employee_record"
    assert _get(client_for, people["rm"].user, url).status_code == 200


@ON
def test_awaiting_first_call_follows_the_r10_rule(people, client_for):
    mine = _lead(people, "+91 98765 40001")
    called = _lead(people, "+91 98765 40002")
    _lead(people, "+91 98765 40003", rm="rm2")  # someone else's lead never shows
    with at(2026, 11, 2, 10, 15):
        leads.log_call(actor=people["rm"].user, lead_id=called.pk, outcome="NO_ANSWER")

    due = _get(client_for, people["rm"].user, FIRST).json()
    assert [r["lead"] for r in due["results"]] == [mine.pk]
    assignment = LeadAssignment.objects.get(lead=mine, ended_at__isnull=True)
    with at(2026, 11, 2, 10, 30):
        outcome, deadline = r10_outcome(assignment, due["limit_seconds"], datetime.now(IST))
    assert outcome == "PENDING" and due["results"][0]["state"] == "DUE"
    assert datetime.fromisoformat(due["results"][0]["due_at"]) == deadline
    assert due["counts"] == {"total": 1, "due": 1, "overdue": 0}

    late = _get(client_for, people["rm"].user, FIRST, when=(2026, 11, 3, 15, 0)).json()
    assert late["results"][0]["state"] == "OVERDUE"
    assert late["counts"] == {"total": 1, "due": 0, "overdue": 1}

    with at(2026, 11, 3, 15, 5):
        leads.log_call(actor=people["rm"].user, lead_id=mine.pk, outcome="CONNECTED_INTERESTED")
    after = _get(client_for, people["rm"].user, FIRST, when=(2026, 11, 3, 15, 10)).json()
    assert after["results"] == [] and after["counts"]["total"] == 0


@ON
def test_a_reassigned_lead_leaves_the_previous_rms_card(people, client_for):
    lead = _lead(people, "+91 98765 40011")
    with at(2026, 11, 2, 10, 20):
        leads.assign_lead(
            actor=people["dm"],
            lead_id=lead.pk,
            rm_id=people["rm2"].pk,
            version=Lead.objects.get(pk=lead.pk).version,
            reason="Territory change",
        )
    assert _get(client_for, people["rm"].user, FIRST).json()["results"] == []
    rows = _get(client_for, people["rm2"].user, FIRST).json()["results"]
    assert [r["lead"] for r in rows] == [lead.pk]


@ON
def test_my_work_counts_equal_the_operations_monitor(people, client_for, admin_user):
    rm = people["rm"]
    category = TaskCategory.objects.get_or_create(
        code="OPERATIONS", defaults={"name": "Operations"}
    )[0]
    with at(2026, 11, 2, 9, 0):
        for title in ("Send statements", "Collect KYC copy"):
            tasks.create_task(
                actor=admin_user,
                title=title,
                assigned_to=rm,
                department=rm.department,
                category=category,
            )
    with at(2026, 11, 2, 11, 0):
        body = client_for(rm.user).get(WORK).json()
        expected = monitoring.employee_summary(
            datetime.now(IST).date(), datetime.now(IST), employee_id=rm.pk
        )[0]
    assert body["date"] == "2026-11-02"
    assert body["tasks"] == expected["assigned_tasks"] and body["tasks"]["total"] == 2
    assert body["responsibilities"] == expected["daily_activity"]


@ON
def test_the_cards_never_write(people, client_for):
    _lead(people, "+91 98765 40021")
    before = (LeadAssignment.objects.count(), LeadCall.objects.count())
    with CaptureQueriesContext(connection) as queries:
        _get(client_for, people["rm"].user, FIRST)
        _get(client_for, people["rm"].user, WORK)
    writes = [
        q["sql"]
        for q in queries.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        and "django_session" not in q["sql"]
        and "daily_login" not in q["sql"]
        and "last_login" not in q["sql"]
    ]
    assert writes == []
    assert (LeadAssignment.objects.count(), LeadCall.objects.count()) == before
