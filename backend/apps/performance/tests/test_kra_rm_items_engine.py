"""Coordinated KRA / RM metrics implementation (23 Oct 2026): KRA-engine behaviour of items
B (pending R10 cases block finalization), D (provisional and pro-rated PER_WORKING_DAY
targets), E (finalized history and stored evidence), F (KRA targets only from the plan or an
employee override), G (per-employee KPI target overrides), L (HR re-score uses the engine's
scoring) and M (acknowledgement per finalization round).

The seeded RM_KRA v1 plan is activated for December 2026 as in test_rm_plan_end_to_end
(R08 = 20 calls per working day, R11 = 2 meetings per working day; R01 is per month)."""
# ruff: noqa: F811  (the shared `people` fixture is imported, then requested by name)

from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounts import roles
from apps.calendars.services import working_days
from apps.core.errors import AppError, ConflictError, FieldValidationError
from apps.leads import services as leads
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.performance import actuals, kra_engine, review_services, services
from apps.performance import config_services as svc
from apps.performance.models import (
    KPI,
    AppendOnly,
    EmployeeTargetOverride,
    MonthAcknowledgement,
    MonthlyPerformance,
    ScoringRule,
)
from apps.performance.self_review import SelfReviewForbidden
from apps.verification.tests.support import complete_kyc

from .test_rm_plan_end_to_end import (
    _activate_rm_plan,
    _end_override,
    at,
    ist,
    people,  # noqa: F401  (shared fixture)
)

pytestmark = pytest.mark.django_db
D = Decimal
CLOSED = (2027, 1, 4, 9, 0)  # Monday after the month: every December window is over


def _calc(people, now=CLOSED):
    record = services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(*now)
    )
    return MonthlyPerformance.objects.get(pk=record.pk)


def _score(record, code):
    return record.kpi_scores.get(kpi__code=code)


def _result(record, code):
    return _score(record, code).component_results.get()


def _days(first, last):
    return len(working_days(first, last))


def _joined(people, joined=date(2026, 1, 1), left=None):
    Employee.objects.filter(pk=people["rm"].pk).update(date_of_joining=joined, date_of_leaving=left)
    people["rm"].refresh_from_db()


def _sql(statement, params=()):
    with connection.cursor() as cur:
        cur.execute(statement, params)
        return cur.rowcount


def _refused(statement, params=()):
    with pytest.raises(IntegrityError), transaction.atomic():
        _sql(statement, params)


def _sip(people, amount):
    from apps.clients import conversion
    from apps.crm import services as crm

    rm, dm, mis = people["rm"], people["dm"], people["mis"]
    with at(2026, 12, 1, 10, 0):
        lead = leads.create_lead(
            actor=dm, data={"name": "C", "phone": "9500000099", "source": "REFERRAL"}
        )
        lead = leads.assign_lead(actor=dm, lead_id=lead.pk, rm_id=rm.pk, version=lead.version)
        client = conversion.convert(
            actor=rm.user,
            lead_id=lead.pk,
            version=lead.version,
            data={"name": "C", "mobile": "9500000099"},
        )
    with at(2026, 12, 2, 12, 0):
        complete_kyc(client)  # P1/K2 (27-28 Oct 2026): the KYC gates (submission, verification)
        txn = crm.submit_transaction(
            actor=rm.user,
            client_id=client.pk,
            product_category="SIP",
            transaction_date=date(2026, 12, 2),
            amount=amount,
            frequency="MONTHLY",
            external_ref="SIP-L",
        )
        crm.decide_transaction(
            actor=mis, txn_id=txn.pk, version=1, decision="VERIFIED", evidence_ref="RTA"
        )


def _finalize(people, record):
    hr = people["hr"]
    record = review_services.submit(actor=hr, performance=record, version=record.version)
    return review_services.finalize(actor=hr, performance=record, version=record.version)


# --- D: provisional and pro-rated targets -------------------------------------------------------


