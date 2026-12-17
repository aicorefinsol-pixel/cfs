"""Phase 5, package 3: in-app notifications, the reminder / escalation schedule (business days of
the company calendar: Sunday off, Saturdays working only on the 1st and 3rd), the highest-due-stage
rule, recipients and NO_RECIPIENT, idempotency, failure atomicity, the Celery task and heartbeat.
The job takes `now`, and verification happens at a fixed instant (Friday 20 Nov 2026, 10:00 IST),
so no test depends on the real clock."""

from datetime import UTC, date, datetime, timedelta

import pytest
import time_machine

from apps.accounts import roles
from apps.calendars import services as calendar
from apps.calendars.models import CalendarDay
from apps.command_center import services as command_center
from apps.command_center.heartbeat import JOBS, PORTFOLIO_UPDATE_JOB
from apps.command_center.models import SchedulerHeartbeat
from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.notifications.models import EmailStatus, Notification, NotificationKind
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import portfolio_reminders as reminders
from apps.redemptions import portfolio_updates, tasks
from apps.redemptions.models import PortfolioUpdateEvent
from apps.redemptions.tests.pu_helpers import at, item_of, verified_execution
from apps.redemptions.tests.test_db_integrity_0004 import other_client  # noqa: F401
from apps.verification.tests.support import complete_kyc

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("open_recording")]
STAGE_EVENTS = (
    "pu.reminder_sent",
    "pu.escalation_sent",
    "pu.followup_due_sent",
    "pu.no_recipient",
    "pu.stage_skipped",
)
ANCHOR = "2026-11-20"  # the IST date of the verification


def ist(year, month, day, hour=10):
    return datetime(year, month, day, hour, tzinfo=IST)


def run(*when):
    return reminders.run_portfolio_update_reminders(now=ist(*when))


@pytest.fixture
def handlers(ops_a, ops_b, ops_c):
    return ops_a, ops_b, ops_c


@pytest.fixture
def manager(make_user, rm_emp):
    """The RM's reporting manager (the default escalation recipient)."""
    employee = EmployeeFactory(
        user=make_user(roles.EMPLOYEE, email="manager@example.com"),
        email="manager@example.com",
        full_name="Manager Mona",
    )
    Employee.objects.filter(pk=rm_emp.pk).update(reporting_manager=employee)
    return employee


@pytest.fixture
def designated(make_user, settings):
    employee = EmployeeFactory(
        user=make_user(roles.OPERATIONS_MANAGER, email="ops-manager@example.com"),
        email="ops-manager@example.com",
        full_name="Ops Manager Omar",
    )
    settings.REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL = "ops-manager@example.com"
    return employee


@pytest.fixture
def obligation(kyc_client, rm_emp, handlers):
    with at(0):
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RM1"))
    return item.obligation


def _stage_events(ob):
    return list(
        ob.events.filter(action__in=STAGE_EVENTS).order_by("pk").values_list("action", "stage_key")
    )


def _notes(user):
    return list(
        Notification.objects.filter(
            recipient=user, kind=NotificationKind.PORTFOLIO_UPDATE
        ).order_by("pk")
    )


# --- the calendar the tests rely on ----------------------------------------------------------


def test_the_business_day_counts_used_below():
    start = date(2026, 11, 20)  # a Friday
    assert reminders.business_days_after(start, date(2026, 11, 20)) == 0
    assert reminders.business_days_after(start, date(2026, 11, 21)) == 1  # 3rd Saturday works
    assert reminders.business_days_after(start, date(2026, 11, 22)) == 1  # Sunday off
    assert reminders.business_days_after(start, date(2026, 11, 24)) == 3
    assert reminders.business_days_after(start, date(2026, 11, 28)) == 6  # 4th Saturday is off
    assert reminders.business_days_after(start, date(2026, 11, 30)) == 7
    assert reminders.business_days_after(start, date(2026, 12, 8)) == 14
    assert reminders.business_days_after(start, date(2027, 12, 8)) > 366 - 100  # long ranges work


