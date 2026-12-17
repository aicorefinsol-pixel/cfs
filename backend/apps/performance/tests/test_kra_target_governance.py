# ruff: noqa: F401, F811  (the shared `people` fixture is imported, then requested by name)
"""Editable, effective-dated and auditable KRA targets (29 Oct 2026).

- A DRAFT line's target, basis and note are edited by configuration users; the target must fit
  the KPI (unit / basis / direction) and the KPI's unit must be the registered metric's unit.
- Clearing a placeholder is the business owner's approval: it needs an approval reference and is
  audited. Seeded placeholder values are never treated as approved.
- An ACTIVE plan changes only through a new version with a future effective date; the old
  version is retired with a last day; history keeps both.
- A per-employee target override is PROPOSED, then approved or rejected by an Admin / Boss other
  than the proposer; only an APPROVED override is used by the engine.
- No target change re-plans a month that is finalized, under review or calculated after its
  month end.
"""

from datetime import date
from decimal import Decimal

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.errors import ConflictError, FieldValidationError
from apps.org.models import Employee
from apps.performance import config_services as svc
from apps.performance import kra_engine, services
from apps.performance import review_services as review
from apps.performance.models import KPI, EmployeeTargetOverride, KPIWeightVersion
from apps.performance.tests.test_rm_plan_end_to_end import _activate_rm_plan, at, ist, people

pytestmark = pytest.mark.django_db
D = Decimal
REF = "Board minute 2026-11-14 item 4"


def _plan(version=1):
    return KPIWeightVersion.objects.get(configuration="RM_KRA", version=version)


def _line(code, version=1):
    return _plan(version).weights.select_related("kpi").get(kpi__code=code)


def _joined(people):
    Employee.objects.filter(pk=people["rm"].pk).update(date_of_joining=date(2026, 1, 1))
    people["rm"].refresh_from_db()


def _calc(people, now):
    return services.calculate_month(
        actor=None, employee=people["rm"], year=2026, month=12, now=ist(*now)
    )


def _propose(people, actor=None, start=date(2026, 12, 1), end=None, value="12", kpi="RM_R08"):
    return svc.create_target_override(
        actor=actor or people["hr"],
        employee=people["rm"],
        kpi=KPI.objects.get(code=kpi),
        target_value=value,
        effective_from=start,
        effective_to=end,
        reason="Agreed ramp-up",
    )


# --- draft line edits and validation ------------------------------------------------------------


def test_a_draft_target_basis_and_note_are_edited_and_audited(people):
    line = _line("RM_R01")
    with at(2026, 10, 20, 10, 0):
        svc.update_plan_line(
            actor=people["hr"],
            line=line,
            target_value=D("250000"),
            target_note="Proposed for discussion",
        )
    line.refresh_from_db()
    assert line.target_value == D("250000") and line.target_note == "Proposed for discussion"
    event = AuditLog.objects.filter(
        action="performance.config.line_updated", entity_id=str(line.pk)
    ).latest("id")
    assert D(event.old_value["target_value"]) == D("200000")
    assert D(event.new_value["target_value"]) == D("250000")


def test_clearing_a_placeholder_needs_an_approval_reference_and_is_audited(people):
    line = _line("RM_R05")
    assert line.target_is_placeholder
    seeded = line.target_value
    with pytest.raises(FieldValidationError) as exc:
        svc.update_plan_line(actor=people["hr"], line=line, target_is_placeholder=False)
    assert "placeholder_approval_reference" in exc.value.fields
    with pytest.raises(FieldValidationError):
        svc.update_plan_line(
            actor=people["hr"],
            line=line,
            target_is_placeholder=False,
            placeholder_approval_reference="ok",
        )  # too short
    line.refresh_from_db()
    assert line.target_is_placeholder  # nothing changed
    # Editing the value alone keeps the placeholder flag: it is never silently cleared.
    svc.update_plan_line(actor=people["hr"], line=line, target_value=D("85"))
    line.refresh_from_db()
    assert line.target_is_placeholder and line.target_value == D("85")
    svc.update_plan_line(
        actor=people["hr"],
        line=line,
        target_is_placeholder=False,
        placeholder_approval_reference=REF,
    )
    line.refresh_from_db()
    assert not line.target_is_placeholder and line.target_value == D("85") != seeded
    cleared = AuditLog.objects.get(
        action="performance.config.line_placeholder_cleared", entity_id=str(line.pk)
    )
    assert cleared.context["placeholder_approval_reference"] == REF
    assert cleared.old_value["target_is_placeholder"] is True
    assert D(cleared.new_value["target_value"]) == D("85")


