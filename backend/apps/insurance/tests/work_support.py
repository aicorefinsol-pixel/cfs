"""Helpers and fixtures for the Insurance work tests. Test-only.

Who is who: `crm_verifier` verifies the CRM transaction (Insurance department, but WITHOUT the
Insurance role, so never an eligible work reviewer); `make_reviewer` makes eligible reviewers
(Insurance department + Insurance role); `author` is an Insurance Manager filed under
Operations (may manage and assign records, but is not an Insurance verifier, so never a
reviewer)."""

import pytest

from apps.accounts import roles
from apps.crm.tests.intake_support import crm_verify, department_member, fresh, ordinary_submit
from apps.insurance import client_policy_services, work
from apps.insurance.models import (
    InsuranceClient,
    InsuranceCrmLink,
    InsuranceWorkItem,
)

WORK = "/api/v1/insurance/work/"
OVERSIGHT = "/api/v1/insurance/work-oversight/"
PRODUCT = "HEALTH_INS"


@pytest.fixture
def insured(client_obj):
    from apps.crm.tests.intake_support import kyc_done

    return kyc_done(client_obj)


@pytest.fixture
def crm_verifier(make_user):
    return department_member(make_user, "INS", "crm.checker@example.com")


@pytest.fixture
def make_reviewer(make_member):
    def _make(name="reviewer.one", *, manager=False):
        held = (roles.EMPLOYEE, roles.INSURANCE)
        if manager:
            held += (roles.INSURANCE_MANAGER,)
        return fresh(make_member(f"{name}@example.com", held=held, full_name=name))

    return _make


@pytest.fixture
def reviewer(make_reviewer):
    return make_reviewer()


@pytest.fixture
def author(make_member, ops_department):
    return fresh(
        make_member(
            "record.author@example.com",
            held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER),
            department=ops_department,
        )
    )


@pytest.fixture
def holder(make_member, ops_department):
    """Responsible for a record but never a verifier (a manager filed under Operations)."""
    return fresh(
        make_member(
            "record.holder@example.com",
            held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER),
            department=ops_department,
        )
    )


def held_record(author, holder, *, name, mobile) -> InsuranceClient:
    """A hand-entered record somebody who is not a verifier is responsible for."""
    record = manual_record(author, None, name=name, mobile=mobile)
    InsuranceClient.objects.filter(pk=record.pk).update(responsible_employee=holder.employee)
    record.refresh_from_db()
    return record


def give_access(manager, item, record, reviewer):
    """A manager gives `reviewer` access to `record` for this one blocked item."""
    item = reload(item)
    record.refresh_from_db()
    work.grant_access(
        actor=fresh(manager),
        item_id=item.pk,
        insurance_client=record.pk,
        client_version=record.version,
        reviewer=reviewer.employee.pk,
        reason="Needed to compare identity",
    )
    return reload(item)


@pytest.fixture
def verified_business(insured, rm_emp, crm_verifier):
    """Submit and CRM-verify one Insurance transaction; the work item follows by itself."""

    def _make(ref="POL-1", client=None, product=PRODUCT):
        txn = ordinary_submit(rm_emp.user, client or insured, ref, product=product)
        return crm_verify(crm_verifier, txn)

    return _make


def item_of(txn) -> InsuranceWorkItem:
    return InsuranceWorkItem.objects.get(business_transaction=txn)


def reload(item) -> InsuranceWorkItem:
    return InsuranceWorkItem.objects.get(pk=item.pk)


def active_link(item) -> InsuranceCrmLink:
    return InsuranceCrmLink.objects.get(work_item=item, status="ACTIVE")


def manual_record(author, owner, *, name, mobile) -> InsuranceClient:
    """A hand-entered record created by `author`. `owner` is the responsible user (None leaves
    it in the Insurance Managers' unassigned queue)."""
    record = client_policy_services.create_client(
        actor=fresh(author),
        data={
            "name": name,
            "mobile": mobile,
            "responsible_employee": (owner or author).employee.pk,
            "confirm_duplicate": True,
        },
    )
    if owner is None:
        InsuranceClient.objects.filter(pk=record.pk).update(responsible_employee=None)
        record.refresh_from_db()
    return record


def create_new_record(reviewer, item, note=""):
    item = reload(item)
    work.create_record(actor=fresh(reviewer), item_id=item.pk, version=item.version, note=note)
    return reload(item)


def verify_existing(reviewer, item, record, **proof):
    item = reload(item)
    data = {"same_person_confirmed": True, "evidence_ref": "ID file 7", **proof}
    work.verify_record(
        actor=fresh(reviewer),
        item_id=item.pk,
        version=item.version,
        insurance_client=record.pk,
        **data,
    )
    return reload(item)


def detail(client_for, user, item):
    return client_for(fresh(user)).get(f"{WORK}{item.pk}/")
