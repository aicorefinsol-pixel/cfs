"""HR KPI configuration: HR prepares, a DIFFERENT holder of approve_kpi_config approves.
Real role grants only (no legacy Boss fixture)."""

from datetime import date

import pytest
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.performance import config_services as svc
from apps.performance import services
from apps.performance.models import (
    KPI,
    BandScheme,
    KPIPlanFamily,
    KPIWeightVersion,
    ScoringRule,
)

from .test_config_v1 import (  # noqa: F401  (frozen_today: 8 Oct 2026, seeded drafts are future)
    _activate_seeded_rules,
    _complete,
    _kra_plan,
    frozen_today,
)

pytestmark = pytest.mark.django_db
LATER = date(2027, 1, 1)


@pytest.fixture
def hr(make_user):
    return make_user(roles.HR, email="hr.prep@example.com")


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="approver@example.com")


@pytest.fixture
def admin_two(make_user):
    return make_user(roles.ADMIN, email="approver.two@example.com")


def _become_admin(user) -> User:
    user.groups.set(Group.objects.filter(name=roles.ADMIN))
    return User.objects.get(pk=user.pk)


def _restrict_family(code="OPERATIONS_KRA"):
    """Treat a seeded, completable family as an HR-restricted one."""
    KPIPlanFamily.objects.filter(code=code).update(is_hr_restricted=True)


def _hr_plan():
    return KPIWeightVersion.objects.get(configuration="HR_KRA", version=1)


def _hr_saves_kpis(plan, hr):
    """HR re-saves every definition on the plan unchanged: that records HR preparation."""
    for line in plan.weights.select_related("kpi"):
        svc.update_kpi_description(actor=hr, kpi=line.kpi, description=line.kpi.description)


def _refusals(reason):
    return AuditLog.objects.filter(
        action="performance.config.hr_approval_refused", new_value__reason=reason
    )


@pytest.fixture
def prepared_plan(hr, admin):
    _activate_seeded_rules(admin)  # not HR configuration yet
    _restrict_family()
    plan = _kra_plan()
    _complete(plan, hr)
    _hr_saves_kpis(plan, hr)
    return plan


# --- plans -------------------------------------------------------------------------------------


def test_the_untouched_seeded_hr_plan_and_bands_cannot_be_approved_directly(admin):
    with pytest.raises(svc.HrApprovalNotPrepared):
        svc.activate_plan_version(actor=admin, version=_hr_plan())
    with pytest.raises(svc.HrApprovalNotPrepared):
        svc.activate_band_scheme(actor=admin, scheme=BandScheme.objects.get(code="HR_BANDS"))
    assert _refusals("hr_approval_not_prepared").count() == 2


def test_hr_prepares_and_a_different_admin_activates(prepared_plan, hr, admin):
    active = svc.activate_plan_version(actor=admin, version=prepared_plan)
    assert active.status == "ACTIVE" and active.activated_by_id == admin.pk
    row = AuditLog.objects.get(
        action="performance.config.plan_activated", entity_id=str(prepared_plan.pk)
    )
    assert row.actor_user_id == admin.pk
    assert row.context["hr_independent_approval"] is True
    assert hr.pk in row.context["prepared_by"] and admin.pk not in row.context["prepared_by"]
    edits = AuditLog.objects.filter(
        actor_user=hr, action__in=["performance.config.component_created"]
    )
    assert edits.exists()
    for edit in edits:
        assert edit.context["plan_version_id"] == prepared_plan.pk
        assert edit.context["hr_preparer"] is True


def test_hr_cannot_activate_its_own_configuration(prepared_plan, hr):
    with pytest.raises(svc.ActivationAuthorityForbidden):
        svc.activate_plan_version(actor=hr, version=prepared_plan)