def test_the_line_api_requires_the_reference_too(people, client_for):
    line = _line("RM_R09")
    url = f"/api/v1/performance/plan-lines/{line.pk}/"
    version = line.weight_version.version
    body = {"target_is_placeholder": False}
    refused = client_for(people["hr"]).patch(url, body, format="json")
    assert refused.status_code == 400
    assert "placeholder_approval_reference" in refused.json()["fields"]
    ok = client_for(people["hr"]).patch(
        url, {**body, "placeholder_approval_reference": REF}, format="json"
    )
    assert ok.status_code == 200, ok.content
    assert ok.json()["target_is_placeholder"] is False
    assert version == _plan().version
    assert (
        client_for(people["rm"].user).patch(url, {"target_note": "mine"}, format="json").status_code
        == 403
    )


def test_a_target_must_fit_its_kpi(people):
    with pytest.raises(FieldValidationError) as exc:  # a percentage never accumulates per day
        svc.update_plan_line(
            actor=people["hr"], line=_line("RM_R06"), target_basis="PER_WORKING_DAY"
        )
    assert "per-working-day" in " ".join(exc.value.fields["target_value"])
    with pytest.raises(FieldValidationError) as exc:  # higher-is-better: achievement divides by it
        svc.update_plan_line(actor=people["hr"], line=_line("RM_R01"), target_value=D("0"))
    assert "greater than 0" in " ".join(exc.value.fields["target_value"])
    # A lower-is-better target of 0 is valid (0 % stale pipeline is the ideal).
    svc.update_plan_line(actor=people["hr"], line=_line("RM_R06"), target_value=D("0"))
    assert _line("RM_R06").target_value == D("0")


def test_a_kpi_unit_that_differs_from_its_metric_blocks_activation(people):
    KPI.objects.filter(code="RM_R01").update(unit="COUNT")  # test setup: a mismatched unit
    problems = svc.plan_activation_problems(_plan())
    assert any("does not match the system metric RM_R01 (INR)" in p for p in problems)


# --- an ACTIVE plan changes through a new effective-dated version ------------------------------


def test_an_active_plan_changes_only_through_a_new_dated_version(people, client_for):
    plan = _activate_rm_plan(people)
    boss = people["boss"]
    with at(2026, 12, 20, 10, 0):
        with pytest.raises(ConflictError):  # an ACTIVE line is never edited in place
            svc.update_plan_line(actor=boss, line=_line("RM_R01"), target_value=D("1"))
        draft = svc.clone_plan_version(actor=boss, version=plan)
        draft = svc.update_plan_version(actor=boss, version=draft, effective_from=date(2027, 2, 1))
        svc.update_plan_line(
            actor=boss,
            line=_line("RM_R01", draft.version),
            target_value=D("300000"),
            target_note="FY27 target",
        )
        svc.retire_plan_version(
            actor=boss,
            version=plan,
            last_day=date(2027, 1, 31),
            reason="Replaced by the FY27 targets",
        )
        svc.activate_plan_version(actor=boss, version=_plan(draft.version))
    rm = people["rm"]
    assert svc.resolve_plan(rm, date(2027, 1, 31)).version.version == 1
    assert svc.resolve_plan(rm, date(2027, 2, 28)).version.version == draft.version
    assert _line("RM_R01").target_value == D("200000")  # the old version is unchanged

    kpi = KPI.objects.get(code="RM_R01")
    hist = client_for(people["hr"]).get(
        "/api/v1/performance/target-history/", {"configuration": "RM_KRA", "kpi": kpi.pk}
    )
    assert hist.status_code == 200, hist.content
    body = hist.json()
    versions = {v["version"]: v for v in body["versions"]}
    assert versions[1]["status"] == "RETIRED" and versions[1]["effective_to"] == "2027-01-31"
    assert versions[1]["target_value"] == "200000.0000"
    assert versions[draft.version]["status"] == "ACTIVE"
    assert versions[draft.version]["effective_from"] == "2027-02-01"
    assert versions[draft.version]["target_value"] == "300000.0000"
    change = [
        e for e in body["events"] if e["version"] == draft.version and e["action"] == "line_updated"
    ]
    assert change and D(change[-1]["old"]["target_value"]) == D("200000")
    assert D(change[-1]["new"]["target_value"]) == D("300000")
    assert change[-1]["actor"] == boss.pk
    cleared = [e for e in body["events"] if e["action"] == "line_placeholder_cleared"]
    assert cleared == []  # R01 never was a placeholder
    r05 = KPI.objects.get(code="RM_R05")
    r05_hist = (
        client_for(people["hr"])
        .get("/api/v1/performance/target-history/", {"configuration": "RM_KRA", "kpi": r05.pk})
        .json()
    )
    refs = [
        e["approval_reference"]
        for e in r05_hist["events"]
        if e["action"] == "line_placeholder_cleared"
    ]
    assert refs and all(refs)