def test_a_provisional_month_uses_only_the_completed_working_days(people):
    _activate_rm_plan(people)
    _joined(people)
    record = _calc(people, now=(2026, 12, 10, 10, 0))
    days = _days(date(2026, 12, 1), date(2026, 12, 9))
    assert _score(record, "RM_R08").target_value == D(20 * days)
    info = _result(record, "RM_R08").metric_detail["target_info"]
    assert info == {
        "source": "PLAN",
        "override_id": None,
        "value": "20.0000",
        "basis": "PER_WORKING_DAY",
        "eligible_working_days": days,
        "eligible_from": "2026-12-01",
        "eligible_to": "2026-12-09",
    }
    assert _score(record, "RM_R01").target_value == D("200000")  # PER_MONTH: never pro-rated


def test_a_closed_month_uses_every_working_day(people):
    _activate_rm_plan(people)
    _joined(people)
    record = _calc(people)
    assert _score(record, "RM_R08").target_value == D(
        20 * _days(date(2026, 12, 1), date(2026, 12, 31))
    )


def test_a_joiner_and_a_leaver_are_pro_rated_on_per_working_day_lines_only(people):
    _activate_rm_plan(people)
    _joined(people, joined=date(2026, 12, 15))
    joiner = _calc(people)
    assert _score(joiner, "RM_R08").target_value == D(
        20 * _days(date(2026, 12, 15), date(2026, 12, 31))
    )
    assert _score(joiner, "RM_R11").target_value == D(
        2 * _days(date(2026, 12, 15), date(2026, 12, 31))
    )
    assert _score(joiner, "RM_R01").target_value == D("200000")
    _joined(people, left=date(2026, 12, 10))
    leaver = _calc(people)
    assert _score(leaver, "RM_R08").target_value == D(
        20 * _days(date(2026, 12, 1), date(2026, 12, 10))
    )
    assert _result(leaver, "RM_R08").metric_detail["target_info"]["eligible_to"] == "2026-12-10"


def test_no_eligible_working_day_is_not_applicable_never_zero(people):
    _activate_rm_plan(people)
    _joined(people)
    record = _calc(people, now=(2026, 12, 1, 10, 0))  # nothing completed yet
    score = _score(record, "RM_R08")
    assert score.not_applicable
    assert _result(record, "RM_R08").na_reason == kra_engine.NA.NO_ELIGIBLE_WORKING_DAYS


def test_an_employee_who_left_before_the_month_is_not_calculated(people):
    _activate_rm_plan(people)
    _joined(people, left=date(2026, 11, 20))
    with pytest.raises(kra_engine.NotEmployedInPeriod):
        _calc(people)


def test_the_leaving_date_cannot_be_before_the_joining_date(people, client_for, make_user):
    _joined(people, joined=date(2026, 6, 1))
    admin = make_user(roles.ADMIN, email="admin-org@example.com")
    rm = people["rm"]
    response = client_for(admin).patch(
        f"/api/v1/employees/{rm.pk}/",
        {"version": rm.version, "date_of_leaving": "2026-05-31"},
        format="json",
    )
    assert response.status_code == 400 and "date_of_leaving" in response.json()["fields"]
    response = client_for(admin).patch(
        f"/api/v1/employees/{rm.pk}/",
        {"version": rm.version, "date_of_leaving": "2026-12-10"},
        format="json",
    )
    assert response.status_code == 200 and response.json()["date_of_leaving"] == "2026-12-10"


# --- G / F: per-employee target overrides --------------------------------------------------------


def _override(
    people, value="10", start=date(2026, 12, 1), end=None, actor=None, kpi="RM_R08", approve=True
):
    """HR proposes; since 29 Oct 2026 the override takes effect only once another authorized
    approver (here the Boss) approves it."""
    with at(2026, 11, 20, 10, 0):
        row = svc.create_target_override(
            actor=actor or people["hr"],
            employee=people["rm"],
            kpi=KPI.objects.get(code=kpi),
            target_value=value,
            effective_from=start,
            effective_to=end,
            reason="Ramp-up month agreed with the RM",
        )
        if approve:
            row = svc.decide_target_override(
                actor=people["boss"],
                override=row,
                decision="APPROVED",
                note="Approved for the test",
            )
        return row


