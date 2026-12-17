"""Insurance work decisions: new and existing records, hints, reuse of an earlier identity
decision, revocation and replacement, legacy review, ownership and the database rules."""

import pytest
from django.db import DatabaseError, transaction
from django.utils import timezone

from apps.clients import confidentiality
from apps.core.errors import FieldValidationError
from apps.crm.models import BusinessTransaction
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
from apps.insurance import client_policy_services, scope, work
from apps.insurance.errors import InsuranceAccessDenied, InsuranceStateConflict
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceCrmLink,
    InsuranceWorkEvent,
    InsuranceWorkItem,
)

from .work_support import (  # shared fixtures
    active_link,
    author,
    create_new_record,
    crm_verifier,
    detail,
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
SAME_MOBILE = "98765 43210"  # the converted CRM client's number
OTHER_MOBILE = "90000 33333"


def _candidates(client_for, user, item):
    response = detail(client_for, user, item)
    assert response.status_code == 200, response.content
    return response.json()["candidates"]


# --- new record and existing record ------------------------------------------------------------


def test_a_new_record_is_created_from_crm_details_with_no_servicing_owner(
    reviewer, verified_business, insured, rm_emp
):
    txn = verified_business()
    item = create_new_record(reviewer, item_of(txn))
    link = active_link(item)
    record = link.insurance_client
    assert item.status == "VERIFIED" and link.method == "NEW_RECORD"
    assert record.name == insured.name and record.responsible_employee_id is None
    assert link.receipt.source_transaction_id == txn.pk
    assert link.receipt.referring_rm_id == rm_emp.pk
    assert link.verified_by_id == reviewer.pk
    kinds = set(record.events.values_list("event_type", flat=True))
    assert {"CREATED", "BUSINESS_RECEIVED", "IDENTITY_LINK_VERIFIED"} <= kinds


def test_linking_an_existing_record_needs_confirmation_and_evidence(
    reviewer, author, holder, verified_business, insured
):
    record = held_record(author, holder, name=insured.name, mobile=SAME_MOBILE)
    item = give_access(author, item_of(verified_business()), record, reviewer)
    with pytest.raises(FieldValidationError):
        verify_existing(reviewer, item, record, same_person_confirmed=False)
    with pytest.raises(FieldValidationError):
        verify_existing(reviewer, item, record, evidence_ref=" ")
    assert not InsuranceCrmLink.objects.exists()
    done = verify_existing(reviewer, item, record)
    assert active_link(done).method == "EXISTING_RECORD"
    record.refresh_from_db()
    assert record.responsible_employee_id == holder.employee.pk  # never reassigned


def test_a_same_mobile_record_is_only_a_suggestion(
    reviewer, author, holder, verified_business, client_for, insured
):
    record = held_record(author, holder, name="Somebody Else", mobile=SAME_MOBILE)
    item = give_access(author, item_of(verified_business()), record, reviewer)
    assert item.status == "ASSIGNED" and not InsuranceCrmLink.objects.exists()
    assert [c["id"] for c in _candidates(client_for, reviewer, item)] == [record.pk]
    with pytest.raises(FieldValidationError):
        create_new_record(reviewer, item)  # must say why it is not that record
    assert create_new_record(reviewer, item, note="Different person").status == "VERIFIED"


def test_a_name_only_record_outside_access_neither_blocks_nor_appears(
    reviewer, author, verified_business, client_for, insured
):
    hidden = manual_record(author, None, name=insured.name, mobile=OTHER_MOBILE)
    item = item_of(verified_business())
    assert item.assignee_id == reviewer.employee.pk and item.attention == ""
    response = detail(client_for, reviewer, item)
    assert response.json()["candidates"] == []
    assert OTHER_MOBILE not in str(response.json())
    assert f"/insurance/clients/{hidden.pk}" not in str(response.json())
    assert create_new_record(reviewer, item).status == "VERIFIED"


def test_a_record_outside_access_cannot_be_linked_by_id(
    reviewer, author, verified_business, insured
):
    hidden = manual_record(author, None, name=insured.name, mobile=OTHER_MOBILE)
    item = item_of(verified_business())
    with pytest.raises(work.WorkNotFound):
        verify_existing(reviewer, item, hidden)


def test_the_creator_of_the_chosen_record_cannot_verify_it_but_may_create_a_new_one(
    make_reviewer, verified_business, insured
):
    reviewer = make_reviewer("creating.reviewer", manager=True)
    own = client_policy_services.create_client(
        actor=reviewer, data={"name": insured.name, "mobile": SAME_MOBILE}
    )
    # created it, no longer responsible for it (a manager opens it in the unassigned queue)
    InsuranceClient.objects.filter(pk=own.pk).update(responsible_employee=None)
    item = item_of(verified_business())
    assert item.assignee_id == reviewer.employee.pk
    with pytest.raises(InsuranceAccessDenied):
        verify_existing(reviewer, item, own)
    assert create_new_record(reviewer, item, note="Not proven").status == "VERIFIED"


# --- reuse of an earlier identity decision ------------------------------------------------------


def test_later_business_reuses_the_decision_without_a_second_verification(
    reviewer, verified_business
):
    first = create_new_record(reviewer, item_of(verified_business("R-1")))
    second = item_of(verified_business("R-2"))
    link = active_link(second)
    source = active_link(first)
    assert second.status == "VERIFIED" and second.assignee_id is None
    assert link.method == "PRIOR_VERIFICATION" and link.source_link_id == source.pk
    assert (link.verified_by_id, link.verified_at) == (source.verified_by_id, source.verified_at)
    assert link.insurance_client_id == source.insurance_client_id


def test_current_business_waiting_on_the_same_decision_completes_with_it(
    reviewer, verified_business
):
    first, second = item_of(verified_business("W-1")), item_of(verified_business("W-2"))
    create_new_record(reviewer, first)
    assert reload(second).status == "VERIFIED"
    assert active_link(second).method == "PRIOR_VERIFICATION"


def test_recovered_old_business_is_never_completed_without_a_person(
    reviewer, verified_business, monkeypatch
):
    real = work.create_work_item

    def skip(*args, **kwargs):
        raise RuntimeError("not yet")

    monkeypatch.setattr(work, "create_work_item", skip)
    old = verified_business("OLD-1")
    monkeypatch.setattr(work, "create_work_item", real)
    create_new_record(reviewer, item_of(verified_business("NEW-1")))
    work.sweep()
    item = item_of(old)  # verified BEFORE the decision, and not created live
    assert item.status != "VERIFIED"
    assert not InsuranceCrmLink.objects.filter(work_item=item).exists()


def test_an_edited_identity_stops_reuse(reviewer, make_reviewer, verified_business):
    first = create_new_record(reviewer, item_of(verified_business("E-1")))
    record = active_link(first).insurance_client
    InsuranceClient.objects.filter(pk=record.pk).update(responsible_employee=reviewer.employee)
    record.refresh_from_db()
    client_policy_services.update_client(
        actor=reviewer,
        client_id=record.pk,
        version=record.version,
        data={"name": "A Different Name", "confirm_duplicate": True},
    )
    second = item_of(verified_business("E-2"))
    assert second.status != "VERIFIED"
    assert not InsuranceCrmLink.objects.filter(work_item=second).exists()


# --- revocation and replacement -----------------------------------------------------------------


def test_revocation_withdraws_the_whole_pair_and_keeps_all_history(reviewer, verified_business):
    first = create_new_record(reviewer, item_of(verified_business("V-1")))
    second = item_of(verified_business("V-2"))
    original = active_link(first)
    record_id = original.insurance_client_id
    with pytest.raises(FieldValidationError):
        work.revoke_link(actor=fresh(reviewer), link_id=original.pk, reason="")
    work.revoke_link(actor=fresh(reviewer), link_id=original.pk, reason="Wrong person")
    assert InsuranceCrmLink.objects.filter(status="ACTIVE").count() == 0
    assert InsuranceCrmLink.objects.filter(status="REVOKED").count() == 2
    original.refresh_from_db()
    assert original.verified_by_id == reviewer.pk and original.revoke_reason == "Wrong person"
    assert reload(first).status == reload(second).status == "CORRECTION_REQUIRED"
    assert InsuranceClient.objects.filter(pk=record_id).exists()
    assert InsuranceBusinessReceipt.objects.filter(client_id=record_id).count() == 2


def test_a_replacement_needs_a_new_decision_and_keeps_the_original_receipt(
    reviewer, verified_business
):
    txn = verified_business("P-1")
    item = create_new_record(reviewer, item_of(txn))
    old = active_link(item)
    work.revoke_link(actor=fresh(reviewer), link_id=old.pk, reason="Wrong record")
    work.sweep()
    assert reload(item).status == "CORRECTION_REQUIRED"  # never re-applied by itself
    done = create_new_record(reviewer, item)
    new = active_link(done)
    assert new.pk != old.pk and new.receipt.source_transaction_id is None
    old.receipt.refresh_from_db()
    assert old.receipt.source_transaction_id == txn.pk
    from apps.insurance import business_link

    assert old.receipt_id not in business_link.valid_receipts().values_list("pk", flat=True)
    assert business_link.source_of(new.receipt).pk == txn.pk


def test_only_those_who_need_it_may_see_or_revoke_a_link(
    reviewer, make_reviewer, verified_business, client_for
):
    item = create_new_record(reviewer, item_of(verified_business()))
    link = active_link(item)
    outsider = make_reviewer("rev.outsider")  # eligible, but not involved and no access
    with pytest.raises(work.WorkNotFound):
        work.revoke_link(actor=fresh(outsider), link_id=link.pk, reason="Curious")
    assert detail(client_for, outsider, item).status_code == 404
    mine = detail(client_for, reviewer, item).json()["links"][0]
    # the decider no longer has ordinary access to the unowned record: it is not named
    assert mine["insurance_client_name"] is None and mine["can_revoke"] is True


def test_a_dm_holder_sees_verified_unrevoked_unrelated_records_only(
    reviewer, make_reviewer, verified_business
):
    item = create_new_record(reviewer, item_of(verified_business()))
    record = active_link(item).insurance_client
    InsuranceClient.objects.filter(pk=record.pk).update(responsible_employee=reviewer.employee)
    hidden = lambda: set(scope.hidden_insurance_client_pks().values_list("pk", flat=True))  # noqa: E731
    assert record.pk not in hidden()
    work.revoke_link(actor=fresh(reviewer), link_id=active_link(item).pk, reason="Wrong")
    assert record.pk in hidden()
    restricted = restrict(reviewer, "direct")
    assert not scope.clients(restricted).filter(pk=record.pk).exists()
    assert confidentiality.hidden_insurance_client_ids(restricted) >= {record.pk}


# --- legacy links ---------------------------------------------------------------------------------


@pytest.fixture
def legacy(reviewer, author, holder, verified_business, insured, rm_emp, monkeypatch):
    """An automatically made link from before the rule: a receipt with a CRM record and no
    verification, and no work item until the job creates one."""
    record = held_record(author, holder, name=insured.name, mobile=SAME_MOBILE)
    real = work.create_work_item
    monkeypatch.setattr(
        work, "create_work_item", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("old"))
    )
    txn = verified_business("LEG-1")
    monkeypatch.setattr(work, "create_work_item", real)
    receipt = InsuranceBusinessReceipt.objects.create(
        client=record,
        referring_rm=rm_emp,
        received_on=timezone.localdate(),
        source_transaction=txn,
        created_by=author,
        updated_by=author,
    )
    work.sweep()
    return record, receipt, give_access(author, item_of(txn), record, reviewer)


