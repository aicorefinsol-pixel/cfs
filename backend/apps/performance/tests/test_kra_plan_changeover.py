"""Plan changeover at a month end (audit finding E1, reproduced in a sandbox on 16 Oct 2026).

A retired plan version still applies to the days of its own period (retirement sets its last
day): November keeps v1 after v1 is retired on 30 Nov for v2 to start on 1 Dec, through the
department default and through HR overrides, at month close and after reopen + return. A version
whose period overlaps a retired one is refused at activation, and overlapping versions already
in the database are never chosen between silently.
"""

from datetime import date

import pytest
import time_machine

from apps.core.errors import FieldValidationError
from apps.performance import config_services as svc
from apps.performance import kra_engine
from apps.performance import review_services as review
from apps.performance.models import (
    ComponentSource,
    KPIWeightVersion,
    MonthlyComponentResult,
    PerformanceStatus,
)

from .test_kra_calculation import CLOSE, OCT_8, _activate, _calc, _category, _feed, hr  # noqa: F401

pytestmark = pytest.mark.django_db
NOV_20, NOV_30, DEC_1 = date(2026, 11, 20), date(2026, 11, 30), date(2026, 12, 1)
DEC_CLOSE = (2027, 1, 2, 9, 0)
RESOLVED, NO_PLAN = svc.ResolutionState.RESOLVED, svc.ResolutionState.NO_PLAN


def _changeover(  # noqa: F811
    admin_user,
    hr,
    ist,
    v1,
    *,
    v2_from=DEC_1,
    v1_last=NOV_30,
):
    with time_machine.travel(ist(*OCT_8), tick=False):
        v2 = svc.clone_plan_version(actor=hr, version=v1)
        svc.retire_plan_version(
            actor=admin_user, version=v1, last_day=v1_last, reason="Month-end changeover"
        )
        svc.update_plan_version(actor=hr, version=v2, effective_from=v2_from)
        v2 = svc.activate_plan_version(actor=admin_user, version=v2)
    v1.refresh_from_db()
    return v2


def test_default_path_november_keeps_the_retired_v1_and_december_uses_v2(  # noqa: F811
    admin_user,
    hr,
    ops,
    ist,
):
    emp = ops["rahul_emp"]
    v1 = _activate(admin_user, hr, ist, _category(_feed()))
    provisional = _calc(emp, ist, 2026, 11, 10, 9, 0)
    v2 = _changeover(admin_user, hr, ist, v1)
    assert (v1.status, v1.effective_to, v2.effective_from) == ("RETIRED", NOV_30, DEC_1)

    nov, dec = svc.resolve_plan(emp, NOV_30), svc.resolve_plan(emp, DEC_1)
    assert (nov.state, nov.version, nov.source) == (RESOLVED, v1, "DEFAULT")
    assert (dec.state, dec.version, dec.source) == (RESOLVED, v2, "DEFAULT")

    again = _calc(emp, ist, 2026, 11, 25, 9, 0)  # provisional recalculation after retirement
    closed = _calc(emp, ist, *CLOSE)  # month close on 2 Dec
    assert again.pk == closed.pk == provisional.pk
    assert closed.weight_version == v1 and closed.plan_source == "DEFAULT"
    assert closed.cutoff_at == ist(2026, 12, 1, 0, 0)

    december = _calc(emp, ist, *DEC_CLOSE, month=12)
    assert december.weight_version == v2


def test_override_path_follows_the_retired_version_within_its_period(  # noqa: F811
    admin_user,
    hr,
    ops,
    ist,
):
    emp = ops["amit_emp"]
    v1 = _activate(admin_user, hr, ist, _category(_feed()))
    with time_machine.travel(ist(*OCT_8), tick=False):
        svc.create_override(
            actor=hr,
            employee=emp,
            version=v1,
            effective_from=date(2026, 11, 1),
            effective_to=NOV_30,
            reason="Pilot on v1",
        )
    v2 = _changeover(admin_user, hr, ist, v1)
    with time_machine.travel(ist(*OCT_8), tick=False):
        svc.create_override(
            actor=hr, employee=emp, version=v2, effective_from=DEC_1, reason="Pilot on v2"
        )

    nov, dec = svc.resolve_plan(emp, NOV_30), svc.resolve_plan(emp, DEC_1)
    assert (nov.state, nov.version, nov.source) == (RESOLVED, v1, "OVERRIDE")
    assert (dec.state, dec.version, dec.source) == (RESOLVED, v2, "OVERRIDE")
    assert _calc(emp, ist, *CLOSE).weight_version == v1
    assert _calc(emp, ist, *DEC_CLOSE, month=12).weight_version == v2


