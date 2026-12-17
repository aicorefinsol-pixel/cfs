"""Common sourcing services (services.py): submit validation, assignment / claim authority,
status changes, the activity log, CRM transaction linking and the versioned common targets.

Service-level: each test calls the real service with real users and checks the raised error code
and field, or the rows written (prospect, events, assignments, audit)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients.models import Client
from apps.core.errors import FieldValidationError
from apps.sourcing import services
from apps.sourcing.errors import (
    DuplicateSourcedProspect,
    SourcingConflict,
    SourcingDenied,
    SourcingNotFound,
    SourcingVersionConflict,
)
from apps.sourcing.models import (
    CommonTarget,
    LoanCase,
    QuarterFinalization,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingAssignment,
)

from .test_corrections import _txn
from .test_workflow import rm_first_request

pytestmark = pytest.mark.django_db


@pytest.fixture
def people(member):
    """The same cast as test_workflow's `people` fixture."""
    return {
        "source": member("RM", name="Sonia Source"),
        "ops": member("OPS", name="Omkar Ops"),
        "ops2": member("OPS", name="Other Ops"),
        "rm": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Ravi RM"),
        "rm2": member("RM", held=(roles.EMPLOYEE, roles.RELATIONSHIP_MANAGER), name="Rhea RM"),
        "loan": member("LOAN", name="Lata Loan"),
        "loan2": member("LOAN", name="Lalit Loan"),
    }


def body(product="LOAN", **kw):
    data = {
        "product": product,
        "name": "Meera Kapoor",
        "mobile": "98290 11122",
        "estimated_value": "2500000",
        "details": "Home loan, salaried",
    }
    data.update(kw)
    return data


def fields_of(excinfo):
    return excinfo.value.fields


def own_client(rm_user, code="CFS-01001", mobile="9829011122"):
    return Client.objects.create(
        client_code=code,
        name="Meera Kapoor",
        mobile_raw=mobile,
        mobile_normalized=mobile,
        assigned_rm=rm_user.employee,
        onboarded_at=timezone.now(),
        created_by=rm_user,
    )


def submitted_loan(people, by="source", **kw):
    return services.submit_prospect(actor=people[by], data=body("LOAN", **kw))


# --- submit validation ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("override", "field", "message"),
    [
        ({"product": "CRYPTO"}, "product", "Choose Insurance, Loan, SIP or Lumpsum."),
        ({"name": "   "}, "name", "Enter the prospect's name."),
        ({"mobile": "98290"}, "mobile", "Enter a 10-digit mobile number."),
        ({"estimated_value": "lots"}, "estimated_value", "Enter a number."),
        ({"estimated_value": "-1"}, "estimated_value", "It cannot be negative."),
    ],
)
def test_submit_rejects_each_invalid_field_and_writes_nothing(people, override, field, message):
    with pytest.raises(FieldValidationError) as exc:
        services.submit_prospect(actor=people["source"], data=body(**override))
    assert exc.value.code == "validation_error"
    assert fields_of(exc) == {field: [message]}
    assert not SourcedProspect.objects.exists()


def test_a_blank_estimated_value_is_stored_as_unknown(people):
    p = services.submit_prospect(actor=people["source"], data=body(estimated_value=""))
    assert p.estimated_value is None and p.status == "SUBMITTED" and p.workflow == "STANDARD"


def test_the_mobile_keeps_only_the_last_ten_digits(people):
    p = services.submit_prospect(actor=people["source"], data=body(mobile="+91 98290-11122"))
    assert p.mobile == "9829011122"
    assert p.name_key == "meera kapoor"


def test_a_sip_lead_needs_an_active_rm(people):
    with pytest.raises(FieldValidationError) as exc:
        services.submit_prospect(actor=people["source"], data=body("SIP"))
    assert list(fields_of(exc)) == ["assigned_rm"]
    with pytest.raises(FieldValidationError):
        services.submit_prospect(
            actor=people["source"], data=body("SIP", assigned_rm=people["ops"].employee.pk)
        )
    assert not SourcedProspect.objects.exists()


