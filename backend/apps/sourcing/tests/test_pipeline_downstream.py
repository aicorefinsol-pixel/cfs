"""An INTERESTED product answer on the RM pipeline opens the EXISTING downstream workflow once:
SIP / Lumpsum -> Operations request, Insurance -> Insurance V2 lead, Loan -> Loan P4. Nothing is
verified revenue, nothing is duplicated, and the DM lead lineage is kept
(SourcedProspect.origin_lead)."""

import pytest

from apps.accounts import roles
from apps.crm import pipeline
from apps.crm.models import BusinessTransaction, OpportunityProposal
from apps.leads import services as leads
from apps.sourcing.models import LoanCase, SourcedProspect, SourcingEvidence

from .conftest import ins_type  # noqa: F401
from .test_workflow import people  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def dm(make_user):
    return make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm.down@example.com")


@pytest.fixture
def opp(people, dm):  # noqa: F811
    lead = leads.create_lead(
        actor=dm, data={"name": "Meera Kapoor", "phone": "9829011122", "source": "META_ADS"}
    )
    lead = leads.assign_lead(
        actor=dm, lead_id=lead.pk, rm_id=people["rm"].employee.pk, version=lead.version
    )
    o, _ = pipeline.mark_interested(actor=people["rm"], lead_id=lead.pk)
    return o


def _answer(people, opp, product, **extra):  # noqa: F811
    prop = pipeline.propose_product(
        actor=people["rm"], opportunity_id=opp.pk, product=product, expected_amount="100000"
    )
    return pipeline.record_response(
        actor=people["rm"],
        proposal_id=prop.pk,
        version=prop.version,
        response="INTERESTED",
        interest_level="HIGH",
        extra=extra,
    )


@pytest.mark.parametrize("product", ["SIP", "LUMPSUM"])
def test_sip_and_lumpsum_open_one_operations_request_under_one_carrier(  # noqa: F811
    people,
    opp,
    product,
):
    prop = _answer(people, opp, product)
    req = prop.request
    assert req is not None and req.workflow == "OPS_REQUEST" and req.product == product
    carrier = req.parent
    assert carrier.workflow == "RM_FIRST" and carrier.origin == "PIPELINE"
    assert carrier.origin_lead_id == opp.lead_id
    assert (
        not BusinessTransaction.objects.exists() and not SourcingEvidence.objects.exists()
    )  # not revenue


def test_both_sip_and_lumpsum_share_one_carrier_and_a_repeat_is_not_duplicated(  # noqa: F811
    people,
    opp,
):
    a = _answer(people, opp, "SIP")
    b = _answer(people, opp, "LUMPSUM")
    assert a.request.parent_id == b.request.parent_id
    assert SourcedProspect.objects.filter(workflow="RM_FIRST", origin="PIPELINE").count() == 1
    assert SourcedProspect.objects.filter(workflow="OPS_REQUEST").count() == 2
    from apps.core.errors import AppError

    with pytest.raises(AppError):  # the final answer is recorded once
        pipeline.record_response(
            actor=people["rm"], proposal_id=a.pk, version=a.version + 1, response="INTERESTED"
        )
    assert SourcedProspect.objects.filter(workflow="OPS_REQUEST").count() == 2


def test_loan_opens_the_loan_p4_workflow_and_keeps_the_lead_lineage(people, opp):  # noqa: F811
    prop = _answer(people, opp, "LOAN", loan_need="Home loan")
    p = prop.request
    assert p.product == "LOAN" and p.origin_lead_id == opp.lead_id
    assert LoanCase.objects.filter(prospect=p).count() == 1
    p.refresh_from_db()
    assert p.origin_lead_id == opp.lead_id


def test_not_interested_and_callback_open_nothing(people, opp):  # noqa: F811
    prop = pipeline.propose_product(actor=people["rm"], opportunity_id=opp.pk, product="SIP")
    pipeline.record_response(
        actor=people["rm"],
        proposal_id=prop.pk,
        version=prop.version,
        response="NOT_INTERESTED",
        objection="Already invested elsewhere",
    )
    assert not SourcedProspect.objects.exists()
    assert OpportunityProposal.objects.get().response == "NOT_INTERESTED"


def test_insurance_opens_the_insurance_v2_lead_with_the_lineage(  # noqa: F811
    people,
    opp,
    ins_type,
):
    prop = _answer(people, opp, "INSURANCE", insurance_type=ins_type.pk)
    p = prop.request
    p.refresh_from_db()
    assert p.product == "INSURANCE" and p.origin_lead_id == opp.lead_id
    assert not BusinessTransaction.objects.exists()