# --- the initial notification ----------------------------------------------------------------


def test_the_initial_notification_goes_to_the_responsible_rm_in_app_only(obligation, rm_emp):
    notes = _notes(rm_emp.user)
    assert len(notes) == 1
    note = notes[0]
    assert note.email_status == EmailStatus.NOT_REQUIRED  # no e-mail, ever
    assert note.dedup_key == f"pu:{obligation.pk}:open:{rm_emp.user.pk}"
    assert "UTR RM1" in note.body and "40000" in note.body
    assert obligation.client.name in note.title


def test_a_second_redemption_adds_a_short_update_and_a_retry_adds_nothing(
    obligation, kyc_client, rm_emp, handlers
):
    with at(1):
        second = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RM2"))
    assert len(_notes(rm_emp.user)) == 2
    key = f"pu:{obligation.pk}:item{second.pk}:{rm_emp.user.pk}"
    assert _notes(rm_emp.user)[1].dedup_key == key
    reminders.notify_created(obligation, second, created=False)  # the same event again
    assert len(_notes(rm_emp.user)) == 2


# --- the schedule ----------------------------------------------------------------------------


def test_nothing_is_sent_before_three_business_days(obligation, rm_emp):
    for when in ((2026, 11, 20), (2026, 11, 21), (2026, 11, 22), (2026, 11, 23)):
        assert run(*when)["sent"] == 0
    assert _stage_events(obligation) == []
    assert len(_notes(rm_emp.user)) == 1  # only the initial one


def test_the_rm_reminder_comes_after_three_business_days_exactly_once(obligation, rm_emp):
    assert run(2026, 11, 24)["sent"] == 1
    assert _stage_events(obligation) == [("pu.reminder_sent", f"rm:3:{ANCHOR}")]
    reminder = _notes(rm_emp.user)[-1]
    assert reminder.dedup_key == f"pu:{obligation.pk}:rm:3:{ANCHOR}:{rm_emp.user.pk}"
    for _ in range(3):  # retries, a second worker, the next hour: no duplicate
        assert run(2026, 11, 24, 15) == {
            "checked": 1,
            "sent": 0,
            "no_recipient": 0,
            "skipped": 0,
            "error": 0,
        }
    assert len(_stage_events(obligation)) == 1 and len(_notes(rm_emp.user)) == 2


def test_the_first_escalation_after_seven_and_then_every_seven_business_days(
    obligation, rm_emp, manager
):
    run(2026, 11, 24)  # the RM reminder
    assert run(2026, 11, 27)["sent"] == 0  # 6 business days: nothing new
    assert run(2026, 11, 30)["sent"] == 1  # 7
    assert run(2026, 12, 7)["sent"] == 0  # 13
    assert run(2026, 12, 8)["sent"] == 1  # 14
    assert run(2026, 12, 16)["sent"] == 0  # 20
    assert run(2026, 12, 17)["sent"] == 1  # 21, and so on until the obligation is closed
    assert _stage_events(obligation) == [
        ("pu.reminder_sent", f"rm:3:{ANCHOR}"),
        ("pu.escalation_sent", f"esc:1:{ANCHOR}"),
        ("pu.escalation_sent", f"esc:2:{ANCHOR}"),
        ("pu.escalation_sent", f"esc:3:{ANCHOR}"),
    ]
    assert [n.dedup_key for n in _notes(manager.user)] == [
        f"pu:{obligation.pk}:esc:{n}:{ANCHOR}:{manager.user.pk}" for n in (1, 2, 3)
    ]


