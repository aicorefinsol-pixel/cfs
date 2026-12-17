# ruff: noqa: F811, F401
"""Client call log service rules: access, input validation, who may edit which entry and the
call-log visibility rule (client visible AND (client responsible == me OR called_by == me)).
Service functions are called directly where the API serializer refuses input first."""

from datetime import date, datetime

import pytest

from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.insurance import client_call_services as ccs
from apps.insurance.errors import (
    InsuranceAccessDenied,
    InsuranceClientCallEditDenied,
    InsuranceClientCallNotFound,
    InsuranceClientNotFound,
)
from apps.insurance.models import InsuranceClient, InsuranceClientCall, InsuranceClientEvent

from .cov_a_support import (  # noqa: F401
    frozen_today,
    make_mgr_client,
    make_mgr_policy,
    mgr_company,
    outsider,
)

pytestmark = pytest.mark.django_db


def _call(**overrides):
    data = {
        "call_type": "OUTGOING",
        "contact_person": "Kavita Sharma",
        "notes": "Discussed the renewal.",
        "outcome": "CONNECTED",
    }
    data.update(overrides)
    return data


@pytest.fixture
def client_row(frozen_today, make_mgr_client):
    return make_mgr_client()


def _refused(callable_, **kwargs):
    with pytest.raises(FieldValidationError) as exc:
        callable_(**kwargs)
    return exc.value.fields


def test_every_call_service_refuses_a_user_without_insurance_access(
    outsider,
    ins_manager,
    client_row,
):
    call = ccs.log_call(actor=ins_manager, client_id=client_row["id"], data=_call())
    with pytest.raises(InsuranceAccessDenied):
        ccs.calls_for_client(actor=outsider, client_id=client_row["id"])
    with pytest.raises(InsuranceAccessDenied):
        ccs.log_call(actor=outsider, client_id=client_row["id"], data=_call())
    with pytest.raises(InsuranceAccessDenied):
        ccs.edit_call(
            actor=outsider,
            client_id=client_row["id"],
            call_id=call.pk,
            version=1,
            data={"notes": "x"},
        )
    assert InsuranceClientCall.objects.count() == 1
    assert list(ccs.calls_for_client(actor=ins_manager, client_id=client_row["id"])) == [call]


@pytest.mark.parametrize(
    ("override", "field", "message"),
    [
        ({"call_type": "SMS"}, "call_type", "Choose a valid call type."),
        ({"call_type": None}, "call_type", "Choose a valid call type."),
        ({"outcome": "MAYBE"}, "outcome", "Choose a valid outcome."),
        ({"contact_person": None}, "contact_person", "Contact person is required."),
        ({"contact_person": "  "}, "contact_person", "Contact person is required."),
        ({"contact_person": "C" * 151}, "contact_person", "At most 150 characters."),
        ({"notes": None}, "notes", "Discussion notes is required."),
        ({"notes": "N" * 2001}, "notes", "At most 2000 characters."),
        ({"duration_minutes": "5"}, "duration_minutes", "Enter whole minutes."),
        ({"duration_minutes": True}, "duration_minutes", "Enter whole minutes."),
        ({"duration_minutes": 2.5}, "duration_minutes", "Enter whole minutes."),
        ({"duration_minutes": -1}, "duration_minutes", None),
        ({"duration_minutes": 100000}, "duration_minutes", None),
        ({"next_follow_up_on": "2026-11-12"}, "next_follow_up_on", "Enter a date."),
        (
            {"next_follow_up_on": date(2026, 11, 9)},
            "next_follow_up_on",
            "The next follow-up cannot be before the call date.",
        ),
    ],
)
def test_logging_a_call_validates_every_input(ins_manager, client_row, override, field, message):
    fields = _refused(
        ccs.log_call, actor=ins_manager, client_id=client_row["id"], data=_call(**override)
    )
    assert field in fields
    if message is not None:
        assert fields[field] == [message]
    assert not InsuranceClientCall.objects.exists()


def test_logging_a_call_refuses_server_owned_fields_and_unknown_clients(
    ins_manager, ins_user, client_row
):
    fields = _refused(
        ccs.log_call,
        actor=ins_manager,
        client_id=client_row["id"],
        data=_call(called_by=ins_user.pk, called_at="2026-11-01T10:00:00+05:30"),
    )
    assert fields == {
        "called_at": ["This field cannot be set."],
        "called_by": ["This field cannot be set."],
    }
    # a client outside the caller's scope answers like a missing one
    with pytest.raises(InsuranceClientNotFound) as foreign:
        ccs.log_call(actor=ins_user, client_id=client_row["id"], data=_call())
    with pytest.raises(InsuranceClientNotFound) as missing:
        ccs.log_call(actor=ins_user, client_id=999999, data=_call())
    assert str(foreign.value) == str(missing.value)
    assert not InsuranceClientCall.objects.exists()


# --- editing ----------------------------------------------------------------------------------


