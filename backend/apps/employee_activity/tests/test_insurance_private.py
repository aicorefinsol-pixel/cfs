"""The Insurance module's own records are closed to the Admin, so this feature must not give any of
them away: not as rows, not as counts, not in the workbook. Only shared leads and tasks remain."""
# ruff: noqa: F811  (fixtures are imported from the insurance tests, then requested by name)

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.insurance.models import (
    InsuranceClient,
    InsuranceFollowUp,
    InsurancePolicyTerm,
    Prospect,
    RenewalCase,
    RenewalFollowUp,
)
from apps.insurance.tests.conftest import (  # noqa: F401
    ins_client,
    ins_department,
    make_member,
    make_prospect,
    ops_department,
    options,
    payload,
)
from apps.insurance.tests.cov_b_support import (  # noqa: F401
    TODAY,
    at,
    company,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    manager,
    policy_due,
    rm,
    run,
)
from apps.sourcing.models import SourcedProspect, SourcingFollowUp
from apps.sourcing.tests.conftest import ins_type, member  # noqa: F401
from apps.sourcing.tests.test_workflow import _insurance_started, people  # noqa: F401
from apps.tasks.models import Task

from .support import around, cells, detail, everything, kinds, kpi, records, table, workbook

pytestmark = pytest.mark.django_db
DAY = {"date_from": TODAY, "date_to": TODAY}
CLOSED_URLS = (
    "/api/v1/insurance/prospects/",
    "/api/v1/insurance/clients/",
    "/api/v1/insurance/policies/",
    "/api/v1/insurance/renewal-cases/",
    "/api/v1/insurance/follow-ups/",
)


def test_nothing_of_the_insurance_module_reaches_the_admin(
    policy_due, make_prospect, manager, rm, admin_api
):
    before = {who.pk: detail(admin_api, who, **DAY) for who in (rm, manager)}
    policy_due(10)
    prospect = make_prospect(name="Secret Prospect")
    Prospect.objects.update(responsible_employee=rm)
    for days in (-3, 0, 3):  # overdue, today, future
        InsuranceFollowUp.objects.create(
            prospect_id=prospect["id"],
            assigned_employee=rm,
            scheduled_at=timezone.now() + timedelta(days=days),
            created_by=manager.user,
        )
    for who in (rm, manager):
        assert detail(admin_api, who, **DAY) == before[who.pk]  # not one count moved

    run(TODAY)  # opens the renewal case, its follow-up plan and its ordinary task
    case = RenewalCase.objects.get()
    RenewalFollowUp.objects.create(
        case=case,
        assigned_to=rm,
        scheduled_on=TODAY - timedelta(days=1),
        created_by=manager.user,
    )
    client = InsuranceClient.objects.get()
    told = everything(admin_api, rm, **DAY) + everything(admin_api, manager, **DAY)
    for secret in (client.name, client.mobile, "CB-1", "Secret Prospect", "24000", "24,000"):
        assert secret and secret not in told
    for word in ("Policies recorded", "Renewal cases", "Private client", "Open prospects"):
        assert word not in told
    # and the module itself is as closed to the Admin as before
    for url in CLOSED_URLS:
        assert admin_api.get(url).status_code == 403, url


def test_the_renewals_tab_lists_only_the_task_the_admin_can_open(policy_due, rm, admin_api):
    policy_due(10)
    run(TODAY)
    case, task = RenewalCase.objects.get(), Task.objects.get(assigned_to=rm)
    body = detail(admin_api, rm, **DAY)
    assert kpi(body, "open_renewals") == 1
    assert body["pending"] == {"open": 1, "overdue": 0}
    (line,) = cells(admin_api, rm, "renewals", "tasks", **DAY)
    assert (line["title"], line["reference"]) == (task.title, task.reference)
    assert admin_api.get(f"/api/v1/tasks/{task.pk}/").status_code == 200
    (exported,) = table(workbook(admin_api, rm, **DAY)["Renewal tasks"])
    assert (exported["Task"], exported["Reference"]) == (task.title, task.reference)

    # the state is the task's own: moving the private case changes nothing here
    RenewalCase.objects.filter(pk=case.pk).update(due_date=TODAY - timedelta(days=60))
    InsurancePolicyTerm.objects.update(premium_amount="99999")
    assert detail(admin_api, rm, **DAY) == body


# --- follow-ups of shared leads, which the Admin may open --------------------------------------


@pytest.fixture
def shared_lead(people, client_for, member, ins_type):
    pid, _, _, manager = _insurance_started(client_for, member, people, ins_type)
    lead = SourcedProspect.objects.get(pk=pid)

    def _add(days, status="PENDING", note=""):
        return SourcingFollowUp.objects.create(
            prospect=lead,
            assigned_employee=lead.processing_employee,
            due_at=timezone.now() + timedelta(days=days),
            status=status,
            note=note,
            closed_at=None if status == "PENDING" else timezone.now(),
            created_by=manager,
        )

    return lead, _add


def followups(api, employee):
    return {
        r["cells"]["detail"]: r["state"]
        for r in records(api, employee, "pending", "items", **around())["results"]
        if r["cells"]["kind"] == "Follow-up"
    }


def test_pending_counts_open_follow_ups_and_overdue_only_the_late_ones(shared_lead, admin_api):
    lead, add = shared_lead
    isha = lead.processing_employee
    start = detail(admin_api, isha, **around())["pending"]
    add(-2, note="Late")
    add(5, note="Ahead")
    add(-1, "COMPLETED", "Done")
    add(-4, "CANCELLED", "Dropped")
    add(-6, "RESCHEDULED", "Moved")
    assert followups(admin_api, isha) == {"Late": "OVERDUE", "Ahead": "OPEN"}
    body = detail(admin_api, isha, **around())
    assert body["pending"] == {"open": start["open"] + 2, "overdue": start["overdue"] + 1}
    exported = [
        (r["Detail"], r["Status"])
        for r in table(workbook(admin_api, isha, **around())["Pending items"])
        if r["Type"] == "Follow-up"
    ]
    assert len(exported) == 2 and ("Late", "Overdue") in exported


def test_a_completed_follow_up_leaves_pending(shared_lead, admin_api):
    lead, add = shared_lead
    late = add(-2, note="Late")
    isha = lead.processing_employee
    assert "Follow-up" in kinds(admin_api, isha, **around())
    late.status, late.closed_at = "COMPLETED", timezone.now()
    late.save()
    assert "Follow-up" not in kinds(admin_api, isha, **around())