def test_a_loan_names_only_an_active_rm_as_referrer(people):
    with pytest.raises(FieldValidationError) as exc:
        services.submit_prospect(
            actor=people["source"], data=body("LOAN", assigned_rm=people["loan"].employee.pk)
        )
    assert fields_of(exc) == {"assigned_rm": ["Choose an active Relationship Manager."]}


def test_a_loan_referred_for_a_named_rm_records_that_rm(people):
    p = services.submit_prospect(
        actor=people["ops"], data=body("LOAN", assigned_rm=str(people["rm2"].employee.pk))
    )
    assert p.assigned_rm_id == people["rm2"].employee.pk
    assert p.source_employee_id == people["ops"].employee.pk
    assert LoanCase.objects.get(prospect=p).referring_rm_id == people["rm2"].employee.pk


def test_a_loan_from_a_non_rm_without_a_named_rm_has_no_referrer(people):
    p = services.submit_prospect(actor=people["ops"], data=body("LOAN", assigned_rm="not-a-number"))
    assert p.assigned_rm_id is None
    assert LoanCase.objects.get(prospect=p).referring_rm_id is None
    ev = SourcedProspectEvent.objects.get(prospect=p, kind="SUBMITTED")
    assert ev.meta["workflow"] == "STANDARD" and "admin_created" not in ev.meta


def test_an_rm_submits_from_their_own_client_profile_without_reselecting(people):
    rm = people["rm"]
    client = own_client(rm)
    p = services.submit_prospect(
        actor=rm,
        data={"product": "SIP", "name": "", "mobile": "", "existing_client": client.pk},
    )
    # name and mobile come from the client, the RM is the submitter, origin marks the profile
    assert (p.name, p.mobile, p.origin) == ("Meera Kapoor", "9829011122", "RM_CLIENT")
    assert p.assigned_rm_id == rm.employee.pk and p.workflow == "RM_FIRST"
    assert p.existing_client_id == client.pk and p.status == "ASSIGNED"
    ev = SourcedProspectEvent.objects.get(prospect=p, kind="SUBMITTED")
    assert ev.meta["existing_client"] == client.pk and ev.meta["origin"] == "RM_CLIENT"


def test_another_employee_links_a_client_only_by_quoting_its_mobile(people):
    client = own_client(people["rm2"])
    with pytest.raises(FieldValidationError) as exc:
        services.submit_prospect(
            actor=people["source"],
            data=body("LOAN", mobile="97000 00001", existing_client=client.pk),
        )
    assert list(fields_of(exc)) == ["existing_client"]
    with pytest.raises(FieldValidationError):
        services.submit_prospect(actor=people["source"], data=body(existing_client=999999))
    p = services.submit_prospect(actor=people["source"], data=body(existing_client=client.pk))
    assert p.existing_client_id == client.pk


def test_a_duplicate_open_lead_is_refused_with_its_code(people):
    submitted_loan(people)
    with pytest.raises(DuplicateSourcedProspect) as exc:
        services.submit_prospect(actor=people["ops"], data=body(name="MEERA  kapoor"))
    assert exc.value.code == "duplicate_sourced_prospect" and exc.value.status_code == 409
    assert SourcedProspect.objects.count() == 1


def test_an_admin_without_an_employee_creates_a_lead_with_no_source(admin_user):
    p = services.submit_prospect(actor=admin_user, data=body("LOAN"))
    assert p.source_employee_id is None and p.created_by_id == admin_user.pk
    ev = SourcedProspectEvent.objects.get(prospect=p, kind="SUBMITTED")
    assert ev.meta["admin_created"] is True
    audit = AuditLog.objects.get(action="sourcing.prospect_submitted", entity_id=str(p.pk))
    assert audit.context["source_employee_id"] is None and audit.context["admin_created"] is True


# --- visibility -------------------------------------------------------------------------------


def test_a_login_without_an_employee_sees_nothing_and_gets_404(people, make_user):
    p = submitted_loan(people)
    nobody = make_user(roles.EMPLOYEE, email="nobody.cov@example.com")
    assert list(services.visible(nobody)) == []
    with pytest.raises(SourcingNotFound) as exc:
        services.get_visible(nobody, p.pk)
    assert exc.value.status_code == 404


# --- assign / claim ---------------------------------------------------------------------------