def test_a_preparer_who_later_became_admin_cannot_approve(prepared_plan, hr, admin):
    former = _become_admin(hr)
    with pytest.raises(svc.HrApprovalNotIndependent):
        svc.activate_plan_version(actor=former, version=prepared_plan)
    assert _refusals("hr_approval_not_independent").filter(actor_user=former).count() == 1
    assert svc.activate_plan_version(actor=admin, version=prepared_plan).status == "ACTIVE"


def test_retiring_needs_an_independent_approver(prepared_plan, hr, admin, admin_two):
    active = svc.activate_plan_version(actor=admin, version=prepared_plan)
    with pytest.raises(svc.ActivationAuthorityForbidden):
        svc.retire_plan_version(actor=hr, version=active, last_day=LATER, reason="x")
    former = _become_admin(hr)
    with pytest.raises(svc.HrApprovalNotIndependent):
        svc.retire_plan_version(actor=former, version=active, last_day=LATER, reason="x")
    retired = svc.retire_plan_version(
        actor=admin_two, version=active, last_day=LATER, reason="Replaced"
    )
    assert retired.status == "RETIRED"


def test_an_approver_gains_no_hr_month_authority(admin):
    assert not admin.has_perm("performance.review_hr_performance")
    assert not admin.has_perm("performance.configure_hr_kpis")
    with pytest.raises(svc.HrPlanBossOnly):  # approval never means editing
        svc.update_plan_version(actor=admin, version=_hr_plan(), name="Changed")


# --- band schemes and scoring rules ------------------------------------------------------------


def _hr_clone_of_bands(hr):
    copy = svc.clone_band_scheme(actor=hr, scheme=BandScheme.objects.get(code="HR_BANDS"))
    return svc.update_band_scheme(actor=hr, scheme=copy, effective_from=LATER)


def test_a_band_scheme_prepared_by_hr_is_activated_and_retired_independently(hr, admin, admin_two):
    copy = _hr_clone_of_bands(hr)  # not yet used by any plan: still HR configuration
    with pytest.raises(svc.ActivationAuthorityForbidden):
        svc.activate_band_scheme(actor=hr, scheme=copy)
    former = _become_admin(hr)
    with pytest.raises(svc.HrApprovalNotIndependent):
        svc.activate_band_scheme(actor=former, scheme=copy)
    active = svc.activate_band_scheme(actor=admin, scheme=copy)
    assert active.status == "ACTIVE"
    with pytest.raises(svc.HrApprovalNotIndependent):
        svc.retire_band_scheme(actor=former, scheme=active, last_day=LATER, reason="x")
    assert (
        svc.retire_band_scheme(actor=admin_two, scheme=active, last_day=LATER, reason="x").status
        == "RETIRED"
    )


def test_a_scoring_rule_used_by_hr_needs_preparation_and_independence(hr, admin):
    _restrict_family()
    seeded = ScoringRule.objects.get(code="KRA_BENCHMARK", version=1)
    with pytest.raises(svc.HrApprovalNotPrepared):
        svc.activate_scoring_rule(actor=admin, rule=seeded)
    copy = svc.clone_scoring_rule(actor=hr, rule=seeded)
    copy = svc.update_scoring_rule(actor=hr, rule=copy, effective_from=LATER)
    former = _become_admin(hr)
    with pytest.raises(svc.HrApprovalNotIndependent):
        svc.activate_scoring_rule(actor=former, rule=copy)
    assert svc.activate_scoring_rule(actor=admin, rule=copy).status == "ACTIVE"


# --- non-HR configuration is unchanged ---------------------------------------------------------


def test_non_hr_configuration_may_still_be_prepared_and_activated_by_one_admin(admin):
    scheme = svc.create_band_scheme(
        actor=admin,
        code="SALES_BANDS",
        name="Sales bands",
        effective_from=LATER,
        bands=[{"name": "All", "min_points": "0"}],
    )
    assert svc.activate_band_scheme(actor=admin, scheme=scheme).status == "ACTIVE"
    assert not AuditLog.objects.filter(action="performance.config.hr_approval_refused").exists()


