"""Leave Phase 1 under REAL concurrency on PostgreSQL: leave-year version allocation, overlapping
leave-year activation, original working-day snapshots, and the policy / correction races.

Each worker runs in its own thread with its own database connection and its own committed
transaction; a barrier makes them start together; connections are closed in a finally block and
every wait has a timeout. The assertions are about the FINAL database state and the stable error
code the caller receives, not only about which exception was raised. Like the other *_concurrency
tests this needs committed data, so it uses transaction=True with serialized_rollback and starts
from an empty database. The users get their permissions directly (test set-up only); all values are
TEST values."""

import threading
from datetime import date

import pytest
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import connection
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.core.errors import ConflictError
from apps.core.exceptions import exception_handler
from apps.leave import perms, services
from apps.leave.errors import (
    LeaveStateError,
    MakerCheckerViolation,
    PeriodOverlap,
    SnapshotExists,
)
from apps.leave.models import (
    CalendarSnapshot,
    LeavePolicyVersion,
    LeaveYearConfig,
    LifecycleStatus,
    WorkingDaySnapshot,
)
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)

API = "/api/v1/leave"
WAIT = 30  # seconds: a worker or a barrier that takes longer than this fails the test

COMPLETE = {
    "weekly_off_consumption": "NOT_CHARGED",
    "public_holiday_consumption": "NOT_CHARGED",
    "non_working_saturday_consumption": "CHARGED",
    "special_working_day_consumption": "CHARGED",
    "notice_days": 3,
    "emergency_window_days": 2,
    "entitlement_method": "ANNUAL_UPFRONT",
    "annual_credit_days": "7",
    "carry_forward_allowed": False,
    "lapse_rule": "LAPSE_UNUSED_AT_YEAR_END",
}


@pytest.fixture(scope="module", autouse=True)
def _start_from_an_empty_database(django_db_setup, django_db_blocker):
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
    yield
    with django_db_blocker.unblock():
        call_command(
            "flush",
            interactive=False,
            inhibit_post_migrate=True,
            reset_sequences=False,
            verbosity=0,
        )
        seeded = getattr(connection, "_test_serialized_contents", None)
        if seeded:
            connection.creation.deserialize_db_from_string(seeded)
        else:
            call_command("flush", interactive=False, reset_sequences=False, verbosity=0)


def grant(user, *codes):
    for code in codes:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="leave", codename=code.split(".", 1)[1])
        )
    return type(user).objects.get(pk=user.pk)


@pytest.fixture
def admin(make_user):
    user = grant(make_user(email="leave-conc-admin@example.com"), *perms.ALL)
    user.checker = grant(make_user(email="leave-conc-checker@example.com"), *perms.ALL)
    user.checker2 = grant(make_user(email="leave-conc-checker2@example.com"), *perms.ALL)
    return user


def together(jobs):
    """Run the jobs at the same moment, each on its own connection. Returns the results in job
    order (a returned value, or the exception that job raised)."""
    barrier = threading.Barrier(len(jobs), timeout=WAIT)
    results = [None] * len(jobs)

    def run(index, job):
        try:
            barrier.wait()
            results[index] = job()
        except Exception as error:  # noqa: BLE001 - reported by the assertions
            results[index] = error
        finally:
            connection.close()

    threads = [
        threading.Thread(target=run, args=(i, job), daemon=True) for i, job in enumerate(jobs)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT * 2)
    assert not any(thread.is_alive() for thread in threads), "a worker did not finish in time"
    return results


def year_values(**over):
    return {
        "year_start_month": 4,
        "year_start_day": 1,
        "year_end_month": 3,
        "year_end_day": 31,
        **over,
    }


def api_call(user, method, path, body=None):
    client = APIClient()
    client.force_login(user)
    response = getattr(client, method)(f"{API}{path}", body or {}, format="json")
    return response


def codes(responses):
    return sorted(r.status_code for r in responses)


def audit_count(action):
    return AuditLog.objects.filter(action=action).count()


# --- A. leave-year draft creation: unique, gapless version numbers ---


