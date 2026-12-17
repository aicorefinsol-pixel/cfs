# ruff: noqa: F811  (pytest fixtures are imported from cov_b_support and then requested by name)
"""Renewal case list filters, dashboard and KPI scoping: what each filter keeps, which malformed
parameters are refused, and that an ordinary Insurance user sees only their own KPI row."""

from datetime import timedelta

import pytest

from apps.accounts import roles
from apps.insurance import renewal_reports as reports
from apps.insurance.errors import InsuranceAccessDenied
from apps.insurance.models import InsurancePolicy, RenewalCase

from .cov_b_support import (  # noqa: F401  (fixtures + helpers)
    CASES,
    DASHBOARD,
    KPIS,
    POLICIES,
    TODAY,
    as_user,
    case_of,
    company,
    converted_prospect,
    frozen_today,
    ins_user,
    make_client,
    make_policy,
    manager,
    other,
    plain_client,
    plain_user,
    policy_due,
    rm,
    run,
    share_via_policy,
)

pytestmark = pytest.mark.django_db


def _ids(response):
    assert response.status_code == 200, response.content
    return {row["id"] for row in response.json()["results"]}


@pytest.fixture
def mixed_cases(policy_due, rm, other, manager, as_user):
    """Four cases of one cohort and one unassigned case: pending (Rita), lost (Rita, closed),
    overdue (Omar) and one that expired earlier this month."""
    pending = policy_due(10, name="Pending Pia")
    lost = policy_due(12, name="Lost Lalit")
    overdue = policy_due(-3, name="Overdue Om", responsible=other)
    unassigned = policy_due(14, name="Nobody Nina", responsible=None)
    run(TODAY)
    cases = {
        "pending": case_of(pending),
        "lost": case_of(lost),
        "overdue": case_of(overdue),
        "unassigned": case_of(unassigned),
    }
    closed = as_user(rm).post(
        f"{CASES}{cases['lost'].pk}/close/",
        {"version": cases["lost"].version, "outcome": "LOST", "reason": "Went elsewhere"},
        format="json",
    )
    assert closed.status_code == 200, closed.content
    return cases


def test_status_filters_open_closed_overdue_and_a_single_status(mixed_cases, as_user, manager):
    client = as_user(manager)
    c = mixed_cases
    everything = {case.pk for case in c.values()}
    assert _ids(client.get(CASES)) == everything
    assert _ids(client.get(CASES, {"status": "closed"})) == {c["lost"].pk}
    assert _ids(client.get(CASES, {"status": "open"})) == everything - {c["lost"].pk}
    assert _ids(client.get(CASES, {"status": "overdue"})) == {c["overdue"].pk}
    assert _ids(client.get(CASES, {"status": "LOST"})) == {c["lost"].pk}
    assert _ids(client.get(CASES, {"status": "PENDING"})) == everything - {c["lost"].pk}


def test_employee_filter_picks_a_person_or_the_unassigned(mixed_cases, as_user, manager, other):
    client = as_user(manager)
    c = mixed_cases
    assert _ids(client.get(CASES, {"employee": "none"})) == {c["unassigned"].pk}
    assert _ids(client.get(CASES, {"employee": other.pk})) == {c["overdue"].pk}
    assert _ids(client.get(CASES, {"employee": "999999"})) == set()


def test_date_filters_keep_the_expiry_range_and_the_cohort_month(mixed_cases, as_user, manager):
    client = as_user(manager)
    c = mixed_cases
    window = client.get(
        CASES,
        {
            "due_from": (TODAY + timedelta(days=11)).isoformat(),
            "due_to": (TODAY + timedelta(days=14)).isoformat(),
        },
    )
    assert _ids(window) == {c["lost"].pk, c["unassigned"].pk}
    assert _ids(client.get(CASES, {"due_to": (TODAY - timedelta(days=1)).isoformat()})) == {
        c["overdue"].pk
    }
    # 10 Nov 2026 + 10/12/14 days stay in November, the overdue case expired on 7 Nov.
    assert _ids(client.get(CASES, {"cohort": "2026-11"})) == {
        c["pending"].pk,
        c["lost"].pk,
        c["overdue"].pk,
        c["unassigned"].pk,
    }
    assert _ids(client.get(CASES, {"cohort": "2026-12"})) == set()


