"""Races between Insurance work decisions, each started at the same moment on real PostgreSQL
(committed data, one connection per worker): confirm against reject of one earlier link, two
revocations of one link, two managers granting access for one blocked item, two hand-overs of one
record. Every race must leave exactly one consistent outcome. Same pattern as
test_zz_work_concurrency.py."""

import threading
from contextlib import contextmanager

import pytest
from django.contrib.auth.models import Group
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditLog
from apps.core.errors import AppError
from apps.crm import services as crm_services
from apps.crm.models import BusinessTransaction
from apps.crm.tests.intake_support import crm_verify, fresh, ordinary_submit
from apps.crm.tests.test_zz_transaction_intake_concurrency import (  # noqa: F401
    _person,
    _start_from_an_empty_database,
    make_rm_client,
    together,
)
from apps.insurance import client_policy_services, work
from apps.insurance.errors import InsuranceAccessDenied, InsuranceStateConflict
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceCrmLink,
    InsuranceWorkItem,
)
from apps.insurance.services import name_key
from apps.leads.phone import normalize_phone
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
MOBILE = "98765 43210"  # the CRM client of make_rm_client


def _member(code, *held):
    user = UserFactory()
    user.groups.set(Group.objects.filter(name__in=held))
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code=code))
    return fresh(user)


def _reviewer():
    return _member("INS", roles.EMPLOYEE, roles.INSURANCE)


def _manager():
    # filed under Operations: may assign records but is never an Insurance verifier
    return _member("OPS", roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER)


def _record(creator, owner=None, name="Family Member"):
    return InsuranceClient.objects.create(
        name=name,
        name_key=name_key(name),
        mobile=MOBILE,
        mobile_key=normalize_phone(MOBILE),
        responsible_employee=owner.employee if owner else None,
        created_by=creator,
        updated_by=creator,
    )


def _failures(results):
    unexpected = [r for r in results if isinstance(r, Exception) and not isinstance(r, AppError)]
    assert not unexpected, results
    return [r for r in results if isinstance(r, Exception)]


def _grant(manager, item, record, reviewer):
    item = InsuranceWorkItem.objects.get(pk=item.pk)
    record = InsuranceClient.objects.get(pk=record.pk)
    return work.grant_access(
        actor=fresh(manager),
        item_id=item.pk,
        insurance_client=record.pk,
        client_version=record.version,
        reviewer=reviewer.employee.pk,
        reason="Needed to compare identity",
    )


def _legacy_item(monkeypatch, reviewer):
    rm_user, client = make_rm_client()
    checker = _person("INS")
    real = work.create_work_item

    def boom(*args, **kwargs):
        raise RuntimeError("created before the work module existed")

    monkeypatch.setattr(work, "create_work_item", boom)
    txn = crm_verify(checker, ordinary_submit(rm_user, client, "LEG-RACE", product="HEALTH_INS"))
    monkeypatch.setattr(work, "create_work_item", real)
    creator = _person("INS")
    record = _record(creator, owner=_manager())
    InsuranceBusinessReceipt.objects.create(
        client=record,
        referring_rm=rm_user.employee,
        received_on=timezone.localdate(),
        source_transaction=txn,
        created_by=creator,
        updated_by=creator,
    )
    work.sweep()
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    _grant(_manager(), item, record, reviewer)  # the owner may not review it
    item = InsuranceWorkItem.objects.get(pk=item.pk)
    assert (item.kind, item.assignee.user_id) == ("LEGACY_REVIEW", reviewer.pk)
    return item


def test_confirming_and_rejecting_one_earlier_link_at_once_decides_it_once(monkeypatch):
    reviewer = _reviewer()
    item = _legacy_item(monkeypatch, reviewer)

    results = together(
        [
            lambda: work.confirm_legacy(
                actor=fresh(reviewer),
                item_id=item.pk,
                version=item.version,
                same_person_confirmed=True,
                evidence_ref="ID file",
            ),
            lambda: work.reject_legacy(
                actor=fresh(reviewer), item_id=item.pk, version=item.version, reason="Not them"
            ),
        ]
    )

    assert len(_failures(results)) == 1, results
    assert InsuranceCrmLink.objects.filter(work_item=item).count() == 1
    assert InsuranceWorkItem.objects.get(pk=item.pk).status in ("VERIFIED", "CORRECTION_REQUIRED")