def _finalize_november(emp, hr, ist):  # noqa: F811
    record = _calc(emp, ist, *CLOSE)
    for result in MonthlyComponentResult.objects.filter(
        kpi_score__monthly_performance=record,
        component__source_type=ComponentSource.MANUAL_ENTRY,
    ):
        record.refresh_from_db()
        review.enter_manual_score(
            actor=hr,
            performance=record,
            version=record.version,
            component_id=result.component_id,
            achievement_pct="100",
            reason="Evidence checked for November",
        )
    record.refresh_from_db()
    record = review.submit(actor=hr, performance=record, version=record.version)
    return review.finalize(actor=hr, performance=record, version=record.version)


def test_month_close_finalize_reopen_and_return_keep_v1_after_retirement(
    admin_user,
    hr,  # noqa: F811
    ops,
    ist,
):
    emp = ops["rahul_emp"]
    v1 = _activate(admin_user, hr, ist, _category(_feed()))
    finalized = _finalize_november(emp, hr, ist)
    assert finalized.status == PerformanceStatus.FINALIZED and finalized.weight_version == v1
    total = finalized.final_total

    v2 = _changeover(admin_user, hr, ist, v1)  # allowed: no finalized month runs past 30 Nov
    reopened = review.reopen(
        actor=admin_user,
        performance=finalized,
        version=finalized.version,
        reason="Re-check after the plan change",
    )
    returned = review.return_for_recalculation(
        actor=hr,
        performance=reopened,
        version=reopened.version,
        reason="Recalculate on the November plan",
        now=ist(*CLOSE),
    )
    assert returned.status == PerformanceStatus.CALCULATED
    assert returned.weight_version == v1 and returned.weight_version != v2
    assert returned.final_total == total


def test_activation_is_refused_while_a_retired_version_still_covers_the_dates(
    admin_user,
    hr,  # noqa: F811
    ops,
    ist,
):
    v1 = _activate(admin_user, hr, ist, _category(_feed()))
    with time_machine.travel(ist(*OCT_8), tick=False):
        v2 = svc.clone_plan_version(actor=hr, version=v1)
        svc.retire_plan_version(actor=admin_user, version=v1, last_day=NOV_30, reason="Changeover")
        svc.update_plan_version(actor=hr, version=v2, effective_from=NOV_20)
        v2.refresh_from_db()
        expected = (
            "OPERATIONS_KRA v1 (retired) still applies until 2026-11-30; start this "
            "version after that day."
        )
        assert expected in svc.plan_activation_problems(v2)
        assert expected in svc.plan_readiness(v2)
        with pytest.raises(FieldValidationError) as refused:
            svc.activate_plan_version(actor=admin_user, version=v2)
        assert expected in refused.value.fields["activation"]
        v2.refresh_from_db()
        assert v2.status == "DRAFT"
        svc.update_plan_version(actor=hr, version=v2, effective_from=DEC_1)  # the fix: after it
        assert svc.activate_plan_version(actor=admin_user, version=v2).status == "ACTIVE"


def test_overlapping_versions_already_in_the_database_are_never_chosen_silently(
    admin_user,
    hr,  # noqa: F811
    ops,
    ist,
):
    emp = ops["rahul_emp"]
    v1 = _activate(admin_user, hr, ist, _category(_feed()))
    # Data written before the activation check counted retired versions: v2 starts on 20 Nov.
    # The state is prepared while v2 is still a DRAFT and v2 is then switched to ACTIVE directly
    # (the service now refuses this overlap, and an ACTIVE plan row can no longer be edited).
    with time_machine.travel(ist(*OCT_8), tick=False):
        v2 = svc.clone_plan_version(actor=hr, version=v1)
        svc.retire_plan_version(
            actor=admin_user, version=v1, last_day=NOV_30, reason="Month-end changeover"
        )
        svc.update_plan_version(actor=hr, version=v2, effective_from=NOV_20)
        KPIWeightVersion.objects.filter(pk=v2.pk).update(
            status="ACTIVE", activated_by=admin_user, activated_at=ist(*OCT_8)
        )
    v1.refresh_from_db()
    v2.refresh_from_db()
    overlap = svc.resolve_plan(emp, NOV_30)
    assert overlap.state == NO_PLAN and overlap.version is None
    assert "Several versions of OPERATIONS_KRA cover this day" in overlap.reason
    with pytest.raises(kra_engine.NoKraPlan, match="Several versions"):
        _calc(emp, ist, *CLOSE)
    assert svc.resolve_plan(emp, date(2026, 11, 19)).version == v1  # outside the overlap
    assert svc.resolve_plan(emp, DEC_1).version == v2
