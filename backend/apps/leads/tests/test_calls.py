"""Lead Phase 2: call logging, activity history, RM follow-up queue, reminders."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import time_machine
from django.db import connection

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.leads import reminders, selectors, services
from apps.leads.errors import LeadTerminal, VersionConflict
from apps.leads.models import Lead, LeadCall, LeadStage
from apps.notifications.models import Notification, NotificationKind
from apps.sla.models import TaskSla
from apps.tasks.models import Task

from .conftest import CANARY

pytestmark = pytest.mark.django_db

IST = ZoneInfo("Asia/Kolkata")
# Leads are created at real time, so the frozen "now" is 10:00 IST on the next IST day (always after
# every lead's created_at, and far from an IST midnight so "+ a few hours" stays on the same day).
BASE = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
NOW = BASE + timedelta(hours=10)
CALLS = "/api/v1/my-leads/{}/calls/"
QUEUE = "/api/v1/my-leads/follow-ups/"


def iso(dt):
    return dt.isoformat()


@pytest.fixture
def assign(dm, client_for):
    def _assign(lead_id, emp, reason=""):
        c = client_for(dm)
        version = c.get(f"/api/v1/leads/{lead_id}/").json()["version"]
        body = {"rm": emp.pk, "version": version}
        if reason:
            body["reason"] = reason
        r = c.post(f"/api/v1/leads/{lead_id}/assign/", body, format="json")
        assert r.status_code == 200, r.content
        return r.json()

    return _assign


@pytest.fixture
def mine(make_lead, assign, rm_emp):
    lead = make_lead()
    assign(lead["id"], rm_emp)
    return lead["id"]


def log(client, lead_id, **body):
    body.setdefault("outcome", "NO_ANSWER")
    return client.post(CALLS.format(lead_id), body, format="json")


# ---------------- A. logging ----------------
def test_rm_logs_call_on_assigned_lead_actor_and_time_are_server_controlled(
    client_for, rm_emp, rm2_emp, mine, make_user
):
    forged = make_user(roles.EMPLOYEE, email="forged@example.com")
    with time_machine.travel(NOW, tick=False):
        r = log(
            client_for(rm_emp.user),
            mine,
            outcome="CONNECTED_INTERESTED",
            notes="  Wants SIP details ",
            called_at=iso(NOW - timedelta(minutes=5)),
            next_followup_at=iso(NOW + timedelta(days=1)),
            logged_by=forged.pk,
            logged_at="2001-01-01T00:00:00Z",
            lead=999,
            assignment=1,
        )
    assert r.status_code == 201, r.content
    body = r.json()
    assert body["logged_by"] == "You"  # RM-facing: never the real name (privacy rule)
    call = LeadCall.objects.get()
    assert call.logged_by_id == rm_emp.user.pk and call.lead_id == mine
    assert call.logged_at == NOW and call.called_at == NOW - timedelta(minutes=5)
    assert call.notes == "Wants SIP details" and call.assignment.rm_id == rm_emp.pk
    assert call.next_followup_at == NOW + timedelta(days=1)
    # lead row and version untouched; one audit row; notes are not copied into audit
    assert Lead.objects.get(pk=mine).version == 2
    row = AuditLog.objects.get(action="lead.call_logged")
    assert "Wants SIP" not in str(row.__dict__)


def test_called_at_defaults_to_server_time_and_naive_is_rejected(client_for, rm_emp, mine):
    c = client_for(rm_emp.user)
    with time_machine.travel(NOW, tick=False):
        assert log(c, mine).status_code == 201
        assert LeadCall.objects.get().called_at == NOW
        # a service call with a naive datetime is refused (API parsing makes values aware)
        with pytest.raises(Exception) as e:
            services.log_call(
                actor=rm_emp.user,
                lead_id=mine,
                outcome="NO_ANSWER",
                called_at=datetime(2026, 10, 15, 9, 0),
            )
        assert "called_at" in str(e.value.fields)


@pytest.mark.parametrize(
    "body,field",
    [
        ({"outcome": "MAYBE"}, "outcome"),
        ({"outcome": ""}, "outcome"),
        ({"outcome": "NO_ANSWER", "notes": "x" * 2001}, "notes"),
        ({"outcome": "NO_ANSWER", "called_at": "not-a-date"}, "called_at"),
        (
            {"outcome": "NO_ANSWER", "called_at": iso(NOW + timedelta(hours=1))},
            "called_at",
        ),  # future
        (
            {"outcome": "NO_ANSWER", "called_at": "2020-01-01T09:00:00+05:30"},
            "called_at",
        ),  # before lead
        (
            {"outcome": "NO_ANSWER", "next_followup_at": iso(NOW - timedelta(hours=1))},
            "next_followup_at",
        ),  # past
        (
            {"outcome": "NO_ANSWER", "next_followup_at": iso(NOW + timedelta(days=400))},
            "next_followup_at",
        ),  # too far
        ({"outcome": "NO_ANSWER", "next_followup_at": "garbage"}, "next_followup_at"),
    ],
)
def test_invalid_input_is_rejected_with_field_errors_and_nothing_saved(
    client_for, rm_emp, mine, body, field
):
    with time_machine.travel(NOW, tick=False):
        r = client_for(rm_emp.user).post(CALLS.format(mine), body, format="json")
    assert r.status_code == 400, r.content
    assert field in r.json()["fields"] and r.json()["message"]
    assert LeadCall.objects.count() == 0


def test_outcome_is_required(client_for, rm_emp, mine):
    r = client_for(rm_emp.user).post(CALLS.format(mine), {"notes": "hi"}, format="json")
    assert r.status_code == 400 and "outcome" in r.json()["fields"]


def test_naive_api_datetime_is_read_as_ist(client_for, rm_emp, mine):
    with time_machine.travel(NOW, tick=False):
        r = log(
            client_for(rm_emp.user),
            mine,
            next_followup_at=(NOW + timedelta(days=1)).replace(tzinfo=None).isoformat(),
        )
    assert r.status_code == 201
    assert LeadCall.objects.get().next_followup_at == NOW + timedelta(days=1)


# ---------------- E. security ----------------
def test_other_rm_cannot_write_or_read_by_guessing_ids(
    client_for, rm_emp, rm2_emp, mine, make_lead, assign
):
    owner = client_for(rm_emp.user)
    with time_machine.travel(NOW, tick=False):
        assert (
            log(
                owner, mine, notes="private-note-1", next_followup_at=iso(NOW + timedelta(days=2))
            ).status_code
            == 201
        )
    other = client_for(rm2_emp.user)
    before = LeadCall.objects.count()
    for pk in (mine, 999999):
        assert log(other, pk).status_code == 404
        assert other.get(f"/api/v1/my-leads/{pk}/").status_code == 404
    assert LeadCall.objects.count() == before
    q = other.get(QUEUE).json()
    assert q["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}
    assert "private-note-1" not in other.get("/api/v1/my-leads/").content.decode()
    assert other.get(CALLS.format(mine)).status_code == 405  # no list endpoint to probe
    # an unassigned lead is just as invisible
    free = make_lead(phone="+91 90000 11111")
    assert log(other, free["id"]).status_code == 404 and log(owner, free["id"]).status_code == 404


def test_marketing_admin_and_anonymous_cannot_log_calls(
    client_for, dm, admin_client, rm_emp, mine, api_client
):
    n = LeadCall.objects.count()
    assert log(client_for(dm), mine).status_code == 403
    assert log(admin_client, mine).status_code == 403
    assert log(api_client, mine).status_code in (401, 403)
    assert api_client.get(QUEUE).status_code in (401, 403)
    assert client_for(dm).get(QUEUE).status_code == 403
    assert admin_client.get(QUEUE).status_code == 403
    assert LeadCall.objects.count() == n


def test_terminal_lead_is_404_to_rm_and_refused_by_service(client_for, rm_emp, mine):
    Lead.objects.filter(pk=mine).update(stage=LeadStage.CLOSED)
    assert log(client_for(rm_emp.user), mine).status_code == 404
    with pytest.raises(LeadTerminal):
        services.log_call(actor=rm_emp.user, lead_id=mine, outcome="NO_ANSWER")


def test_stale_rm_after_reassignment_gets_409_in_service_and_404_over_http(
    client_for, rm_emp, rm2_emp, mine, assign
):
    assign(mine, rm2_emp, reason="load balancing")
    with pytest.raises(VersionConflict):
        services.log_call(actor=rm_emp.user, lead_id=mine, outcome="NO_ANSWER")
    assert log(client_for(rm_emp.user), mine).status_code == 404
    assert LeadCall.objects.count() == 0


def test_calls_are_append_only_in_the_database(client_for, rm_emp, mine):
    assert log(client_for(rm_emp.user), mine).status_code == 201
    call = LeadCall.objects.get()
    with connection.cursor() as cur:
        for sql in ("UPDATE leads_call SET notes = 'x'", "DELETE FROM leads_call"):
            with pytest.raises(Exception) as e, connection.cursor() as c2:
                c2.execute("SAVEPOINT s")
                c2.execute(sql)
            assert "append-only" in str(e.value)
            cur.execute("ROLLBACK TO SAVEPOINT s")
    assert LeadCall.objects.get().pk == call.pk


def test_rm_post_response_never_contains_real_actor_name_or_user_id(client_for, dm, rm_emp, mine):
    user = rm_emp.user
    user.first_name, user.last_name = "Zorbaxian", "Quillfeather"
    user.save()
    with time_machine.travel(NOW, tick=False):
        r = log(client_for(user), mine, outcome="CONNECTED_INTERESTED", notes="spoke")
    assert r.status_code == 201, r.content
    body = r.json()
    assert body["logged_by"] == "You"
    raw = r.content.decode()
    assert "Zorbaxian" not in raw and "Quillfeather" not in raw and user.email not in raw
    # exact key set: no user id / actor field can appear
    # (23 Oct, item I: the duplicate-call correction fields; still no actor id or name)
    assert set(body) == {
        "id",
        "called_at",
        "logged_at",
        "outcome",
        "outcome_label",
        "notes",
        "next_followup_at",
        "logged_by",
        "voided",
        "duplicate_of",
        "void_reason",
        "voided_at",
    }
    # the RM's own history read agrees ("You"), and Marketing keeps the real identity
    hist = client_for(user).get(f"/api/v1/my-leads/{mine}/").json()["call_history"]
    assert [h["logged_by"] for h in hist] == ["You"]
    md = client_for(dm).get(f"/api/v1/leads/{mine}/").json()["call_history"]
    assert md[0]["logged_by"] == "Zorbaxian Quillfeather"


# ---------------- B. history / visibility ----------------
def test_history_on_rm_and_marketing_detail_without_source_leak(
    client_for, dm, admin_client, rm_emp, mine
):
    c = client_for(rm_emp.user)
    with time_machine.travel(NOW, tick=False):
        log(c, mine, outcome="NO_ANSWER", notes="first try")
        log(
            c,
            mine,
            outcome="CONNECTED_INTERESTED",
            notes="spoke",
            next_followup_at=iso(NOW + timedelta(days=1)),
        )
    rm_view = c.get(f"/api/v1/my-leads/{mine}/")
    data = rm_view.json()
    assert [h["notes"] for h in data["call_history"]] == ["spoke", "first try"]  # newest first
    assert data["call_history"][0]["outcome_label"] == "Connected - interested"
    assert data["call_history"][0]["logged_by"] and data["call_history"][0]["logged_at"]
    assert datetime.fromisoformat(data["next_followup_at"]) == NOW + timedelta(days=1)
    assert CANARY not in rm_view.content.decode() and "source" not in data
    for viewer in (client_for(dm), admin_client):
        d = viewer.get(f"/api/v1/leads/{mine}/")
        assert d.status_code == 200 and len(d.json()["call_history"]) == 2
        assert d.json()["next_followup_at"]


def test_next_followup_is_cleared_by_a_later_call_without_one(client_for, rm_emp, mine):
    c = client_for(rm_emp.user)
    with time_machine.travel(NOW, tick=False):
        log(c, mine, next_followup_at=iso(NOW + timedelta(days=1)))
        assert c.get(QUEUE).json()["counts"]["upcoming"] == 1
        log(c, mine, outcome="WRONG_NUMBER")
        assert c.get(QUEUE).json()["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}
        assert c.get(f"/api/v1/my-leads/{mine}/").json()["next_followup_at"] is None
        assert len(c.get(f"/api/v1/my-leads/{mine}/").json()["call_history"]) == 2  # nothing erased


def test_new_rm_sees_call_history_but_no_old_followup(client_for, rm_emp, rm2_emp, mine, assign):
    with time_machine.travel(NOW, tick=False):
        log(
            client_for(rm_emp.user),
            mine,
            notes="by Ravi",
            next_followup_at=iso(NOW + timedelta(hours=3)),
        )
    assign(mine, rm2_emp, reason="load balancing")
    new, old = client_for(rm2_emp.user), client_for(rm_emp.user)
    with time_machine.travel(NOW, tick=False):
        assert new.get(QUEUE).json()["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}
        assert old.get(QUEUE).json()["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}
    d = new.get(f"/api/v1/my-leads/{mine}/").json()
    assert [h["notes"] for h in d["call_history"]] == ["by Ravi"] and d["next_followup_at"] is None
    assert d["call_history"][0]["logged_by"] == "Previous RM" and (
        rm_emp.user.get_full_name() or rm_emp.user.email
    ) not in str(d["call_history"])
    assert old.get(f"/api/v1/my-leads/{mine}/").status_code == 404
    # the new RM can log and gets a fresh follow-up of their own
    with time_machine.travel(NOW, tick=False):
        assert log(new, mine, next_followup_at=iso(NOW + timedelta(days=1))).status_code == 201
        assert new.get(QUEUE).json()["counts"]["upcoming"] == 1
    assert LeadCall.objects.count() == 2
    assert (
        LeadCall.objects.filter(logged_by=rm_emp.user).count() == 1
    )  # old entry preserved, same actor


# ---------------- C. follow-up queue ----------------
def _seed_followup(rm_emp, lead_id, when):
    from apps.leads.models import LeadAssignment

    a = LeadAssignment.objects.get(lead_id=lead_id, ended_at__isnull=True)
    return LeadCall.objects.create(
        lead_id=lead_id,
        assignment=a,
        logged_by=rm_emp.user,
        called_at=when - timedelta(days=2),
        outcome="BUSY_CALL_BACK",
        next_followup_at=when,
    )


def test_queue_sections_are_classified_in_ist_and_sorted(
    client_for, rm_emp, rm2_emp, make_lead, assign
):
    ids = []
    for i in range(6):
        lead = make_lead(phone=f"+91 98000 0000{i}", name=f"Lead {i}")
        assign(lead["id"], rm_emp)
        ids.append(lead["id"])
    other = make_lead(phone="+91 98000 09999")
    assign(other["id"], rm2_emp)
    day = BASE
    plan = {
        ids[0]: day + timedelta(days=-2, hours=9),  # overdue (two days ago)
        ids[1]: day + timedelta(hours=9, minutes=59),  # overdue: earlier today, already passed
        ids[2]: day + timedelta(hours=10, seconds=1),  # due today (not yet)
        ids[3]: day + timedelta(hours=23, minutes=59),  # due today, last minute of IST day
        ids[4]: day + timedelta(days=1),  # upcoming: 00:00 IST tomorrow
        ids[5]: day + timedelta(days=9, hours=11),  # upcoming
    }
    for lead_id, when in plan.items():
        _seed_followup(rm_emp, lead_id, when)
    _seed_followup(rm2_emp, other["id"], day + timedelta(hours=11))
    with time_machine.travel(NOW, tick=False):
        q = client_for(rm_emp.user).get(QUEUE)
    assert q.status_code == 200
    d = q.json()
    got = {k: [i["lead_id"] for i in d[k]] for k in ("overdue", "today", "upcoming")}
    assert got == {
        "overdue": [ids[0], ids[1]],
        "today": [ids[2], ids[3]],
        "upcoming": [ids[4], ids[5]],
    }
    assert d["counts"] == {"overdue": 2, "today": 2, "upcoming": 2}
    first = d["today"][0]
    assert (
        first["ref"] == f"L-{ids[2]:06d}" and first["name"] and first["phone"] and first["call_id"]
    )
    assert first["last_outcome_label"] == "Busy / call back"
    assert other["id"] not in sum(got.values(), [])  # no other RM's items
    # the link target exists for every item and is the caller's own authorised page
    c = client_for(rm_emp.user)
    for item in d["overdue"] + d["today"] + d["upcoming"]:
        assert c.get(f"/api/v1/my-leads/{item['lead_id']}/").status_code == 200


def test_ist_midnight_boundary_uses_ist_not_utc(client_for, rm_emp, mine):
    # 23:30 IST on 15 Oct is 18:00 UTC on 15 Oct; 00:30 IST on 16 Oct is 19:00 UTC on 15 Oct
    # (still "15 Oct" in UTC).
    late = BASE + timedelta(hours=23, minutes=30)
    _seed_followup(rm_emp, mine, BASE + timedelta(days=1, minutes=30))
    with time_machine.travel(late, tick=False):
        counts = client_for(rm_emp.user).get(QUEUE).json()["counts"]
    assert counts == {"overdue": 0, "today": 0, "upcoming": 1}
    with time_machine.travel(BASE + timedelta(days=1, minutes=10), tick=False):
        assert client_for(rm_emp.user).get(QUEUE).json()["counts"]["today"] == 1


def test_queue_empty_and_excludes_terminal_and_reassigned(client_for, rm_emp, mine):
    c = client_for(rm_emp.user)
    with time_machine.travel(NOW, tick=False):
        assert c.get(QUEUE).json()["counts"] == {"overdue": 0, "today": 0, "upcoming": 0}
        _seed_followup(rm_emp, mine, NOW + timedelta(hours=2))
        assert c.get(QUEUE).json()["counts"]["today"] == 1
        Lead.objects.filter(pk=mine).update(stage=LeadStage.CONVERTED)
        assert c.get(QUEUE).json()["counts"]["today"] == 0


def test_queue_section_cap_keeps_true_counts(rm_emp, mine):
    _seed_followup(rm_emp, mine, NOW + timedelta(hours=1))
    now, sections, counts = selectors.followup_queue(rm_emp.user, now=NOW, cap=0)
    assert sections["today"] == [] and counts["today"] == 1


def test_queue_query_count_does_not_grow_with_leads(
    client_for, rm_emp, make_lead, assign, django_assert_max_num_queries
):
    for i in range(5):
        lead = make_lead(phone=f"+91 97000 0000{i}")
        assign(lead["id"], rm_emp)
        _seed_followup(rm_emp, lead["id"], NOW + timedelta(hours=i + 1))
    c = client_for(rm_emp.user)
    with time_machine.travel(NOW, tick=False), django_assert_max_num_queries(12):
        assert c.get(QUEUE).json()["counts"]["today"] == 5


# ---------------- D. reminders ----------------
def test_reminder_job_is_idempotent_and_targets_only_due_current_followups(
    rm_emp, rm2_emp, make_lead, assign
):
    a = make_lead(phone="+91 96000 00001")
    assign(a["id"], rm_emp)
    b = make_lead(phone="+91 96000 00002")
    assign(b["id"], rm_emp)
    c_ = make_lead(phone="+91 96000 00003")
    assign(c_["id"], rm_emp)
    _seed_followup(rm_emp, a["id"], NOW - timedelta(minutes=1))  # due
    _seed_followup(rm_emp, b["id"], NOW + timedelta(hours=1))  # not yet due
    _seed_followup(rm_emp, c_["id"], NOW - timedelta(hours=2))  # due ...
    c_call = LeadCall.objects.filter(lead_id=c_["id"]).get()
    LeadCall.objects.create(
        lead_id=c_["id"],
        assignment=c_call.assignment,
        logged_by=rm_emp.user,
        called_at=NOW - timedelta(hours=1),
        outcome="CONNECTED_INTERESTED",
    )  # ... but cleared
    first = reminders.notify_due_followups(now=NOW)
    second = reminders.notify_due_followups(now=NOW)
    third = reminders.notify_due_followups(now=NOW + timedelta(minutes=5))
    assert first["created"] == 1 and second["created"] == 0 and third["created"] == 0
    n = Notification.objects.get(kind=NotificationKind.FOLLOWUP_DUE)
    assert n.recipient_id == rm_emp.user.pk and n.dedup_key.startswith("lead-followup-due:")
    assert n.task_id is None and n.clock_id is None and n.email_status == "NOT_REQUIRED"
    assert "L-" in n.title and CANARY not in n.title + n.body
    # the later hour makes b due: one new notification only
    again = reminders.notify_due_followups(now=NOW + timedelta(hours=2))
    assert (
        again["created"] == 1
        and Notification.objects.filter(kind=NotificationKind.FOLLOWUP_DUE).count() == 2
    )


def test_reminder_not_sent_for_reassigned_terminal_or_inactive_rm(
    rm_emp, rm2_emp, make_lead, assign
):
    x = make_lead(phone="+91 95000 00001")
    assign(x["id"], rm_emp)
    y = make_lead(phone="+91 95000 00002")
    assign(y["id"], rm_emp)
    z = make_lead(phone="+91 95000 00003")
    assign(z["id"], rm_emp)
    for lead in (x, y, z):
        _seed_followup(rm_emp, lead["id"], NOW - timedelta(minutes=1))
    assign(x["id"], rm2_emp, reason="load balancing")  # old follow-up no longer current
    Lead.objects.filter(pk=y["id"]).update(stage=LeadStage.CLOSED)
    rm_emp.user.is_active = False
    rm_emp.user.save()
    out = reminders.notify_due_followups(now=NOW)
    assert out["created"] == 0 and out["skipped"] == 1 and Notification.objects.count() == 0
    rm_emp.user.is_active = True
    rm_emp.user.save()
    assert reminders.notify_due_followups(now=NOW)["created"] == 1


def test_concurrent_duplicate_insert_is_ignored(rm_emp, mine):
    call = _seed_followup(rm_emp, mine, NOW - timedelta(minutes=1))
    Notification.objects.create(
        recipient=rm_emp.user,
        kind=NotificationKind.FOLLOWUP_DUE,
        title="t",
        body="b",
        dedup_key=reminders.dedup_key(call.pk),
    )
    assert reminders.notify_due_followups(now=NOW)["created"] == 0
    assert Notification.objects.count() == 1


def test_celery_task_and_single_beat_entry():
    from django.conf import settings

    from apps.leads.tasks import notify_due_followups_task

    entries = [
        v
        for v in settings.CELERY_BEAT_SCHEDULE.values()
        if v["task"] == "leads.notify_due_followups"
    ]
    assert len(entries) == 1 and entries[0]["schedule"] == 60.0
    assert notify_due_followups_task.name == "leads.notify_due_followups"
    assert notify_due_followups_task()["created"] == 0


def test_notification_kind_fits_column():
    assert (
        len(NotificationKind.FOLLOWUP_DUE.value) <= Notification._meta.get_field("kind").max_length
    )


# ---------------- scope: no task / SLA / KRA side effects ----------------
def test_calls_and_reminders_create_no_task_sla_rows(client_for, rm_emp, mine):
    t, s = Task.objects.count(), TaskSla.objects.count()
    with time_machine.travel(NOW, tick=False):
        log(client_for(rm_emp.user), mine, next_followup_at=iso(NOW + timedelta(minutes=10)))
    reminders.notify_due_followups(now=NOW + timedelta(hours=1))
    assert (Task.objects.count(), TaskSla.objects.count()) == (t, s)


def test_management_command_runs_one_idempotent_pass(rm_emp, mine, capsys):
    from django.core.management import call_command

    _seed_followup(rm_emp, mine, NOW - timedelta(minutes=1))
    with time_machine.travel(NOW, tick=False):
        call_command("lead_followup_tick")
        call_command("lead_followup_tick")
    out = capsys.readouterr().out
    assert "1 reminder(s) created" in out and "0 reminder(s) created" in out
    assert Notification.objects.filter(kind=NotificationKind.FOLLOWUP_DUE).count() == 1


# ---------------- reminder starvation regression (more due follow-ups than one page) --------------
def _bulk_due(dm, rm, n, *, start=0, when=None):
    """n assigned leads each with one due follow-up (ORM bulk; no API for speed).
    Returns call ids."""
    from apps.leads.models import LeadAssignment

    when = when or NOW - timedelta(hours=1)
    leads = Lead.objects.bulk_create(
        [
            Lead(
                name=f"Bulk {start + i}",
                phone_raw=f"9{start + i:09d}",
                phone_normalized=f"9{start + i:09d}",
                stage=LeadStage.ASSIGNED,
                assigned_rm=rm,
                assigned_at=NOW - timedelta(days=3),
                created_by=dm,
            )
            for i in range(n)
        ]
    )
    LeadAssignment.objects.bulk_create(
        [LeadAssignment(lead=lead, rm=rm, assigned_by=dm) for lead in leads]
    )
    asg = {a.lead_id: a for a in LeadAssignment.objects.filter(lead__in=leads)}
    calls = LeadCall.objects.bulk_create(
        [
            LeadCall(
                lead=lead,
                assignment=asg[lead.pk],
                logged_by=rm.user,
                called_at=when - timedelta(days=1),
                outcome="BUSY_CALL_BACK",
                next_followup_at=when + timedelta(seconds=i),
            )
            for i, lead in enumerate(leads)
        ]
    )
    return leads, calls


def _kind_count():
    return Notification.objects.filter(kind=NotificationKind.FOLLOWUP_DUE).count()


def test_more_than_500_due_followups_all_notified_once_and_rerun_creates_none(dm, rm_emp):
    _bulk_due(dm, rm_emp, 501)
    first = reminders.notify_due_followups(now=NOW)
    assert first["created"] == 501 and first["due"] == 501 and _kind_count() == 501
    assert reminders.notify_due_followups(now=NOW) == {"due": 0, "created": 0, "skipped": 0}
    assert reminders.notify_due_followups(now=NOW + timedelta(days=1))["created"] == 0
    assert _kind_count() == 501
    assert len(set(Notification.objects.values_list("dedup_key", flat=True))) == 501


def test_small_page_size_never_starves_later_rows_across_repeated_passes(dm, rm_emp, monkeypatch):
    monkeypatch.setattr(reminders, "BATCH", 3)
    _bulk_due(dm, rm_emp, 10)
    assert reminders.notify_due_followups(now=NOW)["created"] == 10  # paged inside one pass
    assert reminders.notify_due_followups(now=NOW)["created"] == 0
    # a previously partial state (first rows already notified, later ones not) completes the rest
    Notification.objects.filter(
        dedup_key__in=list(
            Notification.objects.order_by("-id").values_list("dedup_key", flat=True)[:6]
        )
    ).delete()
    assert _kind_count() == 4
    assert reminders.notify_due_followups(now=NOW)["created"] == 6 and _kind_count() == 10


def test_skipped_and_ineligible_rows_ahead_in_order_do_not_block_eligible_rows(
    dm, rm_emp, rm2_emp, monkeypatch
):
    monkeypatch.setattr(reminders, "BATCH", 2)
    _, early = _bulk_due(
        dm, rm2_emp, 5, start=100, when=NOW - timedelta(hours=5)
    )  # earliest due: RM2
    _bulk_due(dm, rm_emp, 5, start=200, when=NOW - timedelta(hours=1))  # later due: RM1
    rm2_emp.user.is_active = False
    rm2_emp.user.save()  # RM2 inactive
    out = reminders.notify_due_followups(now=NOW)
    assert out["skipped"] == 5 and out["created"] == 5 and _kind_count() == 5
    assert set(Notification.objects.values_list("recipient_id", flat=True)) == {rm_emp.user.pk}
    again = reminders.notify_due_followups(now=NOW)  # skipped rows are re-examined, never notified
    assert again["created"] == 0 and again["skipped"] == 5 and _kind_count() == 5
    rm2_emp.user.is_active = True
    rm2_emp.user.save()
    assert reminders.notify_due_followups(now=NOW)["created"] == 5 and _kind_count() == 10


def test_superseded_cleared_reassigned_and_terminal_still_excluded_in_a_large_batch(
    dm, rm_emp, rm2_emp, monkeypatch, assign
):
    monkeypatch.setattr(reminders, "BATCH", 4)
    leads, calls = _bulk_due(dm, rm_emp, 9, start=300)
    # 0: superseded by a later call with a new future follow-up; 1: cleared by a later call;
    # 2: closed; 3: converted; 4: reassigned; 5-8: stay eligible
    a = calls[0].assignment
    LeadCall.objects.create(
        lead=leads[0],
        assignment=a,
        logged_by=rm_emp.user,
        called_at=NOW - timedelta(minutes=30),
        outcome="NO_ANSWER",
        next_followup_at=NOW + timedelta(days=1),
    )
    LeadCall.objects.create(
        lead=leads[1],
        assignment=calls[1].assignment,
        logged_by=rm_emp.user,
        called_at=NOW - timedelta(minutes=30),
        outcome="WRONG_NUMBER",
    )
    Lead.objects.filter(pk=leads[2].pk).update(stage=LeadStage.CLOSED)
    Lead.objects.filter(pk=leads[3].pk).update(stage=LeadStage.CONVERTED)
    from apps.leads.models import LeadOriginalSource

    LeadOriginalSource.objects.create(
        lead=leads[4], source_code="OTHER"
    )  # bulk rows have none; the API needs it
    assign(leads[4].pk, rm2_emp, reason="load balancing")
    out = reminders.notify_due_followups(now=NOW)
    assert out["created"] == 4 and _kind_count() == 4
    keys = set(Notification.objects.values_list("dedup_key", flat=True))
    assert keys == {reminders.dedup_key(c.pk) for c in calls[5:]}
    assert reminders.notify_due_followups(now=NOW)["created"] == 0
    # the superseded follow-up becomes due later and is notified once, for its new call
    later = reminders.notify_due_followups(now=NOW + timedelta(days=2))
    assert later["created"] == 1 and _kind_count() == 5
