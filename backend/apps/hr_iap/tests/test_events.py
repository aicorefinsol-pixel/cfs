from datetime import timedelta

import pytest
from django.db import connection

from apps.core.errors import FieldValidationError
from apps.hr_iap import services
from apps.hr_iap.errors import DmNotConfigured, HrIapConflict
from apps.hr_iap.models import EventTransition, ScheduleChange, ScheduleEntry
from apps.org.models import Department
from apps.tasks.models import Task

from .conftest import today

pytestmark = pytest.mark.django_db


def confirm(hr, event, **kw):
    args = dict(
        event_date=today() + timedelta(days=10),
        start_time="15:00",
        end_time="16:30",
        venue="Hall",
        title="Retirement",
    )
    args.update(kw)
    return services.confirm_date(actor=hr, event_id=event.pk, **args)


def test_default_minimum_is_25_from_configuration_not_code(hr, event, coordinator, settings):
    ev, _ = confirm(hr, event)
    assert ev.min_attendees_snapshot == 25 and ev.min_attendees_source == "DEFAULT"
    import pathlib

    src = pathlib.Path(services.__file__).read_text()
    import re

    assert not re.search(r"\b25\b", src)  # no hard-coded 25 in the service
    settings.HR_IAP_DEFAULT_MIN_ATTENDEES = 30  # the default itself is configuration
    from apps.hr_iap import kra

    assert kra.effective_h05(today()).min_attendees == 30


def test_effective_approved_kra_overrides_default_and_snapshot_is_frozen(
    hr, event, coordinator, plan_with_h05
):
    plan_with_h05(min_attendees=40)
    ev, _ = confirm(hr, event)
    assert (
        ev.min_attendees_snapshot == 40
        and ev.min_attendees_source == "KRA"
        and ev.min_attendees_plan_version_id
    )
    plan_with_h05(min_attendees=10, effective_from=today() - timedelta(days=1))  # later change
    ev.refresh_from_db()
    assert ev.min_attendees_snapshot == 40  # existing events keep their snapshot
    from apps.hr_iap import kra

    assert kra.effective_h05(today()).min_attendees == 10  # new events use the new value


def test_draft_kra_value_does_not_affect_active(hr, event, coordinator, plan_with_h05):
    from apps.performance.models import KPIWeight, KPIWeightVersion

    plan = plan_with_h05(min_attendees=25)
    draft = KPIWeightVersion.objects.create(
        configuration="HR_KRA",
        version=9,
        name="draft",
        effective_from=today() + timedelta(days=30),
        calculation_model="KRA_POINTS",
    )
    KPIWeight.objects.create(
        weight_version=draft,
        kpi=KPIWeight.objects.get(weight_version=plan).kpi,
        weight=2,
        metric_params={"definition_version": 1, "min_attendees": 99, "monthly_target": 4},
    )
    ev, _ = confirm(hr, event)
    assert ev.min_attendees_snapshot == 25


def test_admin_edits_h05_minimum_in_draft_with_audit(boss, plan_with_h05):
    from apps.audit.models import AuditLog
    from apps.performance import config_services
    from apps.performance.models import KPIWeight

    plan = plan_with_h05(draft=True)
    line = KPIWeight.objects.get(weight_version=plan)
    updated = config_services.update_plan_line(
        actor=boss,
        line=line,
        metric_params={"definition_version": 1, "min_attendees": 30, "monthly_target": 4},
    )
    assert updated.metric_params["min_attendees"] == 30
    log = (
        AuditLog.objects.filter(entity_type="kpi_plan_line", entity_id=str(line.pk))
        .order_by("-id")
        .first()
    )
    assert log is not None and "min_attendees" in str(
        log.new_values if hasattr(log, "new_values") else log.__dict__
    )


def test_h05_param_schema_rejects_bad_values():
    from apps.performance.metric_params import HrH05Schema

    s = HrH05Schema()
    assert s.shape_problems({"min_attendees": 0})
    assert s.shape_problems({"monthly_target": "4"})
    assert s.shape_problems({"other": 1})
    assert not s.shape_problems({"min_attendees": 25, "monthly_target": 4})


def test_future_confirmation_creates_schedule_and_exactly_one_task(hr, event, coordinator, dm_dept):
    ev, entry = confirm(hr, event, expected_attendees=40)
    task = entry.task
    assert ev.status == "DATE_CONFIRMED" and entry.event_date == today() + timedelta(days=10)
    assert task.title == "Prepare IAP Pamphlet — Sharma Industries"
    assert task.assigned_to_id == coordinator.pk and task.department_id == dm_dept.pk
    for needle in (
        "Sharma Industries",
        "Retirement",
        "Hall",
        "15:00",
        "16:30",
        "Hema HR",
        f"/hr-iap/events/{ev.pk}",
    ):
        assert needle in task.description
    assert task.trigger_at is None  # a future event time is never written to the Task
    confirm(hr, event)  # a retry creates nothing new
    assert Task.objects.filter(title__startswith="Prepare IAP Pamphlet").count() == 1
    assert ScheduleEntry.objects.filter(event=ev).count() == 1