def test_a_legacy_link_gets_review_work_and_is_never_bulk_approved(legacy):
    record, receipt, item = legacy
    assert item.kind == "LEGACY_REVIEW" and item.source_receipt_id == receipt.pk
    assert not InsuranceCrmLink.objects.exists()
    assert record.pk in set(scope.hidden_insurance_client_pks().values_list("pk", flat=True))


def test_confirming_a_legacy_link_needs_proof(legacy, reviewer):
    _, receipt, item = legacy
    item = reload(item)
    with pytest.raises(FieldValidationError):
        work.confirm_legacy(actor=fresh(reviewer), item_id=item.pk, version=item.version)
    work.confirm_legacy(
        actor=fresh(reviewer),
        item_id=item.pk,
        version=item.version,
        same_person_confirmed=True,
        evidence_ref="Old proposal form",
    )
    link = active_link(item)
    assert link.method == "LEGACY_CONFIRMED" and link.receipt_id == receipt.pk


def test_rejecting_a_legacy_link_keeps_the_records_and_asks_for_a_replacement(legacy, reviewer):
    record, receipt, item = legacy
    item = reload(item)
    work.reject_legacy(
        actor=fresh(reviewer), item_id=item.pk, version=item.version, reason="Not them"
    )
    link = InsuranceCrmLink.objects.get()
    assert (link.method, link.status) == ("LEGACY_REJECTED", "REVOKED")
    assert reload(item).status == "CORRECTION_REQUIRED"
    assert InsuranceClient.objects.filter(pk=record.pk).exists()
    assert InsuranceBusinessReceipt.objects.filter(pk=receipt.pk).exists()
    assert create_new_record(reviewer, item).status == "VERIFIED"


