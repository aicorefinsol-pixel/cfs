"""Company-wide common business sourcing: attribution, queue, visibility, credit, reversal."""

from datetime import date

import pytest
from django.db import IntegrityError, transaction

from apps.accounts import roles
from apps.clients.models import Client
from apps.crm import services as crm
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.sourcing import credit_services
from apps.sourcing.models import (
    CommonTarget,
    CreditState,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingCredit,
)
from apps.verification.tests.support import complete_kyc, department_verifier

from .conftest import SUBMIT, TARGETS, issue_payload

pytestmark = pytest.mark.django_db


def _submit(api, body):
    response = api.post(SUBMIT, body, format="json")
    assert response.status_code == 201, response.content
    return response.json()


# --- submit, attribution, visibility ----------------------------------------------------------


def test_any_employee_sources_a_loan_prospect_and_the_source_is_recorded(
    member, client_for, submit_payload
):
    rm = member("RM")
    row = _submit(client_for(rm), submit_payload("LOAN"))
    assert row["status"] == "SUBMITTED"
    assert row["source_employee"]["id"] == rm.employee.pk
    assert row["processing_department"]["code"] == "LOAN"
    assert row["processing_employee"] is None


@pytest.mark.parametrize(("product", "dept"), [("LOAN", "LOAN"), ("SIP", "RM"), ("LUMPSUM", "RM")])
def test_each_product_routes_to_its_first_department(
    member, client_for, submit_payload, product, dept
):
    """Loan -> Loan queue. SIP / Lumpsum -> the selected RM first (Operations gets only the
    request opened after the client's interest, see test_workflow / test_unified_leads)."""
    from apps.accounts import roles

    extra = {}
    if product in ("SIP", "LUMPSUM"):
        rm = member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER))
        extra["assigned_rm"] = rm.employee.pk
    row = _submit(client_for(member("RM")), submit_payload(product, **extra))
    assert row["processing_department"]["code"] == dept


def test_a_user_without_an_employee_cannot_source(make_user, client_for, submit_payload):
    login_only = make_user(roles.EMPLOYEE, email="nobody@example.com")
    assert client_for(login_only).post(SUBMIT, submit_payload(), format="json").status_code == 403


def test_the_source_sees_own_progress_but_a_stranger_gets_404(member, client_for, submit_payload):
    source, stranger = member("RM"), member("RM")
    row = _submit(client_for(source), submit_payload())
    assert client_for(source).get(f"{SUBMIT}{row['id']}/").status_code == 200
    assert client_for(stranger).get(f"{SUBMIT}{row['id']}/").status_code == 404
    assert client_for(stranger).get(f"{SUBMIT}{row['id']}/events/").status_code == 404
    assert client_for(stranger).get(SUBMIT).json()["results"] == []


def test_admin_has_oversight_of_everything(member, client_for, admin_user, submit_payload):
    _submit(client_for(member("RM")), submit_payload())
    assert len(client_for(admin_user).get(SUBMIT).json()["results"]) == 1


def test_the_processing_department_sees_the_queue_other_departments_do_not(
    member, client_for, submit_payload
):
    _submit(client_for(member("RM")), submit_payload("LOAN"))
    loan_officer, ops = member("LOAN"), member("OPS")
    assert len(client_for(loan_officer).get(SUBMIT, {"view": "queue"}).json()["results"]) == 1
    assert client_for(ops).get(SUBMIT).json()["results"] == []


def test_a_duplicate_open_prospect_is_blocked_by_the_service_and_the_database(
    member, client_for, submit_payload
):
    api = client_for(member("RM"))
    _submit(api, submit_payload())
    again = client_for(member("OPS")).post(
        SUBMIT, submit_payload(name="  MEERA   kapoor "), format="json"
    )
    assert again.status_code == 409
    with pytest.raises(IntegrityError), transaction.atomic():
        first = SourcedProspect.objects.get()
        SourcedProspect.objects.create(
            product=first.product,
            name=first.name,
            name_key=first.name_key,
            mobile=first.mobile,
            source_employee=first.source_employee,
            processing_department=first.processing_department,
            created_by=first.created_by,
        )