def test_the_target_history_api_is_for_configuration_readers(people, client_for):
    kpi = KPI.objects.get(code="RM_R01")
    url = "/api/v1/performance/target-history/"
    assert (
        client_for(people["rm"].user)
        .get(url, {"configuration": "RM_KRA", "kpi": kpi.pk})
        .status_code
        == 403
    )
    assert client_for(people["hr"]).get(url, {"kpi": kpi.pk}).status_code == 400
    assert (
        client_for(people["hr"]).get(url, {"configuration": "RM_KRA", "kpi": "x"}).status_code
        == 400
    )
    body = client_for(people["hr"]).get(url, {"configuration": "RM_KRA", "kpi": kpi.pk}).json()
    assert body["unit"] == "INR" and body["direction"] == "HIGHER"
    assert body["overrides"] == {"PROPOSED": 0, "APPROVED": 0, "REJECTED": 0}


def test_retiring_never_replans_a_closed_or_reviewed_month(people):
    plan = _activate_rm_plan(people)
    _joined(people)
    record = _calc(people, (2027, 1, 2, 9, 0))  # calculated after the month end
    with at(2027, 1, 3, 10, 0), pytest.raises(ConflictError) as exc:
        svc.retire_plan_version(
            actor=people["boss"],
            version=plan,
            last_day=date(2026, 12, 15),
            reason="Past-dated retirement",
        )
    assert "already calculated after its month end" in str(exc.value)
    with at(2027, 1, 3, 10, 0):
        review.submit(actor=people["hr"], performance=record, version=record.version)
        with pytest.raises(ConflictError) as exc:
            svc.retire_plan_version(
                actor=people["boss"],
                version=plan,
                last_day=date(2026, 12, 15),
                reason="Past-dated retirement",
            )
    assert "under review" in str(exc.value)
    assert _plan().status == "ACTIVE"


def test_a_running_month_may_move_to_the_next_plan(people):
    plan = _activate_rm_plan(people)
    _joined(people)
    _calc(people, (2026, 12, 20, 9, 0))  # provisional: the month is still running
    with at(2026, 12, 20, 10, 0):
        svc.retire_plan_version(
            actor=people["boss"],
            version=plan,
            last_day=date(2026, 12, 25),
            reason="Ends before the month end",
        )
    assert _plan().status == "RETIRED"


# --- per-employee overrides: maker-checker -------------------------------------------------------


def test_a_proposed_override_is_not_used_until_another_approver_approves(people, make_user):
    _activate_rm_plan(people)
    _joined(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people)
    assert row.status == "PROPOSED"
    r08 = KPI.objects.get(code="RM_R08")
    assert kra_engine.target_override_for(people["rm"], r08.pk, date(2026, 12, 31)) is None
    with pytest.raises(svc.OverrideDecisionForbidden):  # HR proposes, never approves
        svc.decide_target_override(
            actor=people["hr"], override=row, decision="APPROVED", note="Approved for the test"
        )
    with at(2026, 11, 21, 10, 0):
        row = svc.decide_target_override(
            actor=people["boss"], override=row, decision="APPROVED", note="Approved for the test"
        )
    assert (row.status, row.decided_by) == ("APPROVED", people["boss"])
    assert kra_engine.target_override_for(people["rm"], r08.pk, date(2026, 12, 31)) == row
    with pytest.raises(ConflictError):  # decided once
        svc.decide_target_override(
            actor=make_user(roles.ADMIN, email="a2@example.com"),
            override=row,
            decision="REJECTED",
            note="Changed my mind",
        )
    record = _calc(people, (2027, 1, 4, 9, 0))
    info = record.kpi_scores.get(kpi=r08).component_results.get().metric_detail["target_info"]
    assert info["source"] == "OVERRIDE" and info["override_id"] == row.pk
    assert AuditLog.objects.filter(action="performance.config.target_override_approved").exists()


def test_the_proposer_never_approves_their_own_override(people, make_user):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people, actor=people["boss"])
        with pytest.raises(svc.OverrideDecisionForbidden):
            svc.decide_target_override(
                actor=people["boss"],
                override=row,
                decision="APPROVED",
                note="Approved for the test",
            )
        other = make_user(roles.ADMIN, email="admin2@example.com")
        assert (
            svc.decide_target_override(
                actor=other, override=row, decision="APPROVED", note="Approved for the test"
            ).status
            == "APPROVED"
        )


