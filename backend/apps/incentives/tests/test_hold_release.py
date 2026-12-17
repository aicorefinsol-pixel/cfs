"""I-03 (18 Oct, round 2): backend tests for incentive HOLD and RELEASE (incentives/services.hold
and POST /api/v1/incentives/statements/<id>/hold/). A hold needs a reason, is audited, bumps the
version and blocks approval and payment; holding an APPROVED statement withdraws the approval,
so it must be approved again after release; nobody holds their own incentive; a paid statement
is never held. (The compliance-hold AUTOMATION stays a business decision, M-5: not built.)"""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import ConflictError, FieldValidationError
from apps.incentives import services
from apps.incentives.models import IncentivePlan, StatementStatus
from apps.org.tests.factories import EmployeeFactory

from .test_incentives import active_plan  # noqa: F401  (activates the confirmed DRAFT plan)

pytestmark = pytest.mark.django_db
HOLD = "/api/v1/incentives/statements/{}/hold/"


@pytest.fixture
def eligible(active_plan, monkeypatch):  # noqa: F811
    """Eligible statements without building a whole verified month (as test_incentives does)."""
    monkeypatch.setattr(services, "check_minimums", lambda *a: [])
    monkeypatch.setattr(
        services,
        "compute_lines",
        lambda *a: [
            {
                "bucket": "ALL",
                "basis": "COMMISSION",
                "total": "60000",
                "transactions": 1,
                "slab_id": None,
                "rate_pct": "10",
                "payout": "6000.00",
                "transaction_ids": [1],
            }
        ],
    )
    IncentivePlan.objects.filter(pk=active_plan.pk).update(requires_finalized_kra=False)
    return active_plan


@pytest.fixture
def calculated(eligible, admin2, rm_emp):
    statement = services.calculate(actor=admin2, employee_id=rm_emp.pk, year=2026, month=12)
    assert statement.status == StatementStatus.CALCULATED and statement.eligible
    return statement


def test_hold_needs_a_reason_and_is_audited(calculated, admin_user):
    with pytest.raises(FieldValidationError) as missing:
        services.hold(
            actor=admin_user, statement_id=calculated.pk, version=calculated.version, reason="  "
        )
    assert "reason" in missing.value.fields
    held = services.hold(
        actor=admin_user,
        statement_id=calculated.pk,
        version=calculated.version,
        reason="Client complaint under review",
    )
    assert held.status == StatementStatus.ON_HOLD
    assert held.hold_reason == "Client complaint under review"
    assert held.version == calculated.version + 1
    row = AuditLog.objects.get(action="incentive.held")
    assert row.actor_user == admin_user and row.new_value["status"] == StatementStatus.ON_HOLD


def test_a_held_statement_cannot_be_approved_or_paid(calculated, admin_user, admin2):
    held = services.hold(
        actor=admin_user,
        statement_id=calculated.pk,
        version=calculated.version,
        reason="Suitability check open",
    )
    with pytest.raises(services.IncentiveState):
        services.approve(actor=admin2, statement_id=held.pk, version=held.version)
    with pytest.raises(services.IncentiveState):
        services.mark_paid(
            actor=admin2,
            statement_id=held.pk,
            version=held.version,
            paid_on=date(2026, 10, 18),
            payment_ref="NEFT-1",
        )


def test_holding_an_approved_statement_withdraws_the_approval(calculated, admin_user, admin2):
    approved = services.approve(
        actor=admin_user, statement_id=calculated.pk, version=calculated.version
    )
    assert approved.status == StatementStatus.APPROVED and approved.approved_by == admin_user
    held = services.hold(
        actor=admin2,
        statement_id=approved.pk,
        version=approved.version,
        reason="Documentation check failed",
    )
    assert held.status == StatementStatus.ON_HOLD
    assert held.approved_by is None and held.approved_at is None
    released = services.hold(actor=admin2, statement_id=held.pk, version=held.version, release=True)
    assert released.status == StatementStatus.CALCULATED  # must be approved again
    assert released.hold_reason == ""
    assert AuditLog.objects.filter(action="incentive.released").count() == 1
    with pytest.raises(services.IncentiveState):  # not payable until re-approved
        services.mark_paid(
            actor=admin2,
            statement_id=released.pk,
            version=released.version,
            paid_on=date(2026, 10, 18),
            payment_ref="NEFT-1",
        )
    again = services.approve(actor=admin_user, statement_id=released.pk, version=released.version)
    paid = services.mark_paid(
        actor=admin2,
        statement_id=again.pk,
        version=again.version,
        paid_on=date(2026, 10, 18),
        payment_ref="NEFT-1",
    )
    assert paid.amount == Decimal("11000.00")  # 6,000 + the 5,000 activation bonus


def test_release_only_from_hold_and_stale_versions_are_refused(calculated, admin_user):
    with pytest.raises(services.IncentiveState):
        services.hold(
            actor=admin_user, statement_id=calculated.pk, version=calculated.version, release=True
        )
    with pytest.raises(ConflictError):
        services.hold(
            actor=admin_user,
            statement_id=calculated.pk,
            version=calculated.version + 7,
            reason="Stale",
        )


def test_a_paid_statement_is_never_held(calculated, admin_user, admin2):
    approved = services.approve(
        actor=admin_user, statement_id=calculated.pk, version=calculated.version
    )
    services.mark_paid(
        actor=admin2,
        statement_id=approved.pk,
        version=approved.version,
        paid_on=date(2026, 10, 18),
        payment_ref="NEFT-9",
    )
    approved.refresh_from_db()
    with pytest.raises(services.IncentiveState):
        services.hold(
            actor=admin2, statement_id=approved.pk, version=approved.version, reason="Too late"
        )


def test_nobody_holds_their_own_incentive(eligible, admin2, make_user):
    admin_rm = make_user(roles.ADMIN, email="admin-with-incentive@example.com")
    employee = EmployeeFactory(user=admin_rm, full_name="Admin With Incentive")
    statement = services.calculate(actor=admin2, employee_id=employee.pk, year=2026, month=12)
    with pytest.raises(services.IncentiveNotAllowed):
        services.hold(
            actor=admin_rm, statement_id=statement.pk, version=statement.version, reason="Self"
        )


def test_the_hold_api_is_permission_checked(calculated, admin_user, rm_emp, client_for):
    rm = client_for(rm_emp.user)
    refused = rm.post(
        HOLD.format(calculated.pk), {"version": calculated.version, "reason": "x"}, format="json"
    )
    assert refused.status_code == 403
    admin = client_for(admin_user)
    held = admin.post(
        HOLD.format(calculated.pk),
        {"version": calculated.version, "reason": "Complaint upheld"},
        format="json",
    )
    assert held.status_code == 200, held.content
    assert held.json()["status"] == "ON_HOLD" and held.json()["hold_reason"] == "Complaint upheld"
    released = admin.post(
        HOLD.format(calculated.pk),
        {"version": held.json()["version"], "release": True},
        format="json",
    )
    assert released.status_code == 200 and released.json()["status"] == "CALCULATED"
