"""I-05 (18 Oct, round 2): the Admin editor for a DRAFT incentive plan's figures, and versioning.

- PATCH / DELETE /api/v1/incentives/slabs/<id>/ and /api/v1/incentives/minimums/<id>/
  (Admin only; DRAFT plans only; a removal needs a reason; every change audited old -> new).
- Figures an Admin had confirmed are re-opened by any change: the plan cannot be activated until
  an Admin confirms them again (no plan goes live with figures nobody confirmed).
- POST /api/v1/incentives/plans/<id>/new-version/ copies any version into a new DRAFT version;
  the source is untouched.
- Database trigger (migration 0003): an ACTIVE / RETIRED plan's slabs and minimums are frozen
  even against direct SQL.
No figure is chosen here: the tests edit and then put back the seeded policy values."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.incentives import services
from apps.incentives.models import IncentiveMinimum, IncentivePlan, IncentiveSlab

pytestmark = pytest.mark.django_db
SLAB = "/api/v1/incentives/slabs/{}/"
MINIMUM = "/api/v1/incentives/minimums/{}/"


@pytest.fixture
def plan():
    return IncentivePlan.objects.get(code="RM_INCENTIVE", version=1)


def _slab(plan, minimum):
    return plan.slabs.get(min_amount=Decimal(minimum))


def test_an_admin_edits_a_draft_slab_and_the_change_is_audited(plan, admin2, client_for):
    slab = _slab(plan, "100000")
    r = client_for(admin2).patch(SLAB.format(slab.pk), {"rate_pct": "16"}, format="json")
    assert r.status_code == 200, r.content
    slab.refresh_from_db()
    assert slab.rate_pct == Decimal("16") and slab.min_amount == Decimal("100000")
    row = AuditLog.objects.get(action="incentive.slab_changed")
    assert row.old_value["rate_pct"] == "15.0000" and row.new_value["rate_pct"] == "16.0000"
    # Put the seeded policy figure back (nothing is decided here).
    client_for(admin2).patch(SLAB.format(slab.pk), {"rate_pct": "15"}, format="json")
    slab.refresh_from_db()
    assert slab.rate_pct == Decimal("15")


def test_invalid_slab_figures_are_refused(plan, admin2, client_for):
    slab = _slab(plan, "50000")
    c = client_for(admin2)
    assert (
        c.patch(SLAB.format(slab.pk), {"max_amount": "40000"}, format="json").status_code == 400
    )  # below the minimum
    assert c.patch(SLAB.format(slab.pk), {"rate_pct": "101"}, format="json").status_code == 400
    assert c.patch(SLAB.format(slab.pk), {"kpi_bucket": "GOLD"}, format="json").status_code == 400
    slab.refresh_from_db()
    assert (slab.max_amount, slab.rate_pct) == (Decimal("100000"), Decimal("10"))


def test_minimums_are_edited_and_removed_with_a_reason(plan, admin2, client_for):
    loan = plan.minimums.get(kpi_bucket="LOAN")
    c = client_for(admin2)
    changed = c.patch(MINIMUM.format(loan.pk), {"threshold": "3500000"}, format="json")
    assert changed.status_code == 200, changed.content
    assert AuditLog.objects.filter(action="incentive.minimum_changed").count() == 1
    no_reason = c.delete(MINIMUM.format(loan.pk), {"reason": ""}, format="json")
    assert no_reason.status_code == 400
    removed = c.delete(
        MINIMUM.format(loan.pk), {"reason": "Loan minimum under review"}, format="json"
    )
    assert removed.status_code == 200
    assert not IncentiveMinimum.objects.filter(pk=loan.pk).exists()
    row = AuditLog.objects.get(action="incentive.minimum_removed")
    assert row.old_value["threshold"] == "3500000.00"
    assert row.new_value["reason"] == "Loan minimum under review"


def test_only_an_admin_edits_figures(plan, admin2, rm_emp, make_user, client_for):
    slab = _slab(plan, "50000")
    hr = make_user(roles.HR, email="hr.figures@example.com")  # HR does not configure incentives
    for user in (hr, rm_emp.user):
        c = client_for(user)
        assert c.patch(SLAB.format(slab.pk), {"rate_pct": "11"}, format="json").status_code == 403
        assert c.delete(SLAB.format(slab.pk), {"reason": "x"}, format="json").status_code == 403
    slab.refresh_from_db()
    assert slab.rate_pct == Decimal("10")
    changed = client_for(admin2).patch(SLAB.format(slab.pk), {"rate_pct": "11"}, format="json")
    assert changed.status_code == 200


def test_a_change_after_confirmation_requires_confirming_again(plan, admin2):
    services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="Policy v3 s9 approved")
    plan.refresh_from_db()
    assert plan.has_placeholder_values is False
    services.update_slab(actor=admin2, slab_id=_slab(plan, "200000").pk, rate_pct="21")
    plan.refresh_from_db()
    assert plan.has_placeholder_values is True
    assert AuditLog.objects.filter(action="incentive.plan_values_reopened").count() == 1
    with pytest.raises(Exception) as refused:
        services.activate_plan(actor=admin2, plan_id=plan.pk)
    assert "placeholders" in str(refused.value)
    services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="21% top slab approved")
    assert services.activate_plan(actor=admin2, plan_id=plan.pk).status == "ACTIVE"


def test_an_active_plans_figures_are_frozen_in_the_service_and_the_database(plan, admin2):
    services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="approved for the test")
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    slab = _slab(plan, "50000")
    with pytest.raises(services.IncentiveState):
        services.update_slab(actor=admin2, slab_id=slab.pk, rate_pct="12")
    with pytest.raises(services.IncentiveState):
        services.delete_minimum(actor=admin2, minimum_id=plan.minimums.first().pk, reason="x")
    for sql in (
        "UPDATE incentives_slab SET rate_pct = 99 WHERE id = %s",
        "DELETE FROM incentives_slab WHERE id = %s",
    ):
        with pytest.raises(DatabaseError) as exc, transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql, [slab.pk])
        assert "frozen" in str(exc.value)
    with pytest.raises(DatabaseError), transaction.atomic():
        IncentiveSlab.objects.create(
            plan=plan, kpi_bucket="ALL", basis="COMMISSION", min_amount=1, rate_pct=1
        )
    slab.refresh_from_db()
    assert slab.rate_pct == Decimal("10")


def test_a_new_version_copies_the_figures_and_leaves_the_source_alone(plan, admin2, client_for):
    services.confirm_plan_values(actor=admin2, plan_id=plan.pk, note="approved for the test")
    services.activate_plan(actor=admin2, plan_id=plan.pk)
    r = client_for(admin2).post(
        f"/api/v1/incentives/plans/{plan.pk}/new-version/",
        {"effective_from": "2027-04-01"},
        format="json",
    )
    assert r.status_code == 201, r.content
    copy = IncentivePlan.objects.get(pk=r.json()["id"])
    assert (copy.code, copy.version, copy.status) == ("RM_INCENTIVE", 2, "DRAFT")
    assert copy.has_placeholder_values is True and copy.effective_from == date(2027, 4, 1)

    def figures(p):
        return sorted(
            (s.kpi_bucket, s.basis, s.min_amount, s.max_amount, s.rate_pct) for s in p.slabs.all()
        )

    assert figures(copy) == figures(plan)
    assert copy.minimums.count() == plan.minimums.count()
    services.update_slab(actor=admin2, slab_id=copy.slabs.get(min_amount=50000).pk, rate_pct="9")
    assert _slab(plan, "50000").rate_pct == Decimal("10")  # source untouched
    again = client_for(admin2).post(
        f"/api/v1/incentives/plans/{plan.pk}/new-version/",
        {"effective_from": "2027-05-01"},
        format="json",
    )
    assert again.status_code == 409  # one DRAFT at a time
    assert AuditLog.objects.filter(action="incentive.plan_versioned").count() == 1
