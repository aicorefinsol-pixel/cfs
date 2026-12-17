"""String representations of Insurance models (unsaved instances; no database rows needed)."""

from datetime import UTC, datetime

from apps.insurance import models, perms


def test_permission_code_constant():
    assert perms.ACCESS_PROSPECTS == "insurance.access_prospects"


def test_option_and_prospect_strings():
    option = models.InsuranceOption(kind=models.OptionKind.INSURANCE_TYPE, code="LIFE")
    assert str(option) == f"{models.OptionKind.INSURANCE_TYPE}:LIFE"

    prospect = models.Prospect(pk=42)
    assert str(prospect) == prospect.serial == models.format_serial(42)


def test_prospect_event_contact_and_followup_strings():
    prospect = models.Prospect(pk=7)
    serial = models.format_serial(7)

    event = models.ProspectEvent(prospect=prospect, kind=models.EventKind.CREATED)
    assert str(event) == f"{serial} CREATED"

    when = datetime(2026, 11, 3, 10, 30, tzinfo=UTC)
    contact = models.InsuranceContact(prospect=prospect, mode="CALL", contacted_at=when)
    assert str(contact) == f"{serial} CALL {when}"

    followup = models.InsuranceFollowUp(pk=9, prospect=prospect, status="OPEN")
    assert str(followup) == f"{serial} follow-up #9 (OPEN)"


def test_security_approval_string():
    row = models.InsuranceSecurityApproval(
        pk=5,
        action=models.InsuranceSecurityApproval.Action.GRANT_ROLE,
        status=models.InsuranceSecurityApproval.Status.PENDING,
    )
    assert str(row) == "GRANT_ROLE - PENDING (approval #5)"


def test_company_and_client_strings_use_the_name():
    assert str(models.InsuranceCompany(name="Acme Assurance")) == "Acme Assurance"
    assert str(models.InsuranceClient(name="Asha Rao")) == "Asha Rao"


def test_client_event_call_and_policy_strings():
    assert str(models.InsuranceClientEvent(pk=3, event_type="CREATED")) == "CREATED #3"
    assert str(models.InsuranceClientCall(pk=4, client_id=12)) == "Call 4 with insurance client 12"
    assert str(models.InsurancePolicy(pk=8)) == "Policy 8"
    assert str(models.InsurancePolicyTerm(policy_id=8, sequence=2)) == "Policy 8 term 2"
    assert str(models.InsurancePolicyEvent(pk=6, event_type="ISSUED")) == "ISSUED #6"
    assert str(models.InsuranceBusinessReceipt(pk=11)) == "Business receipt 11"


def test_renewal_strings():
    assert str(models.RenewalCase(pk=13)) == "Renewal case 13"
    assert str(models.RenewalCaseEvent(pk=14, event_type="OPENED")) == "OPENED #14"
    assert str(models.RenewalFollowUp(pk=15)) == "Renewal follow-up 15"
    assert str(models.RenewalReminder(milestone=30, term_id=16)) == "Reminder 30d term 16"


def test_followup_is_overdue_only_when_pending_and_past_due():
    from datetime import timedelta

    from django.utils import timezone

    pending = models.InsuranceFollowUp.Status.PENDING
    past = timezone.now() - timedelta(hours=1)
    future = timezone.now() + timedelta(hours=1)

    assert models.InsuranceFollowUp(status=pending, scheduled_at=past).is_overdue is True
    assert models.InsuranceFollowUp(status=pending, scheduled_at=future).is_overdue is False
    done = models.InsuranceFollowUp.Status.COMPLETED
    assert models.InsuranceFollowUp(status=done, scheduled_at=past).is_overdue is False
