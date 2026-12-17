"""Patch 2 fixes (3 Nov 2026):
- 0010 reverse never deletes or changes insurance options (pre-existing or seeded);
- insurance_client_event is append-only at PostgreSQL level (0008 trigger, plus the 0011 guard
  that adds it only when missing and whose reverse drops only its own trigger).
DDL in the non-transactional tests runs inside the test's transaction and is rolled back."""

import importlib

import pytest
from django.apps import apps as django_apps
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.accounts import roles
from apps.insurance.models import InsuranceClientEvent, InsuranceOption
from apps.org.models import Employee

from .support import CLIENTS

RECEIPTS = "/api/v1/insurance/business-receipts/"
M0010 = importlib.import_module("apps.insurance.migrations.0010_seed_life_motor_fire_types")
M0011 = importlib.import_module("apps.insurance.migrations.0011_client_event_append_only_guard")
FIELDS = ("id", "kind", "code", "label", "requires_details", "is_active", "sort_order")


def _types():
    rows = InsuranceOption.objects.filter(kind="INSURANCE_TYPE").order_by("id")
    return list(rows.values(*FIELDS))


def _triggers(table):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT t.tgname, p.proname FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
            "WHERE t.tgrelid = %s::regclass AND NOT t.tgisinternal ORDER BY t.tgname",
            [table],
        )
        return cursor.fetchall()


def _function_exists():
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_proc WHERE proname = 'insurance_block_mutation'")
        return cursor.fetchone()[0] == 1


# --- Fix 1: 0010 reverse safety ---------------------------------------------------------------


def test_0010_reverse_is_a_no_op():
    operation = M0010.Migration.operations[0]
    assert operation.reverse_code is not None  # still reversible (rollback is not blocked)
    assert operation.reverse_code.__name__ == "noop"
    assert not hasattr(M0010, "unseed")


@pytest.mark.django_db
def test_0010_seed_leaves_existing_rows_exactly_as_they_are():
    InsuranceOption.objects.filter(kind="INSURANCE_TYPE", code="LIFE").update(
        label="Life (legacy label)", is_active=False, sort_order=5
    )
    InsuranceOption.objects.filter(kind="INSURANCE_TYPE", code="MOTOR").delete()
    before = {r["code"]: r for r in _types()}
    M0010.seed(django_apps, None)
    after = {r["code"]: r for r in _types()}
    assert after["LIFE"] == before["LIFE"]  # label, active status, sort order untouched
    assert after["FIRE"] == before["FIRE"]
    assert (after["MOTOR"]["label"], after["MOTOR"]["sort_order"]) == ("Motor Insurance", 20)
    assert set(after) - {"MOTOR"} == set(before)


@pytest.mark.django_db(transaction=True)
def test_rolling_0010_back_and_forward_keeps_every_option():
    """Real migration executor: insurance back to 0009 (unapplies 0011 and 0010), then forward
    again. Options, including edited and pre-existing ones, survive unchanged."""
    from apps.insurance.models import InsuranceOption as Option

    Option.objects.get_or_create(
        kind="INSURANCE_TYPE", code="LIFE", defaults={"label": "Life Insurance", "sort_order": 10}
    )
    Option.objects.filter(kind="INSURANCE_TYPE", code="LIFE").update(
        label="Life (legacy label)", is_active=False, sort_order=5
    )
    Option.objects.get_or_create(
        kind="INSURANCE_TYPE", code="FIRE", defaults={"label": "Fire Insurance", "sort_order": 30}
    )
    Option.objects.get_or_create(
        kind="INSURANCE_TYPE", code="TERM_LIFE", defaults={"label": "Term Life", "sort_order": 15}
    )
    before = _types()
    leaf = ("insurance", "0011_client_event_append_only_guard")
    executor = MigrationExecutor(connection)
    executor.migrate([("insurance", "0009_business_receipt_and_type_details")])
    assert _types() == before  # reverse deleted / changed nothing
    executor = MigrationExecutor(connection)
    # 3 Nov 2026: forward to every leaf again (insurance 0012 and accounts 0021 depend on 0011
    # and are unapplied by the rollback too); later tests need the full schema.
    executor.migrate(executor.loader.graph.leaf_nodes())
    after = _types()
    assert [r for r in after if r["code"] != "MOTOR"] == [r for r in before if r["code"] != "MOTOR"]
    assert any(r["code"] == "MOTOR" for r in after)  # only a missing seed row is (re)created
    from django.db.migrations.recorder import MigrationRecorder

    applied = MigrationRecorder(connection).applied_migrations()
    assert ("insurance", "0010_seed_life_motor_fire_types") in applied and leaf in applied
    assert ("insurance_client_event_append_only", "insurance_block_mutation") in _triggers(
        "insurance_client_event"
    )