def test_the_backfill_function_only_inserts_pending_work_and_is_idempotent(
    legacy, verified_business
):
    import importlib

    from django.apps import apps

    module = importlib.import_module("apps.insurance.migrations.0015_crm_identity_work_backfill")
    before = (
        InsuranceWorkItem.objects.count(),
        InsuranceWorkEvent.objects.count(),
        list(InsuranceBusinessReceipt.objects.values_list("pk", "version")),
        list(BusinessTransaction.objects.values_list("pk", "status", "version")),
    )
    module.create_pending_work(apps, None)
    module.create_pending_work(apps, None)
    assert InsuranceWorkItem.objects.count() == before[0]  # one per transaction already
    assert InsuranceWorkEvent.objects.count() == before[1]
    assert list(InsuranceBusinessReceipt.objects.values_list("pk", "version")) == before[2]
    assert list(BusinessTransaction.objects.values_list("pk", "status", "version")) == before[3]
    assert not InsuranceCrmLink.objects.exists()


# --- ownership and hand-over ---------------------------------------------------------------------


def test_only_the_current_responsible_employee_hands_over_a_crm_created_record(
    reviewer, author, make_reviewer, verified_business
):
    item = create_new_record(reviewer, item_of(verified_business()))
    record = active_link(item).insurance_client
    with pytest.raises(work.WorkNotFound):  # nobody is responsible yet
        work.handover_choices(fresh(reviewer), record.pk)
    colleague = make_reviewer("rev.colleague")
    client_policy_services.assign_client(
        actor=fresh(author),
        client_id=record.pk,
        version=record.version,
        employee_id=reviewer.employee.pk,
    )
    record.refresh_from_db()
    work.hand_over(
        actor=fresh(reviewer),
        client_id=record.pk,
        version=record.version,
        employee_id=colleague.employee.pk,
        reason="Servicing moves",
    )
    record.refresh_from_db()
    assert record.responsible_employee_id == colleague.employee.pk
    assert record.events.filter(event_type="REASSIGNED").exists()


