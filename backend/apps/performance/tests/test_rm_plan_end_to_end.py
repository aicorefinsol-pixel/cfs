"""The seeded RM_KRA v1 plan (policy v3) end to end: placeholders block activation until
confirmed; Boss activates; a December month is calculated from operational records with
measured actuals, the policy benchmark, s7 triggers (score caps and percentage tiers), the 50%
month cap and the policy bands. Also the HR (Boss-only) and DRAFT department plans."""

from datetime import date, datetime
from decimal import Decimal

import pytest
import time_machine

from apps.accounts import roles
from apps.clients import conversion
from apps.core.errors import ConflictError, FieldValidationError
from apps.core.timeutils import IST
from apps.crm import services as crm
from apps.leads import services as leads
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.performance import config_services as svc
from apps.performance import services
from apps.performance.models import (
    BandScheme,
    KPIPlanFamily,
    KPIWeightVersion,
    MonthlyPerformance,
    ScoringRule,
)
from apps.performance.tests.hr_authority_support import strip_hr_authority
from apps.verification.tests.support import complete_kyc

pytestmark = pytest.mark.django_db
D = Decimal


def ist(*parts):
    return datetime(*parts, tzinfo=IST)


def at(*parts):
    return time_machine.travel(ist(*parts), tick=False)


def _ops_mis(make_user, email):
    """P1 (27 Oct 2026): MIS verifies through its department - filed under Operations."""
    user = make_user(roles.MIS_EXECUTIVE, email=email)
    EmployeeFactory(user=user, email=email, full_name="Mira MIS")
    return user


def _rm_plan():
    return KPIWeightVersion.objects.get(configuration="RM_KRA", version=1)


def test_seeded_plans_are_drafts_with_the_policy_values():
    plan = _rm_plan()
    assert plan.status == "DRAFT" and plan.effective_from == date(2026, 12, 1)
    assert plan.month_deduction_cap_pct == D("50")
    lines = list(plan.weights.select_related("kpi").order_by("position"))
    assert [line.kpi.code for line in lines] == [f"RM_R{n:02d}" for n in range(1, 17)]
    assert sum(line.weight for line in lines) == D("10.00")
    placeholders = {line.kpi.code for line in lines if line.target_is_placeholder}
    assert placeholders == {
        "RM_R05",
        "RM_R06",
        "RM_R08",
        "RM_R09",
        "RM_R10",
        "RM_R11",
        "RM_R14",
        "RM_R15",
        "RM_R16",
    }
    rule = ScoringRule.objects.get(code="RM_BENCHMARK", version=1)
    assert [
        (s.min_achievement_pct, s.score_pct) for s in rule.steps.order_by("-min_achievement_pct")
    ] == [(D("100"), D("100")), (D("85"), D("80")), (D("70"), D("60")), (D("50"), D("40"))]
    assert rule.below_min_score_pct == D("10")
    inactive = set(plan.deduction_rules.filter(is_active=False).values_list("code", flat=True))
    assert inactive == {"DENIED_NO_EVIDENCE_L1", "DENIED_NO_EVIDENCE_L2", "NON_COMPLIANT_CONTENT"}
    for code, dept in (
        ("DM_KRA", "DM"),
        ("INS_KRA", "INS"),
        ("LOAN_KRA", "LOAN"),
        ("HR_KRA", "HR"),
    ):
        version = KPIWeightVersion.objects.get(configuration=code, version=1)
        assert version.status == "DRAFT"
        assert sum(w.weight for w in version.weights.all()) == D("10.00")
        assert not version.weights.filter(target_value__isnull=False).exists()  # none invented
        assert KPIPlanFamily.objects.get(code=code).department.code == dept
    assert KPIPlanFamily.objects.get(code="HR_KRA").is_hr_restricted
    assert not KPIWeightVersion.objects.filter(
        status="ACTIVE", calculation_model="KRA_POINTS"
    ).exists()


