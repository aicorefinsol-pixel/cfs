"""Servicing ownership stays separate from verification; an identity that changed must be
verified again with proof; CRM links only for verified business; record capabilities."""

import logging
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.crm import services as crm_services
from apps.crm.tests.conftest import (  # shared CRM fixtures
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
from apps.insurance import client_policy_services, renewal_services, work
from apps.insurance.errors import InsuranceAccessDenied, InsuranceStateConflict
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceCompany,
    InsuranceCrmLink,
    InsurancePolicy,
    InsuranceWorkItem,
    RenewalCase,
)
from apps.notifications.models import Notification

from .work_support import (  # shared fixtures
    WORK,
    active_link,
    author,
    create_new_record,
    crm_verifier,
    give_access,
    held_record,
    holder,
    insured,
    item_of,
    make_reviewer,
    manual_record,
    reload,
    reviewer,
    verified_business,
    verify_existing,
)

__all__ = [
    "assign",
    "assigned_lead",
    "author",
    "client_obj",
    "convert",
    "crm_verifier",
    "dm",
    "holder",
    "insured",
    "make_lead",
    "make_reviewer",
    "payload",
    "reviewer",
    "rm2_emp",
    "rm_emp",
    "verified_business",
]

pytestmark = pytest.mark.django_db
CLIENTS = "/api/v1/insurance/clients/"


def _record_of(item) -> InsuranceClient:
    return active_link(item).insurance_client


# --- servicing ownership -----------------------------------------------------------------------


def test_a_verifier_cannot_make_themselves_the_owner_but_another_manager_can(
    make_reviewer, author, verified_business
):
    verifier = make_reviewer("verifying.manager", manager=True)
    item = create_new_record(verifier, item_of(verified_business()))
    record = _record_of(item)
    assert record.responsible_employee_id is None  # verifying never assigns an owner
    with pytest.raises(InsuranceAccessDenied):
        client_policy_services.assign_client(
            actor=fresh(verifier),
            client_id=record.pk,
            version=record.version,
            employee_id=verifier.employee.pk,
        )
    record.refresh_from_db()
    assert record.responsible_employee_id is None
    assigned = client_policy_services.assign_client(
        actor=fresh(author),
        client_id=record.pk,
        version=record.version,
        employee_id=verifier.employee.pk,
    )
    assert assigned.responsible_employee_id == verifier.employee.pk


def test_a_verifier_without_the_manager_role_cannot_assign_at_all(reviewer, verified_business):
    record = _record_of(create_new_record(reviewer, item_of(verified_business())))
    with pytest.raises(InsuranceAccessDenied):
        client_policy_services.assign_client(
            actor=fresh(reviewer),
            client_id=record.pk,
            version=record.version,
            employee_id=reviewer.employee.pk,
        )


def test_managers_get_a_count_of_unowned_verified_records_without_client_details(
    reviewer, author, verified_business, insured
):
    record = manual_record(author, None, name=insured.name, mobile="90000 11111")
    create_new_record(reviewer, item_of(verified_business()), note="A different person")
    work.sweep()
    body = Notification.objects.get(recipient=author, kind="INS_WORK").body
    assert "verified record(s) have no servicing owner" in body
    assert insured.name not in body and record.mobile not in body


def test_without_a_manager_nobody_else_is_told_and_the_limit_is_logged(
    reviewer, verified_business, admin_user, caplog
):
    item = create_new_record(reviewer, item_of(verified_business()))
    with caplog.at_level(logging.WARNING):
        work.sweep()
    assert "no authorized Insurance Manager exists" in caplog.text
    assert not Notification.objects.filter(
        recipient__in=[admin_user, item.rm.user], kind="INS_WORK"
    ).exists()
    assert _record_of(item).responsible_employee_id is None


# --- identity changed since it was verified ----------------------------------------------------


