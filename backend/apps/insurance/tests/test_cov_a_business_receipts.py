# ruff: noqa: F401, F811
"""Business received from RMs: the RM-business queue filters, onboarding input rules, correction of
a business receipt (visible only to the client's responsible employee) and client assignment
(Insurance Manager only)."""

from datetime import date
from unittest import mock

import pytest
from django.db import IntegrityError
from django.utils import timezone

from apps.accounts import roles
from apps.clients.models import Client
from apps.core.errors import FieldValidationError
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.insurance import client_policy_services as cps
from apps.insurance.errors import (
    InsuranceAccessDenied,
    InsuranceBusinessReceiptNotFound,
    InsuranceClientNotFound,
    InsuranceStateConflict,
)
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientEvent,
    InsuranceCompany,
    InsuranceOption,
)
from apps.org.models import Employee

from .cov_a_support import (
    QUEUE,
    UNASSIGNED,
    make_mgr_client,
    make_mgr_policy,
    mgr_company,
)
from .crm_link_support import link_through_work

CRM_REFUSAL = "CRM business is handled through Insurance work, not recorded here."

pytestmark = pytest.mark.django_db


@pytest.fixture
def rm(make_member, ops_department):
    user = make_member(
        "rm.anil@example.com",
        held=(roles.EMPLOYEE,),
        department=ops_department,
        full_name="Anil RM",
    )
    return Employee.objects.get(user=user)


@pytest.fixture
def cfs_client(rm):
    return Client.objects.create(
        client_code="C000777",
        name="Meera Joshi",
        mobile_raw="+91 99887 76655",
        mobile_normalized="9988776655",
        assigned_rm=rm,
        onboarded_at=timezone.now(),
        created_by=rm.user,
    )


@pytest.fixture
def make_business(cfs_client, rm):
    def _make(category="LIFE_INS", ref="LIC-1", day=date(2026, 11, 2), status="VERIFIED"):
        txn = BusinessTransaction.objects.create(
            client=cfs_client,
            rm=rm,
            submitted_by=rm.user,
            product_category=ProductCategory.objects.get(code=category),
            transaction_date=day,
            amount=24000,
            annualized_amount=24000,
            frequency="ANNUAL",
            external_ref=ref,
        )
        BusinessTransaction.objects.filter(pk=txn.pk).update(
            status=status,
            verified_by=rm.user,
            verified_at=timezone.now(),
            evidence_ref="EV-1",
            decision_note="checked",
        )
        txn.refresh_from_db()
        return txn

    return _make


def _new_client(**overrides):
    body = {"name": "Meera Joshi", "mobile": "+91 99887 76655"}
    body.update(overrides)
    return body


def _onboard(actor, **data):
    return cps.onboard_business(actor=actor, data=data)


def _refused(callable_, **kwargs):
    with pytest.raises(FieldValidationError) as exc:
        callable_(**kwargs)
    return exc.value.fields


# --- the RM-business queue --------------------------------------------------------------------


def test_queue_filters_by_onboarded_state_and_free_text(manager_client, ins_manager, make_business):
    onboarded = make_business(ref="LIC-ONB")
    pending = make_business("HEALTH_INS", ref="HI-PEND")
    link_through_work(onboarded)

    def ids(**params):
        response = manager_client.get(QUEUE, params)
        assert response.status_code == 200, response.content
        return {row["id"] for row in response.json()["results"]}

    assert ids() == {onboarded.pk, pending.pk}
    assert ids(onboarded="true") == {onboarded.pk}
    assert ids(onboarded="false") == {pending.pk}
    assert ids(q="LIC-ONB") == {onboarded.pk}  # external reference
    assert ids(q="anil") == {onboarded.pk, pending.pk}  # RM name
    assert ids(q="meera") == {onboarded.pk, pending.pk}  # client name
    assert ids(q="99887 7665") == {onboarded.pk, pending.pk}  # mobile digits (4 or more)
    assert ids(q="9988") == {onboarded.pk, pending.pk}
    assert ids(q="998") == set()  # fewer than 4 digits never match on the mobile number
    assert ids(q="nobody-by-this-name") == set()
    assert ids(onboarded="true", q="HI-PEND") == set()
    bad = manager_client.get(QUEUE, {"onboarded": "maybe"})
    assert bad.status_code == 400 and bad.json()["fields"]["onboarded"] == ["Use true or false."]


def test_ordinary_user_sees_only_business_onboarded_to_a_client_they_own(
    manager_client, ins_manager, ins_user, ins_user_two, client_for, make_business
):
    txn = make_business(ref="LIC-OWN")
    make_business("HEALTH_INS", ref="HI-OTHER")
    receipt = link_through_work(txn)
    plain, other = client_for(ins_user), client_for(ins_user_two)
    assert plain.get(QUEUE).json()["count"] == 0  # nothing is theirs yet
    # the manager hands the client over: its business record becomes visible to the new owner
    cps.assign_client(
        actor=ins_manager,
        client_id=receipt.client_id,
        version=receipt.client.version,
        employee_id=ins_user.employee.pk,
    )
    mine = plain.get(QUEUE, {"onboarded": "true"}).json()
    assert [row["id"] for row in mine["results"]] == [txn.pk]
    assert plain.get(QUEUE, {"onboarded": "false"}).json()["count"] == 0
    assert plain.get(QUEUE, {"q": "LIC-OWN"}).json()["count"] == 1
    assert plain.get(QUEUE, {"q": "9988"}).json()["count"] == 1
    assert other.get(QUEUE).json()["count"] == 0
    # whereas the whole queue stays with the manager
    assert manager_client.get(QUEUE).json()["count"] == 2