# --- database rules ------------------------------------------------------------------------------


def _refused(action):
    with pytest.raises(DatabaseError), transaction.atomic():
        action()


def test_the_database_protects_links_items_and_history(reviewer, verified_business):
    item = create_new_record(reviewer, item_of(verified_business()))
    link = active_link(item)
    _refused(lambda: InsuranceCrmLink.objects.filter(pk=link.pk).update(evidence_ref="x"))
    _refused(lambda: InsuranceCrmLink.objects.filter(pk=link.pk).delete())
    _refused(lambda: InsuranceWorkItem.objects.filter(pk=item.pk).delete())
    _refused(
        lambda: InsuranceWorkItem.objects.filter(pk=item.pk).update(rm_id=reviewer.employee.pk)
    )
    event = item.events.first()
    _refused(lambda: InsuranceWorkEvent.objects.filter(pk=event.pk).update(event_type="X"))
    # the job's cursor may change
    InsuranceWorkItem.objects.filter(pk=item.pk).update(last_swept_at=timezone.now())


def test_the_database_refuses_a_second_active_link_for_one_transaction(reviewer, verified_business):
    item = create_new_record(reviewer, item_of(verified_business()))
    link = active_link(item)
    spare = InsuranceBusinessReceipt.objects.create(
        client=link.insurance_client,
        referring_rm=item.rm,
        received_on=timezone.localdate(),
        created_by=reviewer,
        updated_by=reviewer,
    )
    _refused(
        lambda: InsuranceCrmLink.objects.create(
            work_item=item,
            business_transaction=item.business_transaction,
            cfs_client=item.cfs_client,
            insurance_client=link.insurance_client,
            receipt=spare,
            method="NEW_RECORD",
            status="ACTIVE",
            verified_by=reviewer,
            verified_at=timezone.now(),
        )
    )


def test_a_closed_item_accepts_no_further_decision(reviewer, verified_business):
    item = create_new_record(reviewer, item_of(verified_business()))
    with pytest.raises((work.WorkNotFound, InsuranceStateConflict)):
        create_new_record(reviewer, item)