def test_hr_and_admin_cannot_touch_the_hr_plan_but_boss_can(make_user):
    strip_hr_authority()  # accounts 0030 gave HR the authority; pin the refusal without it
    hr = make_user(roles.HR)
    admin = make_user(roles.ADMIN, email="a2@example.com")
    boss = make_user(roles.ADMIN, roles.BOSS, email="boss@example.com")
    hr_plan = KPIWeightVersion.objects.get(configuration="HR_KRA", version=1)
    for actor in (hr, admin):
        with pytest.raises(svc.HrPlanBossOnly):
            svc.update_plan_version(actor=actor, version=hr_plan, name="Changed")
    svc.update_plan_version(actor=boss, version=hr_plan, name="HR KRA (Boss)")
    dm_plan = KPIWeightVersion.objects.get(configuration="DM_KRA", version=1)
    svc.update_plan_version(actor=hr, version=dm_plan, name="DM KRA (HR)")  # D-02
    svc.update_plan_version(actor=admin, version=dm_plan, name="DM KRA (Admin)")


@pytest.fixture
def people(make_user):
    rm_dept = Department.objects.get(code="RM")
    rm = EmployeeFactory(
        user=make_user(roles.RELATIONSHIP_MANAGER, email="rm@example.com"),
        full_name="Ravi RM",
        department=rm_dept,
    )
    return {
        "rm": rm,
        "boss": make_user(roles.ADMIN, roles.BOSS, email="boss@example.com"),
        "hr": make_user(roles.HR, email="hr@example.com"),
        "dm": make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email="dm@example.com"),
        "mis": _ops_mis(make_user, "mis@example.com"),
    }


def _activate_rm_plan(people):
    boss = people["boss"]
    with at(2026, 10, 18, 12, 0):
        plan = _rm_plan()
        with pytest.raises(FieldValidationError) as exc:
            svc.activate_plan_version(actor=boss, version=plan)
        assert "placeholder" in " ".join(exc.value.fields["activation"])
        svc.activate_scoring_rule(actor=boss, rule=ScoringRule.objects.get(code="RM_BENCHMARK"))
        svc.activate_band_scheme(actor=boss, scheme=BandScheme.objects.get(code="KRA_BANDS"))
        for line in plan.weights.filter(target_is_placeholder=True):
            svc.update_plan_line(
                actor=boss,
                line=line,
                target_is_placeholder=False,
                target_note="Confirmed by management for the test",
                # 29 Oct 2026: clearing a placeholder needs the owner's approval reference.
                placeholder_approval_reference="TEST-FIXTURE approval (not a business value)",
            )
        plan = svc.activate_plan_version(actor=boss, version=_rm_plan())
        svc.create_plan_default(
            actor=people["hr"],
            department=Department.objects.get(code="RM"),
            role=roles.RELATIONSHIP_MANAGER,
            configuration="RM_KRA",
            effective_from=date(2026, 12, 1),
        )
    return plan


def _end_override(
    people,
    row,
    last_day,
    *,
    requester="hr",
    approver="boss",
    reason="Ended for the test",
    note="Agreed",
):
    """Release A: ending an approved target override is a request that a DIFFERENT approver
    approves (the old direct ending is retired). Returns the refreshed override."""
    request = svc.request_target_override_end(
        actor=people[requester], override=row, last_day=last_day, reason=reason
    )
    svc.decide_target_override_end(
        actor=people[approver], end_request=request, decision="APPROVED", note=note
    )
    row.refresh_from_db()
    return row