def test_dm_user_sees_future_event_in_schedule_and_task_workspace(
    hr, event, coordinator, dme, client_for
):
    ev, entry = confirm(hr, event)
    rows = client_for(dme).get("/api/v1/hr-iap/dm/schedule/").json()
    assert [r["event_id"] for r in rows] == [ev.pk] and rows[0]["task_reference"]
    from apps.notifications.models import Notification

    assert Notification.objects.filter(recipient=coordinator.user, task=entry.task).count() == 1


def test_missing_coordinator_or_not_live_blocks_confirmation(hr, event, dm_dept, admin):
    with pytest.raises(DmNotConfigured):  # no coordinator configured
        confirm(hr, event)
    event.refresh_from_db()
    assert (
        event.status == "DATE_PENDING"
        and not ScheduleEntry.objects.exists()
        and not Task.objects.exists()
    )


def test_dm_department_not_live_blocks(hr, event, coordinator):
    Department.objects.filter(code="DM").update(is_live=False)
    with pytest.raises(DmNotConfigured):
        confirm(hr, event)
    assert not Task.objects.exists()


def test_inactive_coordinator_blocks_no_random_assignee(hr, event, coordinator):
    coordinator.is_active = False
    coordinator.save()
    with pytest.raises(DmNotConfigured):
        confirm(hr, event)


def test_coordinator_must_be_dm_active_employee(admin, hr):
    emp = hr.employee
    with pytest.raises(FieldValidationError):
        services.set_dm_coordinator(actor=admin, employee_id=emp.pk)
    with pytest.raises(Exception):  # noqa: B017 - HR cannot configure
        services.set_dm_coordinator(actor=hr, employee_id=emp.pk)


def test_past_date_rejected(hr, event, coordinator):
    with pytest.raises(FieldValidationError):
        confirm(hr, event, event_date=today() - timedelta(days=1))


def test_reschedule_keeps_old_and_new_and_one_entry(hr, confirmed):
    with pytest.raises(FieldValidationError):
        services.reschedule_event(
            actor=hr,
            event_id=confirmed.pk,
            event_date=today() + timedelta(days=20),
            start_time="10:00",
            end_time="11:00",
            reason="",
        )
    old = confirmed.event_date
    ev = services.reschedule_event(
        actor=hr,
        event_id=confirmed.pk,
        event_date=today() + timedelta(days=20),
        start_time="10:00",
        end_time="11:00",
        reason="Venue clash",
    )
    entry = ScheduleEntry.objects.get(event=ev)
    assert ScheduleEntry.objects.count() == 1 and entry.event_date == ev.event_date
    change = ScheduleChange.objects.get()
    assert (change.old_date, change.new_date, change.reason, change.actor_id) == (
        old,
        ev.event_date,
        "Venue clash",
        hr.pk,
    )
    assert Task.objects.filter(title__startswith="Prepare IAP Pamphlet").count() == 1
    assert EventTransition.objects.filter(event=ev, action="rescheduled").exists()


def test_cancel_needs_reason_and_history_is_immutable(hr, confirmed):
    with pytest.raises(FieldValidationError):
        services.cancel_event(actor=hr, event_id=confirmed.pk, reason=" ")
    ev = services.cancel_event(actor=hr, event_id=confirmed.pk, reason="Client withdrew")
    assert ev.status == "CANCELLED" and ScheduleEntry.objects.get(event=ev).is_cancelled
    with pytest.raises(HrIapConflict):
        services.cancel_event(actor=hr, event_id=confirmed.pk, reason="again")
    with pytest.raises(Exception):  # noqa: B017 - trigger
        with connection.cursor() as cur:
            cur.execute("DELETE FROM hr_iap_event_transition")


def test_session_validation(hr, confirmed):
    with pytest.raises(FieldValidationError):  # in the future
        services.record_session(
            actor=hr,
            event_id=confirmed.pk,
            held=True,
            actual_date=today() + timedelta(days=1),
            actual_start="10:00",
            actual_end="11:00",
            attendees=30,
        )
    with pytest.raises(FieldValidationError):  # end before start
        services.record_session(
            actor=hr,
            event_id=confirmed.pk,
            held=True,
            actual_date=today() - timedelta(days=1),
            actual_start="11:00",
            actual_end="10:00",
            attendees=30,
        )
    with pytest.raises(FieldValidationError):  # cancellation needs a reason
        services.record_session(actor=hr, event_id=confirmed.pk, held=False)
    ev = services.record_session(
        actor=hr, event_id=confirmed.pk, held=False, cancel_reason="Power failure"
    )
    assert ev.status == "CANCELLED"