def test_a_holiday_moves_the_reminder_and_a_sunday_never_counts(obligation):
    CalendarDay.objects.create(
        calendar=calendar.company_calendar(),
        date=date(2026, 11, 23),
        kind="HOLIDAY",
        name="Festival",
    )
    assert run(2026, 11, 24)["sent"] == 0  # Sat 21 = 1, Mon 23 is a holiday, Tue 24 = 2
    assert run(2026, 11, 22)["sent"] == 0  # a Sunday
    assert run(2026, 11, 25)["sent"] == 1  # 3
    assert _stage_events(obligation) == [("pu.reminder_sent", f"rm:3:{ANCHOR}")]


def test_after_downtime_only_the_highest_due_stage_is_sent_and_the_rest_are_recorded(
    obligation, rm_emp, manager
):
    summary = run(2026, 12, 8)  # never ran before: the RM reminder, esc 1 and esc 2 are all due
    assert summary["sent"] == 1 and summary["skipped"] == 2
    assert _stage_events(obligation) == [
        ("pu.escalation_sent", f"esc:2:{ANCHOR}"),
        ("pu.stage_skipped", f"skip:rm:3:{ANCHOR}"),
        ("pu.stage_skipped", f"skip:esc:1:{ANCHOR}"),
    ]
    assert len(_notes(manager.user)) == 1 and len(_notes(rm_emp.user)) == 1  # initial only
    skipped = obligation.events.get(stage_key=f"skip:esc:1:{ANCHOR}")
    assert skipped.details["sent_instead"] == f"esc:2:{ANCHOR}"
    assert run(2026, 12, 8, 18) == {
        "checked": 1,
        "sent": 0,
        "no_recipient": 0,
        "skipped": 0,
        "error": 0,
    }
    assert len(_stage_events(obligation)) == 3  # a retry records nothing


def test_a_newer_pending_item_never_resets_the_clock(
    obligation, kyc_client, rm_emp, handlers, manager
):
    with at(24 * 7):  # a second redemption a week later
        item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RM3"))
    run(2026, 11, 30)  # still measured from the OLDEST item (20 Nov): 7 business days
    assert _stage_events(obligation) == [
        ("pu.escalation_sent", f"esc:1:{ANCHOR}"),
        ("pu.stage_skipped", f"skip:rm:3:{ANCHOR}"),
    ]


# --- recipients ------------------------------------------------------------------------------


def test_the_designated_operations_manager_is_preferred_to_the_reporting_manager(
    obligation, manager, designated
):
    run(2026, 11, 30)
    assert len(_notes(designated.user)) == 1 and _notes(manager.user) == []


def test_the_reporting_manager_is_the_fallback_when_nobody_is_designated(obligation, manager):
    run(2026, 11, 30)
    assert len(_notes(manager.user)) == 1


def test_an_inactive_designated_manager_falls_back_to_the_reporting_manager(
    obligation, manager, designated
):
    designated.user.is_active = False
    designated.user.save()
    run(2026, 11, 30)
    assert len(_notes(manager.user)) == 1 and _notes(designated.user) == []


def test_with_nobody_to_escalate_to_a_no_recipient_event_is_recorded_once_and_counted(obligation):
    first = run(2026, 11, 30)
    assert first["no_recipient"] == 1 and first["sent"] == 0 and first["skipped"] == 1
    events = obligation.events.filter(action="pu.no_recipient")
    assert events.count() == 1
    event = events.get()
    assert event.stage_key == f"esc:1:{ANCHOR}" and "reporting manager" in event.reason
    assert Notification.objects.filter(kind=NotificationKind.PORTFOLIO_UPDATE).count() == 1
    again = run(2026, 11, 30, 16)
    assert (
        again["no_recipient"] == 0
        and obligation.events.filter(action="pu.no_recipient").count() == 1
    )  # once for that stage


def test_an_rm_without_an_active_login_gets_a_no_recipient_event_for_the_reminder(
    obligation, rm_emp
):
    rm_emp.user.is_active = False
    rm_emp.user.save()
    assert run(2026, 11, 24)["no_recipient"] == 1
    assert _stage_events(obligation) == [("pu.no_recipient", f"rm:3:{ANCHOR}")]


