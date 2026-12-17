# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""Release A (30 Oct 2026): employee target overrides are governed IN THE DATABASE (performance
0013), not only in the service. Every case runs real SQL against PostgreSQL - the trigger and
the check constraints, never a mock. Also: the service / API rules that match them, legacy rows
and the reverse-migration safety checks."""

import importlib
from datetime import date, timedelta

import pytest
from django.apps import apps as django_apps
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.core.errors import ConflictError, FieldValidationError
from apps.performance import config_services as svc
from apps.performance import kra_engine
from apps.performance.models import KPI, EmployeeTargetOverride
from apps.performance.tests.test_rm_plan_end_to_end import (
    _activate_rm_plan,
    _end_override,
    at,
    people,
)

pytestmark = pytest.mark.django_db
M0012 = importlib.import_module("apps.performance.migrations.0012_target_override_approval")
M0013 = importlib.import_module("apps.performance.migrations.0013_target_override_guard_hardening")
TABLE = "performance_target_override"
_months = iter(range(1, 400))


def _period():
    n = next(_months)
    start = date(2031, 1, 1) + timedelta(days=31 * n)
    return start, start + timedelta(days=20)


def _sql(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchone() if cursor.description else None


def _ddl(statement):
    """DDL / TRUNCATE inside the test transaction: first settle the deferred foreign-key checks
    of the rows inserted so far (PostgreSQL refuses DDL while trigger events are pending)."""
    _sql("SET CONSTRAINTS ALL IMMEDIATE")
    _sql(statement)
    _sql("SET CONSTRAINTS ALL DEFERRED")


def _refused(statement, params=()):
    with pytest.raises(IntegrityError), transaction.atomic():
        _sql(statement, params)


def _ids(people):
    return (
        people["rm"].pk,
        KPI.objects.get(code="RM_R08").pk,
        people["hr"].pk,
        people["boss"].pk,
        people["rm"].user_id,
    )


def _insert(people, status="PROPOSED", note="", decided=False, ended=False):
    employee, kpi, hr, boss, _ = _ids(people)
    start, end = _period()
    return _sql(
        f"INSERT INTO {TABLE} (employee_id, kpi_id, target_value, effective_from, effective_to, "
        "reason, created_by_id, created_at, status, decision_note, decided_by_id, decided_at, "
        "ended_by_id, ended_at, bound_target_basis) VALUES (%s, %s, 10, %s, %s, 'sql', %s, "
        "now(), %s, %s, %s, %s, %s, %s, '') RETURNING id",
        [
            employee,
            kpi,
            start,
            end,
            hr,
            status,
            note,
            boss if decided else None,
            timezone.now() if decided else None,
            boss if ended else None,
            timezone.now() if ended else None,
        ],
    )[0]


def _proposal(people):
    return _insert(people)


def _update(pk, sets, params=()):
    _sql(f"UPDATE {TABLE} SET {sets} WHERE id = %s", [*params, pk])


def _approve_end_sql(pk, back_days, requester, approver):
    """Release A (performance 0018): the ending of an override needs an APPROVED end request.
    Creates and approves one in SQL for the tests that end an override by raw SQL; inside the
    test transaction now() is constant, so decided_at = now() equals ended_at = now()."""
    request_id = _sql(
        "INSERT INTO performance_target_override_end_request (override_id, last_day, reason, "
        "requested_by_id, requested_at, status, decision_note, withdrawal_reason) "
        f"SELECT id, effective_to - %s, 'sql', %s, now(), 'PROPOSED', '', '' FROM {TABLE} "
        "WHERE id = %s RETURNING id",
        [back_days, requester, pk],
    )[0]
    _sql(
        "UPDATE performance_target_override_end_request SET status='APPROVED', "
        "decided_by_id=%s, decided_at=now(), decision_note='ok' WHERE id=%s",
        [approver, request_id],
    )
    return request_id


# --- INSERT --------------------------------------------------------------------------------------


def test_01_a_direct_insert_of_an_approved_row_is_refused(people):
    with pytest.raises(IntegrityError), transaction.atomic():
        _insert(people, status="APPROVED", note="ok", decided=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        _insert(people, status="APPROVED")  # a forged "legacy" row


def test_02_a_direct_insert_of_a_rejected_row_is_refused(people):
    with pytest.raises(IntegrityError), transaction.atomic():
        _insert(people, status="REJECTED", note="no", decided=True)


def test_03_a_valid_proposal_can_be_inserted(people):
    pk = _proposal(people)
    assert EmployeeTargetOverride.objects.get(pk=pk).status == "PROPOSED"


def test_04_a_proposal_carrying_decision_or_ending_metadata_is_refused(people):
    with pytest.raises(IntegrityError), transaction.atomic():
        _insert(people, decided=True)
    with pytest.raises(IntegrityError), transaction.atomic():
        _insert(people, note="pre-filled note")
    with pytest.raises(IntegrityError), transaction.atomic():
        _insert(people, ended=True)


# --- the decision ---------------------------------------------------------------------------


def test_05_06_a_complete_decision_by_another_user_is_accepted(people):
    _, _, _, boss, _ = _ids(people)
    approved, rejected = _proposal(people), _proposal(people)
    _update(
        approved,
        "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note='approved'",
        [boss],
    )
    _update(
        rejected,
        "status='REJECTED', decided_by_id=%s, decided_at=now(), decision_note='rejected'",
        [boss],
    )
    assert EmployeeTargetOverride.objects.get(pk=approved).status == "APPROVED"
    assert EmployeeTargetOverride.objects.get(pk=rejected).status == "REJECTED"


@pytest.mark.parametrize("decision", ["APPROVED", "REJECTED"])
@pytest.mark.parametrize("missing", ["decided_by", "decided_at", "note", "blank_note"])
def test_07_12_a_decision_without_decider_time_or_note_is_refused(people, decision, missing):
    _, _, _, boss, _ = _ids(people)
    pk = _proposal(people)
    by = "NULL" if missing == "decided_by" else str(boss)
    when = "NULL" if missing == "decided_at" else "now()"
    note = {"note": "''", "blank_note": "'   '"}.get(missing, "'reason'")
    _refused(
        f"UPDATE {TABLE} SET status=%s, decided_by_id={by}, decided_at={when}, "
        f"decision_note={note} WHERE id=%s",
        [decision, pk],
    )
    assert EmployeeTargetOverride.objects.get(pk=pk).status == "PROPOSED"


def test_13_the_proposer_cannot_decide_at_database_level(people):
    _, _, hr, _, _ = _ids(people)
    pk = _proposal(people)  # created by HR
    _refused(
        f"UPDATE {TABLE} SET status='APPROVED', decided_by_id=%s, decided_at=now(), "
        "decision_note='self' WHERE id=%s",
        [hr, pk],
    )


def test_14_the_target_employee_cannot_decide_at_database_level(people):
    _, _, _, _, rm_user = _ids(people)
    assert rm_user is not None
    pk = _proposal(people)
    _refused(
        f"UPDATE {TABLE} SET status='APPROVED', decided_by_id=%s, decided_at=now(), "
        "decision_note='mine' WHERE id=%s",
        [rm_user, pk],
    )


def test_15_the_service_lets_an_independent_approver_decide_with_a_note(people):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = svc.create_target_override(
            actor=people["hr"],
            employee=people["rm"],
            kpi=KPI.objects.get(code="RM_R08"),
            target_value="12",
            effective_from=date(2026, 12, 1),
            reason="Ramp-up",
        )
        with pytest.raises(FieldValidationError) as exc:  # the approval needs a reason now
            svc.decide_target_override(actor=people["boss"], override=row, decision="APPROVED")
        assert "note" in exc.value.fields
        row = svc.decide_target_override(
            actor=people["boss"], override=row, decision="APPROVED", note="Agreed with the RM"
        )
    assert (row.status, row.decided_by, row.decision_note) == (
        "APPROVED",
        people["boss"],
        "Agreed with the RM",
    )


def test_a_decision_that_changes_anything_else_is_refused(people):
    _, _, _, boss, _ = _ids(people)
    pk = _proposal(people)
    _refused(
        f"UPDATE {TABLE} SET status='APPROVED', decided_by_id=%s, decided_at=now(), "
        "decision_note='ok', target_value=99 WHERE id=%s",
        [boss, pk],
    )


def test_a_decided_row_is_never_decided_again(people):
    _, _, _, boss, _ = _ids(people)
    pk = _proposal(people)
    _update(pk, "status='REJECTED', decided_by_id=%s, decided_at=now(), decision_note='no'", [boss])
    _refused(f"UPDATE {TABLE} SET status='APPROVED' WHERE id=%s", [pk])
    _refused(f"UPDATE {TABLE} SET decision_note='changed' WHERE id=%s", [pk])
    _refused(
        f"UPDATE {TABLE} SET status='PROPOSED', decided_by_id=NULL, decided_at=NULL, "
        "decision_note='' WHERE id=%s",
        [pk],
    )


# --- ending --------------------------------------------------------------------------------------


def test_16_17_a_proposed_or_rejected_override_cannot_be_ended(people):
    _, _, _, boss, _ = _ids(people)
    proposed, rejected = _proposal(people), _proposal(people)
    _update(
        rejected,
        "status='REJECTED', decided_by_id=%s, decided_at=now(), decision_note='no'",
        [boss],
    )
    for pk in (proposed, rejected):
        _refused(
            f"UPDATE {TABLE} SET effective_to=effective_from, ended_by_id=%s, "
            "ended_at=now() WHERE id=%s",
            [boss, pk],
        )


def test_18_19_an_approved_override_is_ended_once_and_then_immutable(people):
    _, _, hr, boss, _ = _ids(people)
    pk = _proposal(people)
    _update(pk, "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note='ok'", [boss])
    _approve_end_sql(pk, 5, hr, boss)
    _update(pk, "effective_to=effective_to - 5, ended_by_id=%s, ended_at=now()", [boss])
    row = EmployeeTargetOverride.objects.get(pk=pk)
    assert row.ended_by_id == boss  # the final approver, not the requester
    _refused(
        f"UPDATE {TABLE} SET effective_to=effective_to - 2, ended_by_id=%s, "
        "ended_at=now() WHERE id=%s",
        [boss, pk],
    )  # a second ending
    _refused(f"UPDATE {TABLE} SET reason='edited' WHERE id=%s", [pk])
    _refused(f"UPDATE {TABLE} SET target_value=1 WHERE id=%s", [pk])


def test_an_ending_without_who_or_when_or_with_a_later_day_is_refused(people):
    _, _, hr, boss, _ = _ids(people)
    pk = _proposal(people)
    _update(pk, "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note='ok'", [boss])
    _refused(f"UPDATE {TABLE} SET effective_to=effective_to - 1, ended_at=now() WHERE id=%s", [pk])
    _refused(
        f"UPDATE {TABLE} SET effective_to=effective_to + 3, ended_by_id=%s, "
        "ended_at=now() WHERE id=%s",
        [hr, pk],
    )


def test_the_service_refuses_a_second_ending(people):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = svc.create_target_override(
            actor=people["hr"],
            employee=people["rm"],
            kpi=KPI.objects.get(code="RM_R08"),
            target_value="12",
            effective_from=date(2026, 12, 1),
            effective_to=date(2027, 3, 31),
            reason="Ramp-up",
        )
        row = svc.decide_target_override(
            actor=people["boss"], override=row, decision="APPROVED", note="Agreed"
        )
        _end_override(people, row, date(2027, 2, 28))
        with pytest.raises(ConflictError):
            svc.request_target_override_end(
                actor=people["hr"], override=row, last_day=date(2027, 1, 31), reason="Again"
            )


# --- delete / truncate ----------------------------------------------------------------------


def test_20_no_override_is_ever_deleted_or_truncated(people):
    pk = _proposal(people)
    _refused(f"DELETE FROM {TABLE} WHERE id=%s", [pk])
    # The test session switches TRUNCATE guards off for its own flushes (conftest
    # NEW_TRUNCATE_GUARDS); switch this one on inside the test's rolled-back transaction.
    _ddl(f"ALTER TABLE {TABLE} ENABLE TRIGGER performance_target_override_no_truncate")
    _sql("SET CONSTRAINTS ALL IMMEDIATE")
    _refused(f"TRUNCATE {TABLE} CASCADE")
    _ddl(f"ALTER TABLE {TABLE} DISABLE TRIGGER performance_target_override_no_truncate")
    assert EmployeeTargetOverride.objects.filter(pk=pk).exists()


# --- legacy rows and the reverse checks ----------------------------------------------------------


def _legacy_row(people, start=date(2026, 12, 1)):
    """A row as it existed before 0012 (APPROVED, no decision metadata). It cannot be created any
    more (the guard refuses it), so the test switches the row trigger off inside its own
    transaction - exactly what the pre-0012 table looked like."""
    employee, kpi, hr, _, _ = _ids(people)
    _ddl(f"ALTER TABLE {TABLE} DISABLE TRIGGER performance_target_override_guard")
    try:
        return _sql(
            f"INSERT INTO {TABLE} (employee_id, kpi_id, target_value, effective_from, reason, "
            "created_by_id, created_at, status, decision_note, bound_target_basis) VALUES "
            "(%s, %s, 10, %s, 'legacy', %s, now() - interval '30 days', 'APPROVED', '', '') "
            "RETURNING id",
            [employee, kpi, start, hr],
        )[0]
    finally:
        _ddl(f"ALTER TABLE {TABLE} ENABLE TRIGGER performance_target_override_guard")


def test_21_a_legacy_approval_stays_valid_used_and_can_be_ended_once(people):
    _activate_rm_plan(people)
    pk = _legacy_row(people)
    row = EmployeeTargetOverride.objects.get(pk=pk)
    assert (row.status, row.decided_by_id, row.decided_at, row.decision_note) == (
        "APPROVED",
        None,
        None,
        "",
    )
    assert kra_engine.target_override_for(people["rm"], row.kpi_id, date(2026, 12, 31)) == row
    with at(2026, 11, 20, 10, 0):
        _end_override(people, row, date(2026, 12, 31))
    row.refresh_from_db()
    assert row.ended_by == people["boss"] and row.decided_by_id is None  # nothing invented
    # Partial metadata is never valid (checked by the database).
    _ddl(f"ALTER TABLE {TABLE} DISABLE TRIGGER performance_target_override_guard")
    try:
        _refused(f"UPDATE {TABLE} SET decided_at=now() WHERE id=%s", [pk])
    finally:
        _ddl(f"ALTER TABLE {TABLE} ENABLE TRIGGER performance_target_override_guard")


def test_22_23_the_0012_reverse_refuses_with_proposals_or_rejections(people):
    _, _, _, boss, _ = _ids(people)
    _proposal(people)
    with pytest.raises(RuntimeError, match="1 proposed or rejected"):
        M0012.refuse_losing_decisions(django_apps, None)
    pk = _proposal(people)
    _update(pk, "status='REJECTED', decided_by_id=%s, decided_at=now(), decision_note='no'", [boss])
    with pytest.raises(RuntimeError, match="2 proposed or rejected"):
        M0012.refuse_losing_decisions(django_apps, None)


def test_24_the_0012_reverse_refuses_with_recorded_approvals(people):
    _, _, _, boss, _ = _ids(people)
    pk = _proposal(people)
    _update(pk, "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note='ok'", [boss])
    with pytest.raises(RuntimeError, match="0 proposed or rejected and 1 approved"):
        M0012.refuse_losing_decisions(django_apps, None)


def test_25_the_0012_reverse_allows_legacy_approvals_only(people):
    _legacy_row(people)
    M0012.refuse_losing_decisions(django_apps, None)  # nothing would be lost


def test_the_0013_precheck_accepts_valid_rows_and_names_forged_ones(people):
    _, _, _, boss, _ = _ids(people)
    pk = _proposal(people)
    _update(pk, "status='APPROVED', decided_by_id=%s, decided_at=now(), decision_note='ok'", [boss])
    # created 30 days ago; it starts after every period the helpers hand out, so it does not
    # overlap the proposal above (the overlap trigger, performance 0018, would refuse that)
    legacy = _legacy_row(people, start=date(2099, 1, 1))
    long_ago = timezone.now() - timedelta(days=365)
    assert M0013.problems(EmployeeTargetOverride, timezone.now()) == []
    # A "legacy-shaped" approval created after 0012 was applied is a forged row: named, and the
    # migration refuses until a person decides about it.
    found = M0013.problems(EmployeeTargetOverride, long_ago)
    assert found and str(legacy) in found[0] and "after 0012" in found[0]
