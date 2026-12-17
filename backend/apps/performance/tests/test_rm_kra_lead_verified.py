"""RM KPI R01-R04 actuals from verified CFS Lead business flow through the separate RM KRA
configuration (targets, override, scoring); other roles' KRA is not involved."""
# ruff: noqa: F811

from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.org.models import Department
from apps.sourcing.models import Product, SourcedProspect, SourcingEvidence, SourcingStatus

from .test_kra_rm_items_engine import D, _calc, _joined, _override, _score
from .test_rm_plan_end_to_end import _activate_rm_plan, at, people  # noqa: F401

pytestmark = pytest.mark.django_db


def _verified_lead(
    people, *, amount, event, creator=None, owner=None, product=Product.SIP, voided=False
):
    dept = Department.objects.filter(code="OPS").first() or Department.objects.first()
    with at(2026, 12, 1, 10, 0):
        p = SourcedProspect.objects.create(
            product=product,
            name="Lead Client",
            name_key="lead client",
            mobile="9500000077",
            source_employee=creator,
            processing_department=dept,
            client_owner=owner,
            created_by=people["rm"].user,
            status=SourcingStatus.COMPLETED,
            stage="VERIFIED",
            estimated_value=Decimal("9999999"),
        )
        SourcingEvidence.objects.create(
            prospect=p,
            product=product,
            reference=f"REF-{p.pk}",
            event_date=event,
            amount=amount,
            proof_ref="proof.pdf",
            submitted_by=people["rm"].user,
            auto_verified_at=timezone.now(),
            **({"voided_at": timezone.now(), "void_reason": "reversed"} if voided else {}),
        )
    return p


def test_rm_kra_scores_lead_verified_actual_against_the_rm_kra_target(people):
    _activate_rm_plan(people)
    _joined(people)
    _verified_lead(people, amount=Decimal("100000"), event=date(2026, 12, 2), owner=people["rm"])
    record = _calc(people)
    score = _score(record, "RM_R01")
    assert score.actual_value == D("100000")  # verified lead amount, never the 9,999,999 estimate
    assert score.target_value == D("200000")  # from the RM KRA plan (PER_MONTH), not hard-coded
    assert score.achievement_pct == D("50")


def test_rm_target_override_applies_to_the_lead_verified_actual(people):
    _activate_rm_plan(people)
    _joined(people)
    _override(people, value="100000", kpi="RM_R01")  # RM KRA configuration: target changed
    _verified_lead(people, amount=Decimal("100000"), event=date(2026, 12, 2), owner=people["rm"])
    score = _score(_calc(people), "RM_R01")
    assert score.target_value == D("100000") and score.achievement_pct == D("100")


def test_voided_or_unverified_lead_business_is_not_an_actual(people):
    _activate_rm_plan(people)
    _joined(people)
    _verified_lead(
        people, amount=Decimal("100000"), event=date(2026, 12, 2), owner=people["rm"], voided=True
    )
    p = _verified_lead(people, amount=Decimal("50000"), event=date(2026, 12, 3), owner=people["rm"])
    SourcedProspect.objects.filter(pk=p.pk).update(status=SourcingStatus.ASSIGNED)
    assert _score(_calc(people), "RM_R01").actual_value == 0


def test_original_creator_rm_gets_the_source_contribution_once(people):
    _activate_rm_plan(people)
    _joined(people)
    _verified_lead(
        people,
        amount=Decimal("80000"),
        event=date(2026, 12, 2),
        creator=people["rm"].user and people["rm"],
        owner=people["rm"],
    )
    assert _score(_calc(people), "RM_R01").actual_value == D("80000")  # creator AND client RM: once
