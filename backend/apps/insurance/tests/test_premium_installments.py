from datetime import date, datetime
from decimal import Decimal

import pytest
import time_machine

from apps.insurance import premium_installments
from apps.core.timeutils import IST
from apps.insurance.models import InsurancePolicyTerm, PremiumInstallment
from apps.notifications.models import Notification, NotificationKind

from .cov_a_support import frozen_today, make_mgr_client, make_mgr_policy, mgr_company  # noqa: F401

pytestmark = pytest.mark.django_db


def _term(frequency, *, start, expiry, amount="12000.00", renewal=None, anchor=None):
    return InsurancePolicyTerm(
        premium_frequency=frequency,
        premium_amount=Decimal(amount),
        start_date=date.fromisoformat(start),
        expiry_date=date.fromisoformat(expiry),
        renewal_date=date.fromisoformat(renewal) if renewal else None,
        renewal_anchor_day=anchor,
    )


@pytest.mark.parametrize(
    ("frequency", "expected_count"),
    [
        (InsurancePolicyTerm.Frequency.ANNUAL, 12),
        (InsurancePolicyTerm.Frequency.HALF_YEARLY, 24),
        (InsurancePolicyTerm.Frequency.QUARTERLY, 48),
        (InsurancePolicyTerm.Frequency.MONTHLY, 144),
    ],
)
def test_twelve_year_term_generates_every_frequency_installment(frequency, expected_count):
    term = _term(
        frequency,
        start="2021-06-01",
        expiry="2033-06-01",
        amount="12000.00",
        renewal="2021-06-01",
    )
    rows = premium_installments._expected_rows(term)

    assert len(rows) == expected_count
    assert rows[0]["due_date"] == date(2021, 6, 1)
    assert rows[-1]["due_date"] < date(2033, 6, 1)


def test_single_premium_generates_one_payment_at_term_start():
    term = _term(
        InsurancePolicyTerm.Frequency.SINGLE,
        start="2021-06-01",
        expiry="2033-06-01",
        amount="24000.00",
    )
    rows = premium_installments._expected_rows(term)

    assert len(rows) == 1
    assert rows[0]["due_date"] == date(2021, 6, 1)
    assert rows[0]["amount_due"] == Decimal("24000.00")


def test_monthly_anchor_does_not_drift_after_february():
    term = _term(
        InsurancePolicyTerm.Frequency.MONTHLY,
        start="2025-01-31",
        expiry="2025-06-01",
        amount="1200.00",
        renewal="2025-01-31",
        anchor=31,
    )
    rows = premium_installments._expected_rows(term)

    assert [row["due_date"] for row in rows] == [
        date(2025, 1, 31),
        date(2025, 2, 28),
        date(2025, 3, 31),
        date(2025, 4, 30),
        date(2025, 5, 31),
    ]


def test_monthly_installments_reconcile_rounding_to_annual_total():
    term = _term(
        InsurancePolicyTerm.Frequency.MONTHLY,
        start="2026-01-01",
        expiry="2027-01-01",
        amount="100.00",
        renewal="2026-01-01",
    )
    rows = premium_installments._expected_rows(term)

    assert len(rows) == 12
    assert sum((row["amount_due"] for row in rows), Decimal("0.00")) == Decimal("100.00")
    assert rows[-1]["amount_due"] == Decimal("8.37")


def test_five_year_monthly_schedule_has_sixty_installments_not_sixty_one():
    term = _term(
        InsurancePolicyTerm.Frequency.MONTHLY,
        start="2026-01-01",
        expiry="2031-01-01",
        amount="24000.00",
        renewal="2026-01-01",
    )
    rows = premium_installments._expected_rows(term)

    assert len(rows) == 60
    assert rows[0]["due_date"] == date(2026, 1, 1)
    assert rows[-1]["due_date"] == date(2030, 12, 1)
    assert all(row["due_date"] < date(2031, 1, 1) for row in rows)
    assert sum((row["amount_due"] for row in rows), Decimal("0.00")) == Decimal("120000.00")


def test_first_renewal_due_on_expiry_is_included_for_current_term():
    term = _term(
        InsurancePolicyTerm.Frequency.ANNUAL,
        start="2025-12-26",
        expiry="2026-12-25",
        amount="24000.00",
        renewal="2026-12-25",
    )
    rows = premium_installments._expected_rows(term)

    assert len(rows) == 1
    assert rows[0]["due_date"] == date(2026, 12, 25)
    assert rows[0]["amount_due"] == Decimal("24000.00")


def test_installment_schedule_uses_contractual_renewal_date_anchor():
    without_renewal_date = _term(
        InsurancePolicyTerm.Frequency.ANNUAL,
        start="2021-06-01",
        expiry="2025-06-01",
        amount="10000.00",
    )
    with_renewal_date = _term(
        InsurancePolicyTerm.Frequency.ANNUAL,
        start="2021-06-01",
        expiry="2025-06-01",
        amount="10000.00",
        renewal="2022-06-01",
    )
    first = premium_installments._expected_rows(without_renewal_date)
    second = premium_installments._expected_rows(with_renewal_date)

    assert first == []
    assert [row["due_date"] for row in second] == [
        date(2022, 6, 1),
        date(2023, 6, 1),
        date(2024, 6, 1),
    ]


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (30, 30), (29, 30), (15, 15), (14, 15), (7, 7),
        (6, 7), (1, 1), (0, 0), (-1, None), (31, None),
    ],
)
def test_installment_reminder_chooses_next_reached_milestone(days, expected):
    assert premium_installments._milestone(days) == expected