def test_simultaneous_first_leave_year_drafts_get_distinct_versions(admin):
    assert LeaveYearConfig.objects.count() == 0  # nothing to lock on: the original race
    responses = together(
        [lambda: api_call(admin, "post", "/years/", {"year_start_month": 4}) for _ in range(4)]
    )
    assert all(not isinstance(r, Exception) for r in responses), responses
    assert codes(responses) == [201, 201, 201, 201]  # no HTTP 500, no lost request
    versions = sorted(LeaveYearConfig.objects.values_list("version", flat=True))
    assert versions == [1, 2, 3, 4]  # unique and gapless
    assert sorted(r.json()["version"] for r in responses) == [1, 2, 3, 4]
    assert set(LeaveYearConfig.objects.values_list("status", flat=True)) == {"DRAFT"}
    created = AuditLog.objects.filter(action="leave.year_created")
    assert created.count() == 4
    assert {int(a.entity_id) for a in created} == set(
        LeaveYearConfig.objects.values_list("id", flat=True)
    )  # one audit row per draft


def test_many_creators_competing_for_the_same_next_version_never_collide(admin):
    for _ in range(2):
        services.create_draft_year(actor=admin)
    responses = together(
        [lambda: api_call(admin, "post", "/years/", {"year_start_month": 7}) for _ in range(6)]
    )
    assert codes(responses) == [201] * 6, [getattr(r, "content", r) for r in responses]
    assert sorted(LeaveYearConfig.objects.values_list("version", flat=True)) == list(range(1, 9))
    assert audit_count("leave.year_created") == 8


def test_a_version_collision_that_does_get_through_is_a_controlled_409(admin, monkeypatch):
    """Defence in depth: if the lock were bypassed, the database's unique version still refuses the
    duplicate and the caller gets the stable 409, not a raw integrity error / HTTP 500."""
    monkeypatch.setattr(services, "_advisory_lock", lambda key: None)  # no serialisation at all
    responses = together(
        [lambda: api_call(admin, "post", "/years/", {"year_start_month": 4}) for _ in range(4)]
    )
    assert all(not isinstance(r, Exception) for r in responses), responses
    statuses = codes(responses)
    assert set(statuses) <= {201, 409} and 500 not in statuses, statuses
    for response in responses:
        if response.status_code == 409:
            assert response.json()["code"] == "leave_year_version_conflict"
    winners = statuses.count(201)
    assert winners >= 1
    versions = list(LeaveYearConfig.objects.values_list("version", flat=True))
    assert len(versions) == winners == len(set(versions))  # exactly the successful requests
    assert audit_count("leave.year_created") == winners  # a refused request left no audit row


# --- B. leave-year activation: at most one of the overlapping configurations ---


def _overlapping_drafts(admin, count):
    return [
        services.create_draft_year(
            actor=admin, values=year_values(), effective_from=date(2027, 4, 1)
        )
        for _ in range(count)
    ]


def test_two_overlapping_activations_give_one_active_and_one_409(admin):
    first, second = _overlapping_drafts(admin, 2)
    responses = together(
        [
            lambda pk=pk: api_call(admin, "post", f"/years/{pk}/activate/", {"reason": "Set"})
            for pk in (first.pk, second.pk)
        ]
    )
    assert all(not isinstance(r, Exception) for r in responses), responses
    assert codes(responses) == [200, 409]
    loser = next(r for r in responses if r.status_code == 409)
    assert loser.json()["code"] == "leave_period_overlap" and loser.json()["message"]
    active = LeaveYearConfig.objects.filter(status=LifecycleStatus.ACTIVE)
    assert active.count() == 1
    winner = active.get()
    other = LeaveYearConfig.objects.exclude(pk=winner.pk).get()
    assert other.status == LifecycleStatus.DRAFT and other.activated_by_id is None
    assert not other.params_digest  # nothing of the loser was written
    assert winner.params_digest and winner.activated_by_id == admin.pk
    assert audit_count("leave.year_activated") == 1
    assert AuditLog.objects.get(action="leave.year_activated").entity_id == str(winner.pk)


