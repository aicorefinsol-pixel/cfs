"""Deferred-check intake (crm 0006). A user with Digital Marketing access never gets an
immediate answer about a reference: every submission is held for an independent unrestricted
reviewer. Users without that access keep the ordinary 201 / 409 behaviour."""

import uuid

import pytest
from django.db import DatabaseError, connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients import confidentiality
from apps.clients.models import Client, KycStatus
from apps.crm import dashboards, services, transaction_intake
from apps.crm.models import BusinessTransaction, ProductCategory, TransactionIntake

from .intake_support import (
    MINE,
    RESTRICTION_KINDS,
    REVIEW,
    STAFFING,
    TXNS,
    decide_url,
    department_member,
    fresh,
    intake_body,
    kyc_done,
    ordinary_submit,
    restrict,
)

pytestmark = pytest.mark.django_db
TXN_TABLE = "crm_business_transaction"


@pytest.fixture
def client_kyc(client_obj):
    return kyc_done(client_obj)


@pytest.fixture
def restricted_rm(rm_emp, client_kyc):
    # the client is converted by the RM BEFORE the restriction: a restricted RM may not convert
    return restrict(rm_emp.user, "direct")


@pytest.fixture
def ops(make_user):
    return department_member(make_user, "OPS", "ops.reviewer@example.com")


def _submit(client_for, user, body):
    return client_for(fresh(user)).post(TXNS, body, format="json")


def _pending(client_for, user, client, **body) -> TransactionIntake:
    response = _submit(client_for, user, intake_body(client, **body))
    assert response.status_code == 202, response.content
    return TransactionIntake.objects.get(pk=response.json()["id"])


def _accept(client_for, reviewer, intake, **body):
    data = {
        "version": intake.version,
        "decision": "ACCEPT",
        "evidence_checked": True,
        "evidence_ref": "Transaction log 12-A",
        **body,
    }
    return client_for(fresh(reviewer)).post(decide_url(intake.pk), data, format="json")


def _refuse(client_for, reviewer, intake, note="Evidence does not support this."):
    return client_for(fresh(reviewer)).post(
        decide_url(intake.pk),
        {"version": intake.version, "decision": "REFUSE", "note": note},
        format="json",
    )


# --- submission -------------------------------------------------------------------------------


@pytest.mark.parametrize("how", RESTRICTION_KINDS)
def test_every_kind_of_dm_access_routes_to_intake(how, rm_emp, client_kyc, client_for):
    user = restrict(rm_emp.user, how)
    response = _submit(client_for, user, intake_body(client_kyc))
    assert response.status_code == 202, response.content
    assert set(response.json()) == {"id", "message"}
    assert response.json()["message"] == "Received for verification"
    uuid.UUID(response.json()["id"])
    assert TransactionIntake.objects.count() == 1
    assert BusinessTransaction.objects.count() == 0


def test_the_answer_is_the_same_for_a_new_used_and_pending_reference(
    rm_emp, client_kyc, client_for
):
    ordinary_submit(rm_emp.user, client_kyc, "USED-1")  # before the access is granted
    user = restrict(rm_emp.user, "direct")
    answers = [
        _submit(client_for, user, intake_body(client_kyc, external_ref=ref))
        for ref in ("USED-1", "NEW-1", "NEW-1")
    ]
    assert [a.status_code for a in answers] == [202, 202, 202]
    assert {tuple(sorted(a.json())) for a in answers} == {("id", "message")}
    assert len({a.json()["message"] for a in answers}) == 1
    assert len({a.json()["id"] for a in answers}) == 3  # pending entries reserve nothing
    assert BusinessTransaction.objects.count() == 1


def test_submission_never_reads_or_writes_the_transaction_table(
    restricted_rm, client_kyc, client_for
):
    api = client_for(restricted_rm)
    with CaptureQueriesContext(connection) as queries:
        response = api.post(TXNS, intake_body(client_kyc), format="json")
    assert response.status_code == 202, response.content
    touched = [q["sql"] for q in queries.captured_queries if f'"{TXN_TABLE}"' in q["sql"]]
    assert touched == []