def test_follow_up_filter_lists_only_open_cases_with_a_scheduled_follow_up(
    mixed_cases, as_user, rm, manager
):
    c = mixed_cases
    scheduled = as_user(rm).post(
        f"{CASES}{c['pending'].pk}/follow-ups/",
        {"version": c["pending"].version, "scheduled_on": TODAY.isoformat()},
        format="json",
    )
    assert scheduled.status_code == 201, scheduled.content
    client = as_user(manager)
    assert _ids(client.get(CASES, {"follow_up": "today"})) == {c["pending"].pk}
    assert _ids(client.get(CASES, {"follow_up": "missed"})) == set()
    assert _ids(client.get(CASES, {"q": "pending pia"})) == {c["pending"].pk}
    policy_number = c["overdue"].term.policy_number
    assert _ids(client.get(CASES, {"q": policy_number})) == {c["overdue"].pk}


def test_insurer_and_type_filters_narrow_the_list(mixed_cases, as_user, manager):
    client = as_user(manager)
    policy = InsurancePolicy.objects.get(pk=mixed_cases["pending"].policy_id)
    kept = _ids(client.get(CASES, {"insurer": policy.company_id}))
    assert kept == {case.pk for case in mixed_cases.values()}
    assert _ids(client.get(CASES, {"insurer": policy.company_id + 1000})) == set()
    assert _ids(client.get(CASES, {"insurance_type": policy.insurance_type_id})) == kept
    assert _ids(client.get(CASES, {"insurance_type": policy.insurance_type_id + 1000})) == set()


@pytest.mark.parametrize(
    ("param", "value", "message"),
    [
        ("scope", "everyone", "Use all or mine."),
        ("status", "frozen", "Not a valid status filter."),
        ("employee", "rita", "Not a valid id."),
        ("insurer", "x", "Not a valid id."),
        ("insurance_type", "1.2", "Not a valid id."),
        ("due_from", "10/11/2026", "Use the format YYYY-MM-DD."),
        ("due_to", "2026-02-30", "Use the format YYYY-MM-DD."),
        ("cohort", "2026-13", "Use the format YYYY-MM."),
        ("follow_up", "tomorrow", "Use today or missed."),
    ],
)
def test_malformed_case_filters_answer_400(mixed_cases, as_user, manager, param, value, message):
    response = as_user(manager).get(CASES, {param: value})
    assert response.status_code == 400
    [(_, errors)] = response.json()["fields"].items()
    assert errors == [message]


def test_scope_mine_lists_only_cases_assigned_to_the_caller(mixed_cases, as_user, rm, manager):
    assert _ids(as_user(rm).get(CASES, {"scope": "mine"})) == {
        mixed_cases["pending"].pk,
        mixed_cases["lost"].pk,
    }
    assert _ids(as_user(manager).get(CASES, {"scope": "mine"})) == set()


# --- dashboard --------------------------------------------------------------------------------


def test_dashboard_counts_follow_the_scope_employee_and_dimension_filters(
    mixed_cases, policy_due, as_user, rm, other, manager
):
    policy_due(45, name="Later Lata", responsible=None)  # active, no case yet: "upcoming"
    client = as_user(manager)
    everyone = client.get(DASHBOARD).json()
    assert everyone["is_manager"] is True and everyone["scope"] == "all"
    assert everyone["cards"]["upcoming_renewals"] == 1
    assert everyone["cards"]["open_cases"] == 3 and everyone["cards"]["unassigned_cases"] == 1
    assert everyone["cards"]["overdue_renewals"] == 1
    assert everyone["pipeline"]["days_31_60"] == 1 and everyone["pipeline"]["overdue"] == 1

    unowned = client.get(DASHBOARD, {"employee": "none"}).json()
    assert unowned["cards"]["open_cases"] == 1 and unowned["cards"]["upcoming_renewals"] == 1
    omar = client.get(DASHBOARD, {"employee": other.pk}).json()
    assert omar["cards"]["open_cases"] == 1 and omar["cards"]["upcoming_renewals"] == 0
    mine = client.get(DASHBOARD, {"scope": "mine"}).json()
    assert mine["scope"] == "mine"
    assert mine["cards"]["open_cases"] == 0 and mine["cards"]["upcoming_renewals"] == 0
    assert client.get(DASHBOARD, {"scope": "team"}).status_code == 400
    assert client.get(DASHBOARD, {"employee": "abc"}).status_code == 400
    rita = as_user(rm).get(DASHBOARD).json()
    assert rita["is_manager"] is False and rita["cards"]["my_renewals"] == 1