def test_the_recipient_resolver_is_configurable(obligation, manager, settings, make_user):
    other = EmployeeFactory(
        user=make_user(roles.EMPLOYEE, email="custom@example.com"), email="custom@example.com"
    )
    settings.REDEMPTION_PORTFOLIO_ESCALATION_RESOLVER = f"{__name__}.custom_resolver"
    custom_resolver.user = other.user
    run(2026, 11, 30)
    assert len(_notes(other.user)) == 1 and _notes(manager.user) == []


def custom_resolver(obligation):
    return custom_resolver.user, None


def test_the_intervals_are_configurable(obligation, settings, rm_emp):
    settings.REDEMPTION_PORTFOLIO_REMINDER_DAYS = 1
    assert run(2026, 11, 21)["sent"] == 1  # one business day after Friday = Saturday
    assert _stage_events(obligation) == [("pu.reminder_sent", f"rm:1:{ANCHOR}")]


# --- Unable to Assess re-anchors the clock ---------------------------------------------------


def _unable(rm_emp, obligation, follow_up, today=(2026, 11, 23)):
    with time_machine.travel(ist(*today), tick=False):
        return portfolio_updates.record_unable(
            actor=rm_emp.user,
            obligation_id=obligation.pk,
            reason="Client is travelling",
            next_followup_on=follow_up,
        )


def test_an_unable_obligation_is_reminded_from_its_follow_up_date(obligation, rm_emp, manager):
    _unable(rm_emp, obligation, date(2026, 11, 30))
    assert run(2026, 11, 27)["sent"] == 0  # the 20 Nov redemption would be 5 days old: paused
    assert run(2026, 11, 30)["sent"] == 1  # the follow-up date itself
    assert run(2026, 12, 2)["sent"] == 0
    assert run(2026, 12, 3)["sent"] == 1  # 3 business days after the follow-up date
    assert run(2026, 12, 8)["sent"] == 1  # 7 business days after it
    assert _stage_events(obligation) == [
        ("pu.followup_due_sent", "fu:2026-11-30"),
        ("pu.reminder_sent", "rm:3:2026-11-30"),
        ("pu.escalation_sent", "esc:1:2026-11-30"),
    ]
    assert _notes(rm_emp.user)[1].title.startswith("Portfolio update follow-up due")


def test_resuming_returns_the_clock_to_the_oldest_item(obligation, rm_emp):
    _unable(rm_emp, obligation, date(2026, 11, 30))
    with time_machine.travel(ist(2026, 11, 24), tick=False):
        portfolio_updates.resume_assessment(actor=rm_emp.user, obligation_id=obligation.pk)
    assert run(2026, 11, 24)["sent"] == 1
    assert _stage_events(obligation) == [("pu.reminder_sent", f"rm:3:{ANCHOR}")]


# --- failure atomicity -----------------------------------------------------------------------


def test_a_failure_while_notifying_leaves_no_stage_event_and_no_notification(
    obligation, monkeypatch
):
    before = (PortfolioUpdateEvent.objects.count(), Notification.objects.count())

    def boom(*args, **kwargs):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(reminders, "_notify", boom)
    with pytest.raises(reminders.PortfolioReminderError, match="1 obligation"):
        run(2026, 11, 24)
    assert (PortfolioUpdateEvent.objects.count(), Notification.objects.count()) == before
    monkeypatch.undo()
    assert run(2026, 11, 24)["sent"] == 1  # the stage was never recorded, so a retry sends it