def test_created_policy_gets_idempotent_schedule_and_past_rows_need_verification(
    manager_client, make_mgr_client, make_mgr_policy, ins_manager, frozen_today
):
    client = make_mgr_client(name="Instalment Test", mobile="9876500011")
    policy = make_mgr_policy(
        client,
        policy_number="INST-2021-01",
        premium_frequency="ANNUAL",
        premium_amount="24,000",
        start_date="2021-06-01",
        expiry_date="2033-06-01",
        renewal_date="2021-06-01",
    )
    term = InsurancePolicyTerm.objects.get(pk=policy["current_term"]["id"])

    assert term.premium_installments.count() == 12
    assert term.premium_installments.filter(status=PremiumInstallment.Status.UNVERIFIED).count() == 6
    assert term.premium_installments.filter(status=PremiumInstallment.Status.PENDING).count() == 6

    premium_installments.ensure_term_schedule(term, actor=ins_manager)
    assert term.premium_installments.count() == 12

    response = manager_client.get(f"/api/v1/insurance/policies/{policy['id']}/installments/")
    assert response.status_code == 200, response.content
    assert response.json()["total_installments"] == 12
    assert response.json()["unverified_count"] == 6


def test_unverified_installment_can_be_marked_paid_with_evidence(
    manager_client, make_mgr_client, make_mgr_policy, frozen_today
):
    client = make_mgr_client(name="Payment Test", mobile="9876500012")
    policy = make_mgr_policy(
        client,
        policy_number="INST-2021-02",
        premium_frequency="ANNUAL",
        premium_amount="24,000",
        start_date="2021-06-01",
        expiry_date="2033-06-01",
        renewal_date="2021-06-01",
    )
    term = InsurancePolicyTerm.objects.get(pk=policy["current_term"]["id"])
    installment = term.premium_installments.get(sequence=1)

    response = manager_client.post(
        f"/api/v1/insurance/premium-installments/{installment.pk}/paid/",
        {
            "version": installment.version,
            "paid_on": "2021-06-01",
            "payment_reference": "BANK-REF-1001",
            "notes": "Verified against bank statement",
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    installment.refresh_from_db()
    assert installment.status == PremiumInstallment.Status.PAID
    assert installment.paid_on == date(2021, 6, 1)
    assert installment.payment_reference == "BANK-REF-1001"

def test_unverified_installment_requires_historical_payment_evidence(
    manager_client, make_mgr_client, make_mgr_policy, frozen_today
):
    client = make_mgr_client(name="Payment Evidence Test", mobile="9876500013")
    policy = make_mgr_policy(
        client,
        policy_number="INST-2021-03",
        premium_frequency="ANNUAL",
        premium_amount="24,000",
        start_date="2021-06-01",
        expiry_date="2033-06-01",
        renewal_date="2021-06-01",
    )
    term = InsurancePolicyTerm.objects.get(pk=policy["current_term"]["id"])
    installment = term.premium_installments.get(sequence=1)

    response = manager_client.post(
        f"/api/v1/insurance/premium-installments/{installment.pk}/paid/",
        {"version": installment.version, "payment_reference": "", "notes": ""},
        format="json",
    )

    assert response.status_code == 400, response.content
    installment.refresh_from_db()
    assert installment.status == PremiumInstallment.Status.UNVERIFIED

def test_installment_reminders_are_idempotent_and_advance_by_milestone(
    make_mgr_client, make_mgr_policy, frozen_today, ins_manager
):
    client = make_mgr_client(name="Reminder Test", mobile="9876500014")
    policy = make_mgr_policy(
        client,
        policy_number="INST-REM-01",
        premium_frequency="ANNUAL",
        premium_amount="12,000",
        start_date="2026-12-10",
        expiry_date="2027-12-10",
        renewal_date="2026-12-10",
    )
    term = InsurancePolicyTerm.objects.get(pk=policy["current_term"]["id"])
    installment = term.premium_installments.get(sequence=1)
    assert installment.status == PremiumInstallment.Status.PENDING

    first = premium_installments.send_installment_reminders()
    duplicate = premium_installments.send_installment_reminders()

    assert first["installment_reminders_sent"] == 1
    assert duplicate["installment_reminders_sent"] == 0
    assert Notification.objects.filter(
        recipient=ins_manager,
        kind=NotificationKind.INS_PREM_DUE,
    ).count() == 1

    with time_machine.travel(datetime(2026, 11, 25, 12, 0, tzinfo=IST), tick=False):
        second = premium_installments.send_installment_reminders()

    assert second["installment_reminders_sent"] == 1
    assert list(
        installment.reminders.order_by("milestone").values_list("milestone", flat=True)
    ) == [15, 30]
    assert Notification.objects.filter(
        recipient=ins_manager,
        kind=NotificationKind.INS_PREM_DUE,
    ).count() == 2