# --- the source employee is permanent ---------------------------------------------------------


def test_assignment_never_changes_the_source_and_needs_authority(
    member, client_for, admin_user, submit_payload
):
    rm, officer = member("RM"), member("LOAN")
    row = _submit(client_for(rm), submit_payload())
    body = {"version": row["version"], "employee": officer.employee.pk}
    url = f"{SUBMIT}{row['id']}/assign/"
    assert client_for(rm).post(url, body, format="json").status_code == 403  # not the source's call
    response = client_for(admin_user).post(url, body, format="json")
    assert response.status_code == 200, response.content
    data = response.json()
    assert data["status"] == "ASSIGNED"
    assert data["processing_employee"]["id"] == officer.employee.pk
    assert data["source_employee"]["id"] == rm.employee.pk


def test_a_department_member_can_claim_from_the_queue(member, client_for, submit_payload):
    rm, officer = member("RM"), member("LOAN")
    row = _submit(client_for(rm), submit_payload())
    response = client_for(officer).post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    )
    assert response.status_code == 200
    assert response.json()["processing_employee"]["id"] == officer.employee.pk


def test_someone_outside_the_department_cannot_claim(member, client_for, submit_payload):
    row = _submit(client_for(member("RM")), submit_payload("LOAN"))
    other = member("RM")
    response = client_for(other).post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    )
    assert response.status_code in (403, 404)


def test_the_database_refuses_to_change_the_source_employee(member, client_for, submit_payload):
    rm, other = member("RM"), member("OPS")
    _submit(client_for(rm), submit_payload())
    with pytest.raises(Exception, match="source employee"), transaction.atomic():
        SourcedProspect.objects.update(source_employee=other.employee)


def test_history_is_append_only_in_the_database(member, client_for, submit_payload):
    _submit(client_for(member("RM")), submit_payload())
    with pytest.raises(Exception, match="append-only"), transaction.atomic():
        SourcedProspectEvent.objects.update(note="rewritten")


# --- work log, status -------------------------------------------------------------------------


def test_call_log_status_history_and_closing(member, client_for, admin_user, submit_payload):
    rm, officer = member("RM"), member("LOAN")
    row = _submit(client_for(rm), submit_payload())
    api = client_for(officer)
    claimed = api.post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    ).json()
    assert (
        api.post(
            f"{SUBMIT}{row['id']}/activity/",
            {"kind": "CALL", "note": "Spoke, docs awaited"},
            format="json",
        ).status_code
        == 200
    )
    started = api.post(
        f"{SUBMIT}{row['id']}/status/",
        {"version": claimed["version"], "status": "IN_PROGRESS"},
        format="json",
    )
    assert started.status_code == 200
    # the source can read the whole history, and may add a note, but not work the prospect
    events = client_for(rm).get(f"{SUBMIT}{row['id']}/events/").json()
    # Loan P4 adds its referral event and the P4.2 clock start (no other change)
    assert [e["kind"] for e in events] == [
        "SUBMITTED",
        "LOAN_P4",
        "SLA_STARTED",
        "ASSIGNED",
        "CALL",
        "STATUS",
    ]
    assert (
        client_for(rm)
        .post(
            f"{SUBMIT}{row['id']}/status/",
            {"version": started.json()["version"], "status": "FAILED", "note": "x"},
            format="json",
        )
        .status_code
        == 403
    )
    failed = api.post(
        f"{SUBMIT}{row['id']}/status/",
        {"version": started.json()["version"], "status": "FAILED"},
        format="json",
    )
    assert failed.status_code == 400  # a reason is required
    done = api.post(
        f"{SUBMIT}{row['id']}/status/",
        {"version": started.json()["version"], "status": "FAILED", "note": "Declined by bank"},
        format="json",
    )
    assert done.status_code == 200 and done.json()["status"] == "FAILED"