@pytest.mark.parametrize("change", [{"name": "Someone Renamed"}, {"mobile": "90000 22222"}])
def test_an_edited_identity_needs_proof_again(
    change, reviewer, author, holder, verified_business, insured, client_for
):
    record = held_record(author, holder, name=insured.name, mobile="98765 43210")
    first = give_access(author, item_of(verified_business("ID-1")), record, reviewer)
    verify_existing(reviewer, first, record)
    record.refresh_from_db()
    client_policy_services.update_client(
        actor=fresh(holder),
        client_id=record.pk,
        version=record.version,
        data={**change, "confirm_duplicate": True},
    )
    item = item_of(verified_business("ID-2"))
    assert item.status != "VERIFIED"  # nothing is reused after an identity change
    item = give_access(author, item, record, reviewer)  # the earlier access had ended
    shown = client_for(fresh(item.assignee.user)).get(f"{WORK}{item.pk}/").json()
    (candidate,) = [c for c in shown["candidates"] if c["id"] == record.pk]
    assert (candidate["already_verified"], candidate["identity_changed"]) == (False, True)
    with pytest.raises(InsuranceStateConflict):
        work.apply_verified(
            actor=fresh(reviewer),
            item_id=item.pk,
            version=item.version,
            insurance_client=record.pk,
        )
    with pytest.raises(FieldValidationError):
        work.verify_record(
            actor=fresh(reviewer),
            item_id=item.pk,
            version=item.version,
            insurance_client=record.pk,
        )
    done = verify_existing(reviewer, item, record, evidence_ref="New ID 3")
    assert done.status == "VERIFIED"
    assert active_link(done).method == "EXISTING_RECORD"
    assert InsuranceCrmLink.objects.filter(insurance_client=record).count() == 2  # history kept


# --- only currently verified CRM business ------------------------------------------------------


def test_no_link_is_written_for_reversed_business(
    reviewer, author, verified_business, crm_verifier, insured
):
    record = manual_record(author, reviewer, name=insured.name, mobile="98765 43210")
    txn = verified_business("REV-1")
    item = item_of(txn)
    txn.refresh_from_db()
    crm_services.reverse_transaction(
        actor=fresh(crm_verifier), txn_id=txn.pk, version=txn.version, reason="Not issued"
    )
    item = reload(item)
    with pytest.raises((InsuranceStateConflict, work.WorkNotFound)):
        verify_existing(reviewer, item, record)
    assert not InsuranceCrmLink.objects.exists()


@pytest.mark.parametrize("state", ["SUBMITTED", "REJECTED", "REVERSED"])
def test_the_link_writer_accepts_only_currently_verified_business(
    state, reviewer, verified_business, monkeypatch
):
    item = reload(item_of(verified_business(f"STATE-{state}")))
    monkeypatch.setattr(work, "_lock_business", lambda ids: {i: state for i in ids})
    with pytest.raises(InsuranceStateConflict):
        work._require_verified_business(item)


# --- capabilities ------------------------------------------------------------------------------


def test_record_capabilities_follow_the_server_rules(
    reviewer, author, verified_business, client_for
):
    item = create_new_record(reviewer, item_of(verified_business()))
    record = _record_of(item)
    assert work.record_capabilities(fresh(reviewer), record.pk) == {
        "view_crm_links": False,
        "hand_over_responsibility": False,
    }
    client_policy_services.assign_client(
        actor=fresh(author),
        client_id=record.pk,
        version=record.version,
        employee_id=reviewer.employee.pk,
    )
    response = client_for(fresh(reviewer)).get(f"{CLIENTS}{record.pk}/")
    assert response.json()["capabilities"] == {
        "view_crm_links": True,
        "hand_over_responsibility": True,
    }
    restricted = restrict(fresh(reviewer), "direct")
    assert work.record_capabilities(fresh(restricted), record.pk) == {
        "view_crm_links": False,
        "hand_over_responsibility": False,
    }


# --- no active link on reversed business ---------------------------------------------------------


def test_reversal_withdraws_the_link_and_keeps_the_record_and_history(
    reviewer, verified_business, crm_verifier
):
    txn = verified_business("REV-LINKED")
    item = create_new_record(reviewer, item_of(txn))
    link = active_link(item)
    record = link.insurance_client
    receipts = InsuranceBusinessReceipt.objects.count()
    txn.refresh_from_db()
    crm_services.reverse_transaction(
        actor=fresh(crm_verifier), txn_id=txn.pk, version=txn.version, reason="Not issued"
    )
    link.refresh_from_db()
    assert (link.status, link.revoked_by_id) == ("REVOKED", crm_verifier.pk)
    assert not InsuranceCrmLink.objects.filter(business_transaction=txn, status="ACTIVE").exists()
    assert reload(item).status == "CANCELLED"
    assert InsuranceClient.objects.filter(pk=record.pk, is_active=True).exists()
    assert InsuranceBusinessReceipt.objects.count() == receipts


# --- a verifier cannot become the servicing owner by any route ----------------------------------


