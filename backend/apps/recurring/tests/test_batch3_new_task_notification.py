"""Batch 3 (B3-2): in-app notice to the assignee when a scheduled responsibility task is generated
(plan rev 2.2 §2.5 and §5, tests T2-1 to T2-16).

Titles: "New task: …", "New task (generated late): …" (the generator's own `recovered` flag:
an earlier date, more than 60 s after the run time, or a same-day recovery) and "Already late: …"
(resolution overdue on arrival only). Times in IST; no deadline sentence without a running
resolution clock. In-app only, written in the generation transaction, deduplicated per task and
recipient, active logins only.
"""

from datetime import date, time
from importlib import import_module
from unittest import mock

import pytest
from django.core import mail
from django.core.management import call_command
from django.forms.models import model_to_dict

from apps.accounts.models import User
from apps.core.errors import ConflictError
from apps.notifications import services as notification_services
from apps.notifications.models import EmailStatus, Notification, NotificationKind
from apps.org.services import update_employee
from apps.overdue.models import OverdueCase
from apps.recurring import generator
from apps.recurring import services as rs
from apps.recurring.models import Responsibility, ScheduleOccurrence
from apps.sla.models import SlaSetting
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskTemplate

from .scheduled_helpers import at, duty, ist, only, run, task_of, task_type, tick

pytestmark = pytest.mark.django_db

KIND = NotificationKind.TASK_GENERATED
SCHEDULED = "05 Oct 2026, 10:00 IST"
DEADLINE = "05 Oct 2026, 12:00 IST"


def _new_task_notices(**where):
    return Notification.objects.filter(kind=KIND, **where)


def _notice(task):
    return _new_task_notices(task=task).get()


def _assigned(admin_user, ops, template=None, **kwargs):
    """A daily 10:00 duty owned by Rahul, the only active schedule."""
    if template is None:
        template = task_type("ASSIGNMENT")  # FEED_UPLOAD_2H: 10:00 -> 12:00, no acknowledgment
    return only(duty(ops["rahul_emp"], admin_user, template=template, **kwargs))


def _label(task):
    return f"{task.reference} {task.title}"


# --- T2-1 / T2-2: on time vs generated late (59 / 60 / 61 s) -------------------------------------


def test_t2_1_on_time_task_gets_one_in_app_notice(admin_user, ops):
    schedule = _assigned(admin_user, ops)
    run(2026, 10, 5, 10, 0, 59)
    task = task_of(schedule)
    notice = _notice(task)
    assert notice.recipient == ops["rahul"]
    assert notice.title == f"New task: {_label(task)}"
    assert notice.body == f"Scheduled time: {SCHEDULED}. Deadline: {DEADLINE}."
    assert notice.email_status == EmailStatus.NOT_REQUIRED
    assert notice.dedup_key == f"task-new:{task.pk}:{ops['rahul'].pk}"
    assert notice.clock is None
    assert _new_task_notices().count() == 1
    assert mail.outbox == []
    assert notification_services.send_pending_emails() == 0


@pytest.mark.parametrize(("second", "late"), [(0, False), (59, False), (60, False), (61, True)])
def test_t2_2_more_than_60_seconds_after_the_run_time_is_generated_late(
    admin_user, ops, second, late
):
    schedule = _assigned(admin_user, ops)
    minute, second = divmod(second, 60)
    run(2026, 10, 5, 10, minute, second)
    task = task_of(schedule)
    notice = _notice(task)
    if late:
        assert notice.title == f"New task (generated late): {_label(task)}"
        assert notice.body == (
            f"Generated 1 minute after its scheduled time ({SCHEDULED}). "
            f"The original deadline ({DEADLINE}) is unchanged."
        )
    else:
        assert notice.title == f"New task: {_label(task)}"


# --- T2-3 to T2-6: catch-up, overdue on arrival, acknowledgment-only, dependency -----------------


def test_t2_3_earlier_date_catch_up_not_overdue_is_generated_late(admin_user, ops):
    schedule = _assigned(
        admin_user,
        ops,
        template=task_type("ASSIGNMENT", rule="BROKER_MAPPING_24H"),
        frequency="WEEKLY",
        weekdays=[0],
    )  # Mondays, 24 h resolution
    run(2026, 10, 6, 9, 0)  # the scheduler was down on Monday; caught up on Tuesday 09:00
    task = task_of(schedule)
    assert task.occurrence_date == date(2026, 10, 5)
    notice = _notice(task)
    assert notice.title == f"New task (generated late): {_label(task)}"
    assert notice.body == (
        f"Generated 23 hours after its scheduled time ({SCHEDULED}). "
        "The original deadline (06 Oct 2026, 10:00 IST) is unchanged."
    )


