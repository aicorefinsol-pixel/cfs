"""Insurance Client call log / call history (4 Nov 2026, approved plan Part E, D4-A..D8-A).

Covers: several calls per client, newest first; each call stays on its own client; called_by and
created_at come from the server; edit rights (creator: own entries without the call time;
Insurance Manager: any entry, including the call time); version conflicts; the CALL_LOG_EDITED
history row; no delete (API and database); Insurance access on every endpoint; nothing creates a
call automatically; existing client history, CRM activities, lead calls and prospect contacts are
not touched."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest
import time_machine
from django.db import connection, transaction
from django.db.utils import IntegrityError
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.crm.models import RmActivity
from apps.insurance.models import (
    InsuranceClientCall,
    InsuranceClientEvent,
    InsuranceContact,
    InsuranceFollowUp,
)
from apps.leads.models import LeadCall

from .support import CLIENTS

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 11, 10, 11, 0, tzinfo=IST)


def calls_url(client_id):
    return f"{CLIENTS}{client_id}/calls/"


def call_url(client_id, call_id):
    return f"{CLIENTS}{client_id}/calls/{call_id}/"


def body(**overrides):
    data = {
        "call_type": "OUTGOING",
        "contact_person": "Kavita Sharma",
        "notes": "Discussed the health renewal.",
        "outcome": "CONNECTED",
    }
    data.update(overrides)
    return data


@pytest.fixture(autouse=True)
def frozen_now():
    with time_machine.travel(NOW, tick=False) as traveller:
        yield traveller


@pytest.fixture
def colleague(make_member):
    return make_member("omar@example.com", full_name="Omar Other")


@pytest.fixture
def two_clients(make_client):
    return make_client(), make_client(name="Rohit Verma", mobile="91234 56789", email="")


def log(api, client_id, **overrides):
    response = api.post(calls_url(client_id), body(**overrides), format="json")
    assert response.status_code == 201, response.content
    return response.json()


# --- recording and listing --------------------------------------------------------------------


def test_logs_several_calls_newest_first_with_server_identity_and_time(
    plain_client, plain_user, two_clients, frozen_now, share_via_policy
):
    kavita, _ = two_clients
    share_via_policy(kavita, plain_user)  # an ordinary user working a client through a policy
    first = log(
        plain_client,
        kavita["id"],
        call_type="INCOMING",
        duration_minutes=5,
        next_follow_up_on="2026-11-12",
    )
    frozen_now.shift(timedelta(minutes=30))
    second = log(plain_client, kavita["id"], outcome="NO_ANSWER")

    assert first["called_by"] == plain_user.pk and first["called_by_name"]
    assert datetime.fromisoformat(first["called_at"]) == NOW
    assert datetime.fromisoformat(second["called_at"]) == NOW + timedelta(minutes=30)
    assert first["duration_minutes"] == 5 and first["next_follow_up_on"] == "2026-11-12"
    assert first["call_type_label"] == "Incoming" and second["outcome_label"] == "No answer"
    assert first["can_edit"] is True and first["can_correct_time"] is False

    listed = plain_client.get(calls_url(kavita["id"])).json()
    assert listed["count"] == 2
    assert [row["id"] for row in listed["results"]] == [second["id"], first["id"]]
    row = InsuranceClientCall.objects.get(pk=first["id"])
    assert row.called_by_id == plain_user.pk and row.updated_by_id == plain_user.pk
    assert row.created_at == NOW
    assert AuditLog.objects.filter(action="insurance.client_call_logged").count() == 2


def test_each_call_stays_on_its_own_client(ins_client, two_clients):
    kavita, rohit = two_clients
    on_kavita = log(ins_client, kavita["id"])
    on_rohit = log(ins_client, rohit["id"], contact_person="Rohit Verma")
    assert [r["id"] for r in ins_client.get(calls_url(kavita["id"])).json()["results"]] == [
        on_kavita["id"]
    ]
    assert [r["id"] for r in ins_client.get(calls_url(rohit["id"])).json()["results"]] == [
        on_rohit["id"]
    ]
    # The call cannot be reached (or edited) through another client's address.
    wrong = ins_client.patch(
        call_url(rohit["id"], on_kavita["id"]), {"version": 1, "notes": "Moved"}, format="json"
    )
    assert wrong.status_code == 404
    assert InsuranceClientCall.objects.get(pk=on_kavita["id"]).client_id == kavita["id"]
    assert ins_client.get(calls_url(999999)).status_code == 404
    assert ins_client.post(calls_url(999999), body(), format="json").status_code == 404


def test_server_fields_cannot_be_sent_and_input_is_validated(ins_client, two_clients, colleague):
    kavita, rohit = two_clients
    for extra in (
        {"called_by": colleague.pk},
        {"called_at": "2026-11-01T10:00:00+05:30"},
        {"client": rohit["id"]},
        {"version": 3},
    ):
        response = ins_client.post(calls_url(kavita["id"]), body(**extra), format="json")
        assert response.status_code == 400, extra
    for bad in (
        {"call_type": "SMS"},
        {"outcome": "MAYBE"},
        {"notes": "  "},
        {"contact_person": ""},
        {"duration_minutes": 601},
        {"duration_minutes": -1},
        {"next_follow_up_on": "2026-11-09"},
    ):
        response = ins_client.post(calls_url(kavita["id"]), body(**bad), format="json")
        assert response.status_code == 400, bad
        assert set(response.json()["fields"]) & {next(iter(bad))}, response.json()
    assert not InsuranceClientCall.objects.exists()


# --- editing (D5-A) ---------------------------------------------------------------------------


def test_creator_edits_own_call_and_every_edit_is_in_client_history(
    ins_client, ins_user, two_clients
):
    kavita, _ = two_clients
    call = log(ins_client, kavita["id"])
    history_before = list(
        InsuranceClientEvent.objects.filter(client_id=kavita["id"]).values_list(
            "event_type", flat=True
        )
    )
    assert "CALL_LOG_EDITED" not in history_before  # D7-A: creations are not repeated there

    response = ins_client.patch(
        call_url(kavita["id"], call["id"]),
        {"version": 1, "outcome": "CALL_BACK_REQUESTED", "duration_minutes": 7},
        format="json",
    )
    assert response.status_code == 200, response.content
    edited = response.json()
    assert edited["version"] == 2 and edited["outcome"] == "CALL_BACK_REQUESTED"
    assert edited["called_by"] == ins_user.pk and edited["called_at"] == call["called_at"]
    event = InsuranceClientEvent.objects.get(client_id=kavita["id"], event_type="CALL_LOG_EDITED")
    assert event.actor_id == ins_user.pk
    assert event.changes == {
        "call_id": call["id"],
        "fields": {
            "outcome": {"old": "CONNECTED", "new": "CALL_BACK_REQUESTED"},
            "duration_minutes": {"old": None, "new": 7},
        },
    }
    history = ins_client.get(f"{CLIENTS}{kavita['id']}/history/").json()
    assert [row["event_type"] for row in history][-1] == "CALL_LOG_EDITED"
    # Stale form: 409; nothing changed.
    stale = ins_client.patch(
        call_url(kavita["id"], call["id"]), {"version": 1, "notes": "Late edit"}, format="json"
    )
    assert stale.status_code == 409
    assert InsuranceClientCall.objects.get(pk=call["id"]).notes == "Discussed the health renewal."
    # No change at all: 400, no history row.
    same = ins_client.patch(
        call_url(kavita["id"], call["id"]),
        {"version": 2, "outcome": "CALL_BACK_REQUESTED"},
        format="json",
    )
    assert same.status_code == 400
    assert InsuranceClientEvent.objects.filter(event_type="CALL_LOG_EDITED").count() == 1


def test_creator_cannot_correct_the_time_and_others_cannot_edit(
    ins_client, plain_client, plain_user, client_for, colleague, two_clients, share_via_policy
):
    kavita, _ = two_clients  # owned by the acting Insurance Manager (ins_client)
    share_via_policy(kavita, plain_user)  # the plain user sees the client through a policy
    share_via_policy(kavita, colleague)
    call = log(plain_client, kavita["id"])  # the plain user is the creator of this entry
    refused = plain_client.patch(
        call_url(kavita["id"], call["id"]),
        {"version": 1, "called_at": "2026-11-10T09:00:00+05:30"},
        format="json",
    )
    assert refused.status_code == 403  # the creator may not correct the time
    other = client_for(colleague)
    # Call-log visibility rule: a user who is not the client's responsible employee sees ONLY
    # their own entries, never someone else's.
    assert other.get(calls_url(kavita["id"])).json()["results"] == []
    assert (
        other.patch(
            call_url(kavita["id"], call["id"]), {"version": 1, "notes": "Not mine"}, format="json"
        ).status_code
        == 404
    )
    assert log(other, kavita["id"])["called_by"] == colleague.pk  # anyone who sees may add
    mine = other.get(calls_url(kavita["id"])).json()["results"]
    assert [r["called_by"] for r in mine] == [colleague.pk] and mine[0]["can_edit"] is True
    # The responsible employee (the manager) sees every entry.
    everyone = ins_client.get(calls_url(kavita["id"])).json()["results"]
    assert {r["called_by"] for r in everyone} == {plain_user.pk, colleague.pk}
    row = InsuranceClientCall.objects.get(pk=call["id"])
    assert row.version == 1 and row.called_at == NOW
    assert not InsuranceClientEvent.objects.filter(event_type="CALL_LOG_EDITED").exists()


def test_call_log_is_invisible_without_client_scope(ins_client, client_for, colleague, two_clients):
    kavita, _ = two_clients
    call = log(ins_client, kavita["id"])
    stranger = client_for(colleague)  # an Insurance user with no link to the client at all
    assert stranger.get(calls_url(kavita["id"])).status_code == 404
    assert stranger.post(calls_url(kavita["id"]), body(), format="json").status_code == 404
    assert (
        stranger.patch(
            call_url(kavita["id"], call["id"]), {"version": 1, "notes": "x"}, format="json"
        ).status_code
        == 404
    )
    assert InsuranceClientCall.objects.count() == 1


def test_insurance_manager_edits_any_call_and_corrects_the_time(
    ins_client, plain_client, plain_user, two_clients, share_via_policy, ins_user
):
    kavita, _ = two_clients  # the manager (ins_client) is the client's responsible employee
    share_via_policy(kavita, plain_user)
    call = log(plain_client, kavita["id"], next_follow_up_on="2026-11-10")
    boss = ins_client
    shown = boss.get(calls_url(kavita["id"])).json()["results"][0]
    assert shown["can_edit"] is True and shown["can_correct_time"] is True
    future = boss.patch(
        call_url(kavita["id"], call["id"]),
        {"version": 1, "called_at": "2026-11-10T12:00:00+05:30"},
        format="json",
    )
    assert future.status_code == 400 and "called_at" in future.json()["fields"]
    after_follow_up = boss.patch(
        call_url(kavita["id"], call["id"]),
        {"version": 1, "called_at": "2026-11-11T09:00:00+05:30"},
        format="json",
    )
    assert after_follow_up.status_code == 400  # would also be in the future
    corrected = boss.patch(
        call_url(kavita["id"], call["id"]),
        {"version": 1, "called_at": "2026-11-10T09:15:00+05:30", "notes": "Corrected notes"},
        format="json",
    )
    assert corrected.status_code == 200, corrected.content
    row = InsuranceClientCall.objects.get(pk=call["id"])
    assert row.called_at == datetime(2026, 11, 10, 9, 15, tzinfo=IST)
    assert row.called_by_id == plain_user.pk  # unchanged by the manager's edit
    assert row.updated_by_id == ins_user.pk
    assert row.created_at == NOW
    event = InsuranceClientEvent.objects.get(event_type="CALL_LOG_EDITED")
    assert event.actor_id == ins_user.pk
    assert set(event.changes["fields"]) == {"called_at", "notes"}


# --- access and integrity ---------------------------------------------------------------------


def test_every_endpoint_requires_insurance_access(
    client_for, make_user, make_member, ins_client, two_clients
):
    kavita, _ = two_clients
    call = log(ins_client, kavita["id"])
    outsiders = [
        make_user(roles.EMPLOYEE),  # no Insurance role
        make_member("hr@example.com", held=(roles.HR,)),
        make_member("noemp@example.com", with_employee=False),
        make_member("inactive@example.com", employee_active=False),
    ]
    for user in outsiders:
        api = client_for(user)
        assert api.get(calls_url(kavita["id"])).status_code == 403
        assert api.post(calls_url(kavita["id"]), body(), format="json").status_code == 403
        assert (
            api.patch(
                call_url(kavita["id"], call["id"]), {"version": 1, "notes": "x"}, format="json"
            ).status_code
            == 403
        )
    assert InsuranceClientCall.objects.count() == 1


def test_calls_are_never_deleted(ins_client, two_clients):
    kavita, _ = two_clients
    call = log(ins_client, kavita["id"])
    assert ins_client.delete(call_url(kavita["id"], call["id"])).status_code == 405
    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceClientCall.objects.filter(pk=call["id"]).delete()  # database trigger
    assert InsuranceClientCall.objects.filter(pk=call["id"]).exists()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_trigger WHERE tgname = 'insurance_client_call_no_delete'"
        )
        assert cursor.fetchone()[0] == 1


def test_nothing_creates_a_call_automatically(ins_client, make_prospect, two_clients):
    kavita, _ = two_clients
    prospect = make_prospect()  # owned by the acting user (assigned-only scope)
    created = ins_client.post(
        "/api/v1/insurance/follow-ups/",
        {
            "prospect_id": prospect["id"],
            "scheduled_at": (timezone.now() + timedelta(days=1)).isoformat(),
        },
        format="json",
    )
    assert created.status_code == 201, created.content
    done = ins_client.post(
        f"/api/v1/insurance/follow-ups/{created.json()['id']}/complete/",
        {
            "contacted_at": timezone.now().isoformat(),
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "Prospect call.",
        },
        format="json",
    )
    assert done.status_code == 200, done.content
    assert InsuranceFollowUp.objects.get(pk=created.json()["id"]).status == "COMPLETED"
    assert not InsuranceClientCall.objects.exists()
    # Only the call-log service creates rows (no signal, task, follow-up or renewal hook).
    apps_dir = Path(__file__).resolve().parents[3]
    creators = sorted(
        path.relative_to(apps_dir).as_posix()
        for path in apps_dir.rglob("*.py")
        if "tests" not in path.parts
        and "migrations" not in path.parts
        and "InsuranceClientCall.objects.create" in path.read_text(encoding="utf-8-sig")
    )
    assert creators == ["insurance/client_call_services.py"]


def test_existing_histories_are_not_touched(ins_client, two_clients):
    kavita, _ = two_clients
    before = {
        "client_events": list(InsuranceClientEvent.objects.values_list("id", "event_type")),
        "crm": RmActivity.objects.count(),
        "lead_calls": LeadCall.objects.count(),
        "contacts": InsuranceContact.objects.count(),
    }
    history_before = ins_client.get(f"{CLIENTS}{kavita['id']}/history/").json()
    log(ins_client, kavita["id"])
    log(ins_client, kavita["id"], call_type="INCOMING")
    assert (
        list(InsuranceClientEvent.objects.values_list("id", "event_type"))
        == before["client_events"]
    )
    assert ins_client.get(f"{CLIENTS}{kavita['id']}/history/").json() == history_before
    assert RmActivity.objects.count() == before["crm"]
    assert LeadCall.objects.count() == before["lead_calls"]
    assert InsuranceContact.objects.count() == before["contacts"]