def test_the_ordinary_service_refuses_a_restricted_actor_before_writing(restricted_rm, client_kyc):
    with pytest.raises(confidentiality.OperationUnavailable):
        ordinary_submit(restricted_rm, client_kyc, "ANY-1")
    assert BusinessTransaction.objects.count() == 0


def test_a_retry_returns_the_same_intake_and_a_changed_retry_is_refused(
    restricted_rm, client_kyc, client_for
):
    body = intake_body(client_kyc)
    first = _submit(client_for, restricted_rm, body)
    again = _submit(client_for, restricted_rm, body)
    assert first.status_code == again.status_code == 202
    assert first.json() == again.json()
    changed = _submit(client_for, restricted_rm, {**body, "amount": "26000.00"})
    assert changed.status_code == 409
    assert changed.json()["code"] == "idempotency_key_reused"
    assert TransactionIntake.objects.count() == 1


@pytest.mark.parametrize("key", ["", "not-a-uuid"])
def test_a_restricted_submission_needs_a_valid_idempotency_key(
    key, restricted_rm, client_kyc, client_for
):
    response = _submit(client_for, restricted_rm, intake_body(client_kyc, idempotency_key=key))
    assert response.status_code == 400
    assert "idempotency_key" in response.json()["fields"]
    assert TransactionIntake.objects.count() == 0


def test_ordinary_business_checks_still_apply_at_submission(restricted_rm, client_obj, client_for):
    Client.objects.filter(pk=client_obj.pk).update(
        kyc_status=KycStatus.PENDING, kyc_completed_on=None
    )
    blocked = _submit(client_for, restricted_rm, intake_body(client_obj))
    assert blocked.status_code == 409 and blocked.json()["code"] == "kyc_not_verified"
    kyc_done(client_obj)
    sip = _submit(
        client_for,
        restricted_rm,
        intake_body(client_obj, product_category="SIP", frequency="ONE_TIME"),
    )
    assert sip.status_code == 400 and "frequency" in sip.json()["fields"]
    assert TransactionIntake.objects.count() == 0


# --- reviewer eligibility and independence ----------------------------------------------------


def test_only_the_departments_verifier_may_review(
    restricted_rm, client_kyc, client_for, make_user, ops
):
    intake = _pending(client_for, restricted_rm, client_kyc)  # a LUMPSUM product: Operations
    insurance = department_member(make_user, "INS", "ins.reviewer@example.com")
    assert client_for(insurance).get(REVIEW).json()["results"] == []
    assert _refuse(client_for, insurance, intake).status_code == 403
    assert [r["id"] for r in client_for(ops).get(REVIEW).json()["results"]] == [str(intake.pk)]


@pytest.mark.parametrize(
    "how, codename",
    [
        ("role", "import_leads"),
        ("group", "edit_lead_details"),
        ("direct", "edit_lead_details"),  # not one of the older separated permissions
        ("direct", "override_duplicate"),
        ("direct", "decide_closure"),
        ("direct", "import_leads"),
        ("superuser", "import_leads"),
    ],
)
def test_no_digital_marketing_access_may_review(
    how, codename, restricted_rm, client_kyc, client_for, ops
):
    intake = _pending(client_for, restricted_rm, client_kyc)
    reviewer = restrict(ops, how, codename)
    api = client_for(reviewer)
    assert api.get(REVIEW).status_code == 403
    assert _accept(client_for, reviewer, intake).status_code == 403
    intake.refresh_from_db()
    assert intake.status == "PENDING" and BusinessTransaction.objects.count() == 0


@pytest.mark.parametrize("role", [roles.ADMIN, roles.RELATIONSHIP_MANAGER])
def test_admin_and_rm_logins_get_no_review_access(
    role, restricted_rm, client_kyc, client_for, make_user
):
    intake = _pending(client_for, restricted_rm, client_kyc)
    other = department_member(make_user, "OPS", "other@example.com", role)
    assert _accept(client_for, other, intake).status_code == 403