def test_t2_4_resolution_overdue_on_arrival_is_already_late(admin_user, ops):
    schedule = _assigned(admin_user, ops)
    run(2026, 10, 5, 12, 30)
    task = task_of(schedule)
    notice = _notice(task)
    assert notice.title == f"Already late: {_label(task)}"
    assert notice.body == (
        f"Generated after its scheduled time ({SCHEDULED}); its deadline ({DEADLINE}) has "
        "already passed. The original deadline is unchanged."
    )


def test_t2_4b_on_time_but_deadline_before_the_run_time_is_already_late(admin_user, ops):
    """An end-of-day rule with a run time after work end (D2 situation): generated ON TIME, but
    the deadline had already passed, so the body does not claim it was generated late."""
    SlaSetting.objects.update_or_create(pk=1, defaults={"company_work_end": time(18, 0)})
    schedule = _assigned(
        admin_user,
        ops,
        run_time=time(23, 30),
        template=task_type("ASSIGNMENT", rule="MAIL_SAME_DAY"),
    )
    run(2026, 10, 5, 23, 30)
    task = task_of(schedule)
    notice = _notice(task)
    assert notice.title == f"Already late: {_label(task)}"
    assert notice.body == (
        "Scheduled time: 05 Oct 2026, 23:30 IST. Its deadline (05 Oct 2026, 18:00 IST) had "
        "already passed when it was generated. The deadline is unchanged."
    )
    assert "Generated after" not in notice.body


def test_t2_5_acknowledgment_only_overdue_is_not_already_late(admin_user, ops):
    broker = TaskTemplate.objects.get(code="BROKER_MAPPING")  # resolution 24 h, ack 2 h
    schedule = _assigned(admin_user, ops, template=broker)
    run(2026, 10, 5, 12, 30)
    task = task_of(schedule)
    facts = generator.sla.arrival_facts(task)
    assert (facts["resolution_overdue_on_arrival"], facts["ack_overdue_on_arrival"]) == (
        False,
        True,
    )
    notice = _notice(task)
    assert notice.title == f"New task (generated late): {_label(task)}"
    assert notice.body == (
        f"Generated 2 hours 30 minutes after its scheduled time ({SCHEDULED}). "
        "The original deadline (06 Oct 2026, 10:00 IST) is unchanged."
    )


@pytest.mark.parametrize(
    ("parts", "title", "body"),
    [
        (
            (12, 0),
            "New task (generated late)",
            f"Generated 2 hours after its scheduled time ({SCHEDULED}).",
        ),
        ((10, 0), "New task", f"Scheduled time: {SCHEDULED}."),
    ],
)
def test_t2_6_dependency_task_waiting_has_no_deadline_sentence(admin_user, ops, parts, title, body):
    recon = TaskTemplate.objects.get(code="RECONCILIATION")  # DEPENDENCY on Brokerage
    schedule = _assigned(admin_user, ops, template=recon)
    run(2026, 10, 5, *parts)
    task = task_of(schedule)
    assert generator.sla.arrival_facts(task)["resolution_overdue_on_arrival"] is None
    notice = _notice(task)
    assert notice.title == f"{title}: {_label(task)}"
    assert notice.body == body
    assert "Already late" not in notice.title and "deadline" not in notice.body


def test_t2_6b_no_sla_at_all_has_no_deadline_sentence(admin_user, ops):
    schedule = only(duty(ops["rahul_emp"], admin_user))  # no task type, no clock
    run(2026, 10, 5, 10, 0)
    assert _notice(task_of(schedule)).body == f"Scheduled time: {SCHEDULED}."


# --- T2-7 / T2-8: idempotency and rollback -------------------------------------------------------


def test_t2_7_repeated_runs_and_generate_today_give_one_notice(admin_user, ops):
    schedule = _assigned(admin_user, ops)
    for minute in (0, 1, 2):
        run(2026, 10, 5, 10, minute)
    with at(2026, 10, 5, 10, 3):
        assert [r["result"] for r in generator.generate_today(schedule.responsibility)] == [
            "existing"
        ]
    task = task_of(schedule)
    notification_services.notify_task_generated(task, recovered=False)  # a retried call
    notification_services.notify_task_generated(task, recovered=True)
    assert _new_task_notices().count() == 1
    assert _notice(task).title.startswith("New task: ")  # the first one is kept


