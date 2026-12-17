"""RM KPI R01-R04 are credited from CFS Lead business VERIFIED by Operations / Loan / Insurance."""

import pytest

from apps.crm import dashboards
from apps.crm.models import BusinessTransaction
from apps.performance import metrics
from apps.sourcing.models import SourcingCredit

from .conftest import SUBMIT, finish_p4
from .test_corrections import _txn
from .test_workflow import (  # noqa: F401  (people is a fixture)
    act,
    earlier,
    loan_evidence,
    lump_evidence,
    move_to,
    people,
    sip_evidence,
    started,
    ws,
)

pytestmark = pytest.mark.django_db


def _m(employee, code, year=None, month=None):
    from django.utils import timezone

    today = timezone.localdate()
    ctx = dashboards.month_context(employee, year or today.year, month or today.month)
    return metrics.compute(code, ctx)


def _actual(employee, code, **kw):
    v = _m(employee, code, **kw)
    return 0 if v.actual is None else v.actual


def test_sip_counts_only_after_operations_verifies_for_client_rm_and_original_creator(
    people, client_for
):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"], estimated_value="999999")
    # assigned, interested, proposal made, request open: nothing is business yet
    for who in ("rm", "source", "rm2"):
        assert _actual(p[who].employee, "RM_R01") == 0
    act(ops, pid, "evidence", sip_evidence(), versioned=False)
    assert SourcingCredit.objects.count() == 1
    rm, creator, other = p["rm"].employee, p["source"].employee, p["rm2"].employee
    assert _actual(rm, "RM_R01") == 25000  # verified instalment, not the 999999 estimate
    assert _actual(creator, "RM_R01") == 25000  # common source contribution
    assert _actual(other, "RM_R01") == 0
    d = _m(rm, "RM_R01").detail
    assert d["lead_ids"] == [pid] and d["attribution"][str(pid)] == "client_rm"
    assert _m(creator, "RM_R01").detail["attribution"][str(pid)] == "original_creator"
    # no duplicate financial transaction was created
    assert BusinessTransaction.objects.count() == 0
    # evaluating again / repeating the verification never double counts
    act(ops, pid, "evidence", sip_evidence(), versioned=False)
    assert _actual(rm, "RM_R01") == 25000 and SourcingCredit.objects.count() == 1
    # other buckets untouched
    assert _actual(rm, "RM_R02") == 0 and _actual(rm, "RM_R03") == 0 and _actual(rm, "RM_R04") == 0


def test_a_person_who_is_both_creator_and_client_rm_counts_once(people, client_for):
    p = people
    p2 = {**p, "source": p["rm"]}
    pid, ops = started(client_for, p2, "SIP", p["ops"])
    act(ops, pid, "evidence", sip_evidence(), versioned=False)
    assert _actual(p["rm"].employee, "RM_R01") == 25000


def test_lumpsum_goes_to_the_selected_client_rm_only(people, client_for):
    p = people
    pid, ops = started(client_for, p, "LUMPSUM", p["ops"], estimated_value="400000")
    act(ops, pid, "client-owner", {"rm": p["rm2"].employee.pk, "reason": "Rhea covers this client"})
    act(ops, pid, "evidence", lump_evidence(), versioned=False)
    assert _actual(p["rm2"].employee, "RM_R02") == 400000
    assert _actual(p["rm"].employee, "RM_R02") == 0  # not two client RMs for the same business
    assert _actual(p["source"].employee, "RM_R02") == 400000  # creator's source contribution


def test_loan_disbursement_credits_the_creator_only_after_loan_verification(people, client_for):
    p = people
    pid, api = started(client_for, p, "LOAN", p["loan"])
    api.post(
        f"{SUBMIT}{pid}/documents/", {"title": "PAN", "reference": "drive://docs/1"}, format="json"
    )
    api.post(
        f"{SUBMIT}{pid}/contacts/",
        {"contacted_at": earlier(), "outcome": "CONNECTED", "notes": "x"},
        format="json",
    )
    move_to(api, pid, "CONTACTED", "INTERESTED", "DOCS_PENDING")
    finish_p4(api, pid)
    move_to(
        api,
        pid,
        "APPLICATION_SUBMITTED",
        "PROCESSING",
        "SANCTIONED",
        "DISBURSEMENT_PENDING",
        "DISBURSED",
    )
    creator = p["source"].employee
    assert _actual(creator, "RM_R04") == 0  # sanctioned / disbursement pending is not business
    act(api, pid, "evidence", loan_evidence(), versioned=False)
    assert _actual(creator, "RM_R04") == 2500000


def test_reversal_removes_the_business_from_both_scorecards(people, client_for, member):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    act(ops, pid, "evidence", sip_evidence(), versioned=False)
    assert _actual(p["rm"].employee, "RM_R01") == 25000
    from apps.accounts import roles

    adm = client_for(member("OPS", held=(roles.ADMIN,), name="Adm Min"))
    assert (
        adm.post(
            f"{SUBMIT}{pid}/reverse/", {"reason": "Mandate bounced"}, format="json"
        ).status_code
        == 200
    )
    for who in ("rm", "source"):
        assert _actual(p[who].employee, "RM_R01") == 0


def test_lead_linked_crm_transaction_is_counted_once_and_direct_ones_keep_counting(
    people, client_for, member
):
    from django.utils import timezone

    from apps.crm import services as crm
    from apps.verification.tests.support import verifier_for  # noqa: F401

    from .test_corrections import _txn
    from .test_workflow import _verified_txn

    p = people
    linked = _verified_txn(
        p, member, client_for, "SIP", "SIP-FOLIO-7781", amount=25000, annual=300000
    )
    # a direct CRM record that never went through a lead keeps counting for its RM
    direct = _txn(
        p["rm"],
        "SIP",
        "DIRECT-1",
        client=linked.client,
        amount=10000,
        annual=120000,
        when=timezone.localdate(),
    )
    from apps.verification.tests.support import department_verifier

    crm.decide_transaction(
        actor=department_verifier("OPS"),
        txn_id=direct.pk,
        version=direct.version,
        decision="VERIFIED",
        evidence_ref="E2",
    )
    pid, ops = started(client_for, p, "SIP", p["ops"])
    act(ops, pid, "evidence", sip_evidence(crm_transaction=linked.pk), versioned=False)
    assert BusinessTransaction.objects.count() == 2  # linking created no duplicate record
    value = _m(p["rm"].employee, "RM_R01")
    assert value.actual == 10000 + 25000  # direct once + lead once (never the lead's 25000 twice)
    assert value.detail["direct_total"] == "10000.00" and value.detail["lead_total"] == "25000.00"


def test_unverified_crm_transactions_do_not_count(people):
    from datetime import date

    _txn(people["rm"], "SIP", "SUBMITTED-1", amount=77777, annual=77777, when=date.today())
    assert _actual(people["rm"].employee, "RM_R01") == 0


def test_period_is_the_verified_date(people, client_for):
    p = people
    pid, ops = started(client_for, p, "SIP", p["ops"])
    act(ops, pid, "evidence", sip_evidence(), versioned=False)
    from django.utils import timezone

    t = timezone.localdate()
    ny, nm = (t.year + (t.month == 12), t.month % 12 + 1)
    assert _actual(p["rm"].employee, "RM_R01", year=ny, month=nm) == 0
    assert _actual(p["rm"].employee, "RM_R01") == 25000