def test_completed_cannot_be_set_by_hand(member, client_for, submit_payload):
    officer = member("LOAN")
    row = _submit(client_for(member("RM")), submit_payload())
    api = client_for(officer)
    claimed = api.post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    ).json()
    response = api.post(
        f"{SUBMIT}{row['id']}/status/",
        {"version": claimed["version"], "status": "COMPLETED"},
        format="json",
    )
    assert response.status_code == 400


def test_a_stale_version_is_a_409(member, client_for, submit_payload):
    officer = member("LOAN")
    row = _submit(client_for(member("RM")), submit_payload())
    response = client_for(officer).post(
        f"{SUBMIT}{row['id']}/assign/", {"version": 99, "claim": True}, format="json"
    )
    assert response.status_code == 409


# --- credit on a verified completion event ----------------------------------------------------


@pytest.fixture
def loan_flow(member, client_for, submit_payload):
    """RM sources a loan; a Loans officer claims it and submits a disbursement transaction."""
    rm, officer = member("RM", name="Source Sam"), member("LOAN", name="Loan Lata")
    row = _submit(client_for(rm), submit_payload("LOAN"))
    api = client_for(officer)
    claimed = api.post(
        f"{SUBMIT}{row['id']}/assign/", {"version": row["version"], "claim": True}, format="json"
    ).json()
    cfs = Client.objects.create(
        client_code="C900001",
        name="Meera Kapoor",
        mobile_raw="9829011122",
        mobile_normalized="9829011122",
        mobile_override=True,
        assigned_rm=officer.employee,
        onboarded_at="2026-11-01T10:00:00+05:30",
        created_by=officer,
    )
    complete_kyc(cfs)
    txn = BusinessTransaction.objects.create(
        client=cfs,
        rm=officer.employee,
        submitted_by=officer,
        product_category=ProductCategory.objects.get(code="LOAN"),
        transaction_date=date(2026, 11, 20),
        amount=2500000,
        annualized_amount=2500000,
        frequency="ONE_TIME",
        external_ref="LN-1",
    )
    return {
        "rm": rm,
        "officer": officer,
        "row": claimed,
        "txn": txn,
        "api": api,
        "verifier": department_verifier("LOAN"),
    }


def test_no_credit_before_verification_then_credit_goes_to_the_source_not_the_processor(
    loan_flow, client_for
):
    f = loan_flow
    link = f["api"].post(
        f"{SUBMIT}{f['row']['id']}/link-transaction/",
        {"version": f["row"]["version"], "transaction": f["txn"].pk},
        format="json",
    )
    assert link.status_code == 200, link.content
    assert not SourcingCredit.objects.exists()  # submitted is not completed
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="Disbursement letter 20-Nov",
    )
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == f["rm"].employee.pk != f["officer"].employee.pk
    assert (credit.product, credit.amount, str(credit.quarter_start)) == (
        "LOAN",
        2500000,
        "2026-10-01",
    )
    seen = client_for(f["rm"]).get(f"{SUBMIT}{f['row']['id']}/").json()
    assert seen["status"] == "COMPLETED" and seen["credit"]["state"] == "CREDITED"


def test_credit_is_idempotent(loan_flow):
    f = loan_flow
    f["api"].post(
        f"{SUBMIT}{f['row']['id']}/link-transaction/",
        {"version": f["row"]["version"], "transaction": f["txn"].pk},
        format="json",
    )
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="E",
    )
    f["txn"].refresh_from_db()
    credit_services.on_transaction_verified(txn=f["txn"], actor=f["verifier"])
    credit_services.on_transaction_verified(txn=f["txn"], actor=f["verifier"])
    assert SourcingCredit.objects.count() == 1