def test_t2_7b_generate_today_notifies_once(admin_user, ops):
    schedule = _assigned(admin_user, ops)
    with at(2026, 10, 5, 10, 0, 30):
        assert [r["result"] for r in generator.generate_today(schedule.responsibility)] == [
            "generated"
        ]
    run(2026, 10, 5, 10, 1)
    assert _new_task_notices().count() == 1


@pytest.mark.parametrize("where", ["notification", "after_notification"])
def test_t2_8_failure_after_task_creation_rolls_everything_back(admin_user, ops, where):
    schedule = _assigned(admin_user, ops)
    real = notification_services.notify_task_generated

    def notify_then_fail(task, recovered):
        if where == "after_notification":
            real(task, recovered)
            assert _new_task_notices(task=task).count() == 1  # written, then rolled back
        raise RuntimeError("boom")

    with mock.patch.object(generator, "notify_task_generated", side_effect=notify_then_fail):
        assert run(2026, 10, 5, 10, 0)["failed"] == 1
    assert not Task.objects.filter(schedule=schedule).exists()
    assert not _new_task_notices().exists()
    row = ScheduleOccurrence.objects.get(schedule=schedule)
    assert row.status == "FAILED" and row.task is None


# --- T2-9 to T2-13: who never gets a TASK_GENERATED notice ---------------------------------------


def test_t2_9_skipped_missed_failed_paused_and_one_off_paused_never_notify(admin_user, ops):
    nobody = only(duty(None, admin_user, template=task_type("ASSIGNMENT")))
    run(2026, 10, 5, 10, 0)
    assert ScheduleOccurrence.objects.get(schedule=nobody).status == "SKIPPED"
    assert not _new_task_notices().exists()

    missed = _assigned(admin_user, ops)  # Monday and Tuesday due; the scheduler was down
    run(2026, 10, 6, 10, 0)
    statuses = dict(
        ScheduleOccurrence.objects.filter(schedule=missed).values_list("occurrence_date", "status")
    )
    assert statuses == {date(2026, 10, 5): "MISSED", date(2026, 10, 6): "GENERATED"}
    assert list(_new_task_notices().values_list("task__occurrence_date", flat=True)) == [
        date(2026, 10, 6)
    ]

    failing = _assigned(admin_user, ops, start=date(2026, 10, 7))
    with mock.patch.object(generator, "create_scheduled_task", side_effect=RuntimeError("x")):
        run(2026, 10, 7, 10, 0)
    assert ScheduleOccurrence.objects.get(schedule=failing).status == "FAILED"
    run(2026, 10, 7, 10, 5)  # FAILED is never retried
    assert _new_task_notices().count() == 1

    paused = _assigned(admin_user, ops, start=date(2026, 10, 8))
    with at(2026, 10, 8, 9, 0):
        paused.refresh_from_db()
        rs.update_schedule(
            actor=admin_user, schedule=paused, version=paused.version, is_active=False
        )
    run(2026, 10, 8, 10, 0)
    assert not ScheduleOccurrence.objects.filter(schedule=paused).exists()

    once = only(
        duty(
            ops["rahul_emp"],
            admin_user,
            template=task_type("ASSIGNMENT"),
            frequency="ONCE",
            run_date=date(2026, 10, 13),
            start=date(2026, 10, 1),
            end=date(2026, 10, 31),
        )
    )
    for day, active in ((12, False), (14, True)):
        with at(2026, 10, day, 9, 0):
            once.refresh_from_db()
            rs.update_schedule(
                actor=admin_user, schedule=once, version=once.version, is_active=active
            )
    run(2026, 10, 14, 9, 1)
    assert not Task.objects.filter(schedule=once).exists()
    assert generator._once_note_exists(once, date(2026, 10, 13))
    assert _new_task_notices().count() == 1  # still only Tuesday's task


def _set_active(admin_user, employee, active, *parts):
    with at(*parts):
        employee.refresh_from_db()
        update_employee(
            actor=admin_user, employee=employee, version=employee.version, is_active=active
        )
        employee.refresh_from_db()