def test_assign_refuses_a_stale_version_and_a_closed_lead(people, admin_user):
    p = submitted_loan(people)
    with pytest.raises(SourcingVersionConflict) as exc:
        services.assign(
            actor=admin_user,
            prospect_id=p.pk,
            version=p.version + 1,
            employee_id=people["loan"].employee.pk,
        )
    assert exc.value.code == "version_conflict"
    SourcedProspect.objects.filter(pk=p.pk).update(status="CANCELLED")
    with pytest.raises(SourcingConflict) as exc:
        services.assign(
            actor=admin_user, prospect_id=p.pk, version=p.version, employee_id=None, claim=False
        )
    assert exc.value.message == "This prospect is closed."


def test_an_rm_first_lead_is_never_moved_through_assign(people, admin_user):
    p = services.submit_prospect(
        actor=people["source"], data=body("SIP", assigned_rm=people["rm"].employee.pk)
    )
    with pytest.raises(SourcingConflict) as exc:
        services.assign(
            actor=admin_user,
            prospect_id=p.pk,
            version=p.version,
            employee_id=people["rm2"].employee.pk,
        )
    assert "RM reassignment" in exc.value.message


def test_only_the_processing_department_may_claim_and_only_a_manager_may_assign(people):
    p = submitted_loan(people)
    # a Loan employee sees the queue but is no manager (no direct reports): assigning is refused
    with pytest.raises(SourcingDenied) as exc:
        services.assign(
            actor=people["loan"],
            prospect_id=p.pk,
            version=p.version,
            employee_id=people["loan2"].employee.pk,
        )
    assert exc.value.code == "permission_denied"
    # the source can see the lead but is not in the Loan department: no claim
    with pytest.raises(SourcingDenied):
        services.assign(
            actor=people["source"],
            prospect_id=p.pk,
            version=p.version,
            employee_id=None,
            claim=True,
        )
    assert not SourcingAssignment.objects.filter(prospect=p).exists()


def test_an_insurance_lead_cannot_be_claimed(people, member, ins_type):
    from apps.insurance.models import InsuranceOption, OptionKind

    InsuranceOption.objects.get_or_create(
        kind=OptionKind.SOURCE_CATEGORY, code="OTHER", defaults={"label": "Other"}
    )
    ins = member("INS", held=(roles.EMPLOYEE, roles.INSURANCE))
    p = services.submit_prospect(
        actor=people["source"], data=body("INSURANCE", insurance_type=ins_type.pk)
    )
    with pytest.raises(SourcingDenied):
        services.assign(
            actor=ins, prospect_id=p.pk, version=p.version, employee_id=None, claim=True
        )


def test_an_insurance_lead_without_a_type_is_refused(people):
    with pytest.raises(FieldValidationError) as exc:
        services.submit_prospect(actor=people["source"], data=body("INSURANCE"))
    assert list(fields_of(exc)) == ["insurance_type"]
    assert not SourcedProspect.objects.exists()


def test_the_manager_assigns_within_the_department_with_a_reason(people, admin_user):
    p = submitted_loan(people)
    with pytest.raises(FieldValidationError) as exc:
        services.assign(
            actor=admin_user,
            prospect_id=p.pk,
            version=p.version,
            employee_id=people["ops"].employee.pk,
        )
    assert list(fields_of(exc)) == ["employee"]
    p = services.assign(
        actor=admin_user,
        prospect_id=p.pk,
        version=p.version,
        employee_id=people["loan"].employee.pk,
        reason="  Speaks Marathi ",
    )
    assert (p.status, p.stage, p.processing_employee_id) == (
        "ASSIGNED",
        "ASSIGNED",
        people["loan"].employee.pk,
    )
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="ASSIGNED").latest("id")
    assert ev.note == "queue -> Lata Loan: Speaks Marathi"
    assert ev.meta["claim"] is False and ev.meta["previous_employee_id"] is None
    assert SourcingAssignment.objects.get(prospect=p).reason == "  Speaks Marathi "
    assert AuditLog.objects.filter(
        action="sourcing.prospect_assigned", entity_id=str(p.pk)
    ).exists()
    # the same person again is refused
    with pytest.raises(FieldValidationError) as exc:
        services.assign(
            actor=admin_user,
            prospect_id=p.pk,
            version=p.version,
            employee_id=people["loan"].employee.pk,
        )
    assert fields_of(exc) == {"employee": ["The prospect is already assigned to this employee."]}