def test_an_employee_override_wins_over_the_plan_target(people):
    _activate_rm_plan(people)
    _joined(people)
    row = _override(people, value="10")
    record = _calc(people)
    days = _days(date(2026, 12, 1), date(2026, 12, 31))
    assert _score(record, "RM_R08").target_value == D(10 * days)
    info = _result(record, "RM_R08").metric_detail["target_info"]
    assert info["source"] == "OVERRIDE" and info["override_id"] == row.pk
    # Every other line and every other employee keeps the plan's target.
    assert _result(record, "RM_R11").metric_detail["target_info"]["source"] == "PLAN"
    assert _score(record, "RM_R11").target_value == D(2 * days)


def test_override_validation_and_authority(people, make_user):
    _activate_rm_plan(people)
    _override(people, value="10")
    with pytest.raises(ConflictError):  # overlapping period for the same KPI
        _override(people, value="12", start=date(2026, 12, 15))
    with pytest.raises(FieldValidationError) as exc:  # higher-is-better needs a target > 0
        _override(people, value="0", kpi="RM_R11")
    assert "target_value" in exc.value.fields
    other = KPI.objects.filter(is_active=True).exclude(code__startswith="RM_").first()
    with pytest.raises(FieldValidationError) as exc:  # not a measured line of the RM plans
        _override(people, kpi=other.code)
    assert "kpi" in exc.value.fields
    with pytest.raises(FieldValidationError):  # the reason is mandatory
        with at(2026, 11, 20, 10, 0):
            svc.create_target_override(
                actor=people["hr"],
                employee=people["rm"],
                kpi=KPI.objects.get(code="RM_R11"),
                target_value="1",
                effective_from=date(2026, 12, 1),
                reason=" ",
            )
    # Nobody sets their own target: an HR user who is also an RM employee.
    hr_rm = make_user(roles.HR, email="hr-rm@example.com")
    me = EmployeeFactory(user=hr_rm, department=Department.objects.get(code="RM"))
    with pytest.raises(SelfReviewForbidden), at(2026, 11, 20, 10, 0):
        svc.create_target_override(
            actor=hr_rm,
            employee=me,
            kpi=KPI.objects.get(code="RM_R08"),
            target_value="5",
            effective_from=date(2026, 12, 1),
            reason="My own target",
        )


def test_override_api_permissions(people, client_for):
    _activate_rm_plan(people)
    url = "/api/v1/performance/target-overrides/"
    body = {
        "employee": people["rm"].pk,
        "kpi": KPI.objects.get(code="RM_R08").pk,
        "target_value": "15",
        "effective_from": "2026-12-01",
        "reason": "Agreed ramp-up",
    }
    assert client_for(people["rm"].user).post(url, body, format="json").status_code == 403
    assert client_for(people["rm"].user).get(url).status_code == 403
    created = client_for(people["hr"]).post(url, body, format="json")
    assert created.status_code == 201, created.content
    assert created.json()["status"] == "PROPOSED"
    listed = client_for(people["hr"]).get(url, {"employee": people["rm"].pk})
    assert [r["id"] for r in listed.json()] == [created.json()["id"]]
    # 29 Oct 2026: a proposal is approved (by an Admin / Boss other than the proposer), then ended.
    decide = f"{url}{created.json()['id']}/decide/"
    assert (
        client_for(people["hr"]).post(decide, {"decision": "APPROVED"}, format="json").status_code
        == 403
    )
    approved = client_for(people["boss"]).post(
        decide, {"decision": "APPROVED", "note": "Agreed ramp-up"}, format="json"
    )
    assert approved.status_code == 200, approved.content
    assert approved.json()["status"] == "APPROVED"
    assert approved.json()["decided_by"] == people["boss"].pk
    # Release A: the old direct ending is retired (410, nothing changes); ending is a request
    # that a different approver decides.
    override_id = created.json()["id"]
    retired = client_for(people["hr"]).post(
        f"{url}{override_id}/end/", {"last_day": "2026-12-31"}, format="json"
    )
    assert retired.status_code == 410 and retired.json()["code"] == "target_override_end_retired"
    assert EmployeeTargetOverride.objects.get(pk=override_id).ended_at is None
    requested = client_for(people["hr"]).post(
        f"{url}{override_id}/end-requests/",
        {"last_day": "2026-12-31", "reason": "Ramp-up is over"},
        format="json",
    )
    assert requested.status_code == 201, requested.content
    assert requested.json()["status"] == "PROPOSED"
    decide_end = (
        f"/api/v1/performance/target-override-end-requests/{requested.json()['id']}/decide/"
    )
    assert (
        client_for(people["hr"])
        .post(decide_end, {"decision": "APPROVED", "note": "ok"}, format="json")
        .status_code
        == 403
    )
    ended = client_for(people["boss"]).post(
        decide_end, {"decision": "APPROVED", "note": "Agreed"}, format="json"
    )
    assert ended.status_code == 200, ended.content
    assert ended.json()["override_effective_to"] == "2026-12-31"
    assert ended.json()["decided_by"] == people["boss"].pk
    assert ended.json()["requested_by"] == people["hr"].pk
    assert EmployeeTargetOverride.objects.get(pk=override_id).ended_by_id == people["boss"].pk