def test_many_overlapping_activations_still_give_exactly_one_active(admin):
    drafts = _overlapping_drafts(admin, 4)
    responses = together(
        [
            lambda pk=draft.pk: api_call(admin, "post", f"/years/{pk}/activate/", {"reason": "Set"})
            for draft in drafts
        ]
    )
    assert codes(responses) == [200, 409, 409, 409]
    assert {r.json()["code"] for r in responses if r.status_code == 409} == {"leave_period_overlap"}
    assert LeaveYearConfig.objects.filter(status=LifecycleStatus.ACTIVE).count() == 1
    assert LeaveYearConfig.objects.filter(status=LifecycleStatus.DRAFT).count() == 3
    assert audit_count("leave.year_activated") == 1


def test_activations_that_do_not_overlap_do_not_block_each_other(admin):
    early = services.create_draft_year(
        actor=admin,
        values=year_values(),
        effective_from=date(2027, 4, 1),
        effective_to=date(2028, 3, 31),
    )
    late = services.create_draft_year(
        actor=admin,
        values=year_values(
            year_start_month=1, year_start_day=1, year_end_month=12, year_end_day=31
        ),
        effective_from=date(2029, 1, 1),
    )
    responses = together(
        [
            lambda pk=pk: api_call(admin, "post", f"/years/{pk}/activate/", {"reason": "Set"})
            for pk in (early.pk, late.pk)
        ]
    )
    assert codes(responses) == [200, 200], [getattr(r, "content", r) for r in responses]
    assert LeaveYearConfig.objects.filter(status=LifecycleStatus.ACTIVE).count() == 2
    assert audit_count("leave.year_activated") == 2


def test_the_database_overlap_guard_is_still_the_backstop_when_the_service_check_is_skipped(
    admin, monkeypatch
):
    """With the application check and lock removed, the trigger still refuses the second row and
    the caller still gets the controlled 409 (the unexpected-error path is not used)."""
    monkeypatch.setattr(services, "_refuse_overlapping_year", lambda row, *, lock_rows: None)
    monkeypatch.setattr(services, "_advisory_lock", lambda key: None)
    first, second = _overlapping_drafts(admin, 2)
    responses = together(
        [
            lambda pk=pk: api_call(admin, "post", f"/years/{pk}/activate/", {"reason": "Set"})
            for pk in (first.pk, second.pk)
        ]
    )
    assert all(not isinstance(r, Exception) for r in responses), responses
    assert codes(responses) == [200, 409], [getattr(r, "content", r) for r in responses]
    assert next(r for r in responses if r.status_code == 409).json()["code"] == (
        "leave_period_overlap"
    )
    assert LeaveYearConfig.objects.filter(status=LifecycleStatus.ACTIVE).count() == 1


# --- C. original working-day snapshots (service foundation; there is no HTTP route for them) ---


def render(error):
    """What the API layer would answer for this exception (the project's exception handler)."""
    return exception_handler(error, {})


def test_concurrent_original_snapshots_give_one_row_and_controlled_conflicts(admin):
    employee = EmployeeFactory(full_name="Race Employee")
    kwargs = dict(
        employee=employee,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        metric_code="RM_R08",
        actor=admin,
    )
    results = together([lambda: services.create_working_day_snapshot(**kwargs) for _ in range(4)])
    created = [r for r in results if isinstance(r, WorkingDaySnapshot)]
    refused = [r for r in results if not isinstance(r, WorkingDaySnapshot)]
    assert len(created) == 1 and len(refused) == 3, results
    for error in refused:
        assert isinstance(error, SnapshotExists) and isinstance(error, ConflictError), repr(error)
        response = render(error)
        assert response.status_code == 409 and response.data["code"] == (
            "working_day_snapshot_exists"
        )
    assert WorkingDaySnapshot.objects.filter(supersedes__isnull=True).count() == 1
    assert WorkingDaySnapshot.objects.count() == 1
    assert CalendarSnapshot.objects.count() == 1  # the refused creators wrote no calendar row
    assert audit_count("leave.working_days_snapshot_created") == 1
    row = WorkingDaySnapshot.objects.get()
    assert row.pk == created[0].pk and services.verify_working_day_snapshot(row) == []


