"""Separate Renewal Date on the policy term (Dec 2026)."""

from datetime import date

import pytest
from django.db import connection, transaction

from apps.insurance import renewal_dates as rd
from apps.insurance.models import InsurancePolicy, InsurancePolicyTerm
from apps.insurance.renewal_services import open_case

from .support import POLICIES

pytestmark = pytest.mark.django_db


# --- pure date arithmetic ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("base", "months", "anchor", "expected"),
    [
        (date(2026, 1, 31), 1, 31, date(2026, 2, 28)),
        (date(2028, 1, 31), 1, 31, date(2028, 2, 29)),  # leap year
        (date(2026, 2, 28), 1, 31, date(2026, 3, 31)),  # anchor restores the 31st
        (date(2026, 3, 31), 1, 31, date(2026, 4, 30)),
        (date(2026, 11, 30), 3, 30, date(2027, 2, 28)),
        (date(2026, 12, 15), 1, 15, date(2027, 1, 15)),  # year roll
    ],
)
def test_add_months_is_month_end_and_leap_safe(base, months, anchor, expected):
    assert rd.add_months(base, months, anchor) == expected


def test_annual_roll_forward_from_29_feb_returns_on_29_feb_in_leap_years():
    first = rd.next_renewal_date(date(2024, 2, 29), "ANNUAL", 29)
    assert first == date(2025, 2, 28)
    second = rd.next_renewal_date(first, "ANNUAL", 29)
    third = rd.next_renewal_date(second, "ANNUAL", 29)
    fourth = rd.next_renewal_date(third, "ANNUAL", 29)
    assert fourth == date(2028, 2, 29)


@pytest.mark.parametrize(
    ("frequency", "expected"),
    [
        ("ANNUAL", date(2027, 6, 10)),
        ("HALF_YEARLY", date(2026, 12, 10)),
        ("QUARTERLY", date(2026, 9, 10)),
        ("MONTHLY", date(2026, 7, 10)),
        ("SINGLE", None),
    ],
)
def test_next_renewal_follows_the_premium_frequency(frequency, expected):
    assert rd.next_renewal_date(date(2026, 6, 10), frequency) == expected


# --- the date on the term ---------------------------------------------------------------------


def test_a_policy_without_a_renewal_date_runs_on_its_expiry_exactly_as_before(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client(), legacy_no_renewal_date=True)
    term = InsurancePolicyTerm.objects.get(pk=policy["current_term"]["id"])
    assert term.renewal_date is None
    assert term.renewal_due == term.expiry_date == date(2026, 12, 31)
    assert term.renewal_date_missing is True


def test_a_separate_renewal_date_never_replaces_start_or_expiry(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client(), renewal_date="2026-11-25")
    term = InsurancePolicyTerm.objects.get(pk=policy["current_term"]["id"])
    assert (term.start_date, term.expiry_date) == (date(2026, 1, 1), date(2026, 12, 31))
    assert term.renewal_date == date(2026, 11, 25)
    assert term.renewal_due == date(2026, 11, 25)
    assert term.renewal_date_basis == rd.BASIS_ENTERED
    assert policy["current_term"]["renewal_date"] == "2026-11-25"


def test_the_renewal_case_is_due_on_the_renewal_date(
    ins_client, make_client, make_policy, frozen_today, ins_user
):
    policy = make_policy(make_client(), renewal_date="2026-11-25")
    obj = InsurancePolicy.objects.get(pk=policy["id"])
    case, created = open_case(obj, obj.current_term, actor=ins_user, source="TEST")
    assert created and case.due_date == date(2026, 11, 25)


def test_set_renewal_date_moves_the_open_case_and_is_audited(
    ins_client, make_client, make_policy, frozen_today, ins_user
):
    policy = make_policy(make_client())
    obj = InsurancePolicy.objects.get(pk=policy["id"])
    with transaction.atomic():
        case, _ = open_case(obj, obj.current_term, actor=ins_user, source="TEST")
    assert case.due_date == date(2026, 12, 31)
    response = ins_client.post(
        f"{POLICIES}{policy['id']}/renewal-date/",
        {"version": policy["version"], "renewal_date": "2026-12-05", "reason": "Insurer date"},
        format="json",
    )
    assert response.status_code == 200, response.content
    case.refresh_from_db()
    term = InsurancePolicyTerm.objects.get(pk=obj.current_term_id)
    assert case.due_date == date(2026, 12, 5)
    assert (term.start_date, term.expiry_date) == (date(2026, 1, 1), date(2026, 12, 31))
    assert term.renewal_date_basis == rd.BASIS_ENTERED
    history = ins_client.get(f"{POLICIES}{policy['id']}/history/").json()
    assert "RENEWAL_DATE_SET" in str(history)


def test_set_renewal_date_rejects_a_stale_version_and_an_unchanged_value(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client(), renewal_date="2026-11-25")
    url = f"{POLICIES}{policy['id']}/renewal-date/"
    stale = ins_client.post(url, {"version": 99, "renewal_date": "2026-12-01"}, format="json")
    assert stale.status_code == 409
    same = ins_client.post(
        url, {"version": policy["version"], "renewal_date": "2026-11-25"}, format="json"
    )
    assert same.status_code == 400


def test_another_users_policy_is_a_404(ins_client_two, ins_client, make_client, make_policy):
    policy = make_policy(make_client())
    response = ins_client_two.post(
        f"{POLICIES}{policy['id']}/renewal-date/",
        {"version": policy["version"], "renewal_date": "2026-12-01"},
        format="json",
    )
    assert response.status_code == 404


def test_the_gap_report_lists_terms_without_a_date_and_invents_none(
    ins_client, make_client, make_policy, frozen_today
):
    without = make_policy(make_client(), policy_number="A/1", legacy_no_renewal_date=True)
    make_policy(
        make_client(name="Other Person", mobile="9111122222"),
        policy_number="A/2",
        renewal_date="2026-12-01",
    )
    rows = ins_client.get(f"{POLICIES}renewal-date-gaps/").json()["results"]
    assert [r["id"] for r in rows] == [without["id"]]
    term = InsurancePolicyTerm.objects.get(pk=without["current_term"]["id"])
    assert term.renewal_date is None  # never guessed


def test_renewing_rolls_the_renewal_date_forward_by_one_cycle(
    ins_client, make_client, make_policy, frozen_today
):
    policy = make_policy(make_client(), renewal_date="2026-12-15", premium_frequency="ANNUAL")
    response = ins_client.post(
        f"{POLICIES}{policy['id']}/renew/",
        {
            "version": policy["version"],
            "policy_number": "SH/2027/0001",
            "premium_amount": "25,000",
            "premium_frequency": "ANNUAL",
            "sum_insured": "5,00,000",
            "start_date": "2027-01-01",
            "expiry_date": "2027-12-31",
        },
        format="json",
    )
    assert response.status_code == 200, response.content
    term = InsurancePolicy.objects.get(pk=policy["id"]).current_term
    assert term.renewal_date == date(2027, 12, 15)
    assert term.renewal_date_basis == rd.BASIS_ROLLED
    assert term.expiry_date == date(2027, 12, 31)


def test_the_database_column_follows_the_date_without_the_application(
    ins_client, make_client, make_policy
):
    policy = make_policy(make_client(), renewal_date="2026-11-25")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT renewal_due FROM insurance_policy_term WHERE id = %s",
            [policy["current_term"]["id"]],
        )
        assert cursor.fetchone()[0] == date(2026, 11, 25)