def test_an_override_is_never_deleted_or_edited_only_ended(people):
    _activate_rm_plan(people)
    row = _override(people)
    _refused("DELETE FROM performance_target_override WHERE id = %s", [row.pk])
    _refused("UPDATE performance_target_override SET target_value = 99 WHERE id = %s", [row.pk])
    _refused(
        "UPDATE performance_target_override SET effective_to = '2026-12-31' WHERE id = %s", [row.pk]
    )  # ending without who / when
    _refused(
        "UPDATE performance_target_override SET status = 'REJECTED' WHERE id = %s", [row.pk]
    )  # a decision is final
    with pytest.raises(AppendOnly):
        row.delete()
    with at(2026, 11, 25, 10, 0):
        _end_override(people, row, date(2026, 12, 15))
    row.refresh_from_db()
    assert row.effective_to == date(2026, 12, 15) and row.ended_by == people["boss"]
    _refused(
        "UPDATE performance_target_override SET effective_to = '2026-12-31', "
        "ended_at = now() WHERE id = %s",
        [row.pk],
    )  # extending is not ending
    # Ended on 15 Dec: the month's last day (the resolution day, D9) uses the plan again.
    _joined(people)
    assert _result(_calc(people), "RM_R08").metric_detail["target_info"]["source"] == "PLAN"


# --- B: pending R10 cases block finalization --------------------------------------------------


def test_a_pending_r10_case_blocks_finalization_until_recalculated(people):
    _activate_rm_plan(people)
    _joined(people)
    with at(2026, 12, 31, 17, 30):  # Thu; 1 working hour left, deadline Fri 1 Jan 10:30
        lead = leads.create_lead(
            actor=people["dm"], data={"name": "L", "phone": "9500000001", "source": "META_ADS"}
        )
        leads.assign_lead(
            actor=people["dm"], lead_id=lead.pk, rm_id=people["rm"].pk, version=lead.version
        )
    record = _calc(people, now=(2027, 1, 1, 9, 0))  # month closed, window still open
    assert _result(record, "RM_R10").metric_detail["pending"] == 1
    hr = people["hr"]
    record = review_services.submit(actor=hr, performance=record, version=record.version)
    with pytest.raises(review_services.FinalizationBlocked) as exc:
        review_services.finalize(actor=hr, performance=record, version=record.version)
    assert "response window" in " ".join(exc.value.fields["blockers"])
    record = review_services.return_for_recalculation(
        actor=hr,
        performance=record,
        version=record.version,
        reason="R10 window over",
        now=ist(2027, 1, 4, 9, 0),
    )
    detail = _result(record, "RM_R10").metric_detail
    assert detail["pending"] == 0 and len(detail["missed_assignment_ids"]) == 1
    record = _finalize(people, record)
    assert record.status == "FINALIZED"


# --- E: finalized history and evidence ----------------------------------------------------------


