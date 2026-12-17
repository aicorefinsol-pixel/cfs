# ruff: noqa: F811, F401
"""Policy service rules: creation input validation, scope (out-of-scope = missing), editable
fields, renewal date rules, lifecycle action names, renewal decisions and the renewal status shown
for a policy. Service functions are called directly where the API serializer would refuse the
input before the rule is reached."""

from datetime import date, timedelta
from unittest import mock

import pytest
from django.db import IntegrityError

from apps.core.errors import FieldValidationError
from apps.insurance import client_policy_services as cps
from apps.insurance import renewal_services as rs
from apps.insurance.errors import (
    InsuranceAccessDenied,
    InsurancePolicyNotFound,
    InsuranceStateConflict,
    PolicyNumberInUse,
)
from apps.insurance.models import (
    InsurancePolicy,
    InsurancePolicyEvent,
    InsurancePolicyTerm,
    RenewalCase,
)

from .cov_a_support import (  # noqa: F401
    TODAY,
    at,
    frozen_today,
    make_mgr_client,
    make_mgr_policy,
    mgr_company,
    outsider,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def pdata(mgr_company, options, make_mgr_client):
    client = make_mgr_client()

    def _data(**overrides):
        body = {
            "client": client["id"],
            "company": mgr_company["id"],
            "insurance_type": options["health"].pk,
            "policy_number": "SH/2026/0001",
            "premium_amount": "24,000",
            "premium_frequency": "ANNUAL",
            "renewal_date": date(
                2026, 12, 31
            ),  # Dec 2026: a new recurring policy needs its contractual date
            "start_date": date(2026, 1, 1),
            "expiry_date": date(2026, 12, 31),
        }
        body.update(overrides)
        return body

    _data.client = client
    return _data


def _refused(actor, data):
    with pytest.raises(FieldValidationError) as exc:
        cps.create_policy(actor=actor, data=data)
    assert not InsurancePolicy.objects.exists()
    return exc.value.fields


def test_creating_a_policy_requires_insurance_access(outsider, ins_manager, pdata):
    with pytest.raises(InsuranceAccessDenied):
        cps.create_policy(actor=outsider, data=pdata())
    assert not InsurancePolicy.objects.exists()
    assert cps.create_policy(actor=ins_manager, data=pdata()).current_term is not None


@pytest.mark.parametrize(
    ("override", "field", "message"),
    [
        ({"policy_number": ""}, "policy_number", "Policy number is required."),
        ({"policy_number": None}, "policy_number", "Policy number is required."),
        ({"policy_number": "P" * 101}, "policy_number", "At most 100 characters."),
        ({"premium_amount": None}, "premium_amount", None),
        ({"premium_frequency": "DAILY"}, "premium_frequency", "Choose a premium frequency."),
        ({"start_date": None}, "start_date", "Enter the start date."),
        ({"expiry_date": "2026-12-31"}, "expiry_date", "Enter the expiry date."),
        (
            {"expiry_date": date(2025, 12, 31)},
            "expiry_date",
            "The expiry date cannot be before the start date.",
        ),
        ({"company": "abc"}, "company", "Choose an active insurer."),
        ({"company": 999999}, "company", "Choose an active insurer."),
        ({"insurance_type": "abc"}, "insurance_type", "Choose an insurance type."),
        ({"insurance_type": 999999}, "insurance_type", "Choose an insurance type."),
        ({"client": "abc"}, "client", "Choose a client."),
        ({"client": None}, "client", "Choose a client."),
        ({"client": 999999}, "client", "Client not found."),
    ],
)
def test_policy_creation_input_is_validated(ins_manager, pdata, override, field, message):
    fields = _refused(ins_manager, pdata(**override))
    assert field in fields
    if message is not None:
        assert fields[field] == [message]


def test_missing_start_and_expiry_are_both_reported(ins_manager, pdata):
    fields = _refused(ins_manager, pdata(start_date=None, expiry_date=None))
    assert fields == {
        "start_date": ["Enter the start date."],
        "expiry_date": ["Enter the expiry date."],
    }


def test_another_insurance_users_client_cannot_receive_a_policy(ins_user, pdata):
    # the client belongs to the manager: for ordinary user it is the same as a missing client
    fields = _refused(ins_user, pdata())
    assert fields == {"client": ["Client not found."]}


def test_losing_the_policy_number_race_answers_a_conflict_and_saves_no_policy(ins_manager, pdata):
    with mock.patch.object(InsurancePolicy, "save", side_effect=IntegrityError("dup")):
        with pytest.raises(PolicyNumberInUse) as exc:
            cps.create_policy(actor=ins_manager, data=pdata())
    assert exc.value.fields == {
        "policy_number": ["This policy number is already used by another policy."]
    }
    assert not InsurancePolicy.objects.exists()
    assert not InsurancePolicyTerm.objects.exists()


# --- editing, scope, lifecycle actions --------------------------------------------------------


@pytest.fixture
def policy(ins_manager, pdata, frozen_today):
    return cps.create_policy(actor=ins_manager, data=pdata())


def test_update_policy_changes_only_the_editable_fields(ins_manager, policy):
    for field in ("policy_number", "company", "client", "premium_amount"):
        with pytest.raises(FieldValidationError) as exc:
            cps.update_policy(
                actor=ins_manager,
                policy_id=policy.pk,
                version=policy.version,
                data={field: "x"},
            )
        assert exc.value.fields == {field: ["This field cannot be changed."]}
    changed = cps.update_policy(
        actor=ins_manager,
        policy_id=policy.pk,
        version=policy.version,
        data={"portal_name": "Customer portal"},
    )
    assert changed.portal_name == "Customer portal" and changed.version == policy.version + 1


def test_an_out_of_scope_policy_is_not_found_exactly_like_a_missing_one(
    ins_manager, ins_user, policy
):
    with pytest.raises(InsurancePolicyNotFound) as foreign:
        cps.update_policy(
            actor=ins_user, policy_id=policy.pk, version=1, data={"portal_name": "hijack"}
        )
    with pytest.raises(InsurancePolicyNotFound) as missing:
        cps.update_policy(actor=ins_user, policy_id=999999, version=1, data={"portal_name": "x"})
    assert str(foreign.value) == str(missing.value)
    policy.refresh_from_db()
    assert policy.portal_name == ""
    # the responsible manager reaches it
    assert cps.update_policy(
        actor=ins_manager, policy_id=policy.pk, version=1, data={"portal_name": "ok"}
    )


def test_policy_action_rejects_an_unknown_action(ins_manager, policy):
    for bad in ("delete", "", None, "CANCEL"):
        with pytest.raises(FieldValidationError) as exc:
            cps.policy_action(
                actor=ins_manager, policy_id=policy.pk, version=policy.version, action=bad
            )
        assert exc.value.fields == {"action": ["Unknown action."]}
    policy.refresh_from_db()
    assert policy.status == InsurancePolicy.Status.ACTIVE


# --- renewal -----------------------------------------------------------------------------------


def _renewal(**overrides):
    body = {
        "policy_number": "SH/2026/0001",
        "premium_amount": "26,000",
        "premium_frequency": "ANNUAL",
        "start_date": date(2027, 1, 1),
        "expiry_date": date(2027, 12, 31),
    }
    body.update(overrides)
    return body


def test_renewed_on_accepts_iso_text_and_refuses_bad_ones(ins_manager, policy):
    version = policy.version
    for bad, message in (
        ("2026-13-45", "Use the format YYYY-MM-DD."),
        ("tomorrow", "Use the format YYYY-MM-DD."),
        ("2026-11-11", "Cannot be in the future."),  # TODAY is 10 Nov 2026
        ("2025-12-31", "Cannot be before the expiring term's start date."),
    ):
        with pytest.raises(FieldValidationError) as exc:
            cps.renew_policy(
                actor=ins_manager,
                policy_id=policy.pk,
                version=version,
                data=_renewal(renewed_on=bad),
            )
        assert exc.value.fields == {"renewed_on": [message]}, bad
    assert policy.terms.count() == 1

    renewed = cps.renew_policy(
        actor=ins_manager,
        policy_id=policy.pk,
        version=version,
        data=_renewal(renewed_on=" 2026-11-05 "),
    )
    assert renewed.current_term.sequence == 2
    assert renewed.current_term.renewed_on == date(2026, 11, 5)


def test_a_policy_without_a_current_term_cannot_be_renewed(ins_manager, policy):
    InsurancePolicy.objects.filter(pk=policy.pk).update(current_term=None)
    with pytest.raises(InsuranceStateConflict) as exc:
        cps.renew_policy(
            actor=ins_manager, policy_id=policy.pk, version=policy.version, data=_renewal()
        )
    assert "no current term" in str(exc.value)
    assert policy.terms.count() == 1


# --- renewal decisions and renewal status ------------------------------------------------------


def test_renewal_decision_input_is_validated_before_anything_changes(ins_manager, policy):
    cases = (
        ("maybe", "Because", "decision", "Unknown renewal decision."),
        ("decline", None, "reason", "Enter the reason."),
        ("decline", "   ", "reason", "Enter the reason."),
        ("decline", "r" * 1001, "reason", f"At most {cps.MAX_REASON} characters."),
    )
    for decision, reason, field, message in cases:
        with pytest.raises(FieldValidationError) as exc:
            cps.record_renewal_decision(
                actor=ins_manager,
                policy_id=policy.pk,
                version=policy.version,
                decision=decision,
                reason=reason,
            )
        assert exc.value.fields == {field: [message]}
    assert not InsurancePolicyEvent.objects.filter(event_type="RENEWAL_DECLINED").exists()
    assert not RenewalCase.objects.exists()


def test_renewal_status_of_an_unannotated_policy_follows_its_case(
    ins_manager,
    make_mgr_client,
    make_mgr_policy,
    frozen_today,
):
    client = make_mgr_client(name="Due Soon", mobile="91111 22222")
    due = make_mgr_policy(
        client,
        policy_number="DUE-1",
        start_date="2025-12-01",
        expiry_date=(TODAY + timedelta(days=20)).isoformat(),
        responsible_employee=ins_manager.employee.pk,
    )
    far = make_mgr_policy(
        client,
        policy_number="FAR-1",
        start_date="2026-11-01",
        expiry_date="2027-10-31",
        responsible_employee=ins_manager.employee.pk,
    )
    rs.run_renewal_schedule(at(TODAY))
    # Plain model instances carry none of the list annotations: the status is derived from the
    # term's renewal case, or from its expiry date when there is no case.
    due_policy = InsurancePolicy.objects.select_related("current_term").get(pk=due["id"])
    case = RenewalCase.objects.get(term=due_policy.current_term)
    assert not hasattr(due_policy, "renewal_case_status")
    assert cps.renewal_status(due_policy, TODAY) == case.status
    far_policy = InsurancePolicy.objects.select_related("current_term").get(pk=far["id"])
    assert not RenewalCase.objects.filter(term=far_policy.current_term).exists()
    assert cps.renewal_status(far_policy, TODAY) == "NOT_DUE"
    # a decline recorded before renewal cases existed (event only, no case) shows as DECLINED
    InsurancePolicyEvent.objects.create(
        policy=far_policy,
        term=far_policy.current_term,
        event_type=cps.RENEWAL_DECLINED,
        actor=ins_manager,
        changes={"reason": "Moved to another insurer"},
    )
    assert cps.renewal_status(far_policy, TODAY) == "DECLINED"
    # ... and the same answer comes from the list annotations
    listed = cps.with_renewal_decision(InsurancePolicy.objects.filter(pk=far["id"])).get()
    assert cps.renewal_status(listed, TODAY) == "DECLINED"


def test_update_policy_portal_address_and_hand_over_are_separate_edits(
    ins_manager, ins_user, policy
):
    with pytest.raises(FieldValidationError) as exc:
        cps.update_policy(
            actor=ins_manager,
            policy_id=policy.pk,
            version=policy.version,
            data={"portal_url": "http://insecure.example.com"},
        )
    assert "portal_url" in exc.value.fields
    with_url = cps.update_policy(
        actor=ins_manager,
        policy_id=policy.pk,
        version=policy.version,
        data={"portal_url": "https://portal.example.com/login"},
    )
    assert with_url.portal_url == "https://portal.example.com/login"
    with pytest.raises(FieldValidationError) as unchanged:
        cps.update_policy(
            actor=ins_manager,
            policy_id=policy.pk,
            version=with_url.version,
            data={"portal_url": "https://portal.example.com/login"},
        )
    assert unchanged.value.fields == {"non_field_errors": ["Nothing was changed."]}
    # only the manager hands a policy over; an ordinary user may not take it for themselves
    handed = cps.update_policy(
        actor=ins_manager,
        policy_id=policy.pk,
        version=with_url.version,
        data={"responsible_employee": ins_user.employee.pk},
    )
    assert handed.responsible_employee == ins_user.employee