def test_a_rejection_needs_a_note_and_is_never_used(people):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people)
        with pytest.raises(FieldValidationError):
            svc.decide_target_override(actor=people["boss"], override=row, decision="REJECTED")
        with pytest.raises(FieldValidationError):
            svc.decide_target_override(actor=people["boss"], override=row, decision="MAYBE")
        row = svc.decide_target_override(
            actor=people["boss"], override=row, decision="REJECTED", note="Not agreed with the RM"
        )
        assert row.status == "REJECTED" and row.decision_note == "Not agreed with the RM"
        r08 = KPI.objects.get(code="RM_R08")
        assert kra_engine.target_override_for(people["rm"], r08.pk, date(2026, 12, 31)) is None
        with pytest.raises(ConflictError):  # a rejected proposal cannot be ended either
            svc.request_target_override_end(
                actor=people["hr"], override=row, last_day=date(2026, 12, 5), reason="Not needed"
            )
        # A rejected proposal never blocks a new one for the same period.
        again = _propose(people, value="14")
    assert again.status == "PROPOSED"
    assert EmployeeTargetOverride.objects.filter(employee=people["rm"]).count() == 2


def test_override_date_boundaries_follow_the_months_last_day(people):
    """The month's target is resolved on its last day (D9): an override that ends on 30 Dec does
    not apply to December; one that ends on 31 Dec does; one that starts on 1 Jan does not."""
    _activate_rm_plan(people)
    r08 = KPI.objects.get(code="RM_R08")
    month_end = date(2026, 12, 31)

    def approved(**kw):
        with at(2026, 11, 20, 10, 0):
            row = _propose(people, **kw)
            return svc.decide_target_override(
                actor=people["boss"],
                override=row,
                decision="APPROVED",
                note="Approved for the test",
            )

    approved(start=date(2026, 12, 1), end=date(2026, 12, 30))
    assert kra_engine.target_override_for(people["rm"], r08.pk, month_end) is None
    last = approved(start=date(2026, 12, 31), end=date(2026, 12, 31))
    assert kra_engine.target_override_for(people["rm"], r08.pk, month_end) == last
    later = approved(start=date(2027, 1, 1), end=None)
    assert kra_engine.target_override_for(people["rm"], r08.pk, month_end) == last
    assert kra_engine.target_override_for(people["rm"], r08.pk, date(2027, 1, 31)) == later


@pytest.mark.parametrize("state", ["CALCULATED_CLOSED", "UNDER_REVIEW", "FINALIZED"])
def test_an_override_never_replans_a_closed_reviewed_or_finalized_month(people, state):
    _activate_rm_plan(people)
    _joined(people)
    record = _calc(people, (2027, 1, 2, 9, 0))
    with at(2027, 1, 3, 10, 0):
        if state != "CALCULATED_CLOSED":
            record = review.submit(actor=people["hr"], performance=record, version=record.version)
        if state == "FINALIZED":
            record = review.finalize(actor=people["hr"], performance=record, version=record.version)
        with pytest.raises(ConflictError):
            _propose(people, start=date(2026, 12, 1))
        # From the next month on, it is fine.
        assert _propose(people, start=date(2027, 1, 1)).status == "PROPOSED"


def test_approval_rechecks_that_the_month_has_not_closed_meanwhile(people):
    _activate_rm_plan(people)
    _joined(people)
    with at(2026, 12, 20, 10, 0):
        row = _propose(people, start=date(2026, 12, 1))  # December is still running: allowed
    _calc(people, (2027, 1, 2, 9, 0))  # December is then calculated after its month end
    with at(2027, 1, 3, 10, 0), pytest.raises(ConflictError):
        svc.decide_target_override(
            actor=people["boss"], override=row, decision="APPROVED", note="Approved for the test"
        )
    row.refresh_from_db()
    assert row.status == "PROPOSED"


def test_the_decide_api(people, client_for):
    _activate_rm_plan(people)
    with at(2026, 11, 20, 10, 0):
        row = _propose(people)
    url = f"/api/v1/performance/target-overrides/{row.pk}/decide/"
    assert (
        client_for(people["rm"].user).post(url, {"decision": "APPROVED"}, format="json").status_code
        == 403
    )
    assert (
        client_for(people["hr"]).post(url, {"decision": "APPROVED"}, format="json").status_code
        == 403
    )
    bad = client_for(people["boss"]).post(url, {"decision": "REJECTED"}, format="json")
    assert bad.status_code == 400 and "note" in bad.json()["fields"]
    with at(2026, 11, 21, 10, 0):
        done = client_for(people["boss"]).post(
            url, {"decision": "REJECTED", "note": "Too low for December"}, format="json"
        )
    assert done.status_code == 200, done.content
    assert done.json()["status"] == "REJECTED"
    assert done.json()["decision_note"] == "Too low for December"
    assert done.json()["decided_by"] == people["boss"].pk
