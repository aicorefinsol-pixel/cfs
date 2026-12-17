"""Smaller sourcing pieces: the set_insurance_common_targets command, the scheduled tasks, the
follow-up reminder and the Loan L09 / L13 and role common-line metrics.

Everything runs the real code against the test database; time is frozen with timezone.now where
the seeded company calendar matters (7 Dec 2026 is a Monday)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.notifications.models import Notification
from apps.performance.metrics import MetricContext
from apps.sourcing import loan_flow, reminders, role_kpi_metrics, services, tasks
from apps.sourcing import workflow_services as wf
from apps.sourcing.models import CommonTarget, LeadStageSla, LoanReview, SourcingFollowUp

pytestmark = pytest.mark.django_db
CMD = "set_insurance_common_targets"


@pytest.fixture
def people(member):
    return {
        "source": member("RM", name="Sonia Source"),
        "rm": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Ravi RM"),
        "loan": member("LOAN", name="Lata Loan"),
    }


def at(d, hour=10, minute=0):
    return datetime(2026, 12, d, hour, minute, tzinfo=IST)


def freeze(monkeypatch, moment):
    monkeypatch.setattr(timezone, "now", lambda: moment)


def run(*args):
    out = StringIO()
    call_command(CMD, *args, stdout=out)
    return out.getvalue()


def claimed_loan(people, **kw):
    p = services.submit_prospect(
        actor=people["rm"],
        data={"product": "LOAN", "name": "Meera Kapoor", "mobile": "98290 11122", **kw},
    )
    return services.assign(
        actor=people["loan"], prospect_id=p.pk, version=p.version, employee_id=None, claim=True
    )


# --- set_insurance_common_targets ---------------------------------------------------------------


def test_the_command_dry_run_changes_nothing(admin_user):
    before = CommonTarget.objects.count()
    out = run("--admin", admin_user.email, "--effective", "2027-01-01")
    assert "I15: current" in out and "-> 10000" in out
    assert "Dry run: nothing changed" in out
    assert CommonTarget.objects.count() == before


def test_the_command_applies_new_versions_once(admin_user):
    out = run("--admin", admin_user.email, "--effective", "2027-01-01", "--apply")
    assert "Dry run" not in out
    # I17 is already seeded at the final values (1 case, 20 lakh ticket): reported, not re-added
    assert out.count("(already set)") == 1 and "I17: current 1.00 -> 1 (already set)" in out
    for code, value in (("I15", "10000"), ("I16", "10000"), ("I18", "100000")):
        row = services.target_for(code, date(2027, 1, 1))
        assert row.effective_from == date(2027, 1, 1) and row.target_value == Decimal(value)
    assert services.target_for("I17", date(2027, 1, 1)).effective_from < date(2027, 1, 1)
    assert AuditLog.objects.filter(action="sourcing.target_changed").count() == 3
    # running it again finds every target already set and adds no version
    again = run("--admin", admin_user.email, "--effective", "2027-01-01", "--apply")
    assert again.count("(already set)") == 4
    assert AuditLog.objects.filter(action="sourcing.target_changed").count() == 3


def test_the_command_refuses_an_unknown_admin(admin_user):
    before = CommonTarget.objects.count()
    with pytest.raises(CommandError, match="No such user."):
        run("--admin", "nobody@example.com", "--effective", "2027-01-01", "--apply")
    with pytest.raises(CommandError, match="No such user."):
        run("--admin", "admin", "--effective", "2027-01-01", "--apply")
    assert CommonTarget.objects.count() == before


# --- scheduled tasks and the follow-up reminder -----------------------------------------------


def test_the_follow_up_reminder_task_notifies_the_assignee_once(people):
    p = claimed_loan(people)
    fu = wf.add_followup(
        actor=people["loan"], prospect_id=p.pk, due_at=timezone.now() + timedelta(minutes=30)
    )
    SourcingFollowUp.objects.filter(pk=fu.pk).update(due_at=timezone.now() - timedelta(minutes=1))
    assert tasks.notify_due_followups_task() == {"due": 1, "created": 1, "skipped": 0}
    assert tasks.notify_due_followups_task() == {"due": 1, "created": 0, "skipped": 0}
    note = Notification.objects.get(dedup_key=f"src-fu:{fu.pk}")
    assert note.recipient_id == people["loan"].pk and "Meera Kapoor" in note.title


def test_a_due_follow_up_of_an_inactive_employee_is_skipped(people):
    p = claimed_loan(people)
    wf.add_followup(
        actor=people["loan"], prospect_id=p.pk, due_at=timezone.now() + timedelta(minutes=30)
    )
    people["loan"].is_active = False
    people["loan"].save()
    out = reminders.notify_due_followups(now=timezone.now() + timedelta(hours=1))
    assert out == {"due": 1, "created": 0, "skipped": 1}
    assert not Notification.objects.filter(dedup_key__startswith="src-fu:").exists()


def test_the_overdue_task_flags_clocks_and_runs_the_loan_sweep(people, monkeypatch):
    freeze(monkeypatch, at(7, 10, 0))
    p = claimed_loan(people)
    freeze(monkeypatch, at(7, 17, 0))  # P4.2 (2 working hours) is past its due time
    out = tasks.flag_overdue_stages_task()
    assert out == {"flagged": 1, "p4_4_opened": 0}
    row = LeadStageSla.objects.get(prospect=p, stage="LOAN_P4_2")
    assert row.overdue_at == at(7, 17, 0)
    assert tasks.flag_overdue_stages_task() == {"flagged": 0, "p4_4_opened": 0}


def test_the_loan_notice_tasks_follow_the_calendar(people, admin_user, monkeypatch):
    freeze(monkeypatch, at(13, 17, 30))  # Sunday: no day-end control, not Wednesday
    assert tasks.loan_day_end_control_task() == {"sent": 0}
    assert tasks.loan_wednesday_review_reminder_task() == {"sent": 0}
    freeze(monkeypatch, at(9, 11, 30))  # Wednesday
    out = tasks.loan_wednesday_review_reminder_task()
    assert out == {"sent": 2}  # the Loan team member and Admin; no open referral yet
    assert Notification.objects.filter(
        recipient=admin_user, title="Loan pipeline review today, 11:30 AM"
    ).exists()


# --- metrics ------------------------------------------------------------------------------------


def ctx_for(employee, *, cutoff):
    return MetricContext(
        employee=employee,
        period_start=date(2026, 12, 1),
        period_end=date(2026, 12, 31),
        start=datetime(2026, 12, 1, tzinfo=IST),
        end=datetime(2027, 1, 1, tzinfo=IST),
        cutoff=cutoff,
    )


def test_l09_counts_steps_within_standard_late_and_never_done(people, monkeypatch):
    freeze(monkeypatch, at(7, 10, 0))
    on_time = claimed_loan(people)
    late = claimed_loan(people, name="Late Case", mobile="97110 22233")
    never = claimed_loan(people, name="Never Case", mobile="97110 22244")
    freeze(monkeypatch, at(7, 10, 30))
    loan_flow.send_checklist(
        actor=people["loan"],
        prospect_id=on_time.pk,
        version=on_time.version,
        checklist=["PAN"],
        channel="CALL",
    )
    freeze(monkeypatch, at(7, 16, 0))  # after the 2-working-hour standard
    loan_flow.send_checklist(
        actor=people["loan"],
        prospect_id=late.pk,
        version=late.version,
        checklist=["PAN"],
        channel="CALL",
    )
    v = role_kpi_metrics.l09_steps_within_standard(
        ctx_for(people["loan"].employee, cutoff=at(7, 17, 0))
    )
    # on time: P4.2; late: P4.2; never done but past due: P4.2 of `never`. The P4.3 chase clocks
    # of the two sent cases are still inside their window and are not counted yet.
    assert v.detail["within_standard"] == 1 and v.detail["late"] == 2
    assert v.actual == Fraction(100, 3)
    assert LeadStageSla.objects.get(prospect=never, stage="LOAN_P4_2").completed_at is None
    # a different month sees nothing tracked: N/A, not zero
    empty = role_kpi_metrics.l09_steps_within_standard(
        MetricContext(
            employee=people["loan"].employee,
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 30),
            start=datetime(2026, 11, 1, tzinfo=IST),
            end=datetime(2026, 12, 1, tzinfo=IST),
            cutoff=datetime(2026, 12, 1, tzinfo=IST),
        )
    )
    assert empty.actual is None and empty.na_reason == "ZERO_DENOMINATOR"


def test_l13_counts_only_recorded_reviews_of_the_month(people, monkeypatch):
    freeze(monkeypatch, at(10, 12, 0))
    p = claimed_loan(people)
    loan_flow.record_review(
        actor=people["loan"],
        held_at=at(9, 11, 30),
        attendees=["Lata Loan"],
        summary="",
        lines=[{"prospect": p.pk}],
    )
    LoanReview.objects.create(
        scheduled_for=date(2026, 11, 25),
        held_at=datetime(2026, 11, 25, 11, 30, tzinfo=IST),
        held_by=people["loan"],
        attendees=[],
        summary="",
        refs=[],
    )
    v = role_kpi_metrics.l13_reviews_held(ctx_for(people["loan"].employee, cutoff=at(10, 12, 0)))
    assert v.actual == Fraction(1) and v.detail["count"] == 1


def test_every_role_common_line_reports_its_underlying_target(people):
    from apps.performance.metrics import REGISTRY

    fn = REGISTRY["LOAN_L16"]["fn"]
    v = fn(ctx_for(people["loan"].employee, cutoff=at(10, 12, 0)))
    assert v.detail["common_target_code"] == "I17" and v.detail["role_code"] == "L16"
    assert REGISTRY["OPS_O15"]["label"] == "O15 New SIP sourced (% of target)"
    assert "I16" in REGISTRY["DM_M01"]["fn"].__doc__
