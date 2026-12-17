"""Requirement 3 (Life / Motor / Fire / Other with a mandatory custom type) and Requirement 4
(Business RM business onboarded into the Insurance Client Master with RM attribution), 3 Nov 2026.
Uses migrations 0009 (schema) and 0010 (data) in the throwaway test database only."""

from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts import roles
from apps.clients.models import Client
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceClientEvent,
    InsuranceOption,
    InsurancePolicy,
)
from apps.insurance.tests.crm_link_support import link_through_work
from apps.org.models import Employee

from .support import CLIENTS, POLICIES

pytestmark = pytest.mark.django_db

RECEIPTS = "/api/v1/insurance/business-receipts/"
QUEUE = "/api/v1/insurance/rm-business/"


def _type(code):
    return InsuranceOption.objects.get(kind="INSURANCE_TYPE", code=code)


def _policy_body(client, company, type_id, number, **extra):
    body = {
        "client": client["id"],
        "company": company["id"],
        "insurance_type": type_id,
        "policy_number": number,
        "premium_amount": "12000",
        "premium_frequency": "ANNUAL",
        "renewal_date": "2026-12-31",  # Dec 2026: a new recurring policy needs its contractual date
        "start_date": "2026-01-01",
        "expiry_date": "2026-12-31",
    }
    body.update(extra)
    return body


# --- Requirement 3: insurance types -----------------------------------------------------------


def test_the_four_insurance_types_exist_with_standard_values(ins_client):
    types = {
        o["code"]: o for o in ins_client.get("/api/v1/insurance/options/").json()["insurance_types"]
    }
    assert {
        c: (types[c]["label"], types[c]["requires_details"])
        for c in ("LIFE", "MOTOR", "FIRE", "OTHER")
    } == {
        "LIFE": ("Life Insurance", False),
        "MOTOR": ("Motor Insurance", False),
        "FIRE": ("Fire Insurance", False),
        "OTHER": ("Other", True),
    }


@pytest.mark.parametrize(
    ("code", "label"),
    [("LIFE", "Life Insurance"), ("MOTOR", "Motor Insurance"), ("FIRE", "Fire Insurance")],
)
def test_a_predefined_type_saves_its_standard_value(
    ins_client, make_client, company, frozen_today, code, label
):
    client = make_client()
    created = ins_client.post(
        POLICIES, _policy_body(client, company, _type(code).pk, f"{code}-1"), format="json"
    )
    assert created.status_code == 201, created.content
    body = created.json()
    assert body["insurance_type"]["code"] == code
    assert body["insurance_type_details"] == "" and body["insurance_type_display"] == label
    assert InsurancePolicy.objects.get(pk=body["id"]).insurance_type_details == ""


@pytest.mark.parametrize("details", [None, "", "   "])
def test_other_requires_the_custom_type(ins_client, make_client, company, frozen_today, details):
    body = _policy_body(make_client(), company, _type("OTHER").pk, "OTH-1")
    if details is not None:
        body["insurance_type_details"] = details
    response = ins_client.post(POLICIES, body, format="json")
    assert response.status_code == 400
    assert "insurance_type_details" in response.json()["fields"]
    assert not InsurancePolicy.objects.exists()


def test_the_custom_other_value_persists_and_displays(
    ins_client, make_client, company, frozen_today
):
    client = make_client()
    created = ins_client.post(
        POLICIES,
        _policy_body(
            client, company, _type("OTHER").pk, "OTH-1", insurance_type_details="  Marine cargo  "
        ),
        format="json",
    )
    assert created.status_code == 201, created.content
    policy_id = created.json()["id"]
    assert InsurancePolicy.objects.get(pk=policy_id).insurance_type_details == "Marine cargo"
    detail = ins_client.get(f"{POLICIES}{policy_id}/").json()
    assert detail["insurance_type_display"] == "Other: Marine cargo"
    listed = ins_client.get(POLICIES, {"client": client["id"]}).json()["results"][0]
    assert listed["insurance_type_details"] == "Marine cargo"
    history = ins_client.get(f"{POLICIES}{policy_id}/history/").json()
    assert history[0]["changes"]["values"]["insurance_type_details"] == "Marine cargo"