def test_the_database_refuses_the_submitter_or_credited_rm_as_reviewer(
    restricted_rm, client_kyc, client_for
):
    intake = _pending(client_for, restricted_rm, client_kyc)
    with pytest.raises(DatabaseError), transaction.atomic():
        TransactionIntake.objects.filter(pk=intake.pk).update(
            status="NOT_ACCEPTED",
            refusal_code="REVIEWER_REFUSED",
            reviewer_note="x",
            decided_by=intake.submitted_by,
            decided_at=intake.submitted_at,
        )


def test_without_a_reviewer_the_intake_waits_and_is_never_auto_approved(
    restricted_rm, client_kyc, client_for, admin_user
):
    intake = _pending(client_for, restricted_rm, client_kyc)
    assert intake.status == "PENDING"
    audit = AuditLog.objects.get(action="crm.intake_submitted")
    assert audit.context["eligible_reviewer_available"] is False
    rows = client_for(admin_user).get(STAFFING).json()
    lumpsum = next(r for r in rows if r["category"] == "LUMPSUM")
    assert lumpsum["eligible_reviewers"] == 0 and lumpsum["pending"] == 1
    assert client_for(restrict(admin_user, "direct")).get(STAFFING).status_code == 403


# --- decisions ---------------------------------------------------------------------------------


def test_a_refusal_needs_a_note_and_looks_at_no_transaction(
    restricted_rm, client_kyc, client_for, ops
):
    intake = _pending(client_for, restricted_rm, client_kyc)
    assert _refuse(client_for, ops, intake, note="").status_code == 400
    with CaptureQueriesContext(connection) as queries:
        response = _refuse(client_for, ops, intake)
    assert response.status_code == 200, response.content
    assert response.json()["refusal_code"] == "REVIEWER_REFUSED"
    assert not [q for q in queries.captured_queries if f'"{TXN_TABLE}"' in q["sql"]]
    assert BusinessTransaction.objects.count() == 0


@pytest.mark.parametrize(
    "missing, field",
    [
        ({"evidence_checked": False}, "evidence_checked"),
        ({"evidence_ref": "   "}, "evidence_ref"),
    ],
)
def test_evidence_is_required_before_anything_is_compared(
    missing, field, restricted_rm, client_kyc, client_for, ops
):
    intake = _pending(client_for, restricted_rm, client_kyc)
    with CaptureQueriesContext(connection) as queries:
        response = _accept(client_for, ops, intake, **missing)
    assert response.status_code == 400 and field in response.json()["fields"]
    assert not [q for q in queries.captured_queries if f'"{TXN_TABLE}"' in q["sql"]]
    intake.refresh_from_db()
    assert intake.status == "PENDING"


def test_acceptance_creates_one_verified_transaction_and_keeps_the_submitter(
    restricted_rm, client_kyc, client_for, ops
):
    intake = _pending(client_for, restricted_rm, client_kyc)
    response = _accept(client_for, ops, intake)
    assert response.status_code == 200, response.content
    txn = BusinessTransaction.objects.get()
    intake.refresh_from_db()
    assert intake.status == "ACCEPTED" and intake.business_transaction_id == txn.pk
    assert txn.status == "VERIFIED" and txn.verified_by_id == ops.pk
    assert txn.submitted_by_id == restricted_rm.pk and txn.rm_id == intake.rm_id
    assert (txn.external_ref, txn.amount) == (intake.external_ref, intake.amount)
    actions = set(AuditLog.objects.values_list("action", flat=True))
    assert {
        "crm.intake_accepted",
        "crm.transaction_created_from_intake",
        "crm.transaction_verified",
    } <= actions
    again = _accept(client_for, ops, intake)
    assert again.status_code == 409 and again.json()["code"] == "invalid_state"


def test_a_stale_version_is_refused(restricted_rm, client_kyc, client_for, ops):
    intake = _pending(client_for, restricted_rm, client_kyc)
    response = _accept(client_for, ops, intake, version=intake.version + 1)
    assert response.status_code == 409 and response.json()["code"] == "version_conflict"