# --- onboarding input --------------------------------------------------------------------------


def test_onboarding_without_a_crm_record_validates_rm_and_date(ins_manager, rm):
    base = {"referring_rm": rm.pk, "received_on": date(2026, 11, 2), "new_client": _new_client()}
    for field, override, message in (
        ("referring_rm", {"referring_rm": "abc"}, "Choose the Business RM."),
        ("referring_rm", {"referring_rm": None}, "Choose the Business RM."),
        ("referring_rm", {"referring_rm": 999999}, "Choose an active employee."),
        ("received_on", {"received_on": None}, "Enter the date the business was received."),
        ("received_on", {"received_on": "2026-11-02"}, "Enter the date the business was received."),
        ("new_client", {"new_client": "Meera"}, "Enter the client's details."),
        ("client", {"new_client": None, "client": "abc"}, "Choose a client."),
        (
            "client",
            {"new_client": None, "client": None},
            "Choose an existing Insurance client or enter a new one.",
        ),
    ):
        fields = _refused(cps.onboard_business, actor=ins_manager, data={**base, **override})
        assert fields == {field: [message]}, (override, fields)
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClient.objects.exists()


def test_crm_business_can_no_longer_be_onboarded_by_hand_whoever_asks(
    ins_manager, ins_user, make_business, rm
):
    txn = make_business()
    for actor in (ins_manager, ins_user):
        for reference in (txn.pk, "abc"):
            assert _refused(
                cps.onboard_business,
                actor=actor,
                data={
                    "source_transaction": reference,
                    "referring_rm": rm.pk,
                    "new_client": _new_client(),
                },
            ) == {"source_transaction": [CRM_REFUSAL]}
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClient.objects.exists()


def test_a_receipt_insert_refused_by_the_database_is_a_conflict(ins_manager, rm, make_mgr_client):
    client = make_mgr_client()
    with mock.patch.object(
        InsuranceBusinessReceipt.objects, "create", side_effect=IntegrityError("dup")
    ):
        with pytest.raises(InsuranceStateConflict) as exc:
            _onboard(
                ins_manager,
                client=client["id"],
                referring_rm=rm.pk,
                received_on=date(2026, 11, 2),
            )
    assert "already onboarded" in str(exc.value)
    assert not InsuranceBusinessReceipt.objects.exists()
    assert not InsuranceClientEvent.objects.filter(event_type="BUSINESS_RECEIVED").exists()


# --- correcting a receipt ----------------------------------------------------------------------


@pytest.fixture
def receipt(ins_manager, rm, make_mgr_client, options, mgr_company):
    client = make_mgr_client()
    return cps.onboard_business(
        actor=ins_manager,
        data={
            "client": client["id"],
            "referring_rm": rm.pk,
            "received_on": date(2026, 11, 2),
            "company": mgr_company["id"],
            "insurance_type": options["health"].pk,
            "policy_details": "Proposal 12",
        },
    )


def test_correcting_a_receipt_keeps_an_insurer_and_type_deactivated_since(
    ins_manager, receipt, mgr_company, options
):
    InsuranceCompany.objects.filter(pk=mgr_company["id"]).update(is_active=False)
    InsuranceOption.objects.filter(pk=options["health"].pk).update(is_active=False)
    done = cps.correct_business_receipt(
        actor=ins_manager,
        receipt_id=receipt.pk,
        version=receipt.version,
        data={
            "reason": "Typo in the details",
            "company": mgr_company["id"],  # same insurer: kept although deactivated
            "insurance_type": options["health"].pk,
            "received_on": date(2026, 11, 3),
            "policy_details": "Proposal 13",
        },
    )
    assert done.company_id == mgr_company["id"]
    assert done.insurance_type_id == options["health"].pk
    assert done.received_on == date(2026, 11, 3) and done.policy_details == "Proposal 13"
    assert done.version == receipt.version + 1
    event = InsuranceClientEvent.objects.filter(client=done.client).latest("id")
    assert event.event_type == "RM_ATTRIBUTION_CORRECTED"
    assert event.changes["reason"] == "Typo in the details"
    assert set(event.changes["fields"]) == {"received_on", "policy_details"}
    # choosing a different type must be an active one
    fields = _refused(
        cps.correct_business_receipt,
        actor=ins_manager,
        receipt_id=receipt.pk,
        version=done.version,
        data={"reason": "Wrong type", "insurance_type": options["term"].pk + 999},
    )
    assert fields == {"insurance_type": ["Choose an insurance type."]}


