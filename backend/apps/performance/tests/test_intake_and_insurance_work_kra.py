"""The deferred-check intake and Insurance work change no KRA input. R07 and R10 keep their
meaning: R10 ignores only the self-assignment of a valid RM Add Client entry."""

import pathlib
import re
import uuid

import pytest
from django.utils import timezone

from apps.clients import intake as add_client
from apps.crm import dashboards
from apps.crm.tests.conftest import (  # shared CRM fixtures
    assign,
    assigned_lead,
    client_obj,
    convert,
    dm,
    make_lead,
    payload,
    rm2_emp,
    rm_emp,
)
from apps.crm.tests.intake_support import crm_verify, department_member, fresh, ordinary_submit
from apps.insurance import work
from apps.insurance.models import InsuranceBusinessReceipt
from apps.insurance.tests.conftest import (
    ins_department,
    make_member,
    ops_department,
)
from apps.insurance.tests.work_support import (  # shared fixtures
    author,
    crm_verifier,
    insured,
    item_of,
    make_reviewer,
    manual_record,
    verified_business,
)
from apps.leads.models import LeadAssignment
from apps.performance import metrics
from apps.verification.tests.support import complete_kyc

__all__ = [
    "assign",
    "assigned_lead",
    "author",
    "client_obj",
    "convert",
    "crm_verifier",
    "dm",
    "ins_department",
    "insured",
    "make_lead",
    "make_member",
    "make_reviewer",
    "ops_department",
    "payload",
    "rm2_emp",
    "rm_emp",
    "verified_business",
]

pytestmark = pytest.mark.django_db


def _measure(employee, code):
    today = timezone.localdate()
    return metrics.compute(code, dashboards.month_context(employee, today.year, today.month))


def test_no_kra_incentive_or_review_code_reads_the_new_tables():
    apps_dir = pathlib.Path(__file__).resolve().parents[2]
    pattern = re.compile(
        r"TransactionIntake|InsuranceWorkItem|InsuranceCrmLink|InsuranceWorkEvent|"
        r"transaction_intake|insurance_work|apps\.insurance\.work"
    )
    found = [
        str(path.relative_to(apps_dir))
        for folder in ("performance", "incentives", "portfolio_review_kra")
        for path in (apps_dir / folder).rglob("*.py")
        if "tests" not in path.parts and pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_r03_counts_verified_business_whatever_the_insurance_work_does(
    verified_business, rm_emp, make_member
):
    txn = verified_business()  # no eligible reviewer: the work stays pending
    assert item_of(txn).status == "PENDING"
    pending = _measure(rm_emp, "RM_R03").actual
    assert pending
    reviewer = fresh(make_member("late.reviewer@example.com"))
    work.sweep()
    item = item_of(txn)
    work.create_record(actor=reviewer, item_id=item.pk, version=item.version)
    assert _measure(rm_emp, "RM_R03").actual == pending


def _add(rm_user, mobile="+91 90000 77777"):
    client, _ = add_client.add_own_client(
        actor=fresh(rm_user),
        data={
            "name": "Self Added",
            "mobile": mobile,
            "acquisition_source": "SELF_GENERATED",
            "idempotency_key": str(uuid.uuid4()),
        },
    )
    return client


def test_r10_ignores_only_the_rm_add_client_self_assignment(rm_emp, assigned_lead):
    _add(rm_emp.user)
    internal = LeadAssignment.objects.latest("pk")
    ordinary_lead = assigned_lead(phone="+91 90000 88888")
    ordinary = LeadAssignment.objects.get(lead_id=ordinary_lead)
    value = _measure(rm_emp, "RM_R10")
    assert value.detail["excluded_rm_intake_assignment_ids"] == [internal.pk]
    counted = [
        pk
        for key in (
            "on_time_assignment_ids",
            "missed_assignment_ids",
            "pending_assignment_ids",
            "released_assignment_ids",
        )
        for pk in value.detail[key]
    ]
    assert counted == [ordinary.pk]


def test_r07_counts_a_self_added_client_after_kyc_and_a_verified_booking(rm_emp, make_user):
    client = complete_kyc(_add(rm_emp.user))
    assert _measure(rm_emp, "RM_R07").actual in (0, None)
    operations = department_member(make_user, "OPS", "ops.kra@example.com")
    crm_verify(operations, ordinary_submit(rm_emp.user, client, "R07-1"))
    value = _measure(rm_emp, "RM_R07")
    assert value.actual == 1 and value.detail["client_ids"] == [client.pk]


def test_confirming_a_legacy_link_does_not_move_the_business_to_another_rm(
    verified_business, rm_emp, rm2_emp, author, make_reviewer, monkeypatch
):
    reviewer = make_reviewer("legacy.kra", manager=True)
    record = manual_record(author, None, name="Legacy Person", mobile="90000 33333")
    real = work.create_work_item

    def before_the_module(*args, **kwargs):
        raise RuntimeError("created before the work module existed")

    monkeypatch.setattr(work, "create_work_item", before_the_module)
    txn = verified_business("LEG-KRA")
    monkeypatch.setattr(work, "create_work_item", real)
    InsuranceBusinessReceipt.objects.create(
        client=record,
        referring_rm=rm2_emp,  # the old receipt names another RM
        received_on=timezone.localdate(),
        source_transaction=txn,
        created_by=author,
        updated_by=author,
    )
    credited = _measure(rm_emp, "RM_R03").actual
    assert credited and not _measure(rm2_emp, "RM_R03").actual
    work.sweep()
    item = item_of(txn)
    assert (item.kind, item.assignee_id) == ("LEGACY_REVIEW", reviewer.employee.pk)
    work.confirm_legacy(
        actor=fresh(reviewer),
        item_id=item.pk,
        version=item.version,
        same_person_confirmed=True,
        evidence_ref="Old proposal form",
    )
    assert _measure(rm_emp, "RM_R03").actual == credited  # the CRM transaction's RM, as before
    assert not _measure(rm2_emp, "RM_R03").actual


def test_r10_still_judges_an_ordinary_lead_that_was_assigned_and_converted(
    rm_emp, assigned_lead, convert
):
    lead_id = assigned_lead(phone="+91 90000 99999")
    assignment = LeadAssignment.objects.get(lead_id=lead_id)
    assert convert(lead_id, user=rm_emp.user).status_code in (200, 201)
    detail = _measure(rm_emp, "RM_R10").detail
    assert not detail.get("excluded_rm_intake_assignment_ids")
    judged = (
        detail["on_time_assignment_ids"]
        + detail["missed_assignment_ids"]
        + detail["pending_assignment_ids"]
    )
    assert judged == [assignment.pk]