# --- KPI definitions of HR families -------------------------------------------------------------


def _hr_kpi() -> KPI:
    return KPI.objects.get(code="HR_HIRING")  # seeded, on the HR_KRA draft


def test_only_hr_may_edit_a_kpi_definition_used_by_an_hr_plan(hr, admin):
    kpi = _hr_kpi()
    before = (kpi.description, kpi.is_active)
    with pytest.raises(svc.HrPlanBossOnly):
        svc.update_kpi_description(actor=admin, kpi=kpi, description="Admin wording")
    with pytest.raises(svc.HrPlanBossOnly):
        svc.update_kpi(actor=admin, kpi=kpi, category="Admin category")
    with pytest.raises(svc.HrPlanBossOnly):
        services.set_kpi_active(actor=admin, kpi=kpi, is_active=False)
    kpi.refresh_from_db()
    assert (kpi.description, kpi.is_active) == before
    assert (
        AuditLog.objects.filter(
            action="performance.config.hr_plan_refused", actor_user=admin
        ).count()
        == 3
    )

    svc.update_kpi_description(actor=hr, kpi=kpi, description="HR wording")
    row = AuditLog.objects.get(action="performance.config.kpi_updated", entity_id=str(kpi.pk))
    assert row.actor_user_id == hr.pk and row.occurred_at is not None
    assert row.context["hr_preparer"] is True and row.context["kpi_id"] == kpi.pk
    assert _hr_plan().pk in row.context["hr_plan_version_ids"]


def test_a_definition_without_recorded_hr_preparation_is_not_approved(hr, admin):
    _activate_seeded_rules(admin)
    _restrict_family()
    plan = _kra_plan()
    _complete(plan, hr)  # the plan is prepared, its seeded definitions have no history
    code = plan.weights.select_related("kpi").first().kpi.code
    with pytest.raises(svc.HrApprovalNotPrepared) as refused:
        svc.activate_plan_version(actor=admin, version=plan)
    assert code in str(refused.value.message)
    plan.refresh_from_db()
    assert plan.status == "DRAFT"
    _hr_saves_kpis(plan, hr)
    assert (
        AuditLog.objects.filter(action="performance.config.kpi_reprepared", actor_user=hr).count()
        == plan.weights.count()
    )
    assert svc.activate_plan_version(actor=admin, version=plan).status == "ACTIVE"


def test_whoever_edited_a_definition_cannot_approve_after_a_role_change(
    prepared_plan, make_user, admin
):
    editor = make_user(roles.HR, email="kpi.editor@example.com")
    kpi = prepared_plan.weights.select_related("kpi").first().kpi
    svc.update_kpi_description(actor=editor, kpi=kpi, description="Edited by a second HR")
    former = _become_admin(editor)
    with pytest.raises(svc.HrApprovalNotIndependent):
        svc.activate_plan_version(actor=former, version=prepared_plan)
    assert svc.activate_plan_version(actor=admin, version=prepared_plan).status == "ACTIVE"


def test_an_unused_clone_of_hr_bands_is_still_edited_by_hr_only(hr, admin):
    copy = svc.clone_band_scheme(actor=hr, scheme=BandScheme.objects.get(code="HR_BANDS"))
    with pytest.raises(svc.HrPlanBossOnly):
        svc.update_band_scheme(actor=admin, scheme=copy, effective_from=LATER)
    assert svc.update_band_scheme(actor=hr, scheme=copy, effective_from=LATER)


def test_a_definition_no_hr_plan_uses_is_unchanged_for_admin(admin):
    kpi = KPI.objects.get(code="RM_R01")
    done = svc.update_kpi_description(actor=admin, kpi=kpi, description="Admin wording")
    assert done.description == "Admin wording"
    row = AuditLog.objects.get(action="performance.config.kpi_updated", entity_id=str(kpi.pk))
    assert row.context["hr_plan_version_ids"] == []