def test_one_failing_obligation_does_not_stop_the_others_and_the_run_still_fails(
    obligation,
    other_client,  # noqa: F811
    rm_emp,
    handlers,
    monkeypatch,
):
    complete_kyc(other_client)
    with at(0):
        second = item_of(verified_execution(rm_emp, other_client, handlers, "UTR RM9")).obligation
    real = reminders.process_obligation

    def selective(obligation_id, today):
        if obligation_id == obligation.pk:
            raise RuntimeError("only this one fails")
        return real(obligation_id, today)

    monkeypatch.setattr(reminders, "process_obligation", selective)
    with pytest.raises(reminders.PortfolioReminderError, match="1 obligation"):
        run(2026, 11, 24)
    assert _stage_events(second) == [("pu.reminder_sent", f"rm:3:{ANCHOR}")]  # still processed
    assert _stage_events(obligation) == []


# --- the Celery task and its heartbeat -------------------------------------------------------


def test_the_task_is_registered_scheduled_and_listed_for_monitoring(settings):
    from config.celery import app

    app.loader.import_default_modules()
    assert "redemptions.portfolio_update_reminders" in app.tasks
    entry = settings.CELERY_BEAT_SCHEDULE["portfolio-update-reminders"]
    assert entry["task"] == "redemptions.portfolio_update_reminders"
    assert PORTFOLIO_UPDATE_JOB in JOBS


def test_a_successful_run_records_a_healthy_heartbeat_with_its_summary(obligation):
    result = tasks.portfolio_update_reminders_task()
    beat = SchedulerHeartbeat.objects.get(job=PORTFOLIO_UPDATE_JOB)
    assert beat.last_status == SchedulerHeartbeat.STATUS_SUCCESS and beat.last_error == ""
    assert beat.last_summary == result and result["checked"] == 1
    status, _ = command_center.job_status(beat, beat.last_success_at)
    assert status == command_center.HEALTHY