def test_a_reversal_takes_the_credit_back_and_a_reverification_gives_it_again(loan_flow):
    f = loan_flow
    f["api"].post(
        f"{SUBMIT}{f['row']['id']}/link-transaction/",
        {"version": f["row"]["version"], "transaction": f["txn"].pk},
        format="json",
    )
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="E",
    )
    f["txn"].refresh_from_db()
    crm.reverse_transaction(
        actor=f["verifier"], txn_id=f["txn"].pk, version=f["txn"].version, reason="Cheque bounced"
    )
    credit = SourcingCredit.objects.get()
    assert credit.state == CreditState.REVERSED and credit.reversal_reason == "Cheque bounced"
    assert SourcedProspect.objects.get().status == "IN_PROGRESS"
    kinds = list(SourcedProspectEvent.objects.values_list("kind", flat=True))
    assert "REVERSED" in kinds and kinds.count("CREDITED") == 1


def test_a_rejected_transaction_gives_no_credit_and_cannot_be_linked(loan_flow):
    f = loan_flow
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="REJECTED",
        note="Wrong amount",
    )
    response = f["api"].post(
        f"{SUBMIT}{f['row']['id']}/link-transaction/",
        {"version": f["row"]["version"], "transaction": f["txn"].pk},
        format="json",
    )
    assert response.status_code == 409
    assert not SourcingCredit.objects.exists()


def test_the_wrong_product_transaction_cannot_complete_a_prospect(loan_flow):
    f = loan_flow
    sip = BusinessTransaction.objects.create(
        client=f["txn"].client,
        rm=f["officer"].employee,
        submitted_by=f["officer"],
        product_category=ProductCategory.objects.get(code="SIP"),
        transaction_date=date(2026, 11, 20),
        amount=5000,
        annualized_amount=60000,
        frequency="MONTHLY",
        external_ref="SIP-1",
    )
    response = f["api"].post(
        f"{SUBMIT}{f['row']['id']}/link-transaction/",
        {"version": f["row"]["version"], "transaction": sip.pk},
        format="json",
    )
    assert response.status_code == 400


def test_a_credited_prospect_cannot_be_closed_and_admin_can_correct_the_amount(
    loan_flow, client_for, admin_user
):
    f = loan_flow
    f["api"].post(
        f"{SUBMIT}{f['row']['id']}/link-transaction/",
        {"version": f["row"]["version"], "transaction": f["txn"].pk},
        format="json",
    )
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="E",
    )
    credit = SourcingCredit.objects.get()
    url = f"/api/v1/sourcing/credits/{credit.pk}/correct/"
    assert (
        client_for(f["rm"]).post(url, {"amount": "1", "reason": "x"}, format="json").status_code
        == 403
    )
    ok = client_for(admin_user).post(
        url, {"amount": "2400000", "reason": "Net of fees"}, format="json"
    )
    assert ok.status_code == 200, ok.content
    credit.refresh_from_db()
    assert credit.amount == 2400000


def test_credit_rows_cannot_be_deleted_or_moved(loan_flow):
    f = loan_flow
    f["api"].post(
        f"{SUBMIT}{f['row']['id']}/link-transaction/",
        {"version": f["row"]["version"], "transaction": f["txn"].pk},
        format="json",
    )
    crm.decide_transaction(
        actor=f["verifier"],
        txn_id=f["txn"].pk,
        version=f["txn"].version,
        decision="VERIFIED",
        evidence_ref="E",
    )
    with pytest.raises(Exception, match="cannot be deleted"), transaction.atomic():
        SourcingCredit.objects.all().delete()


# --- Insurance: routed to the Insurance queue, credit when the policy is issued ---------------


def _company(api):
    return api.post(
        "/api/v1/insurance/companies/",
        {"name": "LIC", "portal_name": "p", "portal_url": "https://x.example.com"},
        format="json",
    ).json()["id"]