def test_invalid_type_requests_are_rejected(ins_client, make_client, company, frozen_today):
    client = make_client()
    with_details = ins_client.post(
        POLICIES,
        _policy_body(client, company, _type("LIFE").pk, "L-1", insurance_type_details="Term"),
        format="json",
    )
    assert (
        with_details.status_code == 400
        and "insurance_type_details" in with_details.json()["fields"]
    )
    too_long = ins_client.post(
        POLICIES,
        _policy_body(client, company, _type("OTHER").pk, "L-2", insurance_type_details="x" * 201),
        format="json",
    )
    assert too_long.status_code == 400
    source = InsuranceOption.objects.get(kind="SOURCE_CATEGORY", code="OTHER")
    wrong_kind = ins_client.post(
        POLICIES, _policy_body(client, company, source.pk, "L-3"), format="json"
    )
    assert wrong_kind.status_code == 400 and "insurance_type" in wrong_kind.json()["fields"]
    created = ins_client.post(
        POLICIES,
        _policy_body(client, company, _type("OTHER").pk, "L-4", insurance_type_details="Marine"),
        format="json",
    ).json()
    fixed = ins_client.patch(
        f"{POLICIES}{created['id']}/",
        {"version": 1, "insurance_type_details": "Cargo"},
        format="json",
    )
    assert fixed.status_code == 400  # D-C: the type (and its custom text) is fixed