def test_two_revocations_of_one_link_leave_it_revoked_once():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    reviewer = _reviewer()
    crm_verify(checker, ordinary_submit(rm_user, client, "REV-RACE", product="HEALTH_INS"))
    item = InsuranceWorkItem.objects.get()
    work.create_record(actor=fresh(reviewer), item_id=item.pk, version=item.version)
    link = InsuranceCrmLink.objects.get()

    results = together(
        [
            lambda: work.revoke_link(actor=fresh(reviewer), link_id=link.pk, reason="Wrong person"),
            lambda: work.revoke_link(actor=fresh(reviewer), link_id=link.pk, reason="Wrong person"),
        ]
    )

    # exactly one revokes; the other is told so, never given a blank success
    assert len(_failures(results)) == 1, results
    assert all(r is not None for r in results)
    assert InsuranceCrmLink.objects.filter(status="ACTIVE").count() == 0
    assert InsuranceCrmLink.objects.get().status == "REVOKED"
    assert InsuranceWorkItem.objects.get().status != "VERIFIED"  # it needs a new verification


def test_revoking_while_more_business_is_attached_never_deadlocks():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    held = (roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER)
    first, second = _member("INS", *held), _member("INS", *held)
    one = crm_verify(checker, ordinary_submit(rm_user, client, "LOCK-1", product="HEALTH_INS"))
    two = crm_verify(checker, ordinary_submit(rm_user, client, "LOCK-2", product="HEALTH_INS"))
    other = InsuranceWorkItem.objects.get(business_transaction=two)
    # given back once, so the decision below is not applied to it automatically
    work.return_item(
        actor=fresh(other.assignee.user), item_id=other.pk, version=other.version, reason="Later"
    )
    item = InsuranceWorkItem.objects.get(business_transaction=one)
    decider = fresh(item.assignee.user)
    work.create_record(actor=decider, item_id=item.pk, version=item.version)
    link = InsuranceCrmLink.objects.get()
    other.refresh_from_db()
    assert other.status != "VERIFIED" and other.assignee is not None
    applier = fresh(other.assignee.user)
    reviser = first if applier.pk != first.pk else second

    results = together(
        [
            lambda: work.revoke_link(actor=fresh(reviser), link_id=link.pk, reason="Wrong"),
            lambda: work.apply_verified(
                actor=fresh(applier),
                item_id=other.pk,
                version=other.version,
                insurance_client=link.insurance_client_id,
            ),
        ]
    )

    _failures(results)  # a refusal is fine; a deadlock or database error is not
    assert not InsuranceCrmLink.objects.filter(status="ACTIVE").exists()
    assert not InsuranceWorkItem.objects.filter(status="VERIFIED").exists()


def _blocked_item():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    first, second = _reviewer(), _reviewer()
    m1, m2 = _manager(), _manager()
    record = _record(m1)  # unassigned, same mobile: nobody but a manager can open it
    crm_verify(checker, ordinary_submit(rm_user, client, "ACC-RACE", product="HEALTH_INS"))
    item = InsuranceWorkItem.objects.get()
    assert (item.status, item.attention) == ("PENDING", "ACCESS_REQUIRED")
    return item, record, (first, second), (m1, m2)