# --- status -----------------------------------------------------------------------------------


def _claimed_loan(people):
    p = submitted_loan(people)
    return services.assign(
        actor=people["loan"], prospect_id=p.pk, version=p.version, employee_id=None, claim=True
    )


def test_set_status_authority_and_validation(people):
    p = _claimed_loan(people)
    # the source may only withdraw (cancel); anything else is refused
    with pytest.raises(SourcingDenied):
        services.set_status(
            actor=people["source"], prospect_id=p.pk, version=p.version, status="IN_PROGRESS"
        )
    with pytest.raises(FieldValidationError) as exc:
        services.set_status(
            actor=people["loan"], prospect_id=p.pk, version=p.version, status="COMPLETED"
        )
    assert list(fields_of(exc)) == ["status"]
    with pytest.raises(FieldValidationError) as exc:
        services.set_status(
            actor=people["loan"], prospect_id=p.pk, version=p.version, status="FAILED", note=" "
        )
    assert fields_of(exc) == {"note": ["Give the reason."]}
    p = services.set_status(
        actor=people["loan"], prospect_id=p.pk, version=p.version, status="IN_PROGRESS"
    )
    assert p.status == "IN_PROGRESS" and p.closed_at is None
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="STATUS").latest("id")
    assert (ev.old_status, ev.new_status) == ("ASSIGNED", "IN_PROGRESS")


def test_the_source_withdraws_their_own_lead_and_pending_followups_are_cancelled(people):
    from apps.sourcing import workflow_services as wf

    p = _claimed_loan(people)
    fu = wf.add_followup(
        actor=people["loan"], prospect_id=p.pk, due_at=timezone.now() + timedelta(days=2)
    )
    p.refresh_from_db()
    p = services.set_status(
        actor=people["source"],
        prospect_id=p.pk,
        version=p.version,
        status="CANCELLED",
        note="Client bought elsewhere",
    )
    assert p.status == "CANCELLED" and p.close_reason == "Client bought elsewhere"
    assert p.closed_at is not None
    fu.refresh_from_db()
    assert fu.status == "CANCELLED" and fu.outcome == "Prospect cancelled"
    audit = AuditLog.objects.get(action="sourcing.prospect_status_changed", entity_id=str(p.pk))
    assert audit.new_value == {"status": "CANCELLED", "note": "Client bought elsewhere"}


def test_closing_the_only_operations_request_closes_the_rm_lead(people, client_for):
    lead, rid = rm_first_request(client_for, people)
    req = SourcedProspect.objects.get(pk=rid)
    req = services.assign(
        actor=people["ops"], prospect_id=rid, version=req.version, employee_id=None, claim=True
    )
    services.set_status(
        actor=people["ops"],
        prospect_id=rid,
        version=req.version,
        status="FAILED",
        note="Mandate could not be set up",
    )
    parent = SourcedProspect.objects.get(pk=lead)
    # a request existed but none completed: the RM lead is FAILED, not "not interested"
    assert parent.status == "FAILED" and parent.stage == "NOT_INTERESTED"
    assert parent.close_reason == "No product went ahead"


# --- activity log -----------------------------------------------------------------------------


def test_log_activity_authority_and_validation(people, admin_user):
    p = submitted_loan(people)
    with pytest.raises(SourcingDenied):  # a Loan colleague sees the queue but is not on the lead
        services.log_activity(actor=people["loan"], prospect_id=p.pk, kind="CALL", note="Hi")
    with pytest.raises(FieldValidationError) as exc:
        services.log_activity(actor=people["source"], prospect_id=p.pk, kind="CALL", note="  ")
    assert fields_of(exc) == {"note": ["Write what happened."]}
    with pytest.raises(FieldValidationError) as exc:
        services.log_activity(actor=people["source"], prospect_id=p.pk, kind="STAGE", note="x")
    assert fields_of(exc) == {"kind": ["Choose Call or Note."]}
    services.log_activity(actor=admin_user, prospect_id=p.pk, kind="NOTE", note=" Rang twice ")
    ev = SourcedProspectEvent.objects.filter(prospect=p, kind="NOTE").get()
    assert ev.note == "Rang twice" and ev.actor_id == admin_user.pk
    rows = services.timeline(people["source"], p.pk)
    assert [r["kind"] for r in rows][-1] == "NOTE"
    assert rows[-1]["origin"] == "sourcing" and rows[-1]["id"] == f"s{ev.pk}"