# --- Requirement 4: Business RM onboarding --------------------------------------------------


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
def other_rm(make_member, ops_department):
    user = make_member(
        "rm.sunita@example.com",
        held=(roles.EMPLOYEE,),
        department=ops_department,
        full_name="Sunita RM",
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
    def _make(category="LIFE_INS", status="SUBMITTED", ref="LIC-1", day=date(2026, 11, 2)):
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
        if status != "SUBMITTED":
            BusinessTransaction.objects.filter(pk=txn.pk).update(
                status=status,
                verified_by=rm.user,
                verified_at=timezone.now(),
                evidence_ref="EV-1",
                decision_note="checked",
                reversal_reason="r",
                reversed_at=timezone.now() if status == "REVERSED" else None,
            )
            txn.refresh_from_db()
        return txn

    return _make


def _new_client(**overrides):
    body = {
        "name": "Meera Joshi",
        "mobile": "+91 99887 76655",
        "email": "",
        "address": "",
        "remarks": "",
        "responsible_employee": None,
    }
    body.update(overrides)
    return body


def test_the_queue_lists_only_insurance_business_from_rms(ins_client, make_business, rm):
    life = make_business("LIFE_INS", ref="LIC-1")
    health = make_business("HEALTH_INS", "VERIFIED", ref="HI-1")
    make_business("LUMPSUM_MF", ref="MF-1")  # not insurance
    make_business("LIFE_INS", "REJECTED", ref="LIC-REJ")  # not business received
    rows = ins_client.get(QUEUE).json()["results"]
    assert sorted(r["id"] for r in rows) == sorted([life.pk, health.pk])
    row = next(r for r in rows if r["id"] == life.pk)
    assert row["client"] == {"name": "Meera Joshi", "mobile": "+91 99887 76655"}
    assert row["rm"]["full_name"] == "Anil RM" and row["product"] == "Life insurance"
    assert row["transaction_date"] == "2026-11-02" and row["onboarded"] is None


CRM_REFUSAL = "CRM business is handled through Insurance work, not recorded here."


def test_a_work_decision_preserves_the_rm_attribution_and_creates_no_policy(
    ins_client, ins_user, make_business, rm, cfs_client, frozen_today
):
    txn = make_business(status="VERIFIED")
    txn_before = BusinessTransaction.objects.values().get(pk=txn.pk)
    cfs_before = Client.objects.values().get(pk=cfs_client.pk)
    receipt = link_through_work(txn)
    client = receipt.client
    assert receipt.referring_rm == rm and receipt.received_on == date(2026, 11, 2)
    assert receipt.source_transaction_id == txn.pk
    assert receipt.insurance_type.code == "LIFE"
    assert (client.name, client.mobile) == ("Meera Joshi", "+91 99887 76655")
    assert not InsurancePolicy.objects.exists()  # business received is not a policy
    # The general CRM records are untouched.
    assert BusinessTransaction.objects.values().get(pk=txn.pk) == txn_before
    assert Client.objects.values().get(pk=cfs_client.pk) == cfs_before
    events = list(InsuranceClientEvent.objects.filter(client=client).order_by("id"))
    assert [e.event_type for e in events] == [
        "CREATED",
        "BUSINESS_RECEIVED",
        "IDENTITY_LINK_VERIFIED",
    ]
    assert events[1].actor == ins_user
    assert events[1].changes["values"]["referring_rm"] == {"id": rm.pk, "name": "Anil RM"}
    queued = ins_client.get(QUEUE).json()["results"][0]
    assert queued["onboarded"] == {
        "receipt_id": receipt.pk,
        "client_id": client.pk,
        "client_name": "Meera Joshi",
    }
    assert ins_client.get(QUEUE, {"onboarded": "false"}).json()["count"] == 0


@pytest.mark.parametrize(
    "category, status",
    [
        ("LIFE_INS", "VERIFIED"),
        ("LIFE_INS", "SUBMITTED"),
        ("LIFE_INS", "REJECTED"),
        ("LUMPSUM_MF", "SUBMITTED"),
    ],
)
def test_no_crm_record_can_be_onboarded_by_hand(
    ins_client, make_business, other_rm, category, status
):
    txn = make_business(category, status)
    for extra in ({}, {"referring_rm": other_rm.pk}, {"received_on": "2026-10-01"}):
        response = ins_client.post(
            RECEIPTS,
            {"source_transaction": txn.pk, "new_client": _new_client(), **extra},
            format="json",
        )
        assert response.status_code == 400, response.content
        assert response.json()["fields"] == {"source_transaction": [CRM_REFUSAL]}
    assert not InsuranceClient.objects.exists() and not InsuranceBusinessReceipt.objects.exists()


def _by_hand(rm, **extra):
    return {"referring_rm": rm.pk, "received_on": "2026-11-02", **extra}


def test_the_duplicate_warning_applies_and_existing_clients_can_be_used(
    ins_client, make_client, rm, frozen_today
):
    existing = make_client(name="Meera J", mobile="9988776655")
    warned = ins_client.post(RECEIPTS, _by_hand(rm, new_client=_new_client()), format="json")
    assert warned.status_code == 409 and warned.json()["code"] == "duplicate_client_found"
    assert warned.json()["fields"]["duplicates"][0]["id"] == existing["id"]
    assert InsuranceClient.objects.count() == 1 and not InsuranceBusinessReceipt.objects.exists()
    attached = ins_client.post(RECEIPTS, _by_hand(rm, client=existing["id"]), format="json")
    assert attached.status_code == 201, attached.content
    assert attached.json()["client"]["id"] == existing["id"]
    assert InsuranceClient.objects.count() == 1


def test_a_confirmed_duplicate_creates_a_new_client(ins_client, make_client, rm, frozen_today):
    make_client(name="Meera Joshi", mobile="9000000009")
    response = ins_client.post(
        RECEIPTS,
        _by_hand(rm, new_client=_new_client(confirm_duplicate=True)),
        format="json",
    )
    assert response.status_code == 201 and InsuranceClient.objects.count() == 2


def test_manual_onboarding_needs_an_active_rm_and_a_past_date(
    ins_client, rm, other_rm, frozen_today
):
    missing = ins_client.post(RECEIPTS, {"new_client": _new_client()}, format="json")
    assert missing.status_code == 400
    assert {"referring_rm"} <= set(missing.json()["fields"])
    future = ins_client.post(
        RECEIPTS,
        {"new_client": _new_client(), "referring_rm": rm.pk, "received_on": "2026-11-11"},
        format="json",
    )
    assert future.status_code == 400 and "received_on" in future.json()["fields"]
    Employee.objects.filter(pk=other_rm.pk).update(is_active=False)
    inactive = ins_client.post(
        RECEIPTS,
        {"new_client": _new_client(), "referring_rm": other_rm.pk, "received_on": "2026-11-10"},
        format="json",
    )
    assert inactive.status_code == 400 and "referring_rm" in inactive.json()["fields"]
    ok = ins_client.post(
        RECEIPTS,
        {
            "new_client": _new_client(),
            "referring_rm": rm.pk,
            "received_on": "2026-11-10",
            "insurance_type": _type("OTHER").pk,
            "insurance_type_details": "Shop insurance",
        },
        format="json",
    )
    assert ok.status_code == 201, ok.content
    assert ok.json()["receipt"]["source_transaction"] is None
    assert ok.json()["receipt"]["insurance_type_display"] == "Other: Shop insurance"
    no_details = ins_client.post(
        RECEIPTS,
        {
            "client": ok.json()["client"]["id"],
            "referring_rm": rm.pk,
            "received_on": "2026-11-10",
            "insurance_type": _type("OTHER").pk,
        },
        format="json",
    )
    assert no_details.status_code == 400 and "insurance_type_details" in no_details.json()["fields"]


def test_exactly_one_client_choice_and_an_active_client(ins_client, make_client, rm, frozen_today):
    existing = make_client()
    base = {"referring_rm": rm.pk, "received_on": "2026-11-09"}
    both = ins_client.post(
        RECEIPTS, {**base, "client": existing["id"], "new_client": _new_client()}, format="json"
    )
    assert both.status_code == 400 and "client" in both.json()["fields"]
    neither = ins_client.post(RECEIPTS, base, format="json")
    assert neither.status_code == 400 and "client" in neither.json()["fields"]
    unknown = ins_client.post(
        RECEIPTS, {**base, "new_client": {**_new_client(), "pan": "X"}}, format="json"
    )
    assert unknown.status_code == 400 and "new_client.pan" in unknown.json()["fields"]
    ins_client.post(
        f"{CLIENTS}{existing['id']}/active/", {"version": 1, "active": False}, format="json"
    )
    inactive = ins_client.post(RECEIPTS, {**base, "client": existing["id"]}, format="json")
    assert inactive.status_code == 409


def test_attribution_survives_a_change_of_responsible_employee(
    ins_client, make_member, rm, client_for, frozen_today
):
    created = ins_client.post(
        RECEIPTS,
        {"new_client": _new_client(), "referring_rm": rm.pk, "received_on": "2026-11-01"},
        format="json",
    ).json()
    client = created["client"]
    new_owner_login = make_member("manager.ins@example.com")
    new_owner = Employee.objects.get(user=new_owner_login)
    ins_client.patch(
        f"{CLIENTS}{client['id']}/",
        {"version": client["version"], "responsible_employee": new_owner.pk},
        format="json",
    )
    # The client left the acting manager's scope with the hand-over: 404, as for a missing id.
    assert ins_client.get(f"{CLIENTS}{client['id']}/").status_code == 404
    owner_api = client_for(new_owner_login)
    after = owner_api.get(f"{CLIENTS}{client['id']}/").json()
    assert after["responsible_employee"]["id"] == new_owner.pk
    assert after["original_business_rm"]["full_name"] == "Anil RM"
    listed = owner_api.get(CLIENTS, {"business_rm": rm.pk}).json()
    assert [r["id"] for r in listed["results"]] == [client["id"]]
    assert listed["results"][0]["original_business_rm"]["id"] == rm.pk
    # A later business from another RM does not change the ORIGINAL attribution.
    later_rm = Employee.objects.get(
        user=make_member("rm.later@example.com", held=(roles.EMPLOYEE,))
    )
    posted = owner_api.post(
        RECEIPTS,
        {"client": client["id"], "referring_rm": later_rm.pk, "received_on": "2026-11-09"},
        format="json",
    )
    assert posted.status_code == 201, posted.content
    assert owner_api.get(f"{CLIENTS}{client['id']}/").json()["original_business_rm"]["id"] == rm.pk
    receipts = owner_api.get(f"{CLIENTS}{client['id']}/business-receipts/").json()
    assert [r["referring_rm"]["id"] for r in receipts] == [rm.pk, later_rm.pk]
    # The previous owner no longer sees the receipts either.
    assert ins_client.get(f"{CLIENTS}{client['id']}/business-receipts/").status_code == 404


def test_an_rm_correction_needs_a_reason_and_keeps_the_history(
    ins_client, rm, other_rm, frozen_today
):
    created = ins_client.post(
        RECEIPTS,
        {"new_client": _new_client(), "referring_rm": rm.pk, "received_on": "2026-11-01"},
        format="json",
    ).json()
    receipt = created["receipt"]
    url = f"{RECEIPTS}{receipt['id']}/"
    no_reason = ins_client.patch(
        url, {"version": 1, "referring_rm": other_rm.pk, "reason": ""}, format="json"
    )
    assert no_reason.status_code == 400 and "reason" in no_reason.json()["fields"]
    fixed = ins_client.patch(
        url,
        {"version": 1, "referring_rm": other_rm.pk, "reason": "Entered under the wrong RM"},
        format="json",
    )
    assert fixed.status_code == 200, fixed.content
    assert fixed.json()["referring_rm"]["id"] == other_rm.pk and fixed.json()["version"] == 2
    stale = ins_client.patch(
        url, {"version": 1, "policy_details": "x", "reason": "r"}, format="json"
    )
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    same = ins_client.patch(
        url, {"version": 2, "referring_rm": other_rm.pk, "reason": "r"}, format="json"
    )
    assert same.status_code == 400
    event = InsuranceClientEvent.objects.get(event_type="RM_ATTRIBUTION_CORRECTED")
    assert event.changes["reason"] == "Entered under the wrong RM"
    assert event.changes["fields"]["referring_rm"] == {
        "old": {"id": rm.pk, "name": "Anil RM"},
        "new": {"id": other_rm.pk, "name": "Sunita RM"},
    }
    history = ins_client.get(f"{CLIENTS}{created['client']['id']}/history/").json()
    assert [h["event_type"] for h in history] == [
        "CREATED",
        "BUSINESS_RECEIVED",
        "RM_ATTRIBUTION_CORRECTED",
    ]
    details = ins_client.patch(
        url, {"version": 2, "policy_details": "Quote received", "reason": "Update"}, format="json"
    )
    assert details.status_code == 200
    assert InsuranceClientEvent.objects.filter(event_type="BUSINESS_RECEIPT_UPDATED").exists()


def test_business_receipts_are_never_deleted(ins_client, rm, frozen_today):
    ins_client.post(
        RECEIPTS,
        {"new_client": _new_client(), "referring_rm": rm.pk, "received_on": "2026-11-01"},
        format="json",
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceBusinessReceipt.objects.all().delete()
    assert ins_client.delete(f"{RECEIPTS}1/").status_code in (404, 405)


def test_only_insurance_access_sees_or_onboards_rm_business(
    make_member, client_for, make_business, rm
):
    txn = make_business()
    admin = client_for(make_member("plain.admin.rm@example.com", held=(roles.ADMIN,)))
    assert admin.get(QUEUE).status_code == 403
    assert (
        admin.post(
            RECEIPTS, {"source_transaction": txn.pk, "new_client": _new_client()}, format="json"
        ).status_code
        == 403
    )
    rm_client = client_for(rm.user)  # the RM alone (no Insurance role) cannot onboard
    assert rm_client.get(QUEUE).status_code == 403
    assert not InsuranceBusinessReceipt.objects.exists()


def test_received_date_boundary_uses_ist_today(ins_client, rm, frozen_today):
    today = ins_client.post(
        RECEIPTS,
        {
            "new_client": _new_client(),
            "referring_rm": rm.pk,
            "received_on": frozen_today.isoformat(),
        },
        format="json",
    )
    assert today.status_code == 201
    tomorrow = (frozen_today + timedelta(days=1)).isoformat()
    refused = ins_client.post(
        RECEIPTS,
        {"client": today.json()["client"]["id"], "referring_rm": rm.pk, "received_on": tomorrow},
        format="json",
    )
    assert refused.status_code == 400