def test_a_failed_run_is_recorded_as_failed_and_raised(obligation, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(reminders, "process_obligation", boom)
    with pytest.raises(reminders.PortfolioReminderError):
        tasks.portfolio_update_reminders_task()
    beat = SchedulerHeartbeat.objects.get(job=PORTFOLIO_UPDATE_JOB)
    assert beat.last_status == SchedulerHeartbeat.STATUS_FAILED
    assert "PortfolioReminderError" in beat.last_error
    status, detail = command_center.job_status(beat, beat.last_started_at)
    assert status == command_center.FAILED and detail


def test_the_summary_counts_no_recipient_for_operational_monitoring(obligation):
    summary = run(2026, 11, 30)
    assert summary["no_recipient"] == 1 and summary["error"] == 0


# --- isolation -------------------------------------------------------------------------------


def test_another_rm_cannot_see_the_notification(obligation, rm_emp, rm2_emp, client_for):
    mine = client_for(rm_emp.user).get("/api/v1/notifications/").json()["results"]
    theirs = client_for(rm2_emp.user).get("/api/v1/notifications/").json()["results"]
    assert [n["kind"] for n in mine] == ["PORTFOLIO_UPDATE"]
    assert theirs == []


# --- the follow-up date policy: working days and the 30-day horizon ---------------------------


def _unable_event(ob):
    return ob.events.filter(action="pu.unable").order_by("-pk").first()


@pytest.mark.parametrize(
    "requested, effective",
    [
        (date(2026, 11, 25), date(2026, 11, 25)),  # a working day stays as it is
        (date(2026, 11, 28), date(2026, 11, 30)),  # the 4th Saturday is off: Monday
        (date(2026, 11, 29), date(2026, 11, 30)),  # a Sunday: Monday
    ],
)
def test_a_weekend_follow_up_date_moves_to_the_next_working_day(
    obligation, rm_emp, requested, effective
):
    ob = _unable(rm_emp, obligation, requested)
    assert ob.next_followup_on == effective
    details = _unable_event(ob).details
    assert details["requested_followup_on"] == requested.isoformat()
    assert details["next_followup_on"] == effective.isoformat()
    assert details["moved_to_working_day"] is (requested != effective)


def test_a_holiday_follow_up_date_moves_past_consecutive_holidays(obligation, rm_emp):
    for day in (date(2026, 11, 25), date(2026, 11, 26)):
        CalendarDay.objects.create(
            calendar=calendar.company_calendar(), date=day, kind="HOLIDAY", name="Festival"
        )
    ob = _unable(rm_emp, obligation, date(2026, 11, 25))
    assert ob.next_followup_on == date(2026, 11, 27)
    assert _unable_event(ob).details["moved_to_working_day"] is True


def test_the_follow_up_horizon_is_thirty_days_by_default(obligation, rm_emp):
    today = date(2026, 11, 23)
    last = today + timedelta(days=30)  # Wednesday 23 Dec 2026
    assert _unable(rm_emp, obligation, last).next_followup_on == last
    with pytest.raises(FieldValidationError) as caught:
        _unable(rm_emp, obligation, last + timedelta(days=1))
    assert "at most 30 days" in str(caught.value.fields["next_followup_on"])
    obligation.refresh_from_db()
    assert obligation.next_followup_on == last  # the refused request changed nothing


def test_the_horizon_is_configurable_and_judged_on_the_requested_date(obligation, rm_emp, settings):
    settings.REDEMPTION_PORTFOLIO_UNABLE_MAX_DAYS = 6
    sunday = date(2026, 11, 29)  # exactly 6 days ahead of Monday 23 Nov
    assert _unable(rm_emp, obligation, sunday).next_followup_on == date(2026, 11, 30)
    with pytest.raises(FieldValidationError):
        _unable(rm_emp, obligation, date(2026, 11, 30))  # 7 days ahead


def test_every_reassessment_is_an_event_and_an_audit_row(obligation, rm_emp):
    from apps.audit.models import AuditLog

    _unable(rm_emp, obligation, date(2026, 11, 25))
    _unable(rm_emp, obligation, date(2026, 11, 26))
    _unable(rm_emp, obligation, date(2026, 11, 27))
    assert obligation.events.filter(action="pu.unable").count() == 3
    assert AuditLog.objects.filter(action="redemption.portfolio_update_unable").count() == 3
    assert [
        e.details["next_followup_on"]
        for e in obligation.events.filter(action="pu.unable").order_by("pk")
    ] == ["2026-11-25", "2026-11-26", "2026-11-27"]


def test_a_weekend_follow_up_is_notified_on_the_working_day_not_on_the_weekend(obligation, rm_emp):
    _unable(rm_emp, obligation, date(2026, 11, 29))  # a Sunday, moved to Monday 30 Nov
    assert run(2026, 11, 29, 0)["sent"] == 0  # Sunday 00:10: nothing
    assert run(2026, 11, 30, 0)["sent"] == 1  # Monday 00:10
    assert _stage_events(obligation) == [("pu.followup_due_sent", "fu:2026-11-30")]


# --- UNABLE: downtime, a new redemption, the IST day boundary --------------------------------


def test_an_unable_obligation_after_downtime_sends_the_highest_stage_and_records_the_rest(
    obligation, rm_emp, manager
):
    _unable(rm_emp, obligation, date(2026, 11, 30))
    summary = run(2026, 12, 8)  # the follow-up, the RM reminder and escalation 1 are all due
    assert summary["sent"] == 1 and summary["skipped"] == 2
    assert _stage_events(obligation) == [
        ("pu.escalation_sent", "esc:1:2026-11-30"),
        ("pu.stage_skipped", "skip:fu:2026-11-30"),
        ("pu.stage_skipped", "skip:rm:3:2026-11-30"),
    ]
    assert len(_notes(manager.user)) == 1
    assert run(2026, 12, 8, 18)["sent"] == 0 and len(_stage_events(obligation)) == 3


def test_a_new_redemption_while_unable_is_notified_at_once_and_keeps_the_follow_up_anchor(
    obligation, kyc_client, rm_emp, handlers
):
    _unable(rm_emp, obligation, date(2026, 11, 30))
    with at(24 * 5):  # a second redemption is verified on Wednesday 25 Nov
        second = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RM7"))
    assert _notes(rm_emp.user)[-1].dedup_key == (
        f"pu:{obligation.pk}:item{second.pk}:{rm_emp.user.pk}"
    )  # the immediate item notice
    obligation.refresh_from_db()
    assert obligation.status == "UNABLE" and obligation.next_followup_on == date(2026, 11, 30)
    assert reminders.anchor_date(obligation) == (date(2026, 11, 30), "followup")
    assert run(2026, 11, 27)["sent"] == 0  # nothing before the follow-up date


def test_the_ist_day_boundary_decides_the_reminder_day(obligation):
    utc = lambda hour, minute: datetime(2026, 11, 23, hour, minute, tzinfo=UTC)  # noqa: E731
    assert reminders.run_portfolio_update_reminders(now=utc(18, 29))["sent"] == 0  # 23:59 IST 23rd
    assert reminders.run_portfolio_update_reminders(now=utc(18, 31))["sent"] == 1  # 00:01 IST 24th


def test_a_verification_just_after_midnight_ist_anchors_on_the_ist_date(
    kyc_client, rm_emp, handlers
):
    with at(14.5):  # 18:30 + 0.5 h UTC = 00:30 IST on Saturday 21 Nov (still Friday in UTC)
        item = item_of(verified_execution(rm_emp, kyc_client, handlers, "UTR RM8"))
    assert reminders.anchor_date(item.obligation) == (date(2026, 11, 21), "oldest_pending")


# --- a custom resolver: fail closed ---------------------------------------------------------


def _outsider(make_user):
    """An active user outside every read rule of the portfolio updates."""
    return EmployeeFactory(
        user=make_user(roles.EMPLOYEE, email="outsider@example.com"),
        email="outsider@example.com",
        department=Department.objects.get(code="INS"),
    )


def test_a_custom_recipient_who_cannot_open_the_obligation_is_never_notified(
    obligation, settings, make_user, client_for
):
    settings.REDEMPTIONS_ENABLED = True
    outsider = _outsider(make_user)
    settings.REDEMPTION_PORTFOLIO_ESCALATION_RESOLVER = f"{__name__}.custom_resolver"
    custom_resolver.user = outsider.user
    summary = run(2026, 11, 30)
    assert summary["sent"] == 0 and summary["no_recipient"] == 1
    assert _notes(outsider.user) == []
    event = obligation.events.get(action="pu.no_recipient")
    assert event.stage_key == f"esc:1:{ANCHOR}"
    assert "cannot open the obligation" in event.reason
    assert event.details["recipient"] == outsider.user.pk
    again = run(2026, 11, 30, 16)  # a retry: recorded once for the stage
    assert (
        again["no_recipient"] == 0
        and obligation.events.filter(action="pu.no_recipient").count() == 1
    )
    api = client_for(outsider.user)  # and nothing was opened up for them
    assert api.get("/api/v1/portfolio-updates/").json()["results"] == []
    assert api.get(f"/api/v1/portfolio-updates/{obligation.pk}/").status_code == 404


@pytest.mark.parametrize("who", ["handler", "manager"])
def test_a_custom_recipient_who_can_open_it_is_notified_exactly_once(
    obligation, settings, ops_a, manager, who
):
    user = ops_a if who == "handler" else manager.user
    settings.REDEMPTION_PORTFOLIO_ESCALATION_RESOLVER = f"{__name__}.custom_resolver"
    custom_resolver.user = user
    assert run(2026, 11, 30)["sent"] == 1
    assert run(2026, 11, 30, 16)["sent"] == 0 and run(2026, 12, 1)["sent"] == 0
    assert len(_notes(user)) == 1
    assert _stage_events(obligation) == [
        ("pu.escalation_sent", f"esc:1:{ANCHOR}"),
        ("pu.stage_skipped", f"skip:rm:3:{ANCHOR}"),
    ]
