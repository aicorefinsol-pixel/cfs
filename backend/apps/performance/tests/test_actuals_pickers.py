"""P-03 (18 Oct, round 2): the MIS pickers for KPI actual entry.

GET /api/v1/performance/actuals/eligible-employees/?year&month and
GET /api/v1/performance/actuals/eligible-components/?employee&year&month list only what an MIS
user may enter: employees whose plan for the month has MIS-entered (MANUAL_ACTUAL) components,
never the user's own record, and only those components, with the current entry. The plan used
here is the seeded RM plan activated for the test (placeholders confirmed BY THE TEST only)."""

import pytest

from apps.accounts import roles
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import actuals
from apps.performance import config_services as svc

from .test_rm_plan_end_to_end import _activate_rm_plan, _rm_plan, at, people  # noqa: F401

pytestmark = pytest.mark.django_db
EMPLOYEES = "/api/v1/performance/actuals/eligible-employees/"
COMPONENTS = "/api/v1/performance/actuals/eligible-components/"


@pytest.fixture
def setup(people):  # noqa: F811
    with at(2026, 10, 18, 12, 0):
        line = _rm_plan().weights.get(kpi__code="RM_R16")
        component = svc.create_component(
            actor=people["boss"],
            line=line,
            source_type="MANUAL_ACTUAL",
            label="MIS audit of client records",
        )
    _activate_rm_plan(people)
    return people, component


def test_mis_sees_only_employees_with_mis_entered_components(setup, client_for, make_user):
    ppl, _ = setup
    # Someone on no plan with MANUAL_ACTUAL components does not appear.
    EmployeeFactory(
        user=make_user(roles.EMPLOYEE, email="ops@example.com"),
        department=Department.objects.get(code="OPS"),
        full_name="Ops Person",
    )
    with at(2027, 1, 2, 9, 0):
        response = client_for(ppl["mis"]).get(EMPLOYEES, {"year": 2026, "month": 12})
    assert response.status_code == 200, response.content
    rows = response.json()
    assert [r["id"] for r in rows] == [ppl["rm"].pk]
    assert set(rows[0]) == {"id", "full_name", "department", "department_name", "plan"}
    assert rows[0]["plan"] == "RM_KRA v1"


def test_the_component_picker_lists_the_month_components_with_the_current_entry(setup, client_for):
    ppl, component = setup
    mis, rm = ppl["mis"], ppl["rm"]
    with at(2027, 1, 2, 9, 0):
        actuals.enter_actual(
            actor=mis,
            employee=rm,
            year=2026,
            month=12,
            component_id=component.pk,
            actual_value="96",
            evidence_ref="MIS audit sheet Dec-26",
        )
        actuals.enter_actual(
            actor=mis,
            employee=rm,
            year=2026,
            month=12,
            component_id=component.pk,
            actual_value="97",
            evidence_ref="MIS audit sheet v2",
            note="Recounted",
        )
        response = client_for(mis).get(COMPONENTS, {"employee": rm.pk, "year": 2026, "month": 12})
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["plan"] == "RM_KRA v1" and body["month_finalized"] is False
    assert [c["component"] for c in body["components"]] == [component.pk]  # METRIC lines hidden
    item = body["components"][0]
    assert item["kpi_code"] == "RM_R16" and item["label"] == "MIS audit of client records"
    assert item["current_value"] == "97.0000"  # the latest, not the superseded entry
    assert item["current_evidence_ref"] == "MIS audit sheet v2"


def test_pickers_refuse_other_roles_and_the_users_own_month(setup, client_for, make_user):
    ppl, _ = setup
    rm = ppl["rm"]
    for user in (rm.user, ppl["hr"], ppl["dm"]):
        assert client_for(user).get(EMPLOYEES, {"year": 2026, "month": 12}).status_code == 403
        assert (
            client_for(user)
            .get(COMPONENTS, {"employee": rm.pk, "year": 2026, "month": 12})
            .status_code
            == 403
        )
    # An MIS user who is also an employee on the plan never sees or opens their own month.
    mis_rm = make_user(roles.MIS_EXECUTIVE, roles.EMPLOYEE, email="mis2@example.com")
    own = EmployeeFactory(user=mis_rm, department=Department.objects.get(code="RM"))
    with at(2027, 1, 2, 9, 0):
        listed = client_for(mis_rm).get(EMPLOYEES, {"year": 2026, "month": 12}).json()
        assert own.pk not in [r["id"] for r in listed]
        mine = client_for(mis_rm).get(COMPONENTS, {"employee": own.pk, "year": 2026, "month": 12})
    assert mine.status_code == 403


def test_a_month_without_a_plan_has_no_components(setup, client_for):
    ppl, _ = setup
    response = client_for(ppl["mis"]).get(
        COMPONENTS, {"employee": ppl["rm"].pk, "year": 2026, "month": 11}
    )
    assert response.status_code == 200
    assert response.json()["components"] == [] and response.json()["plan"] == ""


def test_a_finalized_month_is_reported_so_the_screen_locks(setup, client_for):
    from apps.performance.models import MonthlyPerformance

    ppl, component = setup
    rm = ppl["rm"]
    MonthlyPerformance.objects.create(
        employee=rm,
        year=2026,
        month=12,
        period_start="2026-12-01",
        period_end="2026-12-31",
        weight_version=_rm_plan(),
        status="FINALIZED",
        calculation_model="KRA_POINTS",
    )
    with at(2027, 1, 5, 9, 0):
        body = (
            client_for(ppl["mis"])
            .get(COMPONENTS, {"employee": rm.pk, "year": 2026, "month": 12})
            .json()
        )
        assert body["month_finalized"] is True
        with pytest.raises(actuals.MonthFinalized):  # and entry stays refused server-side
            actuals.enter_actual(
                actor=ppl["mis"],
                employee=rm,
                year=2026,
                month=12,
                component_id=component.pk,
                actual_value="90",
                evidence_ref="late sheet",
            )