def test_two_managers_granting_access_for_one_item_give_one_verifier_the_item():
    item, record, reviewers, managers = _blocked_item()

    def grant(manager, reviewer):
        return lambda: work.grant_access(
            actor=fresh(manager),
            item_id=item.pk,
            insurance_client=record.pk,
            client_version=record.version,
            reviewer=reviewer.employee.pk,
            reason="Needed to compare identity",
        )

    results = together([grant(managers[0], reviewers[0]), grant(managers[1], reviewers[1])])

    assert len(_failures(results)) == 1, results
    record.refresh_from_db()
    assert record.responsible_employee_id is None  # nobody's responsibility changed
    item.refresh_from_db()
    (event,) = item.events.filter(event_type="ACCESS_GRANTED")
    assert item.assignee_id in {r.employee.pk for r in reviewers}
    assert (item.status, item.assignee_id) == ("ASSIGNED", event.changes["reviewer_employee"])


def test_two_hand_overs_of_one_record_move_it_once():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    owner, first, second = _reviewer(), _reviewer(), _reviewer()
    manager = _manager()
    crm_verify(checker, ordinary_submit(rm_user, client, "HAND-RACE", product="HEALTH_INS"))
    item = InsuranceWorkItem.objects.select_related("assignee__user").get()
    actor = fresh(item.assignee.user)
    work.create_record(actor=actor, item_id=item.pk, version=item.version)
    record = InsuranceCrmLink.objects.get().insurance_client
    client_policy_services.assign_client(
        actor=fresh(manager),
        client_id=record.pk,
        version=record.version,
        employee_id=owner.employee.pk,
    )
    record.refresh_from_db()

    def hand(target):
        return lambda: work.hand_over(
            actor=fresh(owner),
            client_id=record.pk,
            version=record.version,
            employee_id=target.employee.pk,
            reason="Moved to a colleague",
        )

    results = together([hand(first), hand(second)])

    assert len(_failures(results)) == 1, results
    record.refresh_from_db()
    assert record.responsible_employee_id in {first.employee.pk, second.employee.pk}


# --- confirmation against CRM reversal: one lock order, nobody waits for a held transaction ------


@contextmanager
def held(action):
    """Run `action` on another connection inside a database transaction that stays open (with
    every lock it took) until the block ends, then commits."""
    ready, release, errors = threading.Event(), threading.Event(), []

    def run():
        try:
            with transaction.atomic():
                action()
                ready.set()
                release.wait(30)
        except Exception as error:  # noqa: BLE001 - reported below
            errors.append(error)
        finally:
            ready.set()
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert ready.wait(30) and not errors, errors
        yield
    finally:
        release.set()
        thread.join(60)
    assert not thread.is_alive() and not errors, errors


def _verified_item(ref):
    rm_user, client = make_rm_client()
    checker = _person("INS")
    reviewer = _reviewer()
    txn = crm_verify(checker, ordinary_submit(rm_user, client, ref, product="HEALTH_INS"))
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    assert item.assignee.user_id == reviewer.pk
    return rm_user, client, checker, reviewer, txn, item


def _reverse(checker, txn):
    current = BusinessTransaction.objects.get(pk=txn.pk)
    return crm_services.reverse_transaction(
        actor=fresh(checker), txn_id=txn.pk, version=current.version, reason="Not issued"
    )


def _create(reviewer, item):
    return work.create_record(actor=fresh(reviewer), item_id=item.pk, version=item.version)


def test_confirmation_is_refused_while_another_transaction_holds_the_crm_row():
    _, _, _, reviewer, txn, item = _verified_item("H1-HELD")

    with held(lambda: BusinessTransaction.objects.select_for_update().get(pk=txn.pk)):
        with pytest.raises(work.WorkBusy):
            _create(reviewer, item)
        assert not InsuranceCrmLink.objects.exists()
        assert not InsuranceClient.objects.exists()

    current = InsuranceWorkItem.objects.get(pk=item.pk)
    assert (current.status, current.version) == (item.status, item.version)
    _create(reviewer, current)  # nothing was left half done
    assert InsuranceCrmLink.objects.filter(status="ACTIVE").count() == 1