# --- Fix 2: insurance_client_event append-only ------------------------------------------------


@pytest.fixture
def rm(make_member, ops_department):
    user = make_member(
        "rm.guard@example.com",
        held=(roles.EMPLOYEE,),
        department=ops_department,
        full_name="Guard RM",
    )
    return Employee.objects.get(user=user)


@pytest.mark.django_db
def test_services_insert_events_but_update_and_delete_are_blocked(ins_client, rm):
    created = ins_client.post(
        RECEIPTS,
        {
            "new_client": {"name": "Guard Client", "mobile": "9811100001"},
            "referring_rm": rm.pk,
            "received_on": "2026-11-01",
        },
        format="json",
    )
    assert created.status_code == 201, created.content
    receipt = created.json()["receipt"]
    corrected = ins_client.patch(
        f"{RECEIPTS}{receipt['id']}/",
        {
            "version": 1,
            "policy_details": "Quote received",
            "reason": "Update",
        },
        format="json",
    )
    assert corrected.status_code == 200, corrected.content  # INSERTs of events still work
    events = InsuranceClientEvent.objects.filter(client_id=receipt["client"]["id"]).order_by("id")
    assert [e.event_type for e in events] == [
        "CREATED",
        "BUSINESS_RECEIVED",
        "BUSINESS_RECEIPT_UPDATED",
    ]
    for event in events:
        with pytest.raises(IntegrityError), transaction.atomic():
            InsuranceClientEvent.objects.filter(pk=event.pk).update(changes={})
        with pytest.raises(IntegrityError), transaction.atomic():
            InsuranceClientEvent.objects.filter(pk=event.pk).delete()
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE insurance_client_event SET event_type = 'X' WHERE id = %s", [event.pk]
            )
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM insurance_client_event WHERE id = %s", [event.pk])
    assert InsuranceClientEvent.objects.filter(client_id=receipt["client"]["id"]).count() == 3
    assert ins_client.get(f"{CLIENTS}{receipt['client']['id']}/history/").status_code == 200


@pytest.mark.django_db
def test_0011_adds_no_duplicate_when_0008_trigger_exists():
    assert _triggers("insurance_client_event") == [
        ("insurance_client_event_append_only", "insurance_block_mutation")
    ]
    with connection.cursor() as cursor:
        cursor.execute(M0011.FORWARD)  # running it again is still a no-op
    assert _triggers("insurance_client_event") == [
        ("insurance_client_event_append_only", "insurance_block_mutation")
    ]


@pytest.mark.django_db
def test_0011_adds_the_trigger_when_missing_and_reverse_drops_only_its_own(ins_client, rm):
    created = ins_client.post(
        RECEIPTS,
        {
            "new_client": {"name": "Guard Client", "mobile": "9811100002"},
            "referring_rm": rm.pk,
            "received_on": "2026-11-01",
        },
        format="json",
    ).json()
    event_id = InsuranceClientEvent.objects.filter(client_id=created["client"]["id"]).first().pk
    with connection.cursor() as cursor:
        # Simulate a database whose 0008 trigger is missing (rolled back with the test).
        cursor.execute("DROP TRIGGER insurance_client_event_append_only ON insurance_client_event")
    InsuranceClientEvent.objects.filter(pk=event_id).update(changes={"x": 1})  # now unprotected
    with connection.cursor() as cursor:
        cursor.execute(M0011.FORWARD)
    assert _triggers("insurance_client_event") == [(M0011.GUARD, "insurance_block_mutation")]
    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceClientEvent.objects.filter(pk=event_id).update(changes={})
    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceClientEvent.objects.filter(pk=event_id).delete()
    actor_id = InsuranceClientEvent.objects.get(pk=event_id).actor_id
    InsuranceClientEvent.objects.create(  # INSERT is still allowed under the guard
        client_id=created["client"]["id"], event_type="TEST", changes={}, actor_id=actor_id
    )
    with connection.cursor() as cursor:
        cursor.execute(M0011.REVERSE)
    assert _triggers("insurance_client_event") == []  # only the guard was dropped
    assert _function_exists()  # the shared function from 0003 is kept
    assert ("insurance_policy_event_append_only", "insurance_block_mutation") in _triggers(
        "insurance_policy_event"
    )
    assert ("insurance_business_receipt_no_delete", "insurance_block_mutation") in _triggers(
        "insurance_business_receipt"
    )


@pytest.mark.django_db
def test_0011_reverse_never_drops_the_0008_trigger():
    with connection.cursor() as cursor:
        cursor.execute(M0011.REVERSE)
    assert _triggers("insurance_client_event") == [
        ("insurance_client_event_append_only", "insurance_block_mutation")
    ]
    assert _function_exists()