@pytest.fixture
def verified_record(make_reviewer, verified_business):
    """(verifier who is also a manager, the unowned record whose identity they verified)"""
    verifier = make_reviewer("route.verifier", manager=True)
    return verifier, _record_of(create_new_record(verifier, item_of(verified_business())))


@pytest.fixture
def second_manager(verified_record, make_reviewer):
    """Another Insurance Manager of the Insurance department (so they may own records), who
    arrives after the record was verified and verified nothing."""
    return make_reviewer("second.manager", manager=True)


def _owned_with_a_policy_for(record, manager, verifier, policy_data):
    """The second manager owns the record; the verifier can open it through a policy that
    manager gave them (an unassigned record is in nobody's own scope)."""
    client_policy_services.assign_client(
        actor=fresh(manager),
        client_id=record.pk,
        version=record.version,
        employee_id=manager.employee.pk,
    )
    record.refresh_from_db()
    client_policy_services.create_policy(
        actor=fresh(manager),
        data=policy_data(record, responsible_employee=verifier.employee.pk),
    )
    record.refresh_from_db()


@pytest.fixture
def policy_data(options, author):
    company = InsuranceCompany.objects.create(
        name="Route Insurer", name_key="route insurer", created_by=author
    )
    today = timezone.localdate()

    def _data(record, **overrides):
        return {
            "client": record.pk,
            "company": company.pk,
            "insurance_type": options["health"].pk,
            "policy_number": "RT/2026/0001",
            "premium_amount": "24,000",
            "premium_frequency": "ANNUAL",
            "sum_insured": "5,00,000",
            "start_date": today - timedelta(days=345),
            "expiry_date": today + timedelta(days=20),
            **overrides,
        }

    return _data


def test_record_edit_cannot_make_the_verifier_owner(verified_record, second_manager, policy_data):
    verifier, record = verified_record
    _owned_with_a_policy_for(record, second_manager, verifier, policy_data)
    change = {"responsible_employee": verifier.employee.pk}
    with pytest.raises(InsuranceAccessDenied):
        client_policy_services.update_client(
            actor=fresh(verifier), client_id=record.pk, version=record.version, data=change
        )
    record.refresh_from_db()
    assert record.responsible_employee_id == second_manager.employee.pk
    done = client_policy_services.update_client(
        actor=fresh(second_manager), client_id=record.pk, version=record.version, data=change
    )
    assert done.responsible_employee_id == verifier.employee.pk


def test_creating_a_policy_cannot_make_the_verifier_responsible(
    verified_record, second_manager, policy_data
):
    verifier, record = verified_record
    _owned_with_a_policy_for(record, second_manager, verifier, policy_data)
    second = {"policy_number": "RT/2026/0002"}
    with pytest.raises(InsuranceAccessDenied):  # the creator is the default responsible
        client_policy_services.create_policy(
            actor=fresh(verifier), data=policy_data(record, **second)
        )
    assert InsurancePolicy.objects.count() == 1
    policy = client_policy_services.create_policy(
        actor=fresh(second_manager),
        data=policy_data(record, responsible_employee=verifier.employee.pk, **second),
    )
    assert policy.responsible_employee_id == verifier.employee.pk


def test_policy_and_renewal_ownership_cannot_be_taken_by_the_verifier(
    verified_record, second_manager, reviewer, policy_data
):
    verifier, record = verified_record
    client_policy_services.assign_client(
        actor=fresh(second_manager),
        client_id=record.pk,
        version=record.version,
        employee_id=second_manager.employee.pk,
    )
    policy = client_policy_services.create_policy(
        actor=fresh(second_manager),
        data=policy_data(record, responsible_employee=reviewer.employee.pk),
    )
    renewal_services.run_renewal_schedule()
    case = RenewalCase.objects.get(policy=policy)

    def reassign(actor, employee):
        current = RenewalCase.objects.get(pk=case.pk)
        return renewal_services.reassign_case(
            actor=fresh(actor),
            case_id=current.pk,
            version=current.version,
            employee_id=employee.employee.pk,
            reason="Servicing change",
        )

    def make_responsible(actor, employee):
        current = InsurancePolicy.objects.get(pk=policy.pk)
        return client_policy_services.update_policy(
            actor=fresh(actor),
            policy_id=current.pk,
            version=current.version,
            data={"responsible_employee": employee.employee.pk},
        )

    # another manager lets the verifier see the case; the verifier cannot take the policy
    reassign(second_manager, verifier)
    with pytest.raises(InsuranceAccessDenied):
        make_responsible(verifier, verifier)
    assert InsurancePolicy.objects.get(pk=policy.pk).responsible_employee_id != verifier.employee.pk

    # another manager gives the verifier the policy and takes the case back
    make_responsible(second_manager, verifier)
    if RenewalCase.objects.get(pk=case.pk).assigned_to_id != reviewer.employee.pk:
        reassign(second_manager, reviewer)
    with pytest.raises(InsuranceAccessDenied):
        reassign(verifier, verifier)
    assert RenewalCase.objects.get(pk=case.pk).assigned_to_id == reviewer.employee.pk
    reassign(second_manager, verifier)  # a different manager may
    assert RenewalCase.objects.get(pk=case.pk).assigned_to_id == verifier.employee.pk


