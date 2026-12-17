"""LoanClient regression (Dec 2026 RM scope): the Loan client workflow is unchanged and stays a
separate, department-owned record - never a CRM Client."""

from datetime import date

import pytest
from django.utils import timezone

from apps.clients.models import Client
from apps.org.models import Department
from apps.sourcing import client_services
from apps.sourcing.models import LoanClient, LoanClientEvent, SourcedProspect, SourcingEvidence

from .test_workflow import people  # noqa: F401

pytestmark = pytest.mark.django_db


def _loan(people, admin_user, name="Meera Kapoor", mobile="9829011122"):
    return SourcedProspect.objects.create(
        product="LOAN",
        name=name,
        name_key=name.casefold(),
        mobile=mobile,
        processing_department=Department.objects.get(code="LOAN"),
        processing_employee=people["loan"].employee,
        source_employee=people["rm"].employee,
        created_by=people["rm"],
        workflow="STANDARD",
        status="IN_PROGRESS",
    )


def _evidence(p, ref, amount="2500000"):
    return SourcingEvidence.objects.create(
        prospect=p,
        product="LOAN",
        reference=ref,
        event_date=date(2026, 12, 10),
        amount=amount,
        proof_ref="proof",
        submitted_by=p.created_by,
        auto_verified_at=timezone.now(),
    )


def test_no_loan_client_exists_before_verified_disbursement(people, admin_user):
    _loan(people, admin_user)
    assert LoanClient.objects.count() == 0 and Client.objects.count() == 0


def test_new_loan_client_is_owned_by_the_loan_employee_and_is_not_a_crm_client(people, admin_user):
    p = _loan(people, admin_user)
    out = client_services._loan_client(people["rm"], p, _evidence(p, "LN-1"))
    lc = LoanClient.objects.get()
    assert out["linked"] is False and out["type"] == "loan"
    assert lc.owner_id == people["loan"].employee.pk  # Loan employee owns it
    assert lc.source_employee_id == people["rm"].employee.pk  # the source is shown separately
    assert lc.prospect_id == p.pk and lc.client_code.startswith("LN-")
    assert Client.objects.count() == 0  # CRM Client and LoanClient stay distinct


def test_repeat_disbursement_links_the_existing_person_and_never_copies_it(people, admin_user):
    first = _loan(people, admin_user)
    client_services._loan_client(people["rm"], first, _evidence(first, "LN-1"))
    SourcedProspect.objects.filter(pk=first.pk).update(status="COMPLETED")  # the first loan is done
    second = _loan(people, admin_user)  # same mobile: same person
    out = client_services._loan_client(people["rm"], second, _evidence(second, "LN-2", "900000"))
    assert out["linked"] is True
    assert LoanClient.objects.count() == 1
    second.refresh_from_db()
    assert second.loan_client_id == LoanClient.objects.get().pk
    actions = list(LoanClientEvent.objects.order_by("id").values_list("action", flat=True))
    assert actions == ["created", "loan_linked"]


def test_a_closed_loan_client_is_reactivated_by_a_new_disbursement(people, admin_user):
    p = _loan(people, admin_user)
    client_services._loan_client(people["rm"], p, _evidence(p, "LN-1"))
    SourcedProspect.objects.filter(pk=p.pk).update(status="COMPLETED")
    LoanClient.objects.update(status="CLOSED")
    q = _loan(people, admin_user)
    client_services._loan_client(people["rm"], q, _evidence(q, "LN-3"))
    assert LoanClient.objects.get().status == "ACTIVE"
    assert "reactivated" in LoanClientEvent.objects.values_list("action", flat=True)


def test_a_reversal_reopens_the_lead_but_keeps_the_loan_client_record(people, admin_user):
    from apps.sourcing import credit_services

    p = _loan(people, admin_user)
    client_services._loan_client(people["rm"], p, _evidence(p, "LN-1"))
    credit_services._reopen_without_credit(p, actor=admin_user, reason="Cheque bounced")
    p.refresh_from_db()
    assert p.status == "IN_PROGRESS"
    assert LoanClient.objects.count() == 1 and Client.objects.count() == 0


def test_no_processing_employee_fails_safely_and_creates_nothing(people, admin_user):
    from apps.sourcing.errors import SourcingConflict

    p = _loan(people, admin_user)
    SourcedProspect.objects.filter(pk=p.pk).update(processing_employee=None)
    p.refresh_from_db()
    with pytest.raises(SourcingConflict):
        client_services._loan_client(people["rm"], p, _evidence(p, "LN-9"))
    assert LoanClient.objects.count() == 0 and LoanClientEvent.objects.count() == 0
    p.refresh_from_db()
    assert p.loan_client_id is None


def test_a_repeat_customer_without_a_processing_employee_still_links_the_existing_record(
    people, admin_user
):
    first = _loan(people, admin_user)
    client_services._loan_client(people["rm"], first, _evidence(first, "LN-1"))
    SourcedProspect.objects.filter(pk=first.pk).update(status="COMPLETED")
    second = _loan(people, admin_user)
    SourcedProspect.objects.filter(pk=second.pk).update(processing_employee=None)
    second.refresh_from_db()
    out = client_services._loan_client(people["rm"], second, _evidence(second, "LN-2"))
    assert out["linked"] is True and LoanClient.objects.count() == 1
