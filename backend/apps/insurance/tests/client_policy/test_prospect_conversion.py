"""Prospect -> client conversion: only after the policy is issued, one time, attributed."""

from datetime import date

import pytest
from django.db import transaction

from apps.insurance.models import (
    InsuranceClient,
    InsurancePolicy,
    Prospect,
    ProspectConversion,
    ProspectEvent,
)
from apps.sourcing.models import SourcingCredit

from .support import PROSPECTS

pytestmark = pytest.mark.django_db


@pytest.fixture
def issued(company):
    def _body(prospect, **policy_over):
        policy = {
            "company": company["id"],
            "policy_number": "TL/2026/0042",
            "premium_amount": "42,000",
            "premium_frequency": "ANNUAL",
            "sum_insured": "1,00,00,000",
            "start_date": "2026-11-01",
            "expiry_date": "2027-10-31",
            "renewal_date": "2027-10-15",
            "policy_issued_on": "2026-11-02",
        }
        policy.update(policy_over)
        return {
            "version": prospect["version"],
            "confirm_policy_issued": True,
            "client": {"mobile": "98290 11122", "email": "k@example.com"},
            "policy": policy,
        }

    return _body


def _convert(api, prospect, body):
    return api.post(f"{PROSPECTS}{prospect['id']}/convert/", body, format="json")


def test_conversion_creates_client_policy_and_record_atomically(
    ins_client, make_prospect, issued, frozen_today, ins_employee
):
    prospect = make_prospect()
    response = _convert(ins_client, prospect, issued(prospect))
    assert response.status_code == 201, response.content
    conv = ProspectConversion.objects.get()
    assert conv.prospect_id == prospect["id"]
    assert conv.client.source_prospect_id == prospect["id"]
    assert conv.policy.client_id == conv.client_id
    assert conv.policy_number == "TL/2026/0042"
    assert conv.first_year_premium == 42000
    assert conv.converted_by.employee == ins_employee
    assert conv.policy_issued_on == date(2026, 11, 2)
    assert Prospect.objects.get(pk=prospect["id"]).status == "CONVERTED"
    # the history shows the status change that the conversion caused
    assert ProspectEvent.objects.filter(prospect_id=prospect["id"], new_status="CONVERTED").exists()
    assert conv.term.renewal_date == date(2027, 10, 15)


def test_a_policy_that_is_not_issued_does_not_convert(
    ins_client, make_prospect, issued, frozen_today
):
    prospect = make_prospect()
    body = issued(prospect)
    body["confirm_policy_issued"] = False
    assert _convert(ins_client, prospect, body).status_code == 400
    assert not ProspectConversion.objects.exists()
    assert not InsuranceClient.objects.exists()


def test_an_issue_date_in_the_future_is_refused(ins_client, make_prospect, issued, frozen_today):
    prospect = make_prospect()
    response = _convert(ins_client, prospect, issued(prospect, policy_issued_on="2027-01-01"))
    assert response.status_code == 400
    assert not ProspectConversion.objects.exists()


def test_a_second_conversion_is_blocked(ins_client, make_prospect, issued, frozen_today):
    prospect = make_prospect()
    assert _convert(ins_client, prospect, issued(prospect)).status_code == 201
    fresh = ins_client.get(f"{PROSPECTS}{prospect['id']}/").json()
    again = _convert(ins_client, fresh, issued(fresh, policy_number="TL/2026/0043"))
    assert again.status_code == 409
    assert ProspectConversion.objects.count() == 1 and InsurancePolicy.objects.count() == 1


def test_a_failed_conversion_leaves_nothing_behind(ins_client, make_prospect, issued, frozen_today):
    prospect = make_prospect()
    bad = issued(prospect, expiry_date="2026-10-01")  # before the start date
    assert _convert(ins_client, prospect, bad).status_code == 400
    assert not (
        ProspectConversion.objects.exists()
        or InsuranceClient.objects.exists()
        or InsurancePolicy.objects.exists()
    )
    assert Prospect.objects.get(pk=prospect["id"]).status == "NEW"


def test_a_stale_version_conflicts(ins_client, make_prospect, issued, frozen_today):
    prospect = make_prospect()
    body = issued(prospect)
    body["version"] = 77
    assert _convert(ins_client, prospect, body).status_code == 409


def test_another_users_prospect_is_a_404(ins_client, ins_client_two, make_prospect, issued):
    prospect = make_prospect()
    assert _convert(ins_client_two, prospect, issued(prospect)).status_code == 404


def test_unknown_fields_are_rejected(ins_client, make_prospect, issued, frozen_today):
    prospect = make_prospect()
    body = issued(prospect)
    body["source_employee"] = 1
    assert _convert(ins_client, prospect, body).status_code == 400


def test_the_status_of_a_converted_prospect_is_locked(
    ins_client, make_prospect, issued, frozen_today
):
    prospect = make_prospect()
    _convert(ins_client, prospect, issued(prospect))
    fresh = ins_client.get(f"{PROSPECTS}{prospect['id']}/").json()
    response = ins_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": fresh["version"], "status": "LOST"},
        format="json",
    )
    assert response.status_code == 400
    assert fresh["is_converted"] is True and fresh["conversion"]["source_employee"]


def test_a_manual_converted_label_is_not_a_verified_conversion(ins_client, converted_prospect):
    prospect = converted_prospect()
    assert prospect["status"] == "CONVERTED" and prospect["is_converted"] is False
    assert not ProspectConversion.objects.exists()


def test_the_source_employee_is_the_creator_and_gets_the_credit_for_a_direct_prospect(
    ins_client, make_prospect, issued, frozen_today, ins_employee
):
    prospect = make_prospect()
    assert prospect["source_employee"]["id"] == ins_employee.pk
    _convert(ins_client, prospect, issued(prospect))
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == ins_employee.pk and credit.amount == 42000
    assert str(credit.quarter_start) == "2026-10-01"


def test_conversion_is_idempotent_for_credit(ins_client, make_prospect, issued, frozen_today):
    from apps.sourcing import credit_services

    prospect = make_prospect()
    _convert(ins_client, prospect, issued(prospect))
    conv = ProspectConversion.objects.get()
    with transaction.atomic():
        credit_services.credit_insurance_issued(conversion=conv, actor=conv.converted_by)
    assert SourcingCredit.objects.count() == 1


def test_the_prospect_source_cannot_be_changed_in_the_database(
    ins_client, make_prospect, ins_user_two
):
    prospect = make_prospect()
    with pytest.raises(Exception, match="source employee"), transaction.atomic():
        Prospect.objects.filter(pk=prospect["id"]).update(source_employee=ins_user_two.employee)