@pytest.fixture
def shared(ins_manager, ins_user, ins_user_two, make_mgr_client, make_mgr_policy, frozen_today):
    """A client owned by `ins_user` whose policy is worked by `ins_user_two`: the owner sees every
    call, the policy holder sees the client but only their own call entries."""
    client = make_mgr_client()
    make_mgr_policy(client, policy_number="SHARE-1", responsible_employee=ins_user_two.employee.pk)
    InsuranceClient.objects.filter(pk=client["id"]).update(responsible_employee=ins_user.employee)
    return client


def test_only_the_creator_or_an_insurance_manager_edits_an_entry(ins_user, ins_user_two, shared):
    by_worker = ccs.log_call(actor=ins_user_two, client_id=shared["id"], data=_call())
    # the client's owner sees the entry but did not log it and is not a manager: refused
    assert list(ccs.calls_for_client(actor=ins_user, client_id=shared["id"])) == [by_worker]
    with pytest.raises(InsuranceClientCallEditDenied):
        ccs.edit_call(
            actor=ins_user,
            client_id=shared["id"],
            call_id=by_worker.pk,
            version=1,
            data={"notes": "Not yours to change"},
        )
    by_worker.refresh_from_db()
    assert by_worker.notes == "Discussed the renewal." and by_worker.version == 1
    assert not InsuranceClientEvent.objects.filter(event_type="CALL_LOG_EDITED").exists()
    # the creator may
    edited = ccs.edit_call(
        actor=ins_user_two,
        client_id=shared["id"],
        call_id=by_worker.pk,
        version=1,
        data={"notes": "Own correction"},
    )
    assert edited.notes == "Own correction" and edited.version == 2


def test_creator_can_change_type_contact_person_and_follow_up_date(ins_user_two, shared):
    call = ccs.log_call(actor=ins_user_two, client_id=shared["id"], data=_call())
    edited = ccs.edit_call(
        actor=ins_user_two,
        client_id=shared["id"],
        call_id=call.pk,
        version=1,
        data={
            "call_type": "INCOMING",
            "contact_person": "Mr Sharma",
            "next_follow_up_on": date(2026, 11, 20),
        },
    )
    assert edited.call_type == "INCOMING" and edited.contact_person == "Mr Sharma"
    assert edited.next_follow_up_on == date(2026, 11, 20)
    event = InsuranceClientEvent.objects.get(event_type="CALL_LOG_EDITED")
    assert set(event.changes["fields"]) == {"call_type", "contact_person", "next_follow_up_on"}
    # follow-up date before the call date, bad type, blank contact: refused, nothing changes
    for data, field in (
        ({"next_follow_up_on": date(2026, 11, 9)}, "next_follow_up_on"),
        ({"next_follow_up_on": "2026-11-20"}, "next_follow_up_on"),
        ({"call_type": "FAX"}, "call_type"),
        ({"contact_person": " "}, "contact_person"),
    ):
        assert field in _refused(
            ccs.edit_call,
            actor=ins_user_two,
            client_id=shared["id"],
            call_id=call.pk,
            version=2,
            data=data,
        )
    assert InsuranceClientCall.objects.get(pk=call.pk).version == 2


def test_edit_refuses_fields_that_are_never_editable_and_unreachable_entries(
    ins_user, ins_user_two, shared
):
    call = ccs.log_call(actor=ins_user_two, client_id=shared["id"], data=_call())
    fields = _refused(
        ccs.edit_call,
        actor=ins_user_two,
        client_id=shared["id"],
        call_id=call.pk,
        version=1,
        data={"called_by": ins_user.pk, "client": 1, "version": 5},
    )
    assert set(fields) == {"called_by", "client", "version"}
    assert all(v == ["This field cannot be changed."] for v in fields.values())
    # a call addressed through the wrong client, or a missing call: same 404
    for client_id, call_id in ((999999, call.pk), (shared["id"], 999999)):
        with pytest.raises(InsuranceClientCallNotFound):
            ccs.edit_call(
                actor=ins_user_two,
                client_id=client_id,
                call_id=call_id,
                version=1,
                data={"notes": "x"},
            )


def test_manager_time_correction_requires_a_timezone_aware_datetime(ins_manager, client_row):
    call = ccs.log_call(actor=ins_manager, client_id=client_row["id"], data=_call())
    for bad in (datetime(2026, 11, 10, 9, 0), "2026-11-10T09:00:00+05:30", None):
        fields = _refused(
            ccs.edit_call,
            actor=ins_manager,
            client_id=client_row["id"],
            call_id=call.pk,
            version=1,
            data={"called_at": bad},
        )
        assert fields == {"called_at": ["Enter the date and time of the call."]}
    ok = ccs.edit_call(
        actor=ins_manager,
        client_id=client_row["id"],
        call_id=call.pk,
        version=1,
        data={"called_at": datetime(2026, 11, 10, 9, 0, tzinfo=IST)},
    )
    assert ok.called_at == datetime(2026, 11, 10, 9, 0, tzinfo=IST) and ok.version == 2
