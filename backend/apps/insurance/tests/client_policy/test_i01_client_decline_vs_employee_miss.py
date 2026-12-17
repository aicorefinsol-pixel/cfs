"""7 Dec 2026: the owner's renewal rule in I01 / D_RENEWAL.

  timely renewal                         -> full credit
  client genuinely declines, contact     -> NOT an employee miss (decision may be recorded after the
  due date)
    documented on or before the due date
  employee did not do the timely work    -> counts as missed
Facts recorded per case: due date, every contact (date, response, who), decision date, closed
date, responsible."""

from datetime import date, datetime

import pytest

from apps.core.timeutils import IST
from apps.insurance.models import InsurancePolicyTerm, RenewalCase, RenewalCaseEvent
from apps.performance import metrics

from .test_kpi_matrix import _ctx, cases  # noqa: F401  (cases is a fixture)

pytestmark = pytest.mark.django_db


def _close(case, status, on):
    """RENEWED needs the new term and the renewal date (database rule), the other outcomes do
    not."""
    extra = {}
    if status == "RENEWED":
        old = case.term
        term = InsurancePolicyTerm.objects.create(
            policy=case.policy,
            sequence=old.sequence + 1,
            policy_number=old.policy_number,
            premium_amount=old.premium_amount,
            premium_frequency=old.premium_frequency,
            start_date=case.due_date,
            expiry_date=date(case.due_date.year + 1, case.due_date.month, case.due_date.day),
            renewed_from=old,
            created_by=old.created_by,
        )
        extra = {"renewal_term": term, "renewed_on": on}
    RenewalCase.objects.filter(pk=case.pk).update(
        status=status,
        closed_at=datetime.combine(on, datetime.min.time(), tzinfo=IST),
        outcome_owner=case.assigned_to,
        **extra,
    )


def _contact(case, actor, on, response="NOT_INTERESTED"):
    RenewalCaseEvent.objects.create(
        case=case,
        event_type="CONTACT_RECORDED",
        actor=actor,
        changes={
            "contacted_at": datetime.combine(
                on, datetime.min.time().replace(hour=11), tzinfo=IST
            ).isoformat(),
            "client_response": response,
            "note": "spoke",
        },
    )


def _facts(employee, case):
    value = metrics.compute("INS_I01", _ctx(employee))
    return value, next(c for c in value.detail["cases"] if c["case"] == case.pk)


def test_1_a_timely_renewal_is_full_credit(cases, ins_employee, ins_user):
    _contact(cases[0], ins_user, date(2026, 11, 5), "INTERESTED")
    _close(cases[0], "RENEWED", date(2026, 11, 9))
    value, f = _facts(ins_employee, cases[0])
    assert (
        f["class"] == "TIMELY_RENEWAL" and f["penalised"] is False and f["due_date"] == "2026-11-10"
    )
    assert f["closed_on"] == "2026-11-09" and f["responsible"] == ins_employee.full_name


def test_2_a_client_decline_after_timely_contact_is_not_an_employee_miss(
    cases, ins_employee, ins_user
):
    _contact(cases[0], ins_user, date(2026, 11, 8))
    _close(cases[0], "DECLINED", date(2026, 11, 12))  # recorded AFTER the 10 Nov due date
    value, f = _facts(ins_employee, cases[0])
    assert f["class"] == "CLIENT_DECLINED" and f["penalised"] is False
    assert f["client_decision_on"] == "2026-11-08" and f["first_contact_on"] == "2026-11-08"
    # the other two cases are untouched: 2 missed of 3 (both still open past due), this one is not
    assert value.detail["missed"] == 2 and value.detail["due"] == 3


def test_3_a_decline_after_repeated_follow_up_keeps_every_contact_on_record(
    cases, ins_employee, ins_user
):
    for day, response in (
        (date(2026, 11, 1), "NO_RESPONSE"),
        (date(2026, 11, 4), "NO_RESPONSE"),
        (date(2026, 11, 8), "NOT_INTERESTED"),
    ):
        _contact(cases[0], ins_user, day, response)
    _close(cases[0], "DECLINED", date(2026, 11, 15))
    _, f = _facts(ins_employee, cases[0])
    assert f["class"] == "CLIENT_DECLINED" and f["contacts"] == 3 and f["timely_contacts"] == 3
    assert f["first_contact_on"] == "2026-11-01" and f["last_contact_on"] == "2026-11-08"


def test_4_a_decline_without_timely_contact_is_the_employees_miss(cases, ins_employee, ins_user):
    _close(cases[0], "DECLINED", date(2026, 11, 12))  # no contact at all
    _, f = _facts(ins_employee, cases[0])
    assert (
        f["class"] == "EMPLOYEE_NO_TIMELY_CONTACT" and f["penalised"] is True and f["contacts"] == 0
    )
    _contact(
        cases[1], ins_user, date(2026, 11, 23), "NOT_INTERESTED"
    )  # contact only AFTER the 20 Nov due date
    _close(cases[1], "DECLINED", date(2026, 11, 24))
    value, f2 = _facts(ins_employee, cases[1])
    assert (
        f2["class"] == "EMPLOYEE_NO_TIMELY_CONTACT"
        and f2["timely_contacts"] == 0
        and f2["contacts"] == 1
    )


def test_5_missing_the_deadline_is_the_employees_miss_and_feeds_the_deduction_count(
    cases, ins_employee
):
    value, f = _facts(ins_employee, cases[2])  # still open on 28 Nov
    assert f["class"] == "MISSED_DEADLINE" and f["penalised"] is True
    assert (
        value.detail["missed"] == 3 and value.detail["due"] == 3
    )  # D_RENEWAL reads detail["missed"]


def test_6_a_late_client_response_stays_penalised_but_is_flagged_for_the_business_decision(
    cases, ins_employee, ins_user
):
    _contact(cases[0], ins_user, date(2026, 11, 6), "NO_RESPONSE")
    _contact(cases[0], ins_user, date(2026, 11, 9), "NO_RESPONSE")
    _close(cases[0], "RENEWED", date(2026, 11, 13))  # the client finally paid after the due date
    _, f = _facts(ins_employee, cases[0])
    assert (
        f["class"] == "RENEWED_LATE"
        and f["penalised"] is True
        and f["late_client_response"] is True
    )


def test_7_after_a_reassignment_the_outcome_owner_answers_and_the_facts_name_who_acted(
    cases, ins_employee, ins_user, ins_user_two
):
    other = ins_user_two.employee
    _contact(cases[0], ins_user, date(2026, 11, 7))  # the first employee did the timely work
    _close(cases[0], "DECLINED", date(2026, 11, 14))
    RenewalCase.objects.filter(pk=cases[0].pk).update(assigned_to=other, outcome_owner=other)
    mine = metrics.compute("INS_I01", _ctx(ins_employee))
    theirs, f = _facts(other, cases[0])
    assert all(c["case"] != cases[0].pk for c in mine.detail["cases"])  # no longer theirs
    assert (
        f["class"] == "CLIENT_DECLINED"
        and f["penalised"] is False
        and f["responsible"] == other.full_name
    )
    assert theirs.detail["due"] == 1 and theirs.detail["missed"] == 0
