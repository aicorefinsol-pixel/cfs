from datetime import date, time
from datetime import datetime as dt
from decimal import Decimal
from fractions import Fraction

import pytest

from apps.core.timeutils import IST
from apps.hr_hiring import services
from apps.performance.metrics import REGISTRY, MetricContext, _load

from .conftest import do_stage, finish, ist

pytestmark = pytest.mark.django_db


def run(emp, year=2026, month=12):
    _load()
    start = date(year, month, 1)
    end = date(year + (month == 12), month % 12 + 1, 1)
    a = lambda d: dt.combine(d, time.min, tzinfo=IST)  # noqa: E731
    return REGISTRY["HR_H10"]["fn"](
        MetricContext(
            employee=emp,
            period_start=start,
            period_end=end,
            start=a(start),
            end=a(end),
            cutoff=a(end),
        )
    )


@pytest.fixture(autouse=True)
def gate_on(settings):
    settings.HR_PERFORMANCE_SCORING_ENABLED = True


def test_registered_percent_and_label():
    _load()
    assert REGISTRY["HR_H10"]["unit"] == "PERCENT"


def test_feature_gate_keeps_it_unscored(settings, hr):
    settings.HR_PERFORMANCE_SCORING_ENABLED = False
    v = run(hr.employee)
    assert v.actual is None and v.detail["pending"] == 1 and v.na_reason == "HR_RULES_NOT_CONFIRMED"


def test_no_eligible_requirement_gives_full_credit_not_na(hr):
    v = run(hr.employee)
    assert v.actual == Fraction(100) and v.applicable and v.detail["pending"] == 0
    assert v.detail["source"] == "no_eligible_requirement"


def test_active_requirement_is_pending_and_stage_credit_is_proportional(req, hr):
    do_stage(hr, req, "JD")
    v = run(hr.employee)
    assert v.detail["pending"] == 1 and v.detail["pending_reason"]
    assert v.actual == Fraction(1, 3) * 100  # 0.25 of 0.75


def test_completed_requirement_scores_full_and_no_pending(req, hr):
    finish(hr, req)
    v = run(hr.employee)
    assert (
        v.actual == Fraction(100)
        and v.detail["pending"] == 0
        and Decimal(v.detail["earned"]) == Decimal("0.750")
    )


def test_stage_credit_follows_the_performer(req, hr, hr_two, admin):
    do_stage(hr, req, "JD")
    services.reassign(
        actor=admin, req_id=req.pk, hr_owner_id=hr_two.employee.pk, reason="Cover while on leave"
    )
    do_stage(hr_two, req, "INTERVIEW", "i.pdf", b"2")
    first, second = run(hr.employee), run(hr_two.employee)
    assert (
        first.actual == Fraction(100) and first.detail["pending"] == 0
    )  # performed only JD: full credit of what they did
    assert (
        second.actual == Fraction(50) and second.detail["pending"] == 1
    )  # did Interview, owns the open Close stage


def test_cancelled_is_excluded_and_attribution_is_the_initiation_month(req, hr, admin, freeze):
    services.cancel(actor=admin, req_id=req.pk, reason="Role withdrawn")
    assert run(hr.employee).detail["source"] == "no_eligible_requirement"
    freeze(ist(2026, 12, 31, 12))
    r2 = services.create_requirement(
        actor=admin,
        title="Dec last day",
        department_id=req.department_id,
        vacancies=1,
        jd_details="",
        hr_owner_id=hr.employee.pk,
    )
    assert (r2.period_year, r2.period_month) == (2026, 12)
    assert (
        run(hr.employee, 2027, 1).detail["source"] == "no_eligible_requirement"
    )  # not counted in January
    assert run(hr.employee, 2026, 12).detail["pending"] == 1


def test_no_duplicate_credit_for_the_same_stage(req, hr):
    do_stage(hr, req, "JD")
    from django.db import IntegrityError, transaction

    from apps.hr_hiring.models import StageRecord

    with pytest.raises(IntegrityError), transaction.atomic():
        StageRecord.objects.create(
            requirement=req,
            stage="JD",
            completed_at=req.initiated_at,
            completed_by=hr.employee,
            credit=Decimal("0.25"),
        )


def test_matrix_version_is_frozen_on_the_requirement(req, hr, admin, freeze):
    services.create_matrix_version(
        actor=admin, jd="0.5", interview="0.125", close="0.125", effective_from=date(2026, 12, 14)
    )
    do_stage(hr, req, "JD")
    assert req.stages.get(stage="JD").credit == Decimal("0.250")  # v1 weights still apply
    r2 = services.create_requirement(
        actor=admin,
        title="Second role",
        department_id=req.department_id,
        vacancies=1,
        jd_details="",
        hr_owner_id=hr.employee.pk,
    )
    assert r2.matrix.version == 2
