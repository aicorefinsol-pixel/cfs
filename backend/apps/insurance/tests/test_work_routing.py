"""Insurance work: automatic creation from CRM verification, reviewer assignment, eligibility,
leave, replacement, return, cancellation and what the RM is told."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.crm import services as crm_services
from apps.crm import transaction_intake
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
from apps.crm.tests.intake_support import (
    TXNS,
    department_member,
    fresh,
    intake_body,
    ordinary_submit,
    restrict,
)
from apps.insurance import client_policy_services, work
from apps.insurance.errors import InsuranceAccessDenied, InsuranceRecordVersionConflict
from apps.insurance.models import InsuranceCrmLink, InsuranceWorkItem
from apps.performance.models import ApprovedLeave

from .work_support import (  # shared fixtures
    author,
    create_new_record,
    crm_verifier,
    insured,
    item_of,
    make_reviewer,
    reload,
    reviewer,
    verified_business,
)

__all__ = [
    "assign",
    "assigned_lead",
    "author",
    "client_obj",
    "convert",
    "crm_verifier",
    "dm",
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


def _leave(user, days=5):
    today = timezone.localdate()
    ApprovedLeave.objects.create(
        employee=user.employee,
        start_date=today,
        end_date=today + timedelta(days=days),
        recorded_by=user,
    )


# --- creation ---------------------------------------------------------------------------------


def test_verification_creates_one_assigned_item_without_the_rm_doing_anything(
    reviewer, verified_business, rm_emp
):
    txn = verified_business()
    item = item_of(txn)
    assert item.kind == "NEW_BUSINESS" and item.status == "ASSIGNED"
    assert item.assignee_id == reviewer.employee.pk
    assert item.rm_id == rm_emp.pk and item.submitted_by_id == rm_emp.user.pk
    created = item.events.get(event_type="CREATED")
    assert created.changes["origin"] == "live"
    assert item.events.filter(event_type="ASSIGNED").count() == 1
    assert InsuranceCrmLink.objects.count() == 0  # nothing is linked or approved by itself


def test_a_non_insurance_verification_creates_no_item(reviewer, insured, rm_emp, make_user):
    operations = department_member(make_user, "OPS", "ops.crm@example.com")
    txn = ordinary_submit(rm_emp.user, insured, "MF-1")
    crm_services.decide_transaction(
        actor=operations,
        txn_id=txn.pk,
        version=txn.version,
        decision="VERIFIED",
        evidence_ref="RTA",
    )
    assert InsuranceWorkItem.objects.count() == 0


def test_repeated_routing_and_recovery_add_nothing(reviewer, verified_business):
    txn = verified_business()
    work.on_transaction_verified(BusinessTransaction.objects.get(pk=txn.pk))
    work.sweep()
    work.sweep()
    assert InsuranceWorkItem.objects.count() == 1


def test_a_failure_to_create_work_never_stops_verification_and_is_recovered(
    reviewer, verified_business, monkeypatch
):
    real = work.create_work_item

    def broken(*args, **kwargs):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(work, "create_work_item", broken)
    txn = verified_business()
    assert BusinessTransaction.objects.get(pk=txn.pk).status == "VERIFIED"
    assert InsuranceWorkItem.objects.count() == 0
    monkeypatch.setattr(work, "create_work_item", real)
    assert work.sweep()["created"] == 1
    assert item_of(txn).events.get(event_type="CREATED").changes["origin"] == "recovered"


def test_an_accepted_intake_creates_work_for_the_original_submitter(
    reviewer, insured, rm_emp, crm_verifier, client_for
):
    submitter = restrict(rm_emp.user, "direct")
    response = client_for(submitter).post(
        TXNS,
        intake_body(insured, product_category="HEALTH_INS", external_ref="INTAKE-INS-1"),
        format="json",
    )
    assert response.status_code == 202
    assert InsuranceWorkItem.objects.count() == 0  # a pending intake is not business
    from apps.crm.models import TransactionIntake

    intake = TransactionIntake.objects.get()
    transaction_intake.decide_intake(
        actor=fresh(crm_verifier),
        intake_id=intake.pk,
        version=intake.version,
        decision="ACCEPT",
        evidence_checked=True,
        evidence_ref="Insurer log",
    )
    item = InsuranceWorkItem.objects.get()
    assert item.submitted_by_id == submitter.pk and item.rm_id == rm_emp.pk
    assert item.assignee_id == reviewer.employee.pk


# --- assignment, eligibility and independence ---------------------------------------------------


def test_without_a_reviewer_the_item_waits_flagged(verified_business):
    item = item_of(verified_business())
    assert (item.status, item.assignee_id, item.attention) == ("PENDING", None, "NO_REVIEWER")


def test_the_manager_role_is_not_required(reviewer, verified_business):
    assert not reviewer.groups.filter(name=roles.INSURANCE_MANAGER).exists()
    assert item_of(verified_business()).assignee_id == reviewer.employee.pk


def test_work_goes_to_the_fewest_open_then_the_lowest_employee_id(make_reviewer, verified_business):
    people = sorted((make_reviewer("rev.a"), make_reviewer("rev.b")), key=lambda u: u.employee.pk)
    first, second = people[0].employee.pk, people[1].employee.pk
    assigned = [item_of(verified_business(f"LOAD-{n}")).assignee_id for n in range(3)]
    assert assigned == [first, second, first]


@pytest.mark.parametrize("how", ["role", "group", "direct", "superuser"])
def test_a_dm_holder_is_never_assigned(how, reviewer, verified_business):
    restrict(reviewer, how)
    item = item_of(verified_business())
    assert item.assignee_id is None and item.attention == "NO_REVIEWER"


@pytest.mark.parametrize(
    "case", ["no_insurance_role", "other_department", "relationship_manager", "inactive"]
)
def test_other_ineligible_people_are_never_assigned(
    case, make_member, ops_department, verified_business
):
    kwargs = {
        "no_insurance_role": {"held": (roles.EMPLOYEE,)},
        "other_department": {"department": ops_department},
        "relationship_manager": {
            "held": (roles.EMPLOYEE, roles.INSURANCE, roles.RELATIONSHIP_MANAGER)
        },
        "inactive": {"employee_active": False},
    }[case]
    make_member("not.eligible@example.com", **kwargs)
    assert item_of(verified_business()).assignee_id is None


def test_creating_an_unrelated_same_name_record_does_not_disqualify(
    reviewer, verified_business, insured
):
    # same name, another mobile, created by the reviewer: a suggestion, not the decision
    client_policy_services.create_client(
        actor=reviewer, data={"name": insured.name, "mobile": "90000 22222"}
    )
    item = item_of(verified_business())
    assert item.assignee_id == reviewer.employee.pk
    assert create_new_record(reviewer, item).status == "VERIFIED"


# --- leave ---------------------------------------------------------------------------------------


def test_a_reviewer_on_approved_full_day_leave_is_skipped(make_reviewer, verified_business):
    away, here = make_reviewer("rev.away"), make_reviewer("rev.here")
    _leave(away)
    assert item_of(verified_business()).assignee_id == here.employee.pk


def test_when_everyone_is_on_leave_the_work_waits_and_escalates_only_when_old(
    reviewer, verified_business
):
    _leave(reviewer)
    item = item_of(verified_business())
    assert (item.status, item.assignee_id, item.attention) == ("PENDING", None, "")
    work.sweep(now=timezone.now() + timedelta(hours=49))
    assert reload(item).attention == "NO_REVIEWER"


def test_work_moves_when_its_reviewer_goes_on_leave_and_another_is_free(
    make_reviewer, verified_business
):
    first, other = make_reviewer("rev.one"), make_reviewer("rev.two")
    item = item_of(verified_business())
    holder, free = (first, other) if item.assignee_id == first.employee.pk else (other, first)
    _leave(holder)
    assert work.sweep()["reassigned"] == 1
    assert reload(item).assignee_id == free.employee.pk


# --- replacement, return, cancellation ----------------------------------------------------------


def test_a_reviewer_who_loses_eligibility_is_replaced(make_reviewer, verified_business):
    first = make_reviewer("rev.one")
    item = item_of(verified_business())
    second = make_reviewer("rev.two")
    restrict(first, "direct")
    assert work.sweep()["reassigned"] == 1
    assert reload(item).assignee_id == second.employee.pk
    assert reload(item).events.filter(event_type="REVIEWER_UNAVAILABLE").exists()


def test_an_overdue_item_is_escalated_once(reviewer, verified_business):
    item = item_of(verified_business())
    later = timezone.now() + timedelta(hours=49)
    assert work.sweep(now=later)["escalated"] == 1
    assert work.sweep(now=later)["escalated"] == 0
    assert reload(item).attention == "OVERDUE"


def test_a_return_needs_a_reason_and_goes_to_someone_else(make_reviewer, verified_business):
    people = sorted((make_reviewer("rev.a"), make_reviewer("rev.b")), key=lambda u: u.employee.pk)
    item = item_of(verified_business())
    from apps.core.errors import FieldValidationError

    with pytest.raises(FieldValidationError):
        work.return_item(actor=people[0], item_id=item.pk, version=item.version, reason=" ")
    work.return_item(actor=people[0], item_id=item.pk, version=item.version, reason="Not my area")
    assert reload(item).assignee_id == people[1].employee.pk


def test_a_returned_item_with_nobody_else_stays_returned_and_is_never_auto_completed(
    reviewer, verified_business
):
    first = item_of(verified_business("A-1"))
    second = item_of(verified_business("A-2"))
    work.return_item(
        actor=reviewer, item_id=second.pk, version=second.version, reason="Cannot tell"
    )
    assert (reload(second).status, reload(second).assignee_id) == ("RETURNED", None)
    create_new_record(reviewer, first)  # now an identity decision exists for this client
    work.sweep()
    assert reload(second).status == "RETURNED"
    assert not InsuranceCrmLink.objects.filter(work_item=second).exists()


def test_only_the_assigned_reviewer_may_act_and_stale_versions_are_refused(
    make_reviewer, verified_business
):
    holder = make_reviewer("rev.a")
    item = item_of(verified_business())
    outsider = make_reviewer("rev.b")
    with pytest.raises(work.WorkNotFound):
        work.start(actor=outsider, item_id=item.pk, version=item.version)
    with pytest.raises(InsuranceRecordVersionConflict):
        work.start(actor=holder, item_id=item.pk, version=item.version + 1)
    work.start(actor=holder, item_id=item.pk, version=item.version)
    assert reload(item).status == "PROCESSING"


def test_the_submitter_or_credited_rm_is_never_independent(reviewer, verified_business, rm_emp):
    item = item_of(verified_business())
    assert work.independence_problem(fresh(rm_emp.user), item)
    assert work.independence_problem(reviewer, item) is None
    with pytest.raises((InsuranceAccessDenied, work.WorkNotFound)):
        work.create_record(actor=fresh(rm_emp.user), item_id=item.pk, version=item.version)


def test_reversing_the_crm_business_cancels_open_work(reviewer, verified_business, crm_verifier):
    txn = verified_business()
    txn.refresh_from_db()
    crm_services.reverse_transaction(
        actor=fresh(crm_verifier), txn_id=txn.pk, version=txn.version, reason="Not issued"
    )
    assert (item_of(txn).status, item_of(txn).assignee_id) == ("CANCELLED", None)


def test_cancelled_work_of_verified_business_is_never_silently_dropped(reviewer, verified_business):
    item = item_of(verified_business())
    InsuranceWorkItem.objects.filter(pk=item.pk).update(status="CANCELLED", assignee=None)
    work.sweep()
    assert reload(item).status in ("ASSIGNED", "PENDING")


# --- what the RM is told -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "state, shown",
    [
        ("PENDING", "PROCESSING"),
        ("ASSIGNED", "PROCESSING"),
        ("PROCESSING", "PROCESSING"),
        ("RETURNED", "PROCESSING"),
        ("CORRECTION_REQUIRED", "PROCESSING"),
        ("VERIFIED", "VERIFIED"),
        ("CANCELLED", None),
    ],
)
def test_the_rm_status_contract(state, shown, reviewer, verified_business):
    txn = verified_business()
    changes = {"status": state}
    if state in ("PENDING", "RETURNED", "CANCELLED"):
        changes["assignee"] = None
    if state == "VERIFIED":
        changes["completed_at"] = timezone.now()
    InsuranceWorkItem.objects.filter(business_transaction=txn).update(**changes)
    assert work.rm_status(BusinessTransaction.objects.get(pk=txn.pk)) == shown


def test_the_rm_row_carries_a_status_and_nothing_about_the_review(
    reviewer, verified_business, rm_emp, client_for
):
    verified_business()
    row = client_for(fresh(rm_emp.user)).get(TXNS).json()["results"][0]
    assert row["insurance_status"] == "PROCESSING"
    hidden = {"assignee", "reviewer", "candidates", "insurance_client", "identity_evidence_ref"}
    assert not hidden & set(row)
    assert reviewer.employee.full_name not in str(row)