def test_confirmation_while_a_reversal_owns_the_lock_changes_nothing():
    _, _, checker, reviewer, txn, item = _verified_item("H1-REV-FIRST")

    with held(lambda: _reverse(checker, txn)):
        with pytest.raises(work.WorkBusy):
            _create(reviewer, item)

    with pytest.raises((work.WorkNotFound, InsuranceStateConflict)):
        _create(reviewer, InsuranceWorkItem.objects.get(pk=item.pk))
    assert not InsuranceCrmLink.objects.exists()
    assert not InsuranceClient.objects.exists()
    assert InsuranceWorkItem.objects.get(pk=item.pk).status == "CANCELLED"


def test_a_reversal_waits_for_a_confirmation_and_leaves_no_active_link():
    _, _, checker, reviewer, txn, item = _verified_item("H1-CONF-FIRST")
    results = []

    def reverse():
        try:
            results.append(_reverse(checker, txn))
        except Exception as error:  # noqa: BLE001 - reported below
            results.append(error)
        finally:
            connection.close()

    thread = threading.Thread(target=reverse)
    with held(lambda: _create(reviewer, item)):
        thread.start()
        thread.join(1)
        assert thread.is_alive(), results  # it is waiting for the confirmation to commit
    thread.join(60)

    assert not thread.is_alive()
    assert not any(isinstance(r, Exception) for r in results), results
    assert BusinessTransaction.objects.get(pk=txn.pk).status == "REVERSED"
    assert not InsuranceCrmLink.objects.filter(status="ACTIVE").exists()
    assert InsuranceCrmLink.objects.get().status == "REVOKED"  # history kept
    assert InsuranceWorkItem.objects.get(pk=item.pk).status == "CANCELLED"
    assert InsuranceClient.objects.count() == 1


def test_confirmation_and_reversal_started_together_never_leave_an_active_link():
    _, _, checker, reviewer, txn, item = _verified_item("H1-TOGETHER")

    results = together([lambda: _create(reviewer, item), lambda: _reverse(checker, txn)])

    _failures(results)  # a refusal is fine; a deadlock or database error is not
    assert BusinessTransaction.objects.get(pk=txn.pk).status == "REVERSED"
    assert not InsuranceCrmLink.objects.filter(status="ACTIVE").exists()


def test_rejecting_an_earlier_link_is_refused_while_the_crm_row_is_held(monkeypatch):
    reviewer = _reviewer()
    item = _legacy_item(monkeypatch, reviewer)
    txn_id = item.business_transaction_id

    with held(lambda: BusinessTransaction.objects.select_for_update().get(pk=txn_id)):
        with pytest.raises(work.WorkBusy):
            work.reject_legacy(
                actor=fresh(reviewer), item_id=item.pk, version=item.version, reason="Not them"
            )

    assert not InsuranceCrmLink.objects.exists()


def test_confirmation_and_crm_verification_of_one_client_never_deadlock():
    rm_user, client, checker, reviewer, _, item = _verified_item("L3-ONE")
    second = ordinary_submit(rm_user, client, "L3-TWO", product="HEALTH_INS")

    results = together([lambda: _create(reviewer, item), lambda: crm_verify(checker, second)])

    _failures(results)
    assert BusinessTransaction.objects.get(pk=second.pk).status == "VERIFIED"
    assert InsuranceWorkItem.objects.get(pk=item.pk).status == "VERIFIED"
    assert InsuranceClient.objects.count() == 1


# --- late items and simultaneous revocations ----------------------------------------------------


def test_two_revocations_of_decisions_applied_to_two_businesses_revoke_once():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    reviewer = _reviewer()
    for ref in ("L2-ONE", "L2-TWO"):
        crm_verify(checker, ordinary_submit(rm_user, client, ref, product="HEALTH_INS"))
    item = InsuranceWorkItem.objects.order_by("id").first()
    _create(reviewer, item)  # the same decision is applied to the waiting business
    links = list(InsuranceCrmLink.objects.filter(status="ACTIVE").order_by("id"))
    assert len(links) == 2

    results = together(
        [
            lambda link=link: work.revoke_link(
                actor=fresh(reviewer), link_id=link.pk, reason="Wrong person"
            )
            for link in links
        ]
    )

    assert len(_failures(results)) == 1, results
    assert all(r is not None for r in results)
    assert not InsuranceCrmLink.objects.filter(status="ACTIVE").exists()
    assert InsuranceCrmLink.objects.count() == 2  # history kept
    assert not InsuranceWorkItem.objects.filter(status="VERIFIED").exists()
    assert (
        AuditLog.objects.filter(action="insurance.work_link_revoked").count() == 2
    )  # one per link, none for the loser