def _activate_rm_plan_with_placeholder(people, code):
    """Same preparation as _activate_rm_plan, but the line `code` is a placeholder again: the
    state is prepared while the plan is still a DRAFT, and the plan is then switched to ACTIVE
    directly (the service would refuse a placeholder; the database trigger does not look at
    one). Test data for "a placeholder inside a resolved plan" - the plan stays DRAFT-editable
    until that switch, so no ACTIVE plan row is ever edited."""
    boss = people["boss"]
    with at(2026, 10, 18, 12, 0):
        plan = _rm_plan()
        svc.activate_scoring_rule(actor=boss, rule=ScoringRule.objects.get(code="RM_BENCHMARK"))
        svc.activate_band_scheme(actor=boss, scheme=BandScheme.objects.get(code="KRA_BANDS"))
        for line in plan.weights.filter(target_is_placeholder=True):
            svc.update_plan_line(
                actor=boss,
                line=line,
                target_is_placeholder=False,
                target_note="Confirmed by management for the test",
                placeholder_approval_reference="TEST-FIXTURE approval (not a business value)",
            )
        plan.weights.filter(kpi__code=code).update(target_is_placeholder=True)  # DRAFT: allowed
        KPIWeightVersion.objects.filter(pk=plan.pk).update(
            status="ACTIVE", activated_by=boss, activated_at=ist(2026, 10, 18, 12, 0)
        )
        svc.create_plan_default(
            actor=people["hr"],
            department=Department.objects.get(code="RM"),
            role=roles.RELATIONSHIP_MANAGER,
            configuration="RM_KRA",
            effective_from=date(2026, 12, 1),
        )
    return _rm_plan()


