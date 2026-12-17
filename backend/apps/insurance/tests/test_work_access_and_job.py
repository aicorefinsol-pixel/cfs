"""Access-blocked Insurance work and its audited resolution, the 5-minute job (stored cursor,
per-row failures) and the daily summary notices."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.clients import confidentiality
from apps.core.errors import FieldValidationError
from apps.crm.tests.conftest import (  # noqa: F401  (shared CRM fixtures)
    assign,
    assigned_lead,
    client_obj,
    convert,
    dm,
    make_lead,
    payload,
    rm2_emp,
    rm_emp,
)
from apps.crm.tests.intake_support import fresh, restrict
from apps.insurance import client_policy_services, tasks, work
from apps.insurance.errors import InsuranceAccessDenied, InsuranceRecordVersionConflict
from apps.insurance.models import InsuranceClient, InsuranceWorkItem
from apps.notifications.models import Notification

from .work_support import (  # shared fixtures
    OVERSIGHT,
    WORK,
    author,
    create_new_record,
    crm_verifier,
    held_record,
    holder,
    insured,
    item_of,
    make_reviewer,
    manual_record,
    reload,
    reviewer,
    verified_business,
)

__all__ = [
    "author",
    "crm_verifier",
    "holder",
    "insured",
    "make_reviewer",
    "reviewer",
    "verified_business",
]

pytestmark = pytest.mark.django_db
SAME_MOBILE = "98765 43210"


@pytest.fixture
def blocked(reviewer, author, verified_business):
    """A same-mobile record in the unassigned queue: no reviewer can open it."""
    record = manual_record(author, None, name="Family Member", mobile=SAME_MOBILE)
    return record, item_of(verified_business())


def _grant(actor, item, record, reviewer_user, **overrides):
    record.refresh_from_db()
    data = {
        "item_id": item.pk,
        "insurance_client": record.pk,
        "client_version": record.version,
        "reviewer": reviewer_user.employee.pk,
        "reason": "Needed to compare identity",
        **overrides,
    }
    return work.grant_access(actor=fresh(actor), **data)


# --- blocked and resolved ---------------------------------------------------------------------


def test_a_required_record_nobody_can_open_blocks_without_naming_it(blocked, reviewer):
    _, item = blocked
    assert (item.status, item.assignee_id) == ("PENDING", None)
    assert item.attention == "ACCESS_REQUIRED"
    assert not Notification.objects.filter(body__contains="Family Member").exists()


def test_a_manager_who_may_assign_the_record_sees_and_resolves_it(blocked, reviewer, author):
    record, item = blocked
    rows = work.access_requests(fresh(author))
    assert [r["work_item"] for r in rows] == [item.pk]
    assert [x["id"] for x in rows[0]["records"]] == [record.pk]
    assert [c["id"] for c in rows[0]["records"][0]["reviewers"]] == [reviewer.employee.pk]
    _grant(author, item, record, reviewer)
    record.refresh_from_db()
    item = reload(item)
    assert record.responsible_employee_id is None  # access, never responsibility
    assert not record.events.filter(event_type="ASSIGNED").exists()
    assert (item.status, item.assignee_id) == ("ASSIGNED", reviewer.employee.pk)
    event = item.events.get(event_type="ACCESS_GRANTED", actor=author)
    assert event.changes["insurance_client"] == record.pk
    assert event.changes["reviewer_employee"] == reviewer.employee.pk
    assert AuditLog.objects.filter(action="insurance.work_access_granted").exists()
    assert work.can_access(fresh(reviewer), [record.pk]) == set()  # ordinary scope unchanged
    assert work.reviewable(fresh(reviewer), item, [record.pk]) == {record.pk}


@pytest.mark.parametrize("how", ["direct", "superuser"])
def test_a_dm_manager_gets_nothing(how, blocked, author):
    with pytest.raises(confidentiality.OperationUnavailable):
        work.access_requests(restrict(author, how))


def test_only_a_manager_may_list_or_grant(blocked, reviewer):
    with pytest.raises(InsuranceAccessDenied):
        work.access_requests(fresh(reviewer))


def test_the_grant_checks_reason_version_record_and_target(
    blocked, reviewer, author, make_reviewer
):
    record, item = blocked
    with pytest.raises(FieldValidationError):
        _grant(author, item, record, reviewer, reason="")
    with pytest.raises(work.WorkNotFound):
        _grant(author, item, record, reviewer, insurance_client=record.pk + 999)
    with pytest.raises(InsuranceRecordVersionConflict):
        _grant(author, item, record, reviewer, client_version=record.version + 1)
    with pytest.raises(FieldValidationError):
        _grant(author, item, record, author)  # not an eligible verifier
    record.refresh_from_db()
    assert record.responsible_employee_id is None
    assert reload(item).attention == "ACCESS_REQUIRED"


def test_the_records_creator_is_never_offered(reviewer, author, verified_business):
    record = client_policy_services.create_client(
        actor=reviewer, data={"name": "Own Entry", "mobile": SAME_MOBILE}
    )
    InsuranceClient.objects.filter(pk=record.pk).update(responsible_employee=None)
    item = item_of(verified_business())
    assert item.attention == "ACCESS_REQUIRED"
    rows = work.access_requests(fresh(author))
    assert rows[0]["records"][0]["reviewers"] == []
    assert (
        work.access_resolution(
            item, work.insurance_managers(), timezone.localdate(), work.eligible_reviewers()
        )
        == "NOBODY_CAN_RESOLVE"
    )


def test_a_record_outside_the_managers_reach_shows_only_number_and_owner(
    reviewer, author, holder, verified_business, admin_user, client_for
):
    record = held_record(author, holder, name="Held Elsewhere", mobile=SAME_MOBILE)
    item = item_of(verified_business())
    (row,) = work.access_requests(fresh(author))
    (shown,) = row["records"]
    assert (shown["id"], shown["name"]) == (record.pk, None)
    assert shown["owner_name"] == holder.employee.full_name
    assert [c["id"] for c in shown["reviewers"]] == [reviewer.employee.pk]
    api = client_for(fresh(author)).get(f"{WORK}access-requests/")
    assert "Held Elsewhere" not in str(api.json()) and SAME_MOBILE not in str(api.json())
    response = client_for(admin_user).get(OVERSIGHT)
    assert response.status_code == 200, response.content
    row = response.json()["results"][0]
    assert row["access_resolution"] == "MANAGER_CAN_RESOLVE"
    assert "Held Elsewhere" not in str(response.json())
    work.sweep()
    assert reload(item).attention == "ACCESS_REQUIRED"  # it never disappears


def test_the_manager_list_is_paged_through_the_api(blocked, author, client_for):
    response = client_for(fresh(author)).get(f"{WORK}access-requests/")
    assert response.status_code == 200, response.content
    assert set(response.json()) >= {"count", "results", "next", "previous"}


# --- the job ------------------------------------------------------------------------------------


@pytest.fixture
def three_unstaffed(verified_business):
    return [item_of(verified_business(f"JOB-{n}")) for n in range(3)]


def test_the_cursor_reaches_every_item_when_a_run_is_limited(three_unstaffed, monkeypatch):
    monkeypatch.setattr(work, "SWEEP_BATCH", 1)
    start = timezone.now()
    for minute in range(3):
        result = work.sweep(now=start + timedelta(minutes=5 * minute))
        assert result["deferred"] == 2
    stamps = list(InsuranceWorkItem.objects.values_list("last_swept_at", flat=True))
    assert all(stamps) and len(set(stamps)) == 3


def test_one_failing_item_does_not_stop_the_others_and_moves_back(three_unstaffed, monkeypatch):
    bad = three_unstaffed[0].pk
    real = work._tend

    def tend(item, now):
        if item.pk == bad:
            raise RuntimeError("broken row")
        return real(item, now)

    monkeypatch.setattr(work, "_tend", tend)
    result = work.sweep()
    assert result["failed"] == 1
    assert InsuranceWorkItem.objects.get(pk=bad).last_swept_at is not None
    assert InsuranceWorkItem.objects.filter(last_swept_at__isnull=False).count() == 3


def test_one_failing_creation_does_not_stop_the_others(verified_business, monkeypatch):
    real = work.create_work_item

    def never(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(work, "create_work_item", never)
    first, second = verified_business("MISS-1"), verified_business("MISS-2")

    def all_but_first(txn, **kwargs):
        if txn.pk == first.pk:
            raise RuntimeError("bad row")
        return real(txn, **kwargs)

    monkeypatch.setattr(work, "create_work_item", all_but_first)
    result = work.sweep()
    assert (result["created"], result["failed"], result["uncreated"]) == (1, 1, 1)
    assert InsuranceWorkItem.objects.get().business_transaction_id == second.pk


def test_the_existing_job_tends_work_even_when_renewals_fail(monkeypatch):
    seen = []

    def failing(*args, **kwargs):
        raise RuntimeError("renewals down")

    monkeypatch.setattr(tasks, "run_with_heartbeat", failing)
    monkeypatch.setattr(tasks, "sweep", lambda: seen.append(True))
    with pytest.raises(RuntimeError):
        tasks.run_renewal_schedule_task()
    assert seen == [True]


# --- notices ------------------------------------------------------------------------------------


def test_a_reviewer_gets_one_summary_a_day_however_much_work_arrives(
    reviewer, verified_business, insured
):
    for n in range(4):
        verified_business(f"NOTE-{n}")
    work.sweep()
    work.sweep()
    notes = Notification.objects.filter(recipient=reviewer, kind="INS_WORK")
    assert notes.count() == 1
    assert insured.name not in notes.get().body


def test_management_gets_one_summary_a_day_with_counts(three_unstaffed, admin_user):
    work.sweep()
    work.sweep()
    notes = Notification.objects.filter(recipient=admin_user, kind="INS_WORK_FLAG")
    assert notes.count() == 1
    assert "3 without a reviewer" in notes.get().body


def test_a_dm_holder_receives_no_work_notice(three_unstaffed, admin_user):
    restricted = restrict(admin_user, "direct")
    work.sweep()
    assert not Notification.objects.filter(recipient=restricted).exists()


def test_managers_are_told_once_about_records_without_a_servicing_owner(
    reviewer, author, verified_business
):
    create_new_record(reviewer, item_of(verified_business()))
    work.sweep()
    work.sweep()
    notes = Notification.objects.filter(recipient=author, kind="INS_WORK")
    assert notes.count() == 1
    assert "no servicing owner" in notes.get().body