def test_t2_10_recovered_skips_notify_once_as_generated_late(admin_user, ops):
    feed = Responsibility.objects.get(code="FEED_UPLOAD")  # seeded, nobody owns it
    run(2026, 10, 5, 10, 0)
    with at(2026, 10, 5, 10, 20):
        rs.assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["amit_emp"],
            effective_from=date(2026, 10, 5),
        )
    run(2026, 10, 5, 10, 21)
    task = Task.objects.get(responsibility=feed)
    notice = _notice(task)
    assert notice.recipient == ops["amit"]
    assert notice.title == f"New task (generated late): {_label(task)}"
    assert notice.body.startswith(f"Generated 21 minutes after its scheduled time ({SCHEDULED})")

    # the same inactive owner reactivated the same day (B3-3)
    _set_active(admin_user, ops["amit_emp"], False, 2026, 10, 6, 9, 0)
    run(2026, 10, 6, 10, 0)
    assert (
        generator._owner_skip(
            ScheduleOccurrence.objects.get(
                schedule__responsibility=feed, occurrence_date=date(2026, 10, 6)
            ).detail
        )
        == "inactive"
    )
    _set_active(admin_user, ops["amit_emp"], True, 2026, 10, 6, 10, 30)
    run(2026, 10, 6, 10, 31)
    tuesday = Task.objects.get(responsibility=feed, occurrence_date=date(2026, 10, 6))
    assert _notice(tuesday).title == f"New task (generated late): {_label(tuesday)}"
    run(2026, 10, 6, 10, 32)
    assert _new_task_notices().count() == 2


def test_t2_10b_recovery_within_the_first_minute_says_less_than_a_minute(admin_user, ops):
    feed = Responsibility.objects.get(code="FEED_UPLOAD")
    run(2026, 10, 5, 10, 0, 0)  # skipped: nobody owns it
    with at(2026, 10, 5, 10, 0, 20):
        rs.assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["amit_emp"],
            effective_from=date(2026, 10, 5),
        )
    run(2026, 10, 5, 10, 0, 40)
    task = Task.objects.get(responsibility=feed)
    notice = _notice(task)
    assert notice.title == f"New task (generated late): {_label(task)}"  # a recovery is late
    assert notice.body == (
        f"Generated less than a minute after its scheduled time ({SCHEDULED}). "
        f"The original deadline ({DEADLINE}) is unchanged."
    )


def test_t2_11_replacement_owner_same_day_gets_one_generated_late_notice(admin_user, ops):
    """Approved D-29 (18 Oct): the replacement owner's day is recovered, and like every
    recovery it is announced once as generated late (previously: no task, no notice)."""
    feed = Responsibility.objects.get(code="FEED_UPLOAD")
    with at(2026, 10, 1, 9, 0):
        rs.assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["rahul_emp"],
            effective_from=date(2026, 10, 1),
        )
    _set_active(admin_user, ops["rahul_emp"], False, 2026, 10, 5, 9, 0)
    run(2026, 10, 5, 10, 0)
    with at(2026, 10, 5, 10, 30):
        rs.assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["amit_emp"],
            effective_from=date(2026, 10, 5),
        )
    run(2026, 10, 5, 10, 31)
    task = Task.objects.get(responsibility=feed)
    assert task.assigned_to == ops["amit_emp"]
    notice = _new_task_notices().get()
    assert notice.recipient == ops["amit"]
    assert notice.title == f"New task (generated late): {_label(task)}"
    run(2026, 10, 5, 10, 40)
    assert _new_task_notices().count() == 1


@pytest.mark.parametrize("login", ["inactive", "none"])
def test_t2_12_assignee_without_an_active_login_is_not_notified(admin_user, ops, login):
    if login == "inactive":
        User.objects.filter(pk=ops["rahul"].pk).update(is_active=False)
    else:
        type(ops["rahul_emp"]).objects.filter(pk=ops["rahul_emp"].pk).update(user=None)
    schedule = _assigned(admin_user, ops)
    assert run(2026, 10, 5, 10, 0)["generated"] == 1
    task = task_of(schedule)
    assert task.assigned_to == ops["rahul_emp"]
    assert not _new_task_notices().exists()


def test_t2_13_manual_tasks_still_get_no_notice(ops, new_task):
    with at(2026, 10, 5, 9, 0):
        task = new_task(ops["manager"], ops["rahul_emp"])
    assert task.source != "SCHEDULED"
    assert not _new_task_notices().exists()


# --- T2-14 / T2-15: transfers and deletion -------------------------------------------------------


