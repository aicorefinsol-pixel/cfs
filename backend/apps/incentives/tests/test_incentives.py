"""Incentive workflow: DRAFT policy plan -> activation -> eligibility (verified business only,
KRA month finalized) -> Admin approval (never self) -> one PAID record (policy s9)."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import DatabaseError, transaction

from apps.accounts import roles
from apps.incentives import services
from apps.incentives.models import IncentivePayment, IncentivePlan, StatementStatus

pytestmark = pytest.mark.django_db


def test_policy_plan_is_seeded_as_an_inactive_draft():
    plan = IncentivePlan.objects.get(code="RM_INCENTIVE")
    assert plan.status == "DRAFT" and plan.has_placeholder_values
    assert plan.activation_bonus == Decimal("5000")
    assert sorted((m.kpi_bucket, m.measure, str(m.threshold)) for m in plan.minimums.all()) == [
        ("INSURANCE", "COUNT", "2.00"),
        ("LOAN", "AMOUNT", "3000000.00"),
        ("LUMPSUM", "AMOUNT", "2500000.00"),
        ("SIP", "AMOUNT", "100000.00"),
    ]
    assert [(str(s.min_amount), str(s.rate_pct)) for s in plan.slabs.order_by("min_amount")] == [
        ("50000.00", "10.0000"),
        ("100000.00", "15.0000"),
        ("200000.00", "20.0000"),
    ]


def test_only_admin_configures_and_activates(admin2, admin_user, rm_emp, make_user, client_for):
    plan = IncentivePlan.objects.get(code="RM_INCENTIVE")
    activate = f"/api/v1/incentives/plans/{plan.pk}/activate/"
    url = f"/api/v1/incentives/plans/{plan.pk}/confirm-values/"
    hr = make_user(roles.HR, email="hr.incentive@example.com")  # HR does not configure incentives
    for outsider in (rm_emp.user, hr):
        assert client_for(outsider).post(activate).status_code == 403
        assert client_for(outsider).post(url, {"note": "x"}, format="json").status_code == 403
    # placeholder figures (D-33) block activation until an Admin confirms them, with a note
    r = client_for(admin2).post(activate)
    assert r.status_code == 409 and "placeholders" in r.json()["message"]
    assert client_for(admin2).post(url, {"note": ""}, format="json").status_code == 400
    r = client_for(admin2).post(url, {"note": "Policy v3 s9 approved"}, format="json")
    assert r.status_code == 200 and r.json()["has_placeholder_values"] is False
    from apps.audit.models import AuditLog

    assert AuditLog.objects.filter(action="incentive.plan_values_confirmed").count() == 1
    r = client_for(admin_user).post(activate)  # any Admin may activate
    assert r.status_code == 200 and r.json()["status"] == "ACTIVE"


def test_calculation_without_an_active_plan_is_refused(admin2, rm_emp):
    with pytest.raises(Exception) as exc:
        services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    assert getattr(exc.value, "code", "") == "no_active_incentive_plan"


@pytest.fixture
def active_plan(admin2):
    plan = IncentivePlan.objects.get(code="RM_INCENTIVE")
    services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="approved for the test")
    return services.activate_plan(actor=admin2, plan_id=plan.pk)


def test_ineligible_until_kra_finalized_and_minimums_met(active_plan, admin2, rm_emp):
    statement = services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    assert statement.eligible is False
    assert "not finalized" in statement.ineligible_reason
    assert "SIP minimum not met" in statement.ineligible_reason
    assert statement.total_amount == 0
    with pytest.raises(services.IncentiveState):
        services.approve(actor=admin2, statement_id=statement.pk, version=statement.version)


def test_eligible_statement_approval_and_single_payment(
    active_plan, admin2, admin_user, rm_emp, monkeypatch
):
    monkeypatch.setattr(services, "check_minimums", lambda *a: [])
    from apps.performance.models import MonthlyPerformance  # noqa: F401

    plan = active_plan
    plan_dates = (plan.effective_from, plan.effective_to)
    monkeypatch.setattr(
        services,
        "compute_lines",
        lambda *a: [
            {
                "bucket": "ALL",
                "basis": "COMMISSION",
                "total": "120000",
                "transactions": 3,
                "slab_id": None,
                "rate_pct": "15",
                "payout": "18000.00",
                "transaction_ids": [1, 2, 3],
            }
        ],
    )
    IncentivePlan.objects.filter(pk=plan.pk).update(requires_finalized_kra=False)
    statement = services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    assert statement.eligible and statement.total_amount == Decimal("23000.00")  # + 5000 bonus
    with pytest.raises(services.IncentiveNotAllowed):
        services.calculate(actor=rm_emp.user, employee_id=rm_emp.pk, year=2026, month=12)
    approved = services.approve(
        actor=admin_user, statement_id=statement.pk, version=statement.version
    )
    assert approved.status == StatementStatus.APPROVED
    paid = services.mark_paid(
        actor=admin2,
        statement_id=statement.pk,
        version=approved.version,
        paid_on=date(2026, 10, 18),
        payment_ref="NEFT-1",
    )
    assert paid.amount == Decimal("23000.00")
    with pytest.raises(services.IncentiveState):
        services.mark_paid(
            actor=admin2,
            statement_id=statement.pk,
            version=approved.version + 1,
            paid_on=date(2026, 10, 18),
            payment_ref="NEFT-2",
        )
    assert IncentivePayment.objects.count() == 1
    with pytest.raises(DatabaseError), transaction.atomic():
        IncentivePayment.objects.filter(pk=paid.pk).update(payment_ref="X")
    with pytest.raises(services.IncentiveState):  # never recalculated once paid
        services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    assert plan_dates[0] == date(2026, 12, 1)


def test_rm_sees_only_own_statements(active_plan, admin2, rm_emp, rm2_emp, client_for):
    services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    mine = client_for(rm_emp.user).get("/api/v1/incentives/statements/").json()
    other = client_for(rm2_emp.user).get("/api/v1/incentives/statements/").json()
    assert mine["count"] == 1 and other["count"] == 0
    assert (
        client_for(rm_emp.user)
        .post(
            "/api/v1/incentives/statements/calculate/",
            {"employee": rm_emp.pk, "year": 2026, "month": 12},
            format="json",
        )
        .status_code
        == 403
    )