def test_a_finalized_month_keeps_its_figures_and_evidence(people):
    _activate_rm_plan(people)
    _joined(people)
    record = _finalize(people, _calc(people))
    stored = {s.kpi.code: (s.target_value, s.final_points) for s in record.kpi_scores.all()}
    detail = _result(record, "RM_R16").metric_detail
    assert "complete_client_ids" in detail and "target_info" in detail
    # A later target override would change the month: refused.
    with pytest.raises(ConflictError):
        _override(people)
    # Recalculation is refused and nothing moved.
    with pytest.raises(AppError) as refused:
        _calc(people, now=(2027, 2, 1, 9, 0))
    assert refused.value.status_code == 409
    record.refresh_from_db()
    assert {s.kpi.code: (s.target_value, s.final_points) for s in record.kpi_scores.all()} == stored


# --- L: HR re-score uses the engine's scoring -----------------------------------------------------


def test_hr_rescore_scores_a_proportional_rule_proportionally(people):
    _activate_rm_plan(people)
    _joined(people)
    _sip(people, "100000")  # R01 target 200000 per month -> achievement 50%
    record = _calc(people)
    score = _score(record, "RM_R01")
    assert score.achievement_pct == D("50")
    rule = ScoringRule.objects.create(
        code="PROP_TEST",
        version=1,
        name="Proportional",
        status="ACTIVE",
        effective_from=date(2026, 1, 1),
        method="PROPORTIONAL",
    )
    type(score).objects.filter(pk=score.pk).update(scoring_rule=rule)
    score.refresh_from_db()
    review_services._rescore_kpi(score)
    score.refresh_from_db()
    # Proportional: credit = achievement (50%). The old steps path gave the rule's (empty)
    # steps / below-minimum value instead.
    assert score.benchmark_pct == kra_engine.score_pct(rule, Fraction(50)) == D("50")
    assert score.auto_points == kra_engine.kpi_points(score.weight, D("50"))


def test_hr_rescore_of_a_steps_rule_matches_the_engine(people):
    _activate_rm_plan(people)
    _joined(people)
    record = _calc(people)
    score = _score(record, "RM_R01")
    before = (score.benchmark_pct, score.auto_points)
    review_services._rescore_kpi(score)
    score.refresh_from_db()
    assert (score.benchmark_pct, score.auto_points) == before


# --- M: acknowledgement lifecycle ----------------------------------------------------------------


def test_each_finalization_is_acknowledged_and_the_history_is_kept(people):
    _activate_rm_plan(people)
    _joined(people)
    rm, hr = people["rm"], people["hr"]
    record = _finalize(people, _calc(people))
    with at(2027, 1, 5, 10, 0):
        record = actuals.acknowledge(actor=rm.user, performance=record)
    first = record.employee_acknowledged_at
    assert actuals.current_acknowledgement(record) == first
    with at(2027, 1, 5, 11, 0):  # idempotent within the round
        actuals.acknowledge(actor=rm.user, performance=record)
    assert MonthAcknowledgement.objects.count() == 1
    with at(2027, 1, 6, 10, 0):
        record = review_services.reopen(
            actor=hr, performance=record, version=record.version, reason="Correction requested"
        )
    with pytest.raises(ConflictError):  # not finalized: nothing to acknowledge
        actuals.acknowledge(actor=rm.user, performance=record)
    with at(2027, 1, 6, 12, 0):
        record = review_services.finalize(actor=hr, performance=record, version=record.version)
    assert actuals.current_acknowledgement(record) is None  # the new round is not acknowledged
    detail = review_services.month_detail(record)
    assert detail["current_acknowledged_at"] is None and len(detail["acknowledgements"]) == 1
    with at(2027, 1, 7, 10, 0):
        record = actuals.acknowledge(actor=rm.user, performance=record)
    rounds = list(
        MonthAcknowledgement.objects.order_by("finalization_round").values_list(
            "finalization_round", flat=True
        )
    )
    assert rounds == [0, 1]
    assert record.employee_acknowledged_at == first  # the legacy field keeps the first one
    assert actuals.current_acknowledgement(record) == ist(2027, 1, 7, 10, 0)
    row = MonthAcknowledgement.objects.first()
    _refused("UPDATE performance_month_acknowledgement SET band_name = 'x' WHERE id = %s", [row.pk])
    _refused("DELETE FROM performance_month_acknowledgement WHERE id = %s", [row.pk])