def test_t2_14_transfer_keeps_only_the_existing_reassigned_pair(admin_user, ops):
    feed = Responsibility.objects.get(code="FEED_UPLOAD")
    with at(2026, 10, 1, 9, 0):
        rs.assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["rahul_emp"],
            effective_from=date(2026, 10, 1),
        )
    run(2026, 10, 5, 10, 0)
    task = Task.objects.get(responsibility=feed)
    assert _notice(task).recipient == ops["rahul"]
    with at(2026, 10, 5, 10, 30):
        rs.assign_owner(
            actor=admin_user,
            responsibility=feed,
            employee=ops["amit_emp"],
            effective_from=date(2026, 10, 5),
        )
    task.refresh_from_db()
    assert task.assigned_to == ops["amit_emp"]
    moved = Notification.objects.filter(kind=NotificationKind.TASK_REASSIGNED)
    assert sorted(moved.values_list("recipient_id", flat=True)) == sorted(
        [ops["rahul"].pk, ops["amit"].pk]
    )
    assert _new_task_notices().count() == 1  # Rahul's, from generation; nothing new for Amit
    run(2026, 10, 5, 10, 31)
    assert _new_task_notices().count() == 1


def test_t2_15_deleting_a_generated_task_unlinks_its_notice(admin_user, ops, admin_client):
    schedule = _assigned(admin_user, ops)
    run(2026, 10, 5, 10, 0)
    task = task_of(schedule)
    notice = _notice(task)
    with at(2026, 10, 5, 10, 30):
        task.refresh_from_db()
        task_services.delete_task(actor=admin_user, task=task, version=task.version)
    notice.refresh_from_db()
    assert notice.task is None and notice.kind == KIND
    assert notice.title.startswith("New task: ")  # the text is kept


def test_t2_15b_refused_delete_leaves_the_notice_unchanged(admin_user, ops):
    schedule = _assigned(admin_user, ops)
    run(2026, 10, 5, 10, 0)
    tick(2026, 10, 5, 12, 1)  # overdue: the checker opens an overdue case
    task = task_of(schedule)
    assert OverdueCase.objects.filter(task=task).exists()
    before = model_to_dict(_notice(task))
    with at(2026, 10, 5, 12, 5), pytest.raises(ConflictError):
        task.refresh_from_db()
        task_services.delete_task(actor=admin_user, task=task, version=task.version)
    assert model_to_dict(_notice(task)) == before


# --- T2-16: model choices and migration state -----------------------------------------------------


def test_t2_16_kind_is_last_and_the_migration_state_agrees():
    # Lead Phase 2 added FOLLOWUP_DUE after TASK_GENERATED (migration 0006) and Redemption Phase 5
    # added PORTFOLIO_UPDATE after FOLLOWUP_DUE (migration 0007) and REDEMPTION after it (migration
    # 0008), and Leave Phase 4 appended its four kinds after REDEMPTION (migration 0009) and the
    # Insurance integration appended its three renewal kinds after those (migration 0010) and its
    # two verification work kinds after them (migration 0011), so this guard pins TASK_GENERATED as
    # the last value *of the Batch 3 state* that migration 0005 recorded, and every later kind as
    # appended after it, in order, never inserted before it.
    values = list(NotificationKind.values)
    batch3 = NotificationKind.choices[: values.index("TASK_GENERATED") + 1]
    assert values[values.index("TASK_GENERATED") :] == [
        "TASK_GENERATED",
        "FOLLOWUP_DUE",
        "PORTFOLIO_UPDATE",
        "REDEMPTION",
        "LEAVE_REQUEST",
        "LEAVE_DECISION",
        "LEAVE_REMINDER",
        "LEAVE_ESCALATE",
        "INS_RENEWAL_DUE",
        "INS_RENEWAL_CASE",
        "INS_RENEWAL_FLAG",
        "INS_WORK",
        "INS_WORK_FLAG",
    ]
    assert NotificationKind.TASK_GENERATED.label == "New scheduled task assigned to you"
    assert all(len(v) <= Notification._meta.get_field("kind").max_length for v in values)
    module = import_module("apps.notifications.migrations.0005_alter_notification_kind")
    migration = module.Migration
    assert migration.dependencies == [("notifications", "0004_alter_notification_kind")]
    (operation,) = migration.operations
    assert list(operation.field.choices) == list(batch3)
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)  # exits 1 on drift


def test_t2_16b_run_time_is_shown_in_ist(admin_user, ops):
    schedule = _assigned(admin_user, ops, run_time=time(18, 45))
    run(2026, 10, 5, 18, 45)
    body = _notice(task_of(schedule)).body
    assert "05 Oct 2026, 18:45 IST" in body
    assert ist(2026, 10, 5, 18, 45).utcoffset().total_seconds() == 19800