# --- CRM transaction linking ------------------------------------------------------------------


def test_transaction_candidates_and_linking_authority(people, admin_user):
    p = _claimed_loan(people)
    with pytest.raises(SourcingDenied):
        services.transaction_candidates(people["source"], p.pk)
    with pytest.raises(SourcingDenied):
        services.link_transaction(
            actor=people["source"], prospect_id=p.pk, version=p.version, transaction_id=1
        )
    loan_txn = _txn(people["rm"], "LOAN", "HL-1", amount=2500000, annual=2500000)
    sip_txn = _txn(people["rm"], "SIP", "SIP-1")
    ids = [t.pk for t in services.transaction_candidates(admin_user, p.pk)]
    assert ids == [loan_txn.pk]  # only the prospect's own product bucket
    with pytest.raises(FieldValidationError) as exc:
        services.link_transaction(
            actor=admin_user, prospect_id=p.pk, version=p.version, transaction_id=sip_txn.pk
        )
    assert fields_of(exc) == {"transaction": ["Choose a LOAN business transaction."]}
    with pytest.raises(FieldValidationError):
        services.link_transaction(
            actor=admin_user, prospect_id=p.pk, version=p.version, transaction_id=987654
        )


def test_linking_an_unverified_transaction_moves_the_lead_on_once(people, admin_user):
    p = submitted_loan(people)
    txn = _txn(people["rm"], "LOAN", "HL-2", amount=2500000, annual=2500000)
    p = services.link_transaction(
        actor=admin_user, prospect_id=p.pk, version=p.version, transaction_id=txn.pk
    )
    assert p.transaction_id == txn.pk and p.status == "IN_PROGRESS"
    linked = SourcedProspectEvent.objects.filter(prospect=p, kind="LINKED")
    assert [e.note for e in linked] == [f"transaction {txn.pk} (SUBMITTED)"]
    # linking the same transaction again changes nothing
    again = services.link_transaction(
        actor=admin_user, prospect_id=p.pk, version=p.version, transaction_id=txn.pk
    )
    assert again.version == p.version and linked.count() == 1
    # it cannot complete a second prospect
    other = services.submit_prospect(
        actor=people["source"], data=body(name="Other Person", mobile="97110 22233")
    )
    with pytest.raises(SourcingConflict) as exc:
        services.link_transaction(
            actor=admin_user, prospect_id=other.pk, version=other.version, transaction_id=txn.pk
        )
    assert exc.value.message == "This transaction is already linked to another prospect."
    assert not services.transaction_candidates(admin_user, other.pk)


def test_a_rejected_transaction_cannot_be_linked(people, admin_user):
    p = submitted_loan(people)
    txn = _txn(people["rm"], "LOAN", "HL-3", amount=2500000, annual=2500000)
    from apps.crm import services as crm
    from apps.verification.tests.support import verifier_for

    crm.decide_transaction(
        actor=verifier_for(txn),
        txn_id=txn.pk,
        version=txn.version,
        decision="REJECTED",
        note="Wrong sanction letter",
    )
    with pytest.raises(SourcingConflict) as exc:
        services.link_transaction(
            actor=admin_user, prospect_id=p.pk, version=p.version, transaction_id=txn.pk
        )
    assert "rejected or reversed" in exc.value.message
    assert SourcedProspect.objects.get(pk=p.pk).transaction_id is None


def test_an_insurance_lead_never_links_a_crm_transaction(people, admin_user, ins_type):
    from apps.insurance.models import InsuranceOption, OptionKind

    InsuranceOption.objects.get_or_create(
        kind=OptionKind.SOURCE_CATEGORY, code="OTHER", defaults={"label": "Other"}
    )
    p = services.submit_prospect(
        actor=people["source"], data=body("INSURANCE", insurance_type=ins_type.pk)
    )
    for call in (
        lambda: services.transaction_candidates(admin_user, p.pk),
        lambda: services.link_transaction(
            actor=admin_user, prospect_id=p.pk, version=p.version, transaction_id=1
        ),
    ):
        with pytest.raises(SourcingConflict) as exc:
            call()
        assert "Convert to Client" in exc.value.message