def test_a_pre_existing_acknowledgement_still_counts_for_its_round(people):
    _activate_rm_plan(people)
    _joined(people)
    record = _finalize(people, _calc(people))
    _sql(
        "UPDATE performance_monthly SET employee_acknowledged_at = now() WHERE id = %s", [record.pk]
    )  # acknowledged before item M (no history row)
    record.refresh_from_db()
    assert actuals.current_acknowledgement(record) == record.employee_acknowledged_at
    assert actuals.acknowledge(actor=people["rm"].user, performance=record)
    assert MonthAcknowledgement.objects.count() == 0  # already acknowledged: nothing added


@pytest.mark.django_db(transaction=True)
def test_concurrent_overlapping_target_overrides_only_one_wins():
    import threading

    from apps.accounts.tests.factories import UserFactory
    from apps.performance.models import (
        EmployeeTargetOverride,
        KPIComponent,
        KPIPlanFamily,
        KPIWeight,
        KPIWeightVersion,
    )

    # Self-contained setup: no migration-seeded RM department or RM plan required.
    department = Department.objects.create(code="TSTRACE", name="Target Override Race Test")
    actor = UserFactory(email="target-override-race-actor@example.com")
    employee = Employee.objects.create(
        full_name="Target Override Race Employee",
        email="target-override-race-employee@example.com",
        department=department,
    )
    kpi = KPI.objects.create(
        code="TEST_OVERRIDE_RACE",
        name="Concurrency Test KPI",
        score_source="SYSTEM",
        metric_code="TEST_OVERRIDE_RACE",
        kra_only=True,
    )
    family = KPIPlanFamily.objects.create(
        code="TEST_OVERRIDE_RACE",
        name="Concurrency Test Plan Family",
        department=department,
    )
    plan = KPIWeightVersion.objects.create(
        configuration=family.code,
        version=1,
        name="Concurrency Test Plan",
        effective_from=date(2026, 12, 1),
        status="DRAFT",
        calculation_model="KRA_POINTS",
    )
    line = KPIWeight.objects.create(
        weight_version=plan,
        kpi=kpi,
        weight=D("10.00"),
        target_value=D("10"),
        target_basis="PER_MONTH",
    )
    KPIComponent.objects.create(
        plan_line=line,
        position=1,
        source_type="METRIC",
        metric_code=kpi.code,
        label="Concurrency test metric",
    )

    employee_id, actor_id, kpi_id = employee.pk, actor.pk, kpi.pk
    actor_model = type(actor)
    barrier = threading.Barrier(2)
    result_lock = threading.Lock()
    results = []

    def create_override(effective_from, effective_to):
        outcome = "unexpected"
        try:
            barrier.wait(timeout=10)
            employee_row = Employee.objects.get(pk=employee_id)
            actor_row = actor_model.objects.get(pk=actor_id)
            kpi_row = KPI.objects.get(pk=kpi_id)
            svc.create_target_override(
                actor=actor_row,
                employee=employee_row,
                kpi=kpi_row,
                target_value="10",
                effective_from=effective_from,
                effective_to=effective_to,
                reason="Concurrent overlap regression test",
            )
            outcome = "ok"
        except ConflictError:
            outcome = "conflict"
        except Exception as exc:  # noqa: BLE001
            outcome = f"error:{type(exc).__name__}: {exc}"
        finally:
            try:
                connection.close()
            finally:
                with result_lock:
                    results.append(outcome)

    windows = [
        (date(2026, 12, 1), date(2026, 12, 20)),
        (date(2026, 12, 15), date(2026, 12, 31)),
    ]
    threads = [threading.Thread(target=create_override, args=window) for window in windows]

    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads), "A worker thread did not finish"
    assert results.count("ok") == 1 and results.count("conflict") == 1, results
    assert (
        EmployeeTargetOverride.objects.filter(
            employee_id=employee_id,
            kpi_id=kpi_id,
        ).count()
        == 1
    )