def test_the_unique_original_index_is_still_the_backstop_when_the_lock_is_removed(
    admin, monkeypatch
):
    monkeypatch.setattr(services, "_advisory_lock", lambda key: None)
    employee = EmployeeFactory(full_name="Backstop Employee")
    kwargs = dict(
        employee=employee,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        metric_code="RM_R08",
        actor=admin,
    )
    results = together([lambda: services.create_working_day_snapshot(**kwargs) for _ in range(4)])
    errors = [r for r in results if not isinstance(r, WorkingDaySnapshot)]
    assert any(isinstance(r, WorkingDaySnapshot) for r in results)
    assert all(isinstance(e, SnapshotExists) for e in errors), errors  # never a raw IntegrityError
    assert WorkingDaySnapshot.objects.count() == 1
    assert audit_count("leave.working_days_snapshot_created") == 1


def test_different_employees_snapshot_together_and_share_one_calendar_snapshot(admin):
    people = [EmployeeFactory(full_name=f"Parallel {n}") for n in range(4)]
    results = together(
        [
            lambda e=e: services.create_working_day_snapshot(
                employee=e,
                period_start=date(2026, 11, 1),
                period_end=date(2026, 11, 30),
                metric_code="RM_R08",
                actor=admin,
            )
            for e in people
        ]
    )
    assert all(isinstance(r, WorkingDaySnapshot) for r in results), results
    assert WorkingDaySnapshot.objects.count() == 4
    assert CalendarSnapshot.objects.count() == 1  # identical facts: one immutable calendar row
    assert {r.calendar_snapshot_id for r in results} == {CalendarSnapshot.objects.get().pk}


def test_duplicate_corrections_of_one_original_give_one_superseding_snapshot(admin):
    employee = EmployeeFactory(full_name="Correction Race")
    original = services.create_working_day_snapshot(
        employee=employee,
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        metric_code="RM_R08",
        actor=admin,
        exclusions={date(2026, 11, 2): "Joined later"},
    )
    results = together(
        [
            lambda n=n: services.correct_working_day_snapshot(
                actor=admin,
                snapshot_id=original.pk,
                reason="Fix",
                evidence=f"Ref {n}",
                exclusions={date(2026, 11, 3 + n): "Moved"},
            )
            for n in range(3)
        ]
    )
    fixed = [r for r in results if isinstance(r, WorkingDaySnapshot)]
    refused = [r for r in results if not isinstance(r, WorkingDaySnapshot)]
    assert len(fixed) == 1 and len(refused) == 2, results
    assert all(isinstance(e, LeaveStateError) and render(e).status_code == 409 for e in refused), (
        refused
    )
    assert WorkingDaySnapshot.objects.count() == 2
    assert WorkingDaySnapshot.objects.filter(supersedes=original).count() == 1
    assert audit_count("leave.working_days_snapshot_corrected") == 1
    original.refresh_from_db()
    assert original.excluded_dates == [{"date": "2026-11-02", "reason": "Joined later"}]


# --- policy versions: the existing races stay closed ---


def _policy_draft(admin, start=date(2027, 4, 1), **over):
    return services.create_draft_policy(
        actor=admin, leave_type_code="CL", values={**COMPLETE, **over}, effective_from=start
    )


def test_the_same_policy_version_activated_twice_is_activated_once(admin):
    draft = _policy_draft(admin)
    results = together(
        [
            lambda actor=actor: services.activate_policy(
                actor=actor, policy_id=draft.pk, reason="Approved"
            )
            for actor in (admin.checker, admin.checker2)
        ]
    )
    won = [r for r in results if isinstance(r, LeavePolicyVersion)]
    lost = [r for r in results if not isinstance(r, LeavePolicyVersion)]
    assert len(won) == 1 and len(lost) == 1, results
    assert isinstance(lost[0], LeaveStateError) and render(lost[0]).status_code == 409
    assert LeavePolicyVersion.objects.get(pk=draft.pk).status == LifecycleStatus.ACTIVE
    assert audit_count("leave.policy_activated") == 1