# --- common targets ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kw", "field"),
    [
        ({"code": "I99"}, "code"),
        ({"effective_from": date(2027, 2, 1)}, "effective_from"),
        ({"target_value": "abc"}, "target_value"),
        ({"target_value": "0"}, "target_value"),
        ({"code": "I17", "min_average_ticket": "x"}, "min_average_ticket"),
        ({"code": "I17", "min_average_ticket": "-5"}, "min_average_ticket"),
    ],
)
def test_set_target_validation(admin_user, kw, field):
    args = {"code": "I15", "effective_from": date(2027, 1, 1), "target_value": "40000", **kw}
    with pytest.raises(FieldValidationError) as exc:
        services.set_target(actor=admin_user, **args)
    assert list(fields_of(exc)) == [field]
    assert not CommonTarget.objects.filter(effective_from=date(2027, 1, 1)).exists()


def test_set_target_is_admin_only_and_versions_each_change(admin_user, people):
    with pytest.raises(SourcingDenied):
        services.set_target(
            actor=people["source"], code="I17", effective_from=date(2027, 1, 1), target_value=2
        )
    before = CommonTarget.objects.filter(code="I17").order_by("-version").first()
    row = services.set_target(
        actor=admin_user,
        code="I17",
        effective_from=date(2027, 1, 1),
        target_value="2",
        reason="Board decision",
    )
    # the I17 minimum ticket defaults to the guide's 20 lakh; the weight is the fixed 0.125
    assert row.min_average_ticket == Decimal("2000000") and row.weight == Decimal("0.125")
    assert row.version == (before.version + 1 if before else 1)
    nxt = services.set_target(
        actor=admin_user,
        code="I17",
        effective_from=date(2027, 4, 1),
        target_value="3",
        min_average_ticket="2500000",
    )
    assert nxt.version == row.version + 1 and nxt.min_average_ticket == Decimal("2500000")
    assert services.target_for("I17", date(2027, 5, 1)).pk == nxt.pk
    assert services.target_for("I17", date(2027, 2, 1)).pk == row.pk
    audit = AuditLog.objects.filter(action="sourcing.target_changed").latest("id")
    assert audit.old_value == {"value": "2.00"}
    assert audit.new_value["version"] == nxt.version and audit.new_value["code"] == "I17"


def test_a_finalised_quarter_takes_no_new_target(admin_user):
    QuarterFinalization.objects.create(quarter_start=date(2027, 4, 1), finalized_by=admin_user)
    with pytest.raises(FieldValidationError) as exc:
        services.set_target(
            actor=admin_user, code="I16", effective_from=date(2027, 1, 1), target_value=1
        )
    assert "finalised" in fields_of(exc)["effective_from"][0]


def test_finalize_quarter_rules_and_idempotence(admin_user, people):
    with pytest.raises(SourcingDenied):
        services.finalize_quarter(actor=people["source"], quarter_start=date(2026, 1, 1))
    with pytest.raises(FieldValidationError) as exc:
        services.finalize_quarter(actor=admin_user, quarter_start=date(2026, 2, 1))
    assert fields_of(exc) == {"quarter_start": ["Use the first day of a quarter."]}
    from apps.sourcing import quarters

    current = quarters.quarter_start(timezone.localdate())
    with pytest.raises(FieldValidationError) as exc:
        services.finalize_quarter(actor=admin_user, quarter_start=current)
    assert fields_of(exc) == {"quarter_start": ["The quarter has not ended yet."]}
    row = services.finalize_quarter(actor=admin_user, quarter_start=date(2025, 10, 1))
    again = services.finalize_quarter(actor=admin_user, quarter_start=date(2025, 10, 1))
    assert row.pk == again.pk and row.finalized_by_id == admin_user.pk
    assert AuditLog.objects.filter(action="sourcing.quarter_finalized").count() == 1