def test_a_held_late_item_is_refused_at_once_and_the_transaction_stays_usable():
    *_, item = _verified_item("L2-HELD")

    with held(lambda: InsuranceWorkItem.objects.select_for_update().get(pk=item.pk)):
        with transaction.atomic():
            with pytest.raises(work.WorkBusy):
                work._locked_item(item.pk, nowait=True)
            assert InsuranceWorkItem.objects.count() == 1


# --- responsibility changing while a verification is decided -------------------------------------


def _granted_item(ref):
    rm_user, client = make_rm_client()
    checker = _person("INS")
    reviewer = _reviewer()
    owner = _manager()
    record = _record(owner, owner=owner)
    txn = crm_verify(checker, ordinary_submit(rm_user, client, ref, product="HEALTH_INS"))
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    _grant(_manager(), item, record, reviewer)
    return reviewer, owner, record, InsuranceWorkItem.objects.get(pk=item.pk)


def _verify(reviewer, item, record):
    return work.verify_record(
        actor=fresh(reviewer),
        item_id=item.pk,
        version=item.version,
        insurance_client=record.pk,
        same_person_confirmed=True,
        evidence_ref="ID file",
    )


def _make_owner(manager, record, target):
    current = InsuranceClient.objects.get(pk=record.pk)
    return client_policy_services.assign_client(
        actor=fresh(manager),
        client_id=current.pk,
        version=current.version,
        employee_id=target.employee.pk,
    )


def test_verification_during_an_ownership_change_is_a_safe_conflict():
    reviewer, owner, record, item = _granted_item("OWN-FIRST")

    with held(lambda: _make_owner(owner, record, reviewer)):
        with pytest.raises(work.WorkBusy):
            _verify(reviewer, item, record)
        assert not InsuranceCrmLink.objects.exists()

    with pytest.raises(InsuranceAccessDenied):  # now they service it
        _verify(reviewer, InsuranceWorkItem.objects.get(pk=item.pk), record)
    assert not InsuranceCrmLink.objects.exists()


def test_an_ownership_change_waits_for_a_verification_already_being_decided():
    reviewer, owner, record, item = _granted_item("VER-FIRST")
    results = []

    def change():
        try:
            results.append(_make_owner(owner, record, reviewer))
        except Exception as error:  # noqa: BLE001 - reported below
            results.append(error)
        finally:
            connection.close()

    thread = threading.Thread(target=change)
    with held(lambda: _verify(reviewer, item, record)):
        thread.start()
        thread.join(1)
        assert thread.is_alive(), results  # it waits for the decision to commit
    thread.join(60)

    assert not thread.is_alive()
    assert not any(isinstance(r, Exception) for r in results), results
    # the decision was made while they were independent; the change came after it
    assert InsuranceCrmLink.objects.get().verified_by_id == reviewer.pk
    assert InsuranceClient.objects.get(pk=record.pk).responsible_employee_id == (
        reviewer.employee.pk
    )


def test_ownership_change_and_verification_started_together_never_race():
    reviewer, owner, record, item = _granted_item("OWN-TOGETHER")

    results = together(
        [
            lambda: _make_owner(owner, record, reviewer),
            lambda: _verify(reviewer, item, record),
        ]
    )

    _failures(results)  # a refusal is fine; a deadlock or database error is not
    link = InsuranceCrmLink.objects.first()
    if link is not None:  # decided first: the ownership change is recorded after it
        moved = InsuranceClient.objects.get(pk=record.pk).events.filter(
            event_type__in=("ASSIGNED", "REASSIGNED")
        )
        assert all(e.created_at >= link.verified_at for e in moved)