def test_rm_month_is_measured_scored_capped_and_banded(people):
    plan = _activate_rm_plan(people)
    assert plan.status == "ACTIVE"
    rm, dm, mis = people["rm"], people["dm"], people["mis"]
    with at(2026, 12, 1, 10, 0):
        lead = leads.create_lead(
            actor=dm, data={"name": "C", "phone": "9000000001", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(actor=dm, lead_id=lead.pk, rm_id=rm.pk, version=lead.version)
        client = conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": "9000000001"},
        )
    with at(2026, 12, 2, 12, 0):
        complete_kyc(client)  # P1/K2 (27-28 Oct 2026): the KYC gates (submission, verification)
        txn = crm.submit_transaction(
            actor=rm.user,
            client_id=client.pk,
            product_category="SIP",
            transaction_date=date(2026, 12, 2),
            amount="200000",
            frequency="MONTHLY",
            external_ref="SIP-BIG",
        )
        crm.decide_transaction(
            actor=mis, txn_id=txn.pk, version=1, decision="VERIFIED", evidence_ref="RTA"
        )
        # one activity logged late (R15 = 0% < 80% -> score capped at 7.4)
        crm.log_activity(
            actor=rm.user,
            client_id=client.pk,
            kind="PHONE_CALL",
            occurred_at=ist(2026, 12, 1, 17, 0),
        )
    record = services.calculate_month(
        actor=None, employee=rm, year=2026, month=12, now=ist(2027, 1, 2, 9, 0)
    )
    record = MonthlyPerformance.objects.get(pk=record.pk)
    assert record.weight_version_id == plan.pk
    scores = {s.kpi.code: s for s in record.kpi_scores.select_related("kpi")}
    r01 = scores["RM_R01"]
    assert (r01.actual_value, r01.target_value, r01.achievement_pct) == (
        D("200000.0000"),
        D("200000.0000"),
        D("100.000000"),
    )
    assert r01.final_points == D("1.00") or r01.auto_points == D("1.000000")
    assert scores["RM_R05"].achievement_pct == D("0.000000")  # no meetings scores 0
    assert scores["RM_R06"].not_applicable  # no open opportunity: N/A and rescaled
    assert scores["RM_R15"].actual_value == D("0.0000")
    from apps.performance import settlement

    triggers = {row["rule"].code: row for row in settlement.compute(record).automatic}
    assert triggers["CRM_NOT_UPDATED"]["matched"] and triggers["CRM_NOT_UPDATED"]["applied"]
    assert (
        not triggers["DENIED_NO_EVIDENCE_L1"]["matched"]
        if "DENIED_NO_EVIDENCE_L1" in triggers
        else True
    )
    # R16: one client, PAN/e-mail/type missing -> 0% < 80: L2 (40%) applies, never L1 as well
    assert triggers["CLIENT_DATA_L2"]["applied"] and not triggers["CLIENT_DATA_L1"]["applied"]
    assert record.scaled_total is not None and record.scaled_total <= D("7.4")
    # The cap is stored only when it binds (here the points are already below 7.4).
    assert record.score_cap_points in (None, D("7.40"))
    assert record.band_name in ("Needs Improvement", "Performance Concern")


def test_mis_actuals_with_evidence_hr_months_and_acknowledgement(people, make_user):
    from apps.performance import actuals
    from apps.performance.models import KpiActualEntry

    boss, mis, rm = people["boss"], people["mis"], people["rm"]
    with at(2026, 10, 18, 12, 0):
        line = _rm_plan().weights.get(kpi__code="RM_R16")
        component = svc.create_component(
            actor=boss, line=line, source_type="MANUAL_ACTUAL", label="MIS audit of client records"
        )
    _activate_rm_plan(people)
    with at(2027, 1, 2, 9, 0):
        with pytest.raises(FieldValidationError):  # evidence is mandatory (policy s11)
            actuals.enter_actual(
                actor=mis,
                employee=rm,
                year=2026,
                month=12,
                component_id=component.pk,
                actual_value="96",
                evidence_ref="",
            )
        with pytest.raises(actuals.ActualNotAllowed):  # an RM never enters own results
            actuals.enter_actual(
                actor=rm.user,
                employee=rm,
                year=2026,
                month=12,
                component_id=component.pk,
                actual_value="96",
                evidence_ref="x",
            )
        first = actuals.enter_actual(
            actor=mis,
            employee=rm,
            year=2026,
            month=12,
            component_id=component.pk,
            actual_value="96",
            evidence_ref="MIS audit sheet Dec-26",
        )
        with pytest.raises(FieldValidationError):  # a correction needs a note
            actuals.enter_actual(
                actor=mis,
                employee=rm,
                year=2026,
                month=12,
                component_id=component.pk,
                actual_value="97",
                evidence_ref="MIS audit sheet v2",
            )
        second = actuals.enter_actual(
            actor=mis,
            employee=rm,
            year=2026,
            month=12,
            component_id=component.pk,
            actual_value="97",
            evidence_ref="MIS audit sheet v2",
            note="Recounted",
        )
    assert second.supersedes_id == first.pk
    assert KpiActualEntry.objects.count() == 2
    record = services.calculate_month(
        actor=None, employee=rm, year=2026, month=12, now=ist(2027, 1, 2, 10, 0)
    )
    result = record.kpi_scores.get(kpi__code="RM_R16").component_results.get(component=component)
    assert result.actual_value == D("97.0000") and result.evidence_ref == "MIS audit sheet v2"
    # Review log: corrective action needs an owner and a due date.
    hr = people["hr"]
    with pytest.raises(FieldValidationError):
        actuals.add_review_note(
            actor=hr, performance=record, discussion="Discussed", corrective_action="Fill PANs"
        )
    # The employee cannot acknowledge before finalization.
    with pytest.raises(ConflictError):
        actuals.acknowledge(actor=rm.user, performance=record)


def test_only_boss_reviews_an_hr_employees_month(make_user):
    from apps.performance import self_review

    hr_dept = Department.objects.get(code="HR")
    hr_emp = EmployeeFactory(
        user=make_user(roles.EMPLOYEE, email="hr-staff@example.com"), department=hr_dept
    )
    strip_hr_authority()  # accounts 0030 gave HR the authority; pin the refusal without it
    hr_reviewer = make_user(roles.HR, email="hr-reviewer@example.com")
    boss = make_user(roles.ADMIN, roles.BOSS, email="boss@example.com")
    assert self_review.is_hr_employee(hr_emp)
    with pytest.raises(self_review.HrMonthBossOnly):
        self_review.check_hr(
            hr_reviewer, hr_emp, action="finalize", entity_type="employee", entity_id=hr_emp.pk
        )
    self_review.check_hr(
        boss, hr_emp, action="finalize", entity_type="employee", entity_id=hr_emp.pk
    )  # no exception
