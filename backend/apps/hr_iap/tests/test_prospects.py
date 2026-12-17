from datetime import timedelta

import pytest
from django.db import IntegrityError, connection

from apps.core.errors import FieldValidationError
from apps.hr_iap import services
from apps.hr_iap.errors import HrIapConflict, HrIapNotAllowed, HrIapNotFound
from apps.hr_iap.models import HrIapEvent, PreIapCall, PreIapFollowupChange

from .conftest import now

pytestmark = pytest.mark.django_db


def test_create_and_owner_scope(hr, hr_two, prospect_data, client_for):
    p = services.create_prospect(actor=hr, data=prospect_data)
    assert p.owner.user_id == hr.pk
    assert client_for(hr).get(f"/api/v1/hr-iap/prospects/{p.pk}/").status_code == 200
    assert client_for(hr_two).get(f"/api/v1/hr-iap/prospects/{p.pk}/").status_code == 404
    with pytest.raises(HrIapNotFound):
        services.log_call(actor=hr_two, prospect_id=p.pk, called_at=now(), outcome="NO_ANSWER")


def test_validation_and_role_boundaries(hr, admin, dme, prospect_data, client_for):
    bad = dict(prospect_data, mobile="abc")
    with pytest.raises(FieldValidationError):
        services.create_prospect(actor=hr, data=bad)
    with pytest.raises(FieldValidationError):
        services.create_prospect(actor=hr, data=dict(prospect_data, org_name=""))
    for user in (admin, dme):
        with pytest.raises(HrIapNotAllowed):
            services.create_prospect(actor=user, data=prospect_data)
        assert (
            client_for(user)
            .post("/api/v1/hr-iap/prospects/", prospect_data, format="json")
            .status_code
            == 403
        )


def test_no_answer_needs_followup_and_is_logged(hr, prospect):
    with pytest.raises(FieldValidationError):
        services.log_call(actor=hr, prospect_id=prospect.pk, called_at=now(), outcome="NO_ANSWER")
    when = now() + timedelta(days=1)
    p, ev = services.log_call(
        actor=hr,
        prospect_id=prospect.pk,
        called_at=now(),
        outcome="BUSY_CALL_BACK",
        next_followup_at=when,
        notes="busy",
    )
    assert ev is None and p.next_followup_at == when and p.status == "OPEN"
    assert PreIapCall.objects.filter(prospect=p).count() == 1


def test_future_call_time_rejected(hr, prospect):
    with pytest.raises(FieldValidationError):
        services.log_call(
            actor=hr,
            prospect_id=prospect.pk,
            called_at=now() + timedelta(days=1),
            outcome="WRONG_NUMBER",
        )


def test_not_interested_needs_reason_closes_followup_no_event(hr, prospect):
    services.log_call(
        actor=hr,
        prospect_id=prospect.pk,
        called_at=now(),
        outcome="NO_ANSWER",
        next_followup_at=now() + timedelta(days=1),
    )
    with pytest.raises(FieldValidationError):
        services.log_call(
            actor=hr, prospect_id=prospect.pk, called_at=now(), outcome="NOT_INTERESTED"
        )
    p, ev = services.log_call(
        actor=hr,
        prospect_id=prospect.pk,
        called_at=now(),
        outcome="NOT_INTERESTED",
        not_interested_reason="Budget frozen",
    )
    assert ev is None and p.status == "NOT_INTERESTED" and p.next_followup_at is None
    assert not HrIapEvent.objects.exists()
    assert PreIapCall.objects.filter(prospect=p).count() == 2  # history preserved
    with pytest.raises(HrIapConflict):
        services.log_call(
            actor=hr,
            prospect_id=prospect.pk,
            called_at=now(),
            outcome="NO_ANSWER",
            next_followup_at=now() + timedelta(days=1),
        )


def test_interested_creates_exactly_one_event_idempotent(hr, prospect):
    _, e1 = services.log_call(
        actor=hr, prospect_id=prospect.pk, called_at=now(), outcome="INTERESTED"
    )
    _, e2 = services.log_call(
        actor=hr, prospect_id=prospect.pk, called_at=now(), outcome="INTERESTED"
    )  # double click
    assert e1.pk == e2.pk and HrIapEvent.objects.count() == 1
    assert PreIapCall.objects.filter(prospect=prospect).count() == 1
    assert e1.status == "DATE_PENDING" and e1.prospect_id == prospect.pk
    with pytest.raises(IntegrityError):  # the database also refuses a second event
        HrIapEvent.objects.create(
            prospect=prospect, org_name="x", hr_owner=e1.hr_owner, created_by=hr
        )


def test_reschedule_followup_keeps_audit(hr, prospect):
    first = now() + timedelta(days=1)
    services.log_call(
        actor=hr,
        prospect_id=prospect.pk,
        called_at=now(),
        outcome="NO_ANSWER",
        next_followup_at=first,
    )
    with pytest.raises(FieldValidationError):
        services.reschedule_followup(
            actor=hr, prospect_id=prospect.pk, new_at=now() + timedelta(days=3), reason=""
        )
    p = services.reschedule_followup(
        actor=hr,
        prospect_id=prospect.pk,
        new_at=now() + timedelta(days=3),
        reason="Client travelling",
    )
    change = PreIapFollowupChange.objects.get(prospect=p)
    assert change.old_at == first and change.reason == "Client travelling"


def test_queues_sorted_and_reminders_not_duplicated(hr, prospect_data):
    mk = lambda n, delta: services.log_call(  # noqa: E731
        actor=hr,
        prospect_id=services.create_prospect(actor=hr, data=dict(prospect_data, org_name=n)).pk,
        called_at=now(),
        outcome="NO_ANSWER",
        next_followup_at=now() + delta,
    )
    mk("Over", timedelta(seconds=1))
    mk("Later", timedelta(days=5))
    mk("Soon", timedelta(days=2))
    q = services.followup_queues(hr, now=now() + timedelta(days=3))
    assert [x.org_name for x in q["overdue"]] == ["Over", "Soon"]
    assert [x.org_name for x in q["upcoming"]] == ["Later"]
    probe = now() + timedelta(days=1)
    first = services.send_due_reminders(now=probe)
    again = services.send_due_reminders(now=probe)  # a refresh writes nothing new
    assert first == 1 and again == 0


def test_call_log_is_append_only_in_the_database(hr, prospect):
    services.log_call(
        actor=hr,
        prospect_id=prospect.pk,
        called_at=now(),
        outcome="NO_ANSWER",
        next_followup_at=now() + timedelta(days=1),
    )
    with pytest.raises(Exception):  # noqa: B017 - DB trigger
        with connection.cursor() as cur:
            cur.execute("UPDATE hr_iap_call SET notes='x'")
    with pytest.raises(Exception):  # noqa: B017
        with connection.cursor() as cur:
            cur.execute("DELETE FROM hr_iap_call")