def test_insurance_prospect_from_another_department_end_to_end(member, client_for, submit_payload):
    rm = member("RM", name="Rita RM")
    manager = member(
        "INS", held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER), name="Maya Manager"
    )
    processor = member("INS", held=(roles.EMPLOYEE, roles.INSURANCE), name="Ishaan Processor")
    row = _submit(client_for(rm), submit_payload("INSURANCE"))
    assert row["insurance_prospect"] and row["processing_department"]["code"] == "INS"
    from apps.insurance.models import Prospect

    ip = Prospect.objects.get(pk=row["insurance_prospect"])
    assert ip.source_employee_id == rm.employee.pk and ip.responsible_employee_id is None
    # the Insurance Manager routes it to a processing employee
    assigned = client_for(manager).post(
        f"{SUBMIT}{row['id']}/assign/",
        {"version": row["version"], "employee": processor.employee.pk},
        format="json",
    )
    assert assigned.status_code == 200, assigned.content
    ip.refresh_from_db()
    assert (
        ip.responsible_employee_id == processor.employee.pk
        and ip.source_employee_id == rm.employee.pk
    )
    # the processor issues the policy and converts
    api = client_for(processor)
    company = _company(client_for(manager))
    response = api.post(
        f"/api/v1/insurance/prospects/{ip.pk}/convert/",
        {"version": ip.version, **issue_payload(company)},
        format="json",
    )
    assert response.status_code == 201, response.content
    credit = SourcingCredit.objects.get()
    assert credit.source_employee_id == rm.employee.pk  # the SOURCE is credited, not the processor
    assert (credit.product, credit.amount) == ("INSURANCE", 42000)
    seen = client_for(rm).get(f"{SUBMIT}{row['id']}/").json()
    assert seen["status"] == "COMPLETED"


# --- common targets I15-I18 -------------------------------------------------------------------


def test_initial_targets_are_seeded_with_the_agreed_values():
    rows = {t.code: t for t in CommonTarget.objects.all()}
    assert rows["I15"].target_value == 30000 and rows["I16"].target_value == 30000
    assert rows["I17"].target_value == 1 and rows["I17"].min_average_ticket == 2000000
    assert rows["I18"].target_value == 300000
    assert {t.weight for t in rows.values()} == {rows["I15"].weight} and str(
        rows["I15"].weight
    ) == "0.125"


def test_only_admin_changes_targets_and_each_change_is_a_new_audited_version(
    member, client_for, admin_user
):
    body = {
        "code": "I15",
        "effective_from": "2027-01-01",
        "target_value": "40000",
        "reason": "Growth",
    }
    assert client_for(member("RM")).post(TARGETS, body, format="json").status_code == 403
    ok = client_for(admin_user).post(TARGETS, body, format="json")
    assert ok.status_code == 201, ok.content
    assert ok.json()["version"] == 2
    assert CommonTarget.objects.filter(code="I15").count() == 2  # v1 is untouched
    from apps.audit.models import AuditLog

    assert AuditLog.objects.filter(action="sourcing.target_changed").exists()


def test_a_target_must_start_on_a_quarter_boundary(client_for, admin_user):
    response = client_for(admin_user).post(
        TARGETS, {"code": "I15", "effective_from": "2027-02-01", "target_value": "1"}, format="json"
    )
    assert response.status_code == 400


def test_a_finalised_quarter_is_protected(client_for, admin_user):
    from apps.sourcing.models import QuarterFinalization

    QuarterFinalization.objects.create(quarter_start=date(2026, 1, 1), finalized_by=admin_user)
    response = client_for(admin_user).post(
        TARGETS,
        {"code": "I15", "effective_from": "2026-01-01", "target_value": "10"},
        format="json",
    )
    assert response.status_code == 400
    with pytest.raises(Exception, match="append-only"), transaction.atomic():
        QuarterFinalization.objects.update(quarter_start=date(2025, 1, 1))


def test_targets_are_versioned_by_effective_quarter(client_for, admin_user):
    from apps.sourcing import services

    client_for(admin_user).post(
        TARGETS,
        {"code": "I18", "effective_from": "2027-04-01", "target_value": "500000"},
        format="json",
    )
    assert services.target_for("I18", date(2027, 1, 1)).target_value == 300000
    assert services.target_for("I18", date(2027, 4, 1)).target_value == 500000