def test_a_duplicate_creates_nothing_and_leaves_the_existing_record_alone(
    rm_emp, client_kyc, client_for, ops
):
    existing = ordinary_submit(rm_emp.user, client_kyc, "DUP-1")
    user = restrict(rm_emp.user, "direct")
    intake = _pending(client_for, user, client_kyc, external_ref="DUP-1")
    response = _accept(client_for, ops, intake)
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "NOT_ACCEPTED"
    assert response.json()["refusal_code"] == "DUPLICATE_REFERENCE"
    assert BusinessTransaction.objects.count() == 1
    existing.refresh_from_db()
    assert existing.status == "SUBMITTED" and existing.version == 1
    audit = AuditLog.objects.get(action="crm.intake_not_accepted")
    assert audit.new_value["conflicting_transaction_id"] == existing.pk


def test_the_unique_rule_itself_is_enforced_when_the_lookup_is_bypassed(
    rm_emp, client_kyc, client_for, ops, monkeypatch
):
    """A lost race: the pre-check sees nothing, the database index still refuses the insert."""
    ordinary_submit(rm_emp.user, client_kyc, "RACE-1")
    user = restrict(rm_emp.user, "direct")
    intake = _pending(client_for, user, client_kyc, external_ref="RACE-1")
    real = transaction_intake._active_with_reference
    calls = []

    def first_empty(row):
        calls.append(1)
        return BusinessTransaction.objects.none() if len(calls) == 1 else real(row)

    monkeypatch.setattr(transaction_intake, "_active_with_reference", first_empty)
    response = _accept(client_for, ops, intake)
    assert response.json()["refusal_code"] == "DUPLICATE_REFERENCE"
    assert BusinessTransaction.objects.count() == 1


def test_a_failed_kyc_gate_leaves_the_intake_pending(restricted_rm, client_kyc, client_for, ops):
    intake = _pending(client_for, restricted_rm, client_kyc)
    Client.objects.filter(pk=client_kyc.pk).update(
        kyc_status=KycStatus.PENDING, kyc_completed_on=None
    )
    response = _accept(client_for, ops, intake)
    assert response.status_code == 409 and response.json()["code"] == "kyc_not_verified"
    intake.refresh_from_db()
    assert intake.status == "PENDING" and BusinessTransaction.objects.count() == 0


def test_a_failure_after_the_insert_rolls_everything_back(
    restricted_rm, client_kyc, client_for, ops, monkeypatch
):
    intake = _pending(client_for, restricted_rm, client_kyc)

    def explode(**kwargs):
        raise RuntimeError("downstream failure")

    monkeypatch.setattr(services, "decide_transaction", explode)
    with pytest.raises(RuntimeError):
        transaction_intake.decide_intake(
            actor=fresh(ops),
            intake_id=intake.pk,
            version=intake.version,
            decision="ACCEPT",
            evidence_checked=True,
            evidence_ref="log",
        )
    intake.refresh_from_db()
    assert intake.status == "PENDING" and BusinessTransaction.objects.count() == 0


# --- what the submitter sees --------------------------------------------------------------------


def test_the_submitter_sees_only_generic_states(rm_emp, client_kyc, client_for, ops):
    ordinary_submit(rm_emp.user, client_kyc, "DUP-2")
    user = restrict(rm_emp.user, "direct")
    waiting = _pending(client_for, user, client_kyc, external_ref="WAIT-1")
    duplicate = _pending(client_for, user, client_kyc, external_ref="DUP-2")
    refused = _pending(client_for, user, client_kyc, external_ref="NO-1")
    accepted = _pending(client_for, user, client_kyc, external_ref="OK-1")
    _accept(client_for, ops, duplicate)
    _refuse(client_for, ops, refused)
    _accept(client_for, ops, accepted)
    rows = {r["id"]: r for r in client_for(user).get(MINE).json()["results"]}
    allowed = {
        "id",
        "state",
        "state_label",
        "client",
        "client_code",
        "product_category_name",
        "transaction_date",
        "amount",
        "external_ref",
        "submitted_at",
    }
    assert all(set(r) == allowed for r in rows.values())
    labels = {pk: rows[str(pk)]["state_label"] for pk in (waiting.pk, accepted.pk)}
    assert labels == {waiting.pk: "Received for verification", accepted.pk: "Accepted"}
    for row in (rows[str(duplicate.pk)], rows[str(refused.pk)]):
        assert (row["state"], row["state_label"]) == ("NOT_ACCEPTED", "Not accepted")


