"""Dec 2026: KRA configuration, Add component dialog. The plan detail tells the dialog who the
plan is
for (departments, roles, employees) so it can offer only the relevant responsibilities, and a
DELETED responsibility can never become a new component, while components saved earlier stay."""

from datetime import date, datetime

import pytest
import time_machine
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.core.timeutils import IST
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance.models import (
    EmployeeKPIAssignment,
    KPIComponent,
    KPIPlanDefault,
    KPIWeightVersion,
)
from apps.recurring import services
from apps.tasks.models import TaskCategory

pytestmark = pytest.mark.django_db
BASE = "/api/v1/performance"


@pytest.fixture(autouse=True)
def frozen_today():
    with time_machine.travel(datetime(2026, 12, 8, 12, 0, tzinfo=IST), tick=False):
        yield


def _resp(admin_user, code, dept):
    return services.create_responsibility(
        actor=admin_user,
        code=code,
        name=f"Responsibility {code}",
        department=dept,
        category=TaskCategory.objects.filter(is_active=True).first(),
    )


def _plan_and_line(client, configuration):
    plan = client.post(
        f"{BASE}/plans/",
        {"configuration": configuration, "name": "P", "effective_from": "2027-01-01"},
        format="json",
    )
    assert plan.status_code == 201, plan.content
    kpi = client.post(
        f"{BASE}/kpis/", {"code": f"{configuration}_K", "name": "K", "unit": "COUNT"}, format="json"
    )
    assert kpi.status_code == 201, kpi.content
    line = client.post(
        f"{BASE}/plans/{plan.json()['id']}/lines/",
        {"kpi": kpi.json()["id"], "weight": "5"},
        format="json",
    )
    assert line.status_code == 201, line.content
    return plan.json(), line.json()


def _task_component(resp):
    return {
        "source_type": "RESPONSIBILITY_TASKS",
        "responsibility": resp.pk,
        "task_scope": "BOTH",
        "manual_match": "CATEGORY",
        "verification_policy": "NOT_REQUIRED",
    }


def test_plan_detail_names_the_departments_roles_and_employees_it_is_for(admin_client, admin_user):
    dept = Department.objects.get_or_create(code="CTXD", defaults={"name": "Context dept"})[0]
    other = Department.objects.get_or_create(code="CTXE", defaults={"name": "Other dept"})[0]
    plan, _line = _plan_and_line(admin_client, "CTX_KRA")
    group = Group.objects.get(name=roles.EMPLOYEE)
    KPIPlanDefault.objects.create(
        department=dept, role=group, configuration="CTX_KRA", effective_from=date(2027, 1, 1)
    )
    employee = EmployeeFactory(department=other)
    EmployeeKPIAssignment.objects.create(
        employee=employee,
        weight_version=KPIWeightVersion.objects.get(pk=plan["id"]),
        effective_from=date(2027, 1, 1),
    )
    body = admin_client.get(f"{BASE}/plans/{plan['id']}/").json()
    ctx = body["plan_context"]
    assert {d["code"] for d in ctx["departments"]} == {"CTXD", "CTXE"}
    assert ctx["roles"] == [roles.EMPLOYEE]
    assert ctx["employees"] == [{"id": employee.pk, "full_name": employee.full_name}]


def test_a_plan_with_no_default_or_assignment_has_an_empty_context(admin_client):
    plan, _line = _plan_and_line(admin_client, "CTX_NONE")
    ctx = admin_client.get(f"{BASE}/plans/{plan['id']}/").json()["plan_context"]
    assert ctx == {"departments": [], "roles": [], "employees": []}


def test_a_deleted_responsibility_cannot_be_added_as_a_new_component(admin_client, admin_user):
    dept = Department.objects.get_or_create(code="CTXD", defaults={"name": "Context dept"})[0]
    _plan, line = _plan_and_line(admin_client, "CTX_DEL")
    live = _resp(admin_user, "CTX_LIVE", dept)
    gone = _resp(admin_user, "CTX_GONE", dept)
    services.delete_responsibility(actor=admin_user, responsibility=gone)
    refused = admin_client.post(
        f"{BASE}/plan-lines/{line['id']}/components/", _task_component(gone), format="json"
    )
    assert refused.status_code in (400, 409, 422), refused.content
    assert not KPIComponent.objects.filter(responsibility=gone).exists()
    created = admin_client.post(
        f"{BASE}/plan-lines/{line['id']}/components/", _task_component(live), format="json"
    )
    assert created.status_code == 201, created.content


def test_a_component_saved_before_the_delete_is_preserved(admin_client, admin_user):
    dept = Department.objects.get_or_create(code="CTXD", defaults={"name": "Context dept"})[0]
    plan, line = _plan_and_line(admin_client, "CTX_KEEP")
    resp = _resp(admin_user, "CTX_OLD", dept)
    made = admin_client.post(
        f"{BASE}/plan-lines/{line['id']}/components/", _task_component(resp), format="json"
    )
    assert made.status_code == 201, made.content
    services.delete_responsibility(actor=admin_user, responsibility=resp)
    detail = admin_client.get(f"{BASE}/plans/{plan['id']}/").json()
    components = [c for ln in detail["lines"] for c in ln["components"]]
    assert [c["responsibility"]["code"] for c in components] == ["CTX_OLD"]
    assert KPIComponent.objects.filter(responsibility=resp).exists()  # nothing was removed