def test_correcting_the_type_resets_or_requires_the_custom_details(ins_manager, receipt, options):
    other = InsuranceOption.objects.get(kind="INSURANCE_TYPE", code="OTHER")
    fields = _refused(
        cps.correct_business_receipt,
        actor=ins_manager,
        receipt_id=receipt.pk,
        version=receipt.version,
        data={"reason": "Not a standard type", "insurance_type": other.pk},
    )
    assert fields == {"insurance_type_details": ['Enter the custom type: "Other" needs it.']}
    done = cps.correct_business_receipt(
        actor=ins_manager,
        receipt_id=receipt.pk,
        version=receipt.version,
        data={
            "reason": "Marine cover",
            "insurance_type": other.pk,
            "insurance_type_details": "Marine cargo",
        },
    )
    assert done.insurance_type_id == other.pk and done.insurance_type_details == "Marine cargo"
    back = cps.correct_business_receipt(
        actor=ins_manager,
        receipt_id=receipt.pk,
        version=done.version,
        data={"reason": "It was health", "insurance_type": options["health"].pk},
    )
    assert back.insurance_type_id == options["health"].pk and back.insurance_type_details == ""


def test_correction_refuses_unknown_fields_and_hides_receipts_of_other_clients(
    ins_manager, ins_user, receipt
):
    unknown = _refused(
        cps.correct_business_receipt,
        actor=ins_manager,
        receipt_id=receipt.pk,
        version=receipt.version,
        data={"reason": "x", "client": 5, "source_transaction": 7},
    )
    assert unknown == {
        "client": ["This field cannot be changed."],
        "source_transaction": ["This field cannot be changed."],
    }
    # an ordinary user who does not own the client gets the same 404 as for a missing receipt
    with pytest.raises(InsuranceBusinessReceiptNotFound) as foreign:
        cps.correct_business_receipt(
            actor=ins_user,
            receipt_id=receipt.pk,
            version=receipt.version,
            data={"reason": "mine", "policy_details": "hijack"},
        )
    with pytest.raises(InsuranceBusinessReceiptNotFound) as missing:
        cps.correct_business_receipt(
            actor=ins_user,
            receipt_id=999999,
            version=1,
            data={"reason": "mine", "policy_details": "hijack"},
        )
    assert str(foreign.value) == str(missing.value)
    receipt.refresh_from_db()
    assert receipt.policy_details == "Proposal 12"


# --- assigning clients -------------------------------------------------------------------------


def test_assign_client_is_manager_only_and_validates_the_employee(
    ins_manager, ins_user, make_mgr_client, make_member, ops_department
):
    client = make_mgr_client()
    version = client["version"]
    with pytest.raises(InsuranceAccessDenied):
        cps.assign_client(
            actor=ins_user,
            client_id=client["id"],
            version=version,
            employee_id=ins_user.employee.pk,
        )
    for bad in (None, "abc", True, 0, -4, [3]):
        fields = _refused(
            cps.assign_client,
            actor=ins_manager,
            client_id=client["id"],
            version=version,
            employee_id=bad,
        )
        assert fields == {"responsible_employee": ["Choose an employee from the list."]}, bad
    ops = make_member("ops.worker@example.com", held=(roles.EMPLOYEE,), department=ops_department)
    for not_insurance in (ops.employee.pk, 999999):
        fields = _refused(
            cps.assign_client,
            actor=ins_manager,
            client_id=client["id"],
            version=version,
            employee_id=not_insurance,
        )
        assert fields == {
            "responsible_employee": [
                "Choose an active Insurance-department employee with Insurance access."
            ]
        }
    with pytest.raises(InsuranceStateConflict):
        cps.assign_client(
            actor=ins_manager,
            client_id=client["id"],
            version=version,
            employee_id=ins_manager.employee.pk,
        )
    assert InsuranceClient.objects.get(pk=client["id"]).responsible_employee == ins_manager.employee


def test_manager_assigns_from_the_unassigned_queue_but_not_other_peoples_clients(
    manager_client, ins_manager, ins_user, ins_client, make_mgr_client
):
    orphan = make_mgr_client(name="Orphan Client", mobile="90000 22222")
    InsuranceClient.objects.filter(pk=orphan["id"]).update(responsible_employee=None)
    theirs = make_mgr_client(api=ins_client, name="Their Client", mobile="90000 44444")
    assert [r["id"] for r in manager_client.get(UNASSIGNED).json()["results"]] == [orphan["id"]]
    assert ins_client.get(UNASSIGNED).status_code == 403
    # the manager cannot take or hand over a client that belongs to somebody else's scope
    with pytest.raises(InsuranceClientNotFound):
        cps.assign_client(
            actor=ins_manager,
            client_id=theirs["id"],
            version=theirs["version"],
            employee_id=ins_manager.employee.pk,
        )
    assigned = cps.assign_client(
        actor=ins_manager,
        client_id=orphan["id"],
        version=1,
        employee_id=ins_user.employee.pk,
    )
    assert assigned.responsible_employee == ins_user.employee
    assert InsuranceClientEvent.objects.filter(client=assigned, event_type="ASSIGNED").exists()
    assert manager_client.get(UNASSIGNED).json()["count"] == 0
