"""Incentive services, exercised without mocking the calculation: plans are configured through the
services, business is submitted and VERIFIED through the CRM services, and the statement lines,
minimums, eligibility gates, recalculation, approval, hold and payment rules are checked on the
real figures. Also every refusal of the plan editor (DRAFT only, figures validated, audited)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.errors import ConflictError, FieldValidationError
from apps.crm import services as crm
from apps.incentives import services
from apps.incentives.models import (
    IncentiveMinimum,
    IncentivePlan,
    IncentiveSlab,
    IncentiveStatement,
    PlanStatus,
    StatementStatus,
)
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


def _plan(admin, code="COVPLAN", **kw):
    data = {"name": "Coverage plan", "effective_from": date(2026, 1, 1), **kw}
    data.setdefault("requires_finalized_kra", False)
    return services.create_plan(actor=admin, code=code, **data)


def _verified(rm_emp, mis, client, ref, amount, commission=None):
    complete_kyc(client)
    txn = crm.submit_transaction(
        actor=rm_emp.user,
        client_id=client.pk,
        product_category="LUMPSUM_MF",
        transaction_date=TODAY,
        amount=amount,
        external_ref=ref,
    )
    txn = crm.decide_transaction(
        actor=mis, txn_id=txn.pk, version=txn.version, decision="VERIFIED", evidence_ref="RTA"
    )
    if commission is not None:
        txn = crm.record_commission(
            actor=mis, txn_id=txn.pk, version=txn.version, credited=commission
        )
    return txn


@pytest.fixture
def client_obj(assigned_lead, convert):
    from apps.clients.models import Client

    assert convert(assigned_lead()).status_code == 201
    return Client.objects.get()


# --- plans -----------------------------------------------------------------------------------


def test_create_plan_needs_a_code_and_numbers_versions_per_code(admin2, rm_emp):
    with pytest.raises(services.IncentiveNotAllowed):
        _plan(rm_emp.user)
    with pytest.raises(FieldValidationError) as missing:
        services.create_plan(actor=admin2, code="  ", name="x", effective_from=date(2026, 1, 1))
    assert "code" in missing.value.fields
    first = _plan(admin2, code=" covx ", name="")
    assert (first.code, first.version, first.name) == ("COVX", 1, "COVX")  # name defaults to code
    assert first.activation_bonus == Decimal("0") and first.status == PlanStatus.DRAFT
    second = _plan(admin2, code="COVX", activation_bonus=None)
    assert second.version == 2 and second.activation_bonus == Decimal("0")
    row = AuditLog.objects.filter(action="incentive.plan_created", entity_id=str(second.pk)).get()
    assert row.new_value == {"code": "COVX", "version": 2, "effective_from": "2026-01-01"}


def test_slabs_and_minimums_are_validated_and_only_a_draft_changes(admin2):
    plan = _plan(admin2)
    with pytest.raises(FieldValidationError) as bucket:
        services.add_slab(
            actor=admin2, plan_id=plan.pk, kpi_bucket="GOLD", min_amount=0, rate_pct=1
        )
    assert "kpi_bucket" in bucket.value.fields
    with pytest.raises(FieldValidationError) as basis:
        services.add_slab(
            actor=admin2,
            plan_id=plan.pk,
            kpi_bucket="SIP",
            min_amount=0,
            rate_pct=1,
            basis="PROFIT",
        )
    assert "basis" in basis.value.fields
    with pytest.raises(FieldValidationError):
        services.add_minimum(
            actor=admin2, plan_id=plan.pk, kpi_bucket="SIP", measure="WEIGHT", threshold=1
        )
    with pytest.raises(services.IncentiveNotFound):
        services.add_slab(actor=admin2, plan_id=999999, kpi_bucket="SIP", min_amount=0, rate_pct=1)
    slab = services.add_slab(
        actor=admin2, plan_id=plan.pk, kpi_bucket="SIP", min_amount=0, rate_pct=1
    )
    row = AuditLog.objects.get(action="incentive.slab_added", entity_id=str(plan.pk))
    assert row.new_value["max"] is None and row.new_value["bucket"] == "SIP"
    activated = services.activate_plan(actor=admin2, plan_id=plan.pk)
    assert activated.status == PlanStatus.ACTIVE and activated.activated_by == admin2
    with pytest.raises(services.IncentiveState):
        services.add_minimum(
            actor=admin2, plan_id=plan.pk, kpi_bucket="SIP", measure="COUNT", threshold=1
        )
    with pytest.raises(services.IncentiveState):
        services.update_slab(actor=admin2, slab_id=slab.pk, rate_pct="2")
    assert IncentiveSlab.objects.get(pk=slab.pk).rate_pct == Decimal("1")


def test_update_slab_validates_each_figure_and_skips_a_no_change(admin2):
    plan = _plan(admin2)
    slab = services.add_slab(
        actor=admin2,
        plan_id=plan.pk,
        kpi_bucket="SIP",
        min_amount=Decimal("100"),
        max_amount=Decimal("1000"),
        rate_pct=Decimal("5"),
    )
    with pytest.raises(services.IncentiveNotFound):
        services.update_slab(actor=admin2, slab_id=999999, rate_pct="1")
    bad = [
        ({"kpi_bucket": "GOLD"}, "kpi_bucket"),
        ({"basis": "PROFIT"}, "basis"),
        ({"min_amount": "abc"}, "min_amount"),
        ({"min_amount": "-1"}, "min_amount"),
        ({"min_amount": "Infinity"}, "min_amount"),
        ({"max_amount": "50"}, "max_amount"),  # not above the minimum
        ({"rate_pct": "100.5"}, "rate_pct"),
    ]
    for change, field in bad:
        with pytest.raises(FieldValidationError) as err:
            services.update_slab(actor=admin2, slab_id=slab.pk, **change)
        assert field in err.value.fields, change
    before = AuditLog.objects.filter(action="incentive.slab_changed").count()
    same = services.update_slab(
        actor=admin2, slab_id=slab.pk, rate_pct="5.0000", min_amount="100.00"
    )
    assert same.pk == slab.pk
    assert AuditLog.objects.filter(action="incentive.slab_changed").count() == before
    changed = services.update_slab(
        actor=admin2,
        slab_id=slab.pk,
        kpi_bucket="ALL",
        basis="COMMISSION",
        max_amount=None,
    )
    assert (changed.kpi_bucket, changed.basis, changed.max_amount) == ("ALL", "COMMISSION", None)
    row = AuditLog.objects.get(action="incentive.slab_changed")
    assert row.old_value["max"] == "1000.00" and row.new_value["max"] is None
    assert row.new_value["slab_id"] == slab.pk


def test_minimums_are_updated_and_removed_with_audit(admin2):
    plan = _plan(admin2)
    minimum = services.add_minimum(
        actor=admin2, plan_id=plan.pk, kpi_bucket="SIP", measure="AMOUNT", threshold=Decimal("10")
    )
    with pytest.raises(services.IncentiveNotFound):
        services.update_minimum(actor=admin2, minimum_id=999999, threshold="1")
    with pytest.raises(FieldValidationError) as bucket:
        services.update_minimum(actor=admin2, minimum_id=minimum.pk, kpi_bucket="GOLD")
    assert "kpi_bucket" in bucket.value.fields
    with pytest.raises(FieldValidationError) as measure:
        services.update_minimum(actor=admin2, minimum_id=minimum.pk, measure="WEIGHT")
    assert "measure" in measure.value.fields
    assert services.update_minimum(actor=admin2, minimum_id=minimum.pk, threshold="10.00").pk == (
        minimum.pk
    )
    assert not AuditLog.objects.filter(action="incentive.minimum_changed").exists()
    changed = services.update_minimum(
        actor=admin2, minimum_id=minimum.pk, kpi_bucket="LOAN", measure="COUNT", threshold="3"
    )
    assert (changed.kpi_bucket, changed.measure, changed.threshold) == (
        "LOAN",
        "COUNT",
        Decimal("3"),
    )
    row = AuditLog.objects.get(action="incentive.minimum_changed")
    assert row.old_value == {"bucket": "SIP", "measure": "AMOUNT", "threshold": "10.00"}
    with pytest.raises(services.IncentiveNotFound):
        services.delete_minimum(actor=admin2, minimum_id=999999, reason="gone")
    with pytest.raises(FieldValidationError) as reason:
        services.delete_minimum(actor=admin2, minimum_id=minimum.pk, reason=" ")
    assert "reason" in reason.value.fields
    services.delete_minimum(actor=admin2, minimum_id=minimum.pk, reason="Not in the policy")
    assert not IncentiveMinimum.objects.filter(pk=minimum.pk).exists()
    removed = AuditLog.objects.get(action="incentive.minimum_removed")
    assert removed.old_value["minimum_id"] == minimum.pk
    assert removed.new_value == {"reason": "Not in the policy"}


def test_delete_slab_needs_an_existing_slab_and_a_reason(admin2):
    plan = _plan(admin2)
    slab = services.add_slab(
        actor=admin2, plan_id=plan.pk, kpi_bucket="LOAN", min_amount=0, rate_pct=1
    )
    with pytest.raises(services.IncentiveNotFound):
        services.delete_slab(actor=admin2, slab_id=999999, reason="x")
    with pytest.raises(FieldValidationError):
        services.delete_slab(actor=admin2, slab_id=slab.pk, reason="")
    services.delete_slab(actor=admin2, slab_id=slab.pk, reason="Wrong bucket")
    assert not IncentiveSlab.objects.filter(pk=slab.pk).exists()
    row = AuditLog.objects.get(action="incentive.slab_removed")
    assert row.old_value["slab_id"] == slab.pk and row.new_value == {"reason": "Wrong bucket"}


def test_new_version_refusals(admin2):
    plan = _plan(admin2)
    with pytest.raises(services.IncentiveNotFound):
        services.new_plan_version(actor=admin2, plan_id=999999, effective_from=date(2027, 1, 1))
    with pytest.raises(FieldValidationError) as missing:
        services.new_plan_version(actor=admin2, plan_id=plan.pk, effective_from=None)
    assert "effective_from" in missing.value.fields
    with pytest.raises(services.IncentiveState):  # the DRAFT itself is still open for edits
        services.new_plan_version(actor=admin2, plan_id=plan.pk, effective_from=date(2027, 1, 1))
    assert IncentivePlan.objects.filter(code="COVPLAN").count() == 1


def test_activation_problems_name_every_gap(admin2):
    empty = _plan(admin2, code="COVEMPTY")
    assert services.activation_problems(empty) == ["The plan has no slabs and no activation bonus."]
    with pytest.raises(ConflictError) as incomplete:
        services.activate_plan(actor=admin2, plan_id=empty.pk)
    assert incomplete.value.code == "incentive_plan_incomplete"
    assert IncentivePlan.objects.get(pk=empty.pk).status == PlanStatus.DRAFT

    plan = _plan(admin2, code="COVOVER")
    for low, high in (("0", "1000"), ("500", None)):
        services.add_slab(
            actor=admin2,
            plan_id=plan.pk,
            kpi_bucket="SIP",
            min_amount=Decimal(low),
            max_amount=Decimal(high) if high else None,
            rate_pct=1,
        )
    assert services.activation_problems(plan) == ["Slabs for SIP / AMOUNT overlap."]

    live = _plan(admin2, code="COVLIVE", activation_bonus=Decimal("100"))
    services.activate_plan(actor=admin2, plan_id=live.pk)
    nxt = services.new_plan_version(actor=admin2, plan_id=live.pk, effective_from=date(2026, 6, 1))
    problems = services.activation_problems(nxt)
    assert problems[0].startswith("The plan's values are placeholders")
    assert problems[1] == (
        "Version 1 of COVLIVE is active in this period; retire it or end it first."
    )
    # an active version that ended before the new one starts is no overlap
    IncentivePlan.objects.filter(pk=live.pk).update(effective_to=date(2026, 5, 31))
    services.confirm_plan_values(actor=admin2, plan_id=nxt.pk, note="Policy ref 7")
    assert services.activation_problems(IncentivePlan.objects.get(pk=nxt.pk)) == []


def test_confirm_values_refuses_an_already_confirmed_plan(admin2):
    plan = _plan(admin2)
    with pytest.raises(services.IncentiveState) as err:
        services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="Policy")
    assert "already confirmed" in err.value.message


def test_retire_only_an_active_plan(admin2):
    with pytest.raises(services.IncentiveNotFound):
        services.retire_plan(actor=admin2, plan_id=999999)
    plan = _plan(admin2, activation_bonus=Decimal("10"))
    with pytest.raises(services.IncentiveState):
        services.retire_plan(actor=admin2, plan_id=plan.pk)
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    retired = services.retire_plan(actor=admin2, plan_id=plan.pk)
    assert IncentivePlan.objects.get(pk=plan.pk).status == retired.status == PlanStatus.RETIRED
    assert AuditLog.objects.filter(action="incentive.plan_retired", entity_id=str(plan.pk)).exists()


# --- statements from verified business --------------------------------------------------------


@pytest.fixture
def live_plan(admin2):
    plan = _plan(admin2)
    for low, high, rate in (("0", "100000", "1"), ("100000", None, "2")):
        services.add_slab(
            actor=admin2,
            plan_id=plan.pk,
            kpi_bucket="LUMPSUM",
            min_amount=Decimal(low),
            max_amount=Decimal(high) if high else None,
            rate_pct=Decimal(rate),
        )
    services.add_slab(
        actor=admin2,
        plan_id=plan.pk,
        kpi_bucket="ALL",
        basis="COMMISSION",
        min_amount=Decimal("0"),
        rate_pct=Decimal("10"),
    )
    services.add_slab(  # a bucket with no business at all: zero payout, still a line
        actor=admin2,
        plan_id=plan.pk,
        kpi_bucket="INSURANCE",
        min_amount=Decimal("1"),
        rate_pct=Decimal("5"),
    )
    services.add_minimum(
        actor=admin2,
        plan_id=plan.pk,
        kpi_bucket="LUMPSUM",
        measure="AMOUNT",
        threshold=Decimal("1000"),
    )
    services.add_minimum(
        actor=admin2, plan_id=plan.pk, kpi_bucket="ALL", measure="COUNT", threshold=Decimal("1")
    )
    return services.activate_plan(actor=admin2, plan_id=plan.pk)


def test_a_statement_is_calculated_from_verified_business_only(
    live_plan, admin2, rm_emp, mis, client_obj
):
    txn = _verified(rm_emp, mis, client_obj, "FOLIO-A", "150000", commission="1500")
    crm.submit_transaction(  # submitted, never verified: does not count
        actor=rm_emp.user,
        client_id=client_obj.pk,
        product_category="LUMPSUM_MF",
        transaction_date=TODAY,
        amount="5000",
        external_ref="FOLIO-B",
    )
    statement = services.calculate(
        actor=admin2, employee_id=rm_emp.pk, year=TODAY.year, month=TODAY.month
    )
    assert statement.eligible is True and statement.ineligible_reason == ""
    assert statement.plan_id == live_plan.pk and statement.kra_score is None
    minimums, *lines = statement.lines
    assert minimums == {
        "minimums": [
            {
                "bucket": "ALL",
                "measure": "COUNT",
                "threshold": "1.00",
                "value": "1",
                "met": True,
                "message": "",
            },
            {
                "bucket": "LUMPSUM",
                "measure": "AMOUNT",
                "threshold": "1000.00",
                "value": "150000.00",
                "met": True,
                "message": "",
            },
        ]
    }
    by_key = {(line["bucket"], line["basis"]): line for line in lines}
    assert set(by_key) == {("ALL", "COMMISSION"), ("INSURANCE", "AMOUNT"), ("LUMPSUM", "AMOUNT")}
    commission = by_key[("ALL", "COMMISSION")]
    assert (commission["total"], commission["rate_pct"], commission["payout"]) == (
        "1500.00",
        "10.0000",
        "150.00",
    )
    lumpsum = by_key[("LUMPSUM", "AMOUNT")]
    assert lumpsum["total"] == "150000.00" and lumpsum["payout"] == "3000.00"
    assert lumpsum["transaction_ids"] == [txn.pk] and lumpsum["transactions"] == 1
    insurance = by_key[("INSURANCE", "AMOUNT")]
    assert insurance["total"] == "0" and insurance["slab_id"] is None
    assert insurance["payout"] == "0" and insurance["rate_pct"] is None
    assert statement.total_amount == Decimal("3150.00")
    row = AuditLog.objects.get(action="incentive.calculated", entity_id=str(statement.pk))
    assert row.new_value["eligible"] is True and row.new_value["total"] == "3150.00"

    # recalculation updates the same statement (version + 1) until it is approved
    again = services.calculate(
        actor=admin2, employee_id=rm_emp.pk, year=TODAY.year, month=TODAY.month
    )
    assert again.pk == statement.pk and again.version == statement.version + 1
    assert IncentiveStatement.objects.count() == 1


def test_unmet_minimums_and_the_kra_gate_make_a_statement_ineligible(admin2, rm_emp):
    plan = _plan(admin2, min_kra_score=Decimal("6"), activation_bonus=Decimal("500"))
    services.add_minimum(
        actor=admin2, plan_id=plan.pk, kpi_bucket="SIP", measure="AMOUNT", threshold=Decimal("10")
    )
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    statement = services.calculate(
        actor=admin2, employee_id=rm_emp.pk, year=TODAY.year, month=TODAY.month
    )
    assert statement.eligible is False and statement.total_amount == Decimal("0")
    assert statement.ineligible_reason == (
        "KRA score None is below the plan gate 6.00. SIP minimum not met (0 < 10.00)."
    )
    assert statement.lines == [
        {
            "minimums": [
                {
                    "bucket": "SIP",
                    "measure": "AMOUNT",
                    "threshold": "10.00",
                    "value": "0",
                    "met": False,
                    "message": "SIP minimum not met (0 < 10.00).",
                }
            ]
        }
    ]  # no payout line, not even the bonus
    with pytest.raises(services.IncentiveState) as err:
        services.approve(actor=admin2, statement_id=statement.pk, version=statement.version)
    assert "ineligible" in err.value.message


def test_an_eligible_bonus_only_plan_pays_the_bonus(admin2, rm_emp):
    plan = _plan(admin2, activation_bonus=Decimal("750"))
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    statement = services.calculate(
        actor=admin2, employee_id=rm_emp.pk, year=TODAY.year, month=TODAY.month
    )
    assert statement.eligible and statement.total_amount == Decimal("750.00")
    assert statement.lines == [
        {
            "bucket": "BONUS",
            "basis": "ACTIVATION_BONUS",
            "total": None,
            "transactions": 0,
            "slab_id": None,
            "rate_pct": None,
            "payout": "750.00",
            "transaction_ids": [],
        }
    ]


def test_calculate_refuses_an_unknown_employee_and_non_approvers(admin2, rm_emp):
    with pytest.raises(services.IncentiveNotFound):
        services.calculate(actor=admin2, employee_id=999999, year=2026, month=12)
    with pytest.raises(services.IncentiveNotAllowed):
        services.calculate(actor=rm_emp.user, employee_id=rm_emp.pk, year=2026, month=12)


@pytest.fixture
def statement(admin2, rm_emp):
    plan = _plan(admin2, activation_bonus=Decimal("750"))
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    return services.calculate(
        actor=admin2, employee_id=rm_emp.pk, year=TODAY.year, month=TODAY.month
    )


def test_approve_and_pay_refusals(statement, admin2, admin_user, rm_emp):
    with pytest.raises(services.IncentiveNotFound):
        services.approve(actor=admin2, statement_id=999999, version=1)
    with pytest.raises(ConflictError) as stale:
        services.approve(actor=admin2, statement_id=statement.pk, version=statement.version + 3)
    assert stale.value.code == "version_conflict"
    approved = services.approve(actor=admin2, statement_id=statement.pk, version=statement.version)
    with pytest.raises(services.IncentiveState):  # approved once
        services.approve(actor=admin_user, statement_id=approved.pk, version=approved.version)
    with pytest.raises(FieldValidationError) as ref:
        services.mark_paid(
            actor=admin_user,
            statement_id=approved.pk,
            version=approved.version,
            paid_on=TODAY,
            payment_ref="  ",
        )
    assert "payment_ref" in ref.value.fields
    with pytest.raises(FieldValidationError) as future:
        services.mark_paid(
            actor=admin_user,
            statement_id=approved.pk,
            version=approved.version,
            paid_on=TODAY + timedelta(days=1),
            payment_ref="NEFT-9",
        )
    assert "paid_on" in future.value.fields
    with pytest.raises(services.IncentiveNotAllowed):
        services.mark_paid(
            actor=rm_emp.user,
            statement_id=approved.pk,
            version=approved.version,
            paid_on=TODAY,
            payment_ref="NEFT-9",
        )
    assert IncentiveStatement.objects.get(pk=statement.pk).status == StatementStatus.APPROVED


def test_nobody_approves_holds_or_pays_their_own_incentive(make_user, client_for, admin2):
    from apps.accounts import roles
    from apps.org.tests.factories import EmployeeFactory

    boss = make_user(roles.ADMIN, roles.BOSS, email="boss-self@example.com")
    emp = EmployeeFactory(user=boss, email=boss.email, full_name="Bina Boss")
    plan = _plan(admin2, activation_bonus=Decimal("100"))
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    mine = services.calculate(actor=admin2, employee_id=emp.pk, year=TODAY.year, month=TODAY.month)
    with pytest.raises(services.IncentiveNotAllowed):
        services.calculate(actor=boss, employee_id=emp.pk, year=TODAY.year, month=TODAY.month)
    with pytest.raises(services.IncentiveNotAllowed) as approve:
        services.approve(actor=boss, statement_id=mine.pk, version=mine.version)
    assert "own incentive" in approve.value.message
    with pytest.raises(services.IncentiveNotAllowed):
        services.hold(actor=boss, statement_id=mine.pk, version=mine.version, reason="Mine")
    approved = services.approve(actor=admin2, statement_id=mine.pk, version=mine.version)
    with pytest.raises(services.IncentiveNotAllowed) as pay:
        services.mark_paid(
            actor=boss,
            statement_id=approved.pk,
            version=approved.version,
            paid_on=TODAY,
            payment_ref="NEFT-1",
        )
    assert "own incentive" in pay.value.message


def test_a_paid_statement_is_never_held(statement, admin2, admin_user):
    approved = services.approve(actor=admin2, statement_id=statement.pk, version=statement.version)
    services.mark_paid(
        actor=admin_user,
        statement_id=approved.pk,
        version=approved.version,
        paid_on=TODAY,
        payment_ref="NEFT-77",
    )
    paid = IncentiveStatement.objects.get(pk=statement.pk)
    assert paid.status == StatementStatus.PAID
    with pytest.raises(services.IncentiveState):
        services.hold(actor=admin2, statement_id=paid.pk, version=paid.version, reason="Late")
    row = AuditLog.objects.get(action="incentive.paid", entity_id=str(paid.pk))
    assert row.new_value["payment_ref"] == "NEFT-77" and row.new_value["amount"] == "750.00"


def test_a_plan_that_requires_a_finalized_kra_month_waits_for_it(admin2, rm_emp):
    import calendar

    from apps.performance.models import MonthlyPerformance, PerformanceStatus

    plan = _plan(admin2, requires_finalized_kra=True, activation_bonus=Decimal("100"))
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    waiting = services.calculate(
        actor=admin2, employee_id=rm_emp.pk, year=TODAY.year, month=TODAY.month
    )
    assert waiting.eligible is False and waiting.total_amount == Decimal("0")
    assert waiting.ineligible_reason == (
        "The KRA month is not finalized (manager verification pending)."
    )
    MonthlyPerformance.objects.create(
        employee=rm_emp,
        year=TODAY.year,
        month=TODAY.month,
        period_start=TODAY.replace(day=1),
        period_end=TODAY.replace(day=calendar.monthrange(TODAY.year, TODAY.month)[1]),
        status=PerformanceStatus.FINALIZED,
    )
    ready = services.calculate(
        actor=admin2, employee_id=rm_emp.pk, year=TODAY.year, month=TODAY.month
    )
    assert ready.pk == waiting.pk and ready.eligible is True
    assert ready.total_amount == Decimal("100.00") and ready.ineligible_reason == ""


def test_confirming_values_needs_a_note(admin2):
    plan = IncentivePlan.objects.get(code="RM_INCENTIVE", version=1)
    with pytest.raises(FieldValidationError) as err:
        services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="  ")
    assert "note" in err.value.fields
    assert IncentivePlan.objects.get(pk=plan.pk).has_placeholder_values is True