def test_overlapping_policy_activations_give_one_active_version(admin):
    first = _policy_draft(admin)
    second = _policy_draft(admin)
    results = together(
        [
            lambda pk=pk, actor=actor: services.activate_policy(
                actor=actor, policy_id=pk, reason="Approved"
            )
            for pk, actor in ((first.pk, admin.checker), (second.pk, admin.checker2))
        ]
    )
    won = [r for r in results if isinstance(r, LeavePolicyVersion)]
    lost = [r for r in results if not isinstance(r, LeavePolicyVersion)]
    assert len(won) == 1 and len(lost) == 1, results
    assert isinstance(lost[0], PeriodOverlap) and render(lost[0]).status_code == 409
    assert (
        LeavePolicyVersion.objects.filter(
            leave_type__code="CL", status=LifecycleStatus.ACTIVE
        ).count()
        == 1
    )
    assert audit_count("leave.policy_activated") == 1


def test_an_edit_racing_an_activation_never_leaves_the_digest_out_of_step(admin):
    draft = _policy_draft(admin)
    results = together(
        [
            lambda: services.update_draft_policy(
                actor=admin, policy_id=draft.pk, values={"notice_days": 9}
            ),
            lambda: services.activate_policy(
                actor=admin.checker, policy_id=draft.pk, reason="Approved"
            ),
        ]
    )
    edit, activation = results
    assert isinstance(activation, LeavePolicyVersion), activation  # the checker is not an editor
    assert isinstance(edit, LeavePolicyVersion) or isinstance(edit, LeaveStateError), edit
    row = LeavePolicyVersion.objects.select_related("leave_type").get(pk=draft.pk)
    assert row.status == LifecycleStatus.ACTIVE
    from apps.leave import policy

    assert row.params_digest == policy.digest_of(policy.policy_payload(row, "CL"))
    # the activated values are exactly the ones that were digested: an edit that won the race is
    # in the row, one that lost was refused and is not
    assert (row.notice_days == 9) == isinstance(edit, LeavePolicyVersion)


def test_a_checker_who_edits_while_activating_is_never_both(admin):
    """Maker-checker under a race: whoever edits becomes a maker. Either the activation wins and
    the edit is refused as 'not a draft', or the edit wins and the activation is refused."""
    draft = _policy_draft(admin)
    checker = admin.checker
    results = together(
        [
            lambda: services.update_draft_policy(
                actor=checker, policy_id=draft.pk, values={"notice_days": 8}
            ),
            lambda: services.activate_policy(actor=checker, policy_id=draft.pk, reason="Approved"),
        ]
    )
    edit, activation = results
    edited = not isinstance(edit, Exception)
    activated = not isinstance(activation, Exception)
    assert not (edited and activated), results
    if edited:
        assert isinstance(activation, MakerCheckerViolation), activation
    else:
        assert isinstance(edit, LeaveStateError), edit
    row = LeavePolicyVersion.objects.get(pk=draft.pk)
    assert row.status == (LifecycleStatus.ACTIVE if activated else LifecycleStatus.DRAFT)
    if activated:
        assert row.activated_by_id == checker.pk and checker.pk not in row.editor_ids
    else:
        assert checker.pk in row.editor_ids


# --- only the expected conflicts are translated ---


def test_an_unrelated_integrity_error_is_not_turned_into_a_409(admin, monkeypatch):
    from django.db import IntegrityError

    def broken(**kwargs):
        raise IntegrityError("some other constraint")

    monkeypatch.setattr(services, "record", broken)
    with pytest.raises(IntegrityError, match="some other constraint"):
        services.create_draft_year(actor=admin)
    assert LeaveYearConfig.objects.count() == 0  # and nothing was left half-written