# --- access transfer never offers someone who may not verify ------------------------------------


def test_after_an_identity_edit_the_records_creator_is_not_offered_or_accepted(
    make_reviewer, reviewer, author, holder, verified_business, insured
):
    creator = make_reviewer("creating.manager", manager=True)
    record = held_record(creator, holder, name=insured.name, mobile="98765 43210")
    first = give_access(author, item_of(verified_business("TR-1")), record, reviewer)
    verify_existing(reviewer, first, record)

    def offered(item):
        people = work.access_candidates(
            reload(item), record.pk, timezone.localdate(), work.eligible_reviewers()
        )
        return {e.user_id for e in people}

    assert creator.pk in offered(first)  # verified and unchanged: no new identity decision
    record.refresh_from_db()
    client_policy_services.update_client(
        actor=fresh(holder),
        client_id=record.pk,
        version=record.version,
        data={"name": "Someone Renamed", "confirm_duplicate": True},
    )
    item = item_of(verified_business("TR-2"))
    assert creator.pk not in offered(item)

    assert item.attention == "ACCESS_REQUIRED"
    record.refresh_from_db()
    with pytest.raises(FieldValidationError):
        work.grant_access(
            actor=fresh(author),
            item_id=item.pk,
            insurance_client=record.pk,
            client_version=record.version,
            reviewer=creator.employee.pk,
            reason="Needed to compare identity",
        )
    record.refresh_from_db()
    assert record.responsible_employee_id == holder.employee.pk


# --- never the servicing owner: an independent verifier is mandatory ----------------------------


def _hand_to(item, user):
    """Simulate responsibility arriving after the item was assigned: `user` holds the item."""
    InsuranceWorkItem.objects.filter(pk=item.pk).update(
        assignee=user.employee, assigned_at=timezone.now(), status="ASSIGNED", attention=""
    )
    return reload(item)


def _decide(action, user, item, record):
    proof = {"same_person_confirmed": True, "evidence_ref": "ID file 9"}
    common = {"actor": fresh(user), "item_id": item.pk, "version": item.version}
    if action == "verify":
        return work.verify_record(**common, insurance_client=record.pk, **proof)
    if action == "apply":
        return work.apply_verified(**common, insurance_client=record.pk)
    return work.create_record(**common, note="Not this person")


@pytest.mark.parametrize("through", ["record", "policy", "renewal"])
def test_whoever_services_the_record_is_never_routed_and_cannot_decide(
    through, reviewer, make_reviewer, author, holder, verified_business, insured, policy_data
):
    record = held_record(author, holder, name=insured.name, mobile="98765 43210")
    if through == "record":
        InsuranceClient.objects.filter(pk=record.pk).update(responsible_employee=reviewer.employee)
    else:
        mine = reviewer if through == "policy" else holder
        client_policy_services.create_policy(
            actor=fresh(holder),
            data=policy_data(record, responsible_employee=mine.employee.pk),
        )
        if through == "renewal":
            renewal_services.run_renewal_schedule()
            case = RenewalCase.objects.get()
            renewal_services.reassign_case(
                actor=fresh(holder),
                case_id=case.pk,
                version=case.version,
                employee_id=reviewer.employee.pk,
                reason="Servicing change",
            )
    independent = make_reviewer("second.verifier")
    item = item_of(verified_business("OWN-1"))
    assert (item.assignee_id, item.attention) == (None, "ACCESS_REQUIRED")
    record.refresh_from_db()
    offered = work.access_candidates(
        item, record.pk, timezone.localdate(), work.eligible_reviewers()
    )
    assert [e.user_id for e in offered] == [independent.pk]
    with pytest.raises(FieldValidationError):  # access cannot be given to them either
        give_access(author, item, record, reviewer)

    held = _hand_to(item, reviewer)
    assert work.decision_block(fresh(reviewer), held) == work.SERVICING
    for action in ("verify", "apply", "create"):
        with pytest.raises((InsuranceAccessDenied, InsuranceStateConflict)):
            _decide(action, reviewer, held, record)
    with pytest.raises(InsuranceAccessDenied):
        _decide("verify", reviewer, held, record)
    assert not InsuranceCrmLink.objects.exists()
    work.sweep()
    assert reload(item).assignee_id != reviewer.employee.pk