def test_reviewer_text_is_hidden_from_a_restricted_user_only(
    restricted_rm, client_kyc, client_for, ops
):
    _accept(client_for, ops, _pending(client_for, restricted_rm, client_kyc))
    seen = client_for(restricted_rm).get(TXNS).json()["results"][0]
    assert seen["evidence_ref"] == "Not available"
    assert client_for(ops).get(TXNS).json()["results"][0]["evidence_ref"] == "Transaction log 12-A"


def test_restricted_audit_readers_get_no_intake_rows(restricted_rm, client_kyc, client_for, ops):
    _refuse(client_for, ops, _pending(client_for, restricted_rm, client_kyc))
    visible = AuditLog.objects.exclude(confidentiality.audit_q())
    assert not visible.filter(entity_type="crm_transaction_intake").exists()
    assert AuditLog.objects.filter(entity_type="crm_transaction_intake").count() >= 2


# --- ordinary users are unchanged ----------------------------------------------------------------


def test_an_ordinary_rm_keeps_201_and_409(rm_emp, client_kyc, client_for):
    api = client_for(rm_emp.user)
    first = api.post(TXNS, intake_body(client_kyc, external_ref="ORD-1"), format="json")
    assert first.status_code == 201, first.content
    assert first.json()["status"] == "SUBMITTED" and first.json()["external_ref"] == "ORD-1"
    second = api.post(TXNS, intake_body(client_kyc, external_ref="ORD-1"), format="json")
    assert second.status_code == 409
    assert second.json()["code"] == "duplicate_transaction"
    without_key = intake_body(client_kyc, external_ref="ORD-2")
    without_key.pop("idempotency_key")
    assert api.post(TXNS, without_key, format="json").status_code == 201
    assert TransactionIntake.objects.count() == 0


# --- pending business counts nowhere --------------------------------------------------------------


def test_pending_intake_is_in_no_list_metric_dashboard_or_incentive_input(
    rm_emp, client_kyc, client_for, ops
):
    from django.utils import timezone

    from apps.incentives import services as incentives
    from apps.performance import metrics

    user = restrict(rm_emp.user, "direct")
    _pending(client_for, user, client_kyc)
    today = timezone.localdate()
    assert client_for(ops).get(TXNS).json()["count"] == 0
    context = dashboards.month_context(rm_emp, today.year, today.month)
    for code in ("RM_R01", "RM_R02", "RM_R03", "RM_R04"):
        assert not metrics.compute(code, context).actual
    assert incentives._verified(rm_emp, today.year, today.month).count() == 0
    summary = dashboards.rm_summary(rm_emp, today.year, today.month)
    assert set(summary["transactions"].values()) == {0}


def test_a_waiting_intake_fixes_its_categorys_kpi_bucket(
    restricted_rm, client_kyc, client_for, admin_user
):
    """A PENDING intake fixes the bucket (it decides the reviewer and the frequency rule). The
    decided cases are in test_category_lock.py."""
    category = ProductCategory.objects.create(code="TEST_INTAKE", name="T", kpi_bucket="NONE")
    _pending(client_for, restricted_rm, client_kyc, product_category="TEST_INTAKE")
    response = client_for(admin_user).patch(
        f"/api/v1/crm/options/categories/{category.pk}/",
        {"kpi_bucket": "LUMPSUM"},
        format="json",
    )
    assert response.status_code == 409 and response.json()["code"] == "option_in_use"