def test_dashboard_insurer_filter_applies_to_cases_and_to_policies_without_a_case(
    mixed_cases, policy_due, as_user, manager
):
    later = policy_due(45, name="Later Lata")
    insurer = InsurancePolicy.objects.get(pk=later["id"]).company_id
    client = as_user(manager)
    assert client.get(DASHBOARD, {"insurer": insurer}).json()["cards"]["upcoming_renewals"] == 1
    other_insurer = client.get(DASHBOARD, {"insurer": insurer + 1000}).json()
    assert other_insurer["cards"]["upcoming_renewals"] == 0
    assert other_insurer["cards"]["open_cases"] == 0
    typed = client.get(
        DASHBOARD,
        {"insurance_type": InsurancePolicy.objects.get(pk=later["id"]).insurance_type_id + 1000},
    )
    assert typed.json()["cards"]["upcoming_renewals"] == 0


def test_the_report_services_refuse_a_user_without_insurance_access(make_member):
    outsider = make_member("outsider@example.com", held=(roles.EMPLOYEE,))
    with pytest.raises(InsuranceAccessDenied):
        reports.dashboard(actor=outsider, params={})
    with pytest.raises(InsuranceAccessDenied):
        reports.kpis(actor=outsider, params={})


# --- KPIs -------------------------------------------------------------------------------------


def test_kpi_rows_per_owner_for_a_manager_and_one_row_for_an_ordinary_user(
    mixed_cases, as_user, rm, other, manager, plain_user, plain_client
):
    InsurancePolicy.objects.filter(pk=mixed_cases["pending"].policy_id).update(
        responsible_employee=plain_user.employee
    )
    manager_view = as_user(manager).get(KPIS, {"cohort": "2026-11"}).json()
    assert manager_view["is_manager"] is True
    rows = {row["employee_id"]: row for row in manager_view["employees"]}
    assert set(rows) == {rm.pk, other.pk, None}  # Rita, Omar and the unassigned case
    assert manager_view["total"]["eligible"] == 4 and manager_view["total"]["lost"] == 1
    assert manager_view["excluded"] == 0
    only_omar = as_user(manager).get(KPIS, {"cohort": "2026-11", "employee": other.pk}).json()
    assert [row["employee_id"] for row in only_omar["employees"]] == [other.pk]
    assert only_omar["total"]["eligible"] == 4  # totals always cover the whole cohort

    # An ordinary user who can see Rita's case through the policy gets their own (empty) row
    # and never learns who else owns what.
    own = plain_client.get(KPIS, {"cohort": "2026-11"}).json()
    assert own["is_manager"] is False
    assert [row["employee_id"] for row in own["employees"]] == [plain_user.employee.pk]
    assert own["employees"][0]["eligible"] == 0
    assert own["total"]["eligible"] == 1


def test_kpis_say_why_they_are_provisional_and_refuse_a_bad_month(
    mixed_cases, policy_due, as_user, manager
):
    policy_due(45, name="Later Lata")  # expires 25 Dec: no case before the 30-day start
    client = as_user(manager)
    december = client.get(KPIS, {"cohort": "2026-12"}).json()
    assert december["status"] == "provisional"
    assert december["terms_without_case"] == 1
    reasons = " ".join(december["provisional_reasons"])
    assert "1 policy term(s) due in this month have no case yet." in reasons
    assert "30-day workflow start" in reasons
    november = client.get(KPIS, {"cohort": "2026-11"}).json()
    assert "3 eligible case(s) still open." in november["provisional_reasons"]
    assert client.get(KPIS, {"cohort": "Nov-2026"}).status_code == 400
    assert client.get(KPIS, {"cohort": "2026-11", "insurer": "x"}).status_code == 400
    assert RenewalCase.objects.count() == 4