@pytest.mark.parametrize("decision", ["confirm", "reject"])
def test_the_owner_cannot_decide_an_earlier_link_of_their_own_record(
    decision, reviewer, author, verified_business, insured, rm_emp, monkeypatch
):
    record = manual_record(author, reviewer, name=insured.name, mobile="98765 43210")
    real = work.create_work_item
    monkeypatch.setattr(
        work, "create_work_item", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("old"))
    )
    txn = verified_business("OWN-LEG")
    monkeypatch.setattr(work, "create_work_item", real)
    InsuranceBusinessReceipt.objects.create(
        client=record,
        referring_rm=rm_emp,
        received_on=timezone.localdate(),
        source_transaction=txn,
        created_by=author,
        updated_by=author,
    )
    work.sweep()
    item = item_of(txn)
    assert item.assignee_id != reviewer.employee.pk
    item = _hand_to(item, reviewer)
    common = {"actor": fresh(reviewer), "item_id": item.pk, "version": item.version}
    with pytest.raises(InsuranceAccessDenied):
        if decision == "confirm":
            work.confirm_legacy(**common, same_person_confirmed=True, evidence_ref="ID 1")
        else:
            work.reject_legacy(**common, reason="Not them")
    assert not InsuranceCrmLink.objects.exists()


def test_an_independent_verifier_completes_it_and_the_access_ends(
    reviewer, author, holder, verified_business, insured
):
    record = held_record(author, holder, name=insured.name, mobile="98765 43210")
    item = item_of(verified_business("IND-1"))
    with pytest.raises(work.WorkNotFound):  # eligible, but not given the item
        _decide("verify", reviewer, item, record)
    item = give_access(author, item, record, reviewer)
    assert item.assignee_id == reviewer.employee.pk
    with pytest.raises(FieldValidationError):  # the evidence rules are unchanged
        verify_existing(reviewer, item, record, evidence_ref="")
    done = verify_existing(reviewer, item, record)
    assert done.status == "VERIFIED"
    assert active_link(done).verified_by_id == reviewer.pk
    record.refresh_from_db()
    assert record.responsible_employee_id == holder.employee.pk
    assert work.granted_records(fresh(reviewer), done) == set()
    assert work.can_access(fresh(reviewer), [record.pk]) == set()


def test_returning_the_item_ends_the_access(reviewer, author, holder, verified_business, insured):
    record = held_record(author, holder, name=insured.name, mobile="98765 43210")
    item = give_access(author, item_of(verified_business("RET-1")), record, reviewer)
    assert work.granted_records(fresh(reviewer), item) == {record.pk}
    work.return_item(actor=fresh(reviewer), item_id=item.pk, version=item.version, reason="No")
    assert work.granted_records(fresh(reviewer), reload(item)) == set()


def test_only_a_manager_gives_access_and_never_to_the_ineligible(
    reviewer, make_reviewer, author, holder, verified_business, insured, make_member
):
    record = held_record(author, holder, name=insured.name, mobile="98765 43210")
    item = item_of(verified_business("INEL-1"))
    with pytest.raises(InsuranceAccessDenied):  # a verifier without the manager role
        give_access(reviewer, item, record, reviewer)
    myself = make_reviewer("self.manager", manager=True)
    with pytest.raises(FieldValidationError):  # not to themselves
        give_access(myself, item, record, myself)
    plain = fresh(make_member("not.insurance@example.com", held=(roles.EMPLOYEE,)))
    for target in (holder, plain):  # the owner (and not a verifier); not a verifier
        if getattr(target, "employee", None) is not None:
            with pytest.raises(FieldValidationError):
                give_access(author, item, record, target)
    restricted = restrict(make_reviewer("dm.verifier"), "direct")
    with pytest.raises(FieldValidationError):
        give_access(author, item, record, restricted)
    assert not item.events.filter(event_type="ACCESS_GRANTED").exists()
    assert not InsuranceCrmLink.objects.exists()
