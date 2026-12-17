# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""Release A: ending an approved employee target override is a REQUEST that a different approver
decides (performance 0017 / 0018). Real users, services, API and PostgreSQL triggers - never a
mock. Covers: permissions and the HR-department Boss-only rule, requester / employee separation,
mandatory reason, note and withdrawal reason, the lifecycle, the reviewed-month protection, the
final-approver identity, plan-version binding, overlap protection, the direct-SQL guards,
audited refusals (API and service) and the retired /end/ route. Synthetic data only."""

import importlib
import json
from datetime import date

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import Group
from django.db import IntegrityError, connection, transaction

from apps.accounts import roles
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core.errors import ConflictError, FieldValidationError
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.performance import config_services as svc
from apps.performance import kra_engine
from apps.performance.models import (
    KPI,
    AppendOnly,
    EmployeeTargetOverride,
    KPIWeightVersion,
    TargetOverrideEndRequest,
)
from apps.performance.self_review import SelfReviewForbidden
from apps.performance.tests.hr_authority_support import reread, strip_hr_authority
from apps.performance.tests.test_kra_target_governance import _calc, _joined, _propose
from apps.performance.tests.test_rm_plan_end_to_end import (
    _activate_rm_plan,
    _end_override,
    at,
    people,
)

pytestmark = pytest.mark.django_db

M0018 = importlib.import_module(
    "apps.performance.migrations.0018_target_override_end_request_guards"
)
OVERRIDE = "performance_target_override"
REQUEST = "performance_target_override_end_request"
LAST_DAY = date(2026, 12, 15)
BASE = "/api/v1/performance"


# --- helpers ----------------------------------------------------------------------------------


def sql(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def ddl(statement):
    """DDL inside the test transaction (settle deferred foreign-key checks first)."""
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql(statement)
    sql("SET CONSTRAINTS ALL DEFERRED")


def refused(statement, params=(), fragment=None):
    with pytest.raises(IntegrityError) as excinfo, transaction.atomic():
        sql(statement, params)
    if fragment:
        assert fragment in str(excinfo.value)


def allowed(statement, params=()):
    with transaction.atomic():
        return sql(statement, params)


@pytest.fixture
def admin2(make_user):
    return make_user(roles.ADMIN, email="rel-a-admin2@example.com")


@pytest.fixture
def boss2(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="rel-a-boss2@example.com")


@pytest.fixture
def approved(people):
    """An APPROVED open-ended R08 override for the RM: proposed by HR, approved by Boss."""
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people)
        row = svc.decide_target_override(
            actor=people["boss"], override=row, decision="APPROVED", note="Agreed"
        )
    return row


def request_end(people, row, *, last_day=LAST_DAY, reason="Ramp-up is over", actor=None):
    with at(2026, 11, 21, 10, 0):
        return svc.request_target_override_end(
            actor=actor or people["hr"], override=row, last_day=last_day, reason=reason
        )


def decide_end(actor, end_request, decision="APPROVED", note="Agreed"):
    with at(2026, 11, 22, 10, 0):
        return svc.decide_target_override_end(
            actor=actor, end_request=end_request, decision=decision, note=note
        )


def fresh(model, pk, *related):
    qs = model.objects.all()
    return (qs.select_related(*related) if related else qs).get(pk=pk)


def refusals(**filters):
    return AuditLog.objects.filter(action="performance.config.target_override_refused", **filters)


def audits(action, **filters):
    return AuditLog.objects.filter(action=f"performance.config.{action}", **filters)


# --- requesting the ending --------------------------------------------------------------------


def test_hr_requests_the_ending_and_nothing_changes_until_it_is_decided(people, approved):
    request = request_end(people, approved, reason="  Ramp-up is over  ")
    assert (request.status, request.requested_by_id, request.last_day) == (
        "PROPOSED",
        people["hr"].pk,
        LAST_DAY,
    )
    assert request.reason == "Ramp-up is over"  # stripped, stored on the request row
    row = fresh(EmployeeTargetOverride, approved.pk)
    assert row.effective_to is None and row.ended_by_id is None and row.ended_at is None
    (event,) = audits("target_override_end_requested")
    assert event.actor_user_id == people["hr"].pk
    assert event.new_value["reason"] == "Ramp-up is over" and event.new_value["last_day"] == (
        "2026-12-15"
    )


def test_the_old_direct_ending_service_is_retired_and_changes_nothing(people, approved):
    with pytest.raises(svc.TargetOverrideEndRetired):
        svc.end_target_override(actor=people["hr"], override=approved, last_day=LAST_DAY)
    assert fresh(EmployeeTargetOverride, approved.pk).ended_at is None


def test_only_a_configuration_user_may_request_and_the_refusal_is_audited(people, approved):
    for actor in (people["rm"].user, None):
        with pytest.raises(svc.OverrideEndForbidden):
            svc.request_target_override_end(
                actor=actor, override=approved, last_day=LAST_DAY, reason="Because"
            )
    assert not TargetOverrideEndRequest.objects.exists()
    rows = refusals(new_value__reason="missing_configure_permission")
    assert rows.count() == 2
    assert rows.filter(actor_user=people["rm"].user).count() == 1
    assert rows.first().new_value["target_override_id"] == approved.pk


def test_the_employee_cannot_request_the_ending_of_their_own_override(people, approved):
    group = Group.objects.get(name=roles.ADMIN)
    people["rm"].user.groups.add(group)
    actor = User.objects.get(pk=people["rm"].user.pk)  # fresh permission cache
    with pytest.raises(SelfReviewForbidden):
        svc.request_target_override_end(
            actor=actor, override=approved, last_day=LAST_DAY, reason="Mine"
        )
    assert not TargetOverrideEndRequest.objects.exists()


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_the_ending_reason_is_mandatory(people, approved, reason):
    with pytest.raises(FieldValidationError) as excinfo:
        request_end(people, approved, reason=reason)
    assert "reason" in excinfo.value.fields
    assert not TargetOverrideEndRequest.objects.exists()


def test_an_oversized_reason_is_rejected_not_truncated(people, approved):
    with pytest.raises(FieldValidationError):
        request_end(people, approved, reason="x" * 1001)
    request = request_end(people, approved, reason="y" * 1000)
    assert len(request.reason) == 1000 and request.reason == "y" * 1000


def test_the_last_day_rules(people, approved):
    with pytest.raises(FieldValidationError):
        request_end(people, approved, last_day=date(2026, 11, 30))  # before it starts
    with pytest.raises(FieldValidationError):
        request_end(people, approved, last_day=None)
    with at(2026, 11, 20, 10, 0):
        bounded = svc.decide_target_override(
            actor=people["boss"],
            decision="APPROVED",
            note="Agreed",
            override=_propose(
                people,
                kpi="RM_R01",
                start=date(2026, 12, 1),
                end=date(2026, 12, 31),
                value="100000",
            ),
        )
    with pytest.raises(ConflictError):  # not before the end
        request_end(people, bounded, last_day=date(2026, 12, 31))
    assert request_end(people, bounded, last_day=date(2026, 12, 30)).status == "PROPOSED"


def test_only_an_approved_not_yet_ended_override_can_be_requested(people, approved):
    with at(2026, 11, 20, 10, 0):
        proposed = _propose(people, kpi="RM_R01", value="100000")
    with pytest.raises(ConflictError):
        request_end(people, proposed)
    ended = _end_override(people, approved, LAST_DAY)
    with pytest.raises(ConflictError):
        request_end(people, ended, last_day=date(2026, 12, 10))


def test_one_pending_request_per_override(people, approved):
    request_end(people, approved)
    with pytest.raises(ConflictError):
        request_end(people, approved, last_day=date(2026, 12, 20))
    assert TargetOverrideEndRequest.objects.count() == 1


# --- deciding the ending ----------------------------------------------------------------------


def test_a_different_approver_approves_and_ends_the_override_as_final_approver(
    people, approved, admin2
):
    request = request_end(people, approved)
    decided = decide_end(admin2, request)
    assert (decided.status, decided.decided_by_id, decided.decision_note) == (
        "APPROVED",
        admin2.pk,
        "Agreed",
    )
    row = fresh(EmployeeTargetOverride, approved.pk)
    assert row.effective_to == LAST_DAY
    assert row.ended_by_id == admin2.pk  # the final approver ...
    assert decided.requested_by_id == people["hr"].pk  # ... the requester is kept separately
    assert row.ended_at == decided.decided_at  # the approval timestamp
    rm, r08 = people["rm"], KPI.objects.get(code="RM_R08")
    assert kra_engine.target_override_for(rm, r08.pk, date(2026, 12, 31)) is None
    assert kra_engine.target_override_for(rm, r08.pk, date(2026, 12, 10)) == row
    (ended,) = audits("target_override_ended")
    assert ended.new_value["end_request_id"] == request.pk
    assert ended.context["actor_email"] == admin2.email
    assert audits("target_override_end_approved").count() == 1


def test_a_rejection_leaves_the_override_unchanged_and_allows_a_new_request(
    people, approved, admin2
):
    request = request_end(people, approved)
    rejected = decide_end(admin2, request, decision="REJECTED", note="Still needed")
    assert (rejected.status, rejected.decided_by_id) == ("REJECTED", admin2.pk)
    row = fresh(EmployeeTargetOverride, approved.pk)
    assert row.effective_to is None and row.ended_by_id is None and row.ended_at is None
    assert request_end(people, approved, last_day=date(2026, 12, 20)).status == "PROPOSED"
    assert TargetOverrideEndRequest.objects.count() == 2  # history is kept


@pytest.mark.parametrize("note", ["", "   "])
def test_the_decision_note_is_mandatory(people, approved, admin2, note):
    request = request_end(people, approved)
    with pytest.raises(FieldValidationError) as excinfo:
        decide_end(admin2, request, note=note)
    assert "note" in excinfo.value.fields
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"


def test_an_oversized_note_and_an_unknown_decision_are_rejected(people, approved, admin2):
    request = request_end(people, approved)
    with pytest.raises(FieldValidationError):
        decide_end(admin2, request, note="n" * 1001)
    with pytest.raises(FieldValidationError):
        decide_end(admin2, request, decision="MAYBE")
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"


def test_the_requester_cannot_decide_their_own_request_and_the_refusal_survives(people, approved):
    request = request_end(people, approved, actor=people["boss"])  # Boss may request and decide
    with pytest.raises(svc.OverrideDecisionForbidden):
        decide_end(people["boss"], request)
    after = fresh(TargetOverrideEndRequest, request.pk)
    assert after.status == "PROPOSED" and after.decided_by_id is None
    assert fresh(EmployeeTargetOverride, approved.pk).ended_at is None
    rows = refusals(actor_user=people["boss"], new_value__reason="requester_cannot_decide")
    assert rows.count() == 1  # written AFTER the rollback, once
    assert rows.first().new_value["end_request_id"] == request.pk


def test_a_user_without_the_approval_permission_cannot_decide_and_is_audited(people, approved):
    request = request_end(people, approved)
    with pytest.raises(svc.OverrideDecisionForbidden):
        decide_end(people["hr"], request)
    rows = refusals(actor_user=people["hr"], new_value__reason="missing_approval_permission")
    assert rows.count() == 1
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"


def test_the_employee_cannot_decide_the_ending_of_their_own_override(people, approved):
    request = request_end(people, approved)
    people["rm"].user.groups.add(Group.objects.get(name=roles.ADMIN))
    actor = User.objects.get(pk=people["rm"].user.pk)
    with pytest.raises(SelfReviewForbidden):
        decide_end(actor, request)
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"


def test_hr_department_requests_need_hr_authority_and_an_independent_admin_decides(
    people, approved, admin2
):
    Employee.objects.filter(pk=people["rm"].pk).update(department=Department.objects.get(code="HR"))
    override = fresh(EmployeeTargetOverride, approved.pk, "employee")
    strip_hr_authority()  # accounts 0030 gave HR the authority; this pins the refusal without it
    people = {**people, "hr": reread(people["hr"])}
    with pytest.raises(svc.HrPlanBossOnly):
        request_end(people, override)  # HR without the HR grants is not enough
    request = request_end(people, override, actor=people["boss"])
    request = fresh(TargetOverrideEndRequest, request.pk, "override", "override__employee")
    # an independent Admin approves; this gives no authority over HR employees' KRA months
    assert decide_end(admin2, request).status == "APPROVED"
    assert not admin2.has_perm("performance.review_hr_performance")


def test_repeated_and_conflicting_decisions_are_rejected_safely(people, approved, admin2, boss2):
    first = request_end(people, approved)
    decide_end(admin2, first)
    with pytest.raises(ConflictError):
        decide_end(boss2, first)  # decided already
    with pytest.raises(ConflictError):
        decide_end(boss2, first, decision="REJECTED")
    with pytest.raises(ConflictError):
        svc.withdraw_target_override_end(actor=people["hr"], end_request=first, reason="Late")
    assert fresh(TargetOverrideEndRequest, first.pk).status == "APPROVED"
    assert fresh(EmployeeTargetOverride, approved.pk).ended_by_id == admin2.pk


# --- withdrawal -------------------------------------------------------------------------------


def test_the_requester_withdraws_a_pending_request_and_the_record_is_kept(people, approved):
    request = request_end(people, approved)
    with at(2026, 11, 23, 10, 0):
        withdrawn = svc.withdraw_target_override_end(
            actor=people["hr"], end_request=request, reason="Raised by mistake"
        )
    assert withdrawn.status == "WITHDRAWN"
    assert (withdrawn.withdrawn_by_id, withdrawn.withdrawal_reason) == (
        people["hr"].pk,
        "Raised by mistake",
    )
    assert withdrawn.withdrawn_at is not None and withdrawn.decided_by_id is None
    assert fresh(EmployeeTargetOverride, approved.pk).ended_at is None
    assert TargetOverrideEndRequest.objects.filter(pk=request.pk).exists()  # history kept
    assert audits("target_override_end_withdrawn").count() == 1
    assert request_end(people, approved, last_day=date(2026, 12, 20)).status == "PROPOSED"


@pytest.mark.parametrize("reason", ["", "   ", "x" * 1001])
def test_the_withdrawal_reason_is_mandatory_and_not_truncated(people, approved, reason):
    request = request_end(people, approved)
    with pytest.raises(FieldValidationError):
        svc.withdraw_target_override_end(actor=people["hr"], end_request=request, reason=reason)
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"


def test_only_the_original_requester_can_withdraw(people, approved, admin2):
    request = request_end(people, approved)
    with pytest.raises(svc.OverrideEndForbidden):
        svc.withdraw_target_override_end(actor=admin2, end_request=request, reason="Not mine")
    assert refusals(actor_user=admin2, new_value__reason="not_the_requester").count() == 1
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"


def test_approved_and_rejected_requests_cannot_be_withdrawn(people, approved, admin2):
    first = request_end(people, approved)
    decide_end(admin2, first, decision="REJECTED", note="No")
    with pytest.raises(ConflictError):
        svc.withdraw_target_override_end(actor=people["hr"], end_request=first, reason="Late")
    second = request_end(people, approved, last_day=date(2026, 12, 20))
    decide_end(admin2, second)
    with pytest.raises(ConflictError):
        svc.withdraw_target_override_end(actor=people["hr"], end_request=second, reason="Late")


# --- reviewed-month protection ----------------------------------------------------------------


def test_a_closed_calculated_month_blocks_the_request(people, approved):
    _joined(people)
    _calc(people, (2027, 1, 4, 9, 0))  # December calculated after its month end
    with pytest.raises(ConflictError):
        request_end(people, approved, last_day=date(2026, 12, 10))
    assert not TargetOverrideEndRequest.objects.exists()


def test_the_approval_rechecks_the_month_protection_under_the_lock(people, approved, admin2):
    request = request_end(people, approved, last_day=date(2026, 12, 10))
    _joined(people)
    _calc(people, (2027, 1, 4, 9, 0))  # the month was calculated after the request
    with pytest.raises(ConflictError):
        decide_end(admin2, request)
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"
    row = fresh(EmployeeTargetOverride, approved.pk)
    assert row.ended_at is None and row.effective_to is None


# --- plan-version binding ---------------------------------------------------------------------


def test_a_new_override_is_bound_to_the_resolved_plan_version_and_basis(people, approved):
    plan = KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)
    row = fresh(EmployeeTargetOverride, approved.pk)
    assert row.plan_version_id == plan.pk
    assert row.bound_target_basis == plan.weights.get(kpi__code="RM_R08").target_basis
    (created,) = audits("target_override_created")
    assert created.new_value["binding"] == "BOUND"
    assert created.new_value["plan_version_id"] == plan.pk


def test_an_override_stays_unbound_when_no_plan_resolves(people):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people, start=date(2026, 11, 25), end=date(2026, 11, 30))
    assert row.plan_version_id is None and row.bound_target_basis == ""
    assert audits("target_override_created").first().new_value["binding"] == "UNBOUND"
    with at(2026, 11, 21, 10, 0):  # an unbound proposal is still approved as before, flagged
        decided = svc.decide_target_override(
            actor=people["boss"], override=row, decision="APPROVED", note="Agreed"
        )
    assert decided.status == "APPROVED" and decided.plan_version_id is None
    assert audits("target_override_approved").first().new_value["binding"] == "UNBOUND"


def test_the_approval_refuses_a_target_basis_that_drifted_and_audits_it(people):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people)
    assert row.plan_version_id is not None
    ddl(f"ALTER TABLE {OVERRIDE} DISABLE TRIGGER performance_target_override_guard")
    allowed(f"UPDATE {OVERRIDE} SET bound_target_basis = 'PER_MONTH' WHERE id = %s", [row.pk])
    ddl(f"ALTER TABLE {OVERRIDE} ENABLE TRIGGER performance_target_override_guard")
    with pytest.raises(ConflictError) as excinfo:
        with at(2026, 11, 21, 10, 0):
            svc.decide_target_override(
                actor=people["boss"], override=row, decision="APPROVED", note="Agreed"
            )
    assert "target basis" in str(excinfo.value)
    assert fresh(EmployeeTargetOverride, row.pk).status == "PROPOSED"
    assert refusals(actor_user=people["boss"], new_value__reason="plan_binding_drift").count() == 1


def test_the_approval_refuses_a_bound_version_without_the_measured_line(people):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people)
    legacy = KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)
    ddl(f"ALTER TABLE {OVERRIDE} DISABLE TRIGGER performance_target_override_guard")
    allowed(f"UPDATE {OVERRIDE} SET plan_version_id = %s WHERE id = %s", [legacy.pk, row.pk])
    ddl(f"ALTER TABLE {OVERRIDE} ENABLE TRIGGER performance_target_override_guard")
    with pytest.raises(ConflictError) as excinfo:
        with at(2026, 11, 21, 10, 0):
            svc.decide_target_override(
                actor=people["boss"], override=row, decision="APPROVED", note="Agreed"
            )
    assert "no longer has this KPI" in str(excinfo.value)
    assert fresh(EmployeeTargetOverride, row.pk).status == "PROPOSED"


def test_the_binding_does_not_change_how_the_engine_picks_an_override(people, approved):
    rm, r08 = people["rm"], KPI.objects.get(code="RM_R08")
    bound = kra_engine.target_override_for(rm, r08.pk, date(2026, 12, 31))
    assert bound.plan_version_id is not None
    ddl(f"ALTER TABLE {OVERRIDE} DISABLE TRIGGER performance_target_override_guard")
    allowed(
        f"UPDATE {OVERRIDE} SET plan_version_id = NULL, bound_target_basis = '' WHERE id = %s",
        [approved.pk],
    )
    unbound = kra_engine.target_override_for(rm, r08.pk, date(2026, 12, 31))
    assert unbound.pk == bound.pk and unbound.target_value == bound.target_value


# --- overlapping periods ----------------------------------------------------------------------


def insert_override(people, start, end, *, status="PROPOSED", kpi="RM_R08", employee=None):
    return sql(
        f"INSERT INTO {OVERRIDE} (employee_id, kpi_id, target_value, effective_from, "
        "effective_to, reason, created_by_id, created_at, status, decision_note, "
        "bound_target_basis) VALUES (%s, %s, 10, %s, %s, 'sql', %s, now(), %s, '', '') "
        "RETURNING id",
        [
            (employee or people["rm"]).pk,
            KPI.objects.get(code=kpi).pk,
            start,
            end,
            people["hr"].pk,
            status,
        ],
    )[0][0]


def test_the_service_refuses_overlapping_periods_with_inclusive_boundaries(people, approved):
    first = _end_override(people, approved, date(2026, 12, 31))  # 2026-12-01 .. 2026-12-31
    assert first.effective_to == date(2026, 12, 31)
    with at(2026, 11, 20, 10, 0):
        with pytest.raises(ConflictError):
            _propose(people, start=date(2026, 12, 31), end=date(2027, 1, 15))
        assert _propose(people, start=date(2027, 1, 1), end=date(2027, 1, 15)).status == "PROPOSED"


def test_the_database_refuses_overlapping_proposed_or_approved_periods(people):
    insert_override(people, date(2031, 1, 1), date(2031, 1, 31))
    refused_sql = [
        (date(2031, 1, 31), date(2031, 2, 5)),  # shares the last day
        (date(2030, 12, 25), date(2031, 1, 1)),  # shares the first day
        (date(2031, 1, 10), date(2031, 1, 12)),  # inside
        (date(2030, 12, 1), None),  # open-ended over it
        (date(2030, 12, 1), date(2031, 3, 1)),
    ]  # around it
    for start, end in refused_sql:
        with pytest.raises(IntegrityError), transaction.atomic():
            insert_override(people, start, end)
    insert_override(people, date(2031, 2, 1), date(2031, 2, 10))  # adjacent: fine
    insert_override(people, date(2030, 11, 1), date(2030, 11, 30))  # before: fine


def test_an_open_ended_period_blocks_everything_after_its_start(people):
    insert_override(people, date(2031, 1, 1), None)
    refused_ranges = [(date(2040, 1, 1), date(2040, 1, 2)), (date(2031, 1, 1), None)]
    for start, end in refused_ranges:
        with pytest.raises(IntegrityError), transaction.atomic():
            insert_override(people, start, end)
    insert_override(people, date(2030, 1, 1), date(2030, 12, 31))  # entirely before it


def test_other_kpis_other_employees_and_rejected_rows_do_not_block(people):
    insert_override(people, date(2031, 1, 1), date(2031, 1, 31))
    insert_override(people, date(2031, 1, 1), date(2031, 1, 31), kpi="RM_R01")
    insert_override(people, date(2031, 1, 1), date(2031, 1, 31), employee=EmployeeFactory())
    rejected = insert_override(people, date(2032, 1, 1), date(2032, 1, 31))
    allowed(
        f"UPDATE {OVERRIDE} SET status='REJECTED', decided_by_id=%s, decided_at=now(), "
        "decision_note='no' WHERE id=%s",
        [people["boss"].pk, rejected],
    )
    # the rejected one is ignored
    insert_override(people, date(2032, 1, 10), date(2032, 1, 20))


def test_an_approved_row_blocks_overlap_and_the_decision_itself_is_not_blocked(people):
    pk = insert_override(people, date(2031, 1, 1), date(2031, 1, 31))
    allowed(
        f"UPDATE {OVERRIDE} SET status='APPROVED', decided_by_id=%s, decided_at=now(), "
        "decision_note='ok' WHERE id=%s",
        [people["boss"].pk, pk],
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        insert_override(people, date(2031, 1, 15), date(2031, 2, 15))


def test_the_overlap_precheck_names_existing_overlaps_and_changes_nothing(people):
    assert M0018.overlapping_overrides(EmployeeTargetOverride) == []
    ddl(f"ALTER TABLE {OVERRIDE} DISABLE TRIGGER performance_target_override_overlap_guard")
    first = insert_override(people, date(2031, 1, 1), date(2031, 1, 31))
    second = insert_override(people, date(2031, 1, 31), date(2031, 2, 5))
    insert_override(people, date(2031, 3, 1), date(2031, 3, 5))  # not overlapping
    found = M0018.overlapping_overrides(EmployeeTargetOverride)
    assert len(found) == 1 and str(first) in found[0] and str(second) in found[0]
    with pytest.raises(RuntimeError, match="nothing was changed"):
        M0018.precheck(django_apps, None)
    assert EmployeeTargetOverride.objects.count() == 3


# --- end-request rows: direct SQL guards ------------------------------------------------------


def new_request_sql(override_id, requester, last_day="2026-12-15"):
    return sql(
        f"INSERT INTO {REQUEST} (override_id, last_day, reason, requested_by_id, requested_at, "
        "status, decision_note, withdrawal_reason) VALUES (%s, %s, 'sql', %s, now(), 'PROPOSED', "
        "'', '') RETURNING id",
        [override_id, last_day, requester],
    )[0][0]


def upd_request(request_id, sets, params=()):
    sql(f"UPDATE {REQUEST} SET {sets} WHERE id = %s", [*params, request_id])


def test_a_clean_pending_request_can_be_inserted_but_only_one_per_override(people, approved):
    new_request_sql(approved.pk, people["hr"].pk)
    with pytest.raises(IntegrityError), transaction.atomic():
        new_request_sql(approved.pk, people["boss"].pk)


def test_a_request_row_must_be_created_pending_with_a_reason_for_an_approved_override(
    people, approved
):
    base = (
        "INSERT INTO {t} (override_id, last_day, reason, requested_by_id, requested_at, "
        "status, decision_note, withdrawal_reason{extra_cols}) VALUES (%s, '2026-12-15', "
        "%s, %s, now(), %s, %s, ''{extra_vals}) RETURNING id"
    )
    hr = people["hr"].pk
    refused(
        base.format(t=REQUEST, extra_cols="", extra_vals=""),
        [approved.pk, "sql", hr, "APPROVED", "note"],
    )  # born decided
    refused(
        base.format(t=REQUEST, extra_cols="", extra_vals=""),
        [approved.pk, "   ", hr, "PROPOSED", ""],
    )  # blank reason
    refused(
        base.format(t=REQUEST, extra_cols=", withdrawn_by_id", extra_vals=", " + str(hr)),
        [approved.pk, "sql", hr, "PROPOSED", ""],
    )  # withdrawal metadata
    with at(2026, 11, 20, 10, 0):
        proposed = _propose(people, kpi="RM_R01", value="100000")
    refused(
        base.format(t=REQUEST, extra_cols="", extra_vals=""),
        [proposed.pk, "sql", hr, "PROPOSED", ""],
    )  # not approved
    # last day before the override starts
    refused(
        f"INSERT INTO {REQUEST} (override_id, last_day, reason, requested_by_id, "
        "requested_at, status, decision_note, withdrawal_reason) VALUES (%s, '2026-11-30', "
        "'sql', %s, now(), 'PROPOSED', '', '')",
        [approved.pk, hr],
    )


def test_a_request_for_an_already_ended_override_is_refused_by_the_database(
    people, approved, admin2
):
    _end_override(people, approved, LAST_DAY, approver="boss")
    refused(
        f"INSERT INTO {REQUEST} (override_id, last_day, reason, requested_by_id, "
        "requested_at, status, decision_note, withdrawal_reason) VALUES (%s, '2026-12-10', "
        "'sql', %s, now(), 'PROPOSED', '', '')",
        [approved.pk, people["hr"].pk],
    )


def test_the_decision_rules_are_enforced_by_the_database(people, approved, admin2):
    rid = new_request_sql(approved.pk, people["hr"].pk)
    decide = "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note=%s"
    refused(
        f"UPDATE {REQUEST} SET {decide} WHERE id=%s",
        [people["hr"].pk, "ok", rid],
        fragment="requester cannot decide",
    )
    refused(
        f"UPDATE {REQUEST} SET {decide} WHERE id=%s",
        [people["rm"].user_id, "ok", rid],
        fragment="employee cannot decide",
    )
    refused(f"UPDATE {REQUEST} SET {decide} WHERE id=%s", [admin2.pk, "", rid])  # no note
    refused(
        f"UPDATE {REQUEST} SET {decide}, reason='edited' WHERE id=%s", [admin2.pk, "ok", rid]
    )  # more changed
    refused(f"UPDATE {REQUEST} SET last_day = '2026-12-20' WHERE id=%s", [rid])  # an edit
    upd_request(rid, decide, [admin2.pk, "ok"])
    assert fresh(TargetOverrideEndRequest, rid).status == "APPROVED"
    refused(
        f"UPDATE {REQUEST} SET status='WITHDRAWN', withdrawn_by_id=%s, withdrawn_at=now(), "
        "withdrawal_reason='x' WHERE id=%s",
        [people["hr"].pk, rid],
    )  # decided once
    refused(f"UPDATE {REQUEST} SET decision_note='changed' WHERE id=%s", [rid])


def test_only_the_original_requester_can_withdraw_in_the_database(people, approved, admin2):
    rid = new_request_sql(approved.pk, people["hr"].pk)
    withdraw = "status='WITHDRAWN', withdrawn_by_id=%s, withdrawn_at=now(), withdrawal_reason=%s"
    refused(
        f"UPDATE {REQUEST} SET {withdraw} WHERE id=%s",
        [admin2.pk, "x", rid],
        fragment="original requester",
    )
    refused(f"UPDATE {REQUEST} SET {withdraw} WHERE id=%s", [people["hr"].pk, "", rid])
    upd_request(rid, withdraw, [people["hr"].pk, "Raised by mistake"])
    assert fresh(TargetOverrideEndRequest, rid).status == "WITHDRAWN"
    refused(
        f"UPDATE {REQUEST} SET status='REJECTED', decided_by_id=%s, decided_at=now(), "
        "decision_note='x' WHERE id=%s",
        [admin2.pk, rid],
    )


def test_end_requests_are_never_deleted_or_truncated(people, approved):
    rid = new_request_sql(approved.pk, people["hr"].pk)
    refused(f"DELETE FROM {REQUEST} WHERE id=%s", [rid])
    with pytest.raises(AppendOnly):  # the model refuses before the database
        fresh(TargetOverrideEndRequest, rid).delete()
    ddl(f"ALTER TABLE {REQUEST} ENABLE TRIGGER performance_target_override_end_request_no_truncate")
    refused(f"TRUNCATE {REQUEST} CASCADE", fragment="never truncated")
    assert TargetOverrideEndRequest.objects.filter(pk=rid).exists()


# --- the override's ending needs a matching APPROVED request ----------------------------------


END = f"UPDATE {OVERRIDE} SET effective_to=%s, ended_by_id=%s, ended_at={{at}} WHERE id=%s"


def test_a_direct_sql_ending_without_an_approved_request_is_refused(people, approved, admin2):
    refused(
        END.format(at="now()"), [LAST_DAY, admin2.pk, approved.pk], fragment="approved end request"
    )
    rid = new_request_sql(approved.pk, people["hr"].pk)  # still pending
    refused(END.format(at="now()"), [LAST_DAY, admin2.pk, approved.pk])
    assert fresh(EmployeeTargetOverride, approved.pk).ended_at is None
    assert fresh(TargetOverrideEndRequest, rid).status == "PROPOSED"


def test_the_ending_must_match_the_approved_request_exactly(people, approved, admin2, boss2):
    rid = new_request_sql(approved.pk, people["hr"].pk)
    upd_request(
        rid,
        "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note='ok'",
        [admin2.pk],
    )
    refused(END.format(at="now()"), [date(2026, 12, 14), admin2.pk, approved.pk])  # other day
    refused(END.format(at="now()"), [LAST_DAY, boss2.pk, approved.pk])  # other approver
    refused(
        END.format(at="now() + interval '1 second'"), [LAST_DAY, admin2.pk, approved.pk]
    )  # other time
    refused(END.format(at="now()"), [LAST_DAY, people["hr"].pk, approved.pk])  # the requester
    allowed(END.format(at="now()"), [LAST_DAY, admin2.pk, approved.pk])
    row = fresh(EmployeeTargetOverride, approved.pk)
    assert (row.effective_to, row.ended_by_id) == (LAST_DAY, admin2.pk)


def test_an_approved_request_of_another_override_does_not_count(people, approved, admin2):
    with at(2026, 11, 20, 10, 0):
        other = svc.decide_target_override(
            actor=people["boss"],
            decision="APPROVED",
            note="Agreed",
            override=_propose(people, kpi="RM_R01", value="100000"),
        )
    rid = new_request_sql(other.pk, people["hr"].pk)
    upd_request(
        rid,
        "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note='ok'",
        [admin2.pk],
    )
    refused(END.format(at="now()"), [LAST_DAY, admin2.pk, approved.pk])


def test_the_0018_reverse_restores_the_0013_guard_and_forward_reinstalls_the_new_one(
    people, approved, admin2
):
    new_triggers = {
        "performance_target_override_overlap_guard",
        "performance_target_override_end_request_guard",
        "performance_target_override_end_request_no_truncate",
    }

    def names():
        rows = sql(
            "select tgname from pg_trigger where not tgisinternal and tgrelid in "
            f"('{OVERRIDE}'::regclass, '{REQUEST}'::regclass)"
        )
        return {r[0] for r in rows}

    assert new_triggers <= names()
    for statement in M0018.REVERSE_STATEMENTS:
        ddl(statement)
    assert not new_triggers & names() and "performance_target_override_guard" in names()
    # the preceding (0013) behaviour is back: a direct ending needs no request
    allowed(END.format(at="now()"), [LAST_DAY, admin2.pk, approved.pk])
    for statement in M0018.FORWARD_STATEMENTS:
        ddl(statement)
    assert new_triggers <= names()
    with at(2026, 11, 20, 10, 0):
        other = svc.decide_target_override(
            actor=people["boss"],
            decision="APPROVED",
            note="Agreed",
            override=_propose(people, kpi="RM_R01", value="100000"),
        )
    refused(END.format(at="now()"), [LAST_DAY, admin2.pk, other.pk])  # the new rule again


# --- API --------------------------------------------------------------------------------------


def test_the_api_request_list_decide_and_withdraw_flow(people, approved, admin2, client_for):
    hr, boss = client_for(people["hr"]), client_for(admin2)
    url = f"{BASE}/target-overrides/{approved.pk}/end-requests/"
    created = hr.post(url, {"last_day": "2026-12-15", "reason": "Ramp-up is over"}, format="json")
    assert created.status_code == 201, created.content
    body = created.json()
    assert (body["status"], body["requested_by"], body["last_day"]) == (
        "PROPOSED",
        people["hr"].pk,
        "2026-12-15",
    )
    assert body["employee"]["id"] == people["rm"].pk and body["kpi"]["code"] == "RM_R08"
    listed = hr.get(f"{BASE}/target-override-end-requests/", {"override": approved.pk}).json()
    assert [r["id"] for r in listed] == [body["id"]]
    assert hr.get(f"{BASE}/target-override-end-requests/", {"status": "WITHDRAWN"}).json() == []
    assert hr.get(f"{BASE}/target-override-end-requests/", {"status": "BOGUS"}).status_code == 400
    decide = f"{BASE}/target-override-end-requests/{body['id']}/decide/"
    assert hr.post(decide, {"decision": "APPROVED", "note": "x"}, format="json").status_code == 403
    assert boss.post(decide, {"decision": "APPROVED"}, format="json").status_code == 400  # no note
    done = boss.post(decide, {"decision": "APPROVED", "note": "Agreed"}, format="json")
    assert done.status_code == 200, done.content
    assert done.json()["decided_by"] == admin2.pk and done.json()["override_effective_to"] == (
        "2026-12-15"
    )
    again = boss.post(decide, {"decision": "APPROVED", "note": "Agreed"}, format="json")
    assert again.status_code == 409
    withdraw = f"{BASE}/target-override-end-requests/{body['id']}/withdraw/"
    assert hr.post(withdraw, {"reason": "late"}, format="json").status_code == 409


def test_the_api_withdraw_flow_and_requester_only_rule(people, approved, admin2, client_for):
    hr, other = client_for(people["hr"]), client_for(admin2)
    request = request_end(people, approved)
    url = f"{BASE}/target-override-end-requests/{request.pk}/withdraw/"
    assert other.post(url, {"reason": "not mine"}, format="json").status_code == 403
    assert hr.post(url, {"reason": ""}, format="json").status_code == 400
    done = hr.post(url, {"reason": "Raised by mistake"}, format="json")
    assert done.status_code == 200 and done.json()["status"] == "WITHDRAWN"
    assert done.json()["withdrawal_reason"] == "Raised by mistake"


def test_the_old_end_route_answers_410_and_never_changes_the_override(people, approved, client_for):
    response = client_for(people["hr"]).post(
        f"{BASE}/target-overrides/{approved.pk}/end/", {"last_day": "2026-12-31"}, format="json"
    )
    assert response.status_code == 410
    body = response.json()
    assert body["code"] == "target_override_end_retired" and "end-requests" in body["message"]
    row = fresh(EmployeeTargetOverride, approved.pk)
    assert row.ended_at is None and row.effective_to is None
    assert not TargetOverrideEndRequest.objects.exists()


def test_api_permission_refusals_are_audited_once_without_the_request_payload(
    people, approved, client_for, api_client
):
    request = request_end(people, approved)
    rm = client_for(people["rm"].user)
    secret = {"last_day": "2026-12-15", "reason": "Highly sensitive ramp-up reason"}
    attempts = [
        (
            "post",
            f"{BASE}/target-overrides/{approved.pk}/end-requests/",
            secret,
            "POST request_target_override_end",
            "target_override",
            str(approved.pk),
        ),
        (
            "get",
            f"{BASE}/target-override-end-requests/",
            None,
            "GET target_override_end_requests",
            "target_override_end_request",
            "",
        ),
        (
            "post",
            f"{BASE}/target-override-end-requests/{request.pk}/decide/",
            {"decision": "APPROVED", "note": "Highly sensitive note"},
            "POST decide_target_override_end",
            "target_override_end_request",
            str(request.pk),
        ),
        (
            "post",
            f"{BASE}/target-override-end-requests/{request.pk}/withdraw/",
            {"reason": "Highly sensitive reason"},
            "POST withdraw_target_override_end",
            "target_override_end_request",
            str(request.pk),
        ),
    ]
    for method, path, payload, attempted, entity_type, entity_id in attempts:
        before = refusals(actor_user=people["rm"].user).count()
        response = (
            getattr(rm, method)(path, payload, format="json")
            if payload
            else getattr(rm, method)(path)
        )
        assert response.status_code == 403, (path, response.content)
        rows = refusals(actor_user=people["rm"].user)
        assert rows.count() == before + 1  # exactly one audit row
        row = rows.order_by("-id").first()
        assert row.new_value == {
            "attempted": attempted,
            "refused": True,
            "reason": "permission_denied",
        }
        assert (row.entity_type, row.entity_id) == (entity_type, entity_id)
        assert "sensitive" not in json.dumps(row.new_value) + json.dumps(row.context)
    # a signed-out caller is 401 and is not an authenticated refusal
    before = refusals().count()
    assert api_client.get(f"{BASE}/target-override-end-requests/").status_code == 401
    assert refusals().count() == before
    assert fresh(TargetOverrideEndRequest, request.pk).status == "PROPOSED"


def test_the_existing_decision_refusals_are_audited_too(people):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people, actor=people["boss"])  # Boss proposes ...
        with pytest.raises(svc.OverrideDecisionForbidden):
            svc.decide_target_override(
                actor=people["boss"],
                override=row,  # ... and decides
                decision="APPROVED",
                note="Mine",
            )
        with pytest.raises(svc.OverrideDecisionForbidden):
            svc.decide_target_override(
                actor=people["hr"], override=row, decision="APPROVED", note="No right"
            )
    proposer = refusals(actor_user=people["boss"], new_value__reason="proposer_cannot_decide")
    assert proposer.count() == 1
    assert (
        refusals(actor_user=people["hr"], new_value__reason="missing_approval_permission").count()
        == 1
    )
    assert fresh(EmployeeTargetOverride, row.pk).status == "PROPOSED"


def test_an_hr_employees_target_is_proposed_by_hr_and_approved_by_an_independent_admin(
    people, admin2
):
    plan = _activate_rm_plan(people)
    # The RM KRA guard gives RM_KRA only to RM-department employees, and only HR configures the HR
    # department: the employee is put on the RM plan while still an RM, then moves to HR.
    Employee.objects.filter(pk=people["rm"].pk).update(department=Department.objects.get(code="RM"))
    people["rm"].refresh_from_db()
    with at(2026, 11, 20, 10, 0):
        svc.create_override(
            actor=people["hr"],
            employee=people["rm"],
            version=plan,
            effective_from=date(2026, 12, 1),
            reason="This employee is measured on the RM plan",
        )
    Employee.objects.filter(pk=people["rm"].pk).update(department=Department.objects.get(code="HR"))
    people["rm"].refresh_from_db()
    with at(2026, 11, 20, 10, 0):
        with pytest.raises(svc.HrPlanBossOnly):  # an approver has no HR configuration authority
            _propose(people, actor=admin2)
        row = _propose(people)
        with pytest.raises(svc.OverrideDecisionForbidden):  # HR cannot approve
            svc.decide_target_override(
                actor=people["hr"], override=row, decision="APPROVED", note="Agreed"
            )
        people["hr"].groups.set(Group.objects.filter(name=roles.ADMIN))
        former = reread(people["hr"])
        with pytest.raises(svc.OverrideDecisionForbidden):  # nor after changing role
            svc.decide_target_override(
                actor=former, override=row, decision="APPROVED", note="Agreed"
            )
        done = svc.decide_target_override(
            actor=admin2, override=row, decision="APPROVED", note="Agreed"
        )
    assert (done.status, done.decided_by_id) == ("APPROVED", admin2.pk)
    assert not admin2.has_perm("performance.review_hr_performance")
