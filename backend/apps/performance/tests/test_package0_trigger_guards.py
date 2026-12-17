# ruff: noqa: F811  (the shared fixtures are imported, then requested by name)
"""Package 0: PostgreSQL trigger protection of KRA plan configuration (performance 0016).

Every case runs real SQL against PostgreSQL - the triggers, never a mock - and uses raw SQL or
QuerySet.update to prove what the model guards (ORM only) cannot. The triggers check that
digests are PRESENT; no test here implies a non-empty digest is cryptographically correct.
Synthetic data only (see package0_support).
"""

import importlib
from datetime import date

import pytest
from django.apps import apps as django_apps
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError

from apps.performance import config_services as svc
from apps.performance import params_integrity, services
from apps.performance.models import (
    KPI,
    DeductionRule,
    KPIComponent,
    KPIWeight,
    KPIWeightVersion,
)
from apps.performance.tests import package0_support as p0
from apps.performance.tests.package0_support import (  # noqa: F401  (fixtures)
    approver,
    boss,
    frozen_now,
    hr,
    prepared,
    recorder,
)

pytestmark = pytest.mark.django_db

M0016 = importlib.import_module("apps.performance.migrations.0016_plan_config_trigger_guards")
VERSION, LINE, COMPONENT, RULE = (M0016.VERSION, M0016.LINE, M0016.COMPONENT, M0016.RULE)
PROTECTED = (VERSION, LINE, COMPONENT, RULE)
ROW_TRIGGERS = {
    VERSION: M0016.VERSION_TRIGGER,
    LINE: M0016.CHILD_TRIGGERS[LINE],
    COMPONENT: M0016.CHILD_TRIGGERS[COMPONENT],
    RULE: M0016.CHILD_TRIGGERS[RULE],
}
TRUNCATE_TRIGGERS = M0016.TRUNCATE_TRIGGERS
FAKE_DIGEST = "not-a-real-digest"  # presence only: the database never judges correctness
MANIFEST = '{"RM_R08": "x"}'


# --- helpers ----------------------------------------------------------------------------------


def sql(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.description else None


def ddl(statement):
    """DDL inside the test transaction: settle deferred foreign-key checks first (PostgreSQL
    refuses DDL while trigger events are pending), then restore deferral."""
    sql("SET CONSTRAINTS ALL IMMEDIATE")
    sql(statement)
    sql("SET CONSTRAINTS ALL DEFERRED")


def refused(statement, params=(), fragment=None):
    with pytest.raises(IntegrityError) as excinfo, transaction.atomic():
        sql(statement, params)
    if fragment:
        assert fragment in str(excinfo.value)


def allowed(statement, params=()):
    with transaction.atomic():
        return sql(statement, params)


def columns(table):
    rows = sql(
        "select column_name from information_schema.columns "
        "where table_schema = 'public' and table_name = %s order by ordinal_position",
        [table],
    )
    return [r[0] for r in rows]


def copy_row(table, row_id, **overrides):
    """INSERT ... SELECT a copy of a row, with some columns replaced (raw SQL, no ORM guard)."""
    cols = [c for c in columns(table) if c != "id"]
    column_list = ", ".join(f'"{c}"' for c in cols)
    select = ", ".join("%s" if c in overrides else f'"{c}"' for c in cols)
    params = [overrides[c] for c in cols if c in overrides] + [row_id]
    return (
        f"INSERT INTO {table} ({column_list}) SELECT {select} FROM {table} "
        "WHERE id = %s RETURNING id"
    ), params


def version(pk):
    return KPIWeightVersion.objects.get(pk=pk)


def first_line(plan):
    return KPIWeight.objects.filter(weight_version=plan).order_by("id").first()


def first_component(plan):
    return KPIComponent.objects.filter(plan_line__weight_version=plan).order_by("id").first()


def first_rule(plan):
    return DeductionRule.objects.filter(plan_version=plan).order_by("id").first()


def row_counts(plan):
    return (
        KPIWeight.objects.filter(weight_version=plan).count(),
        KPIComponent.objects.filter(plan_line__weight_version=plan).count(),
        DeductionRule.objects.filter(plan_version=plan).count(),
    )


def trigger_names(*tables):
    rows = sql(
        "select c.relname, t.tgname from pg_trigger t join pg_class c on c.oid = t.tgrelid "
        "where not t.tgisinternal and c.relname = any(%s)",
        [list(tables)],
    )
    return {(r[0], r[1]) for r in rows}


def set_params(line_id, value='{"definition_version": 1}'):
    allowed(
        "UPDATE performance_kpi_weight SET metric_params = %s::jsonb WHERE id = %s",
        [value, line_id],
    )


# --- fixtures ---------------------------------------------------------------------------------


@pytest.fixture
def active(prepared, approver):
    return svc.activate_plan_version(actor=approver, version=prepared)


@pytest.fixture
def draft(active, hr):
    """A DRAFT clone of the ACTIVE plan: the editable parent."""
    return svc.clone_plan_version(actor=hr, version=active)


@pytest.fixture(params=["ACTIVE", "RETIRED"])
def locked(request, draft, active, approver):
    """The same plan once ACTIVE and once RETIRED (the clone `draft` is made first)."""
    if request.param == "RETIRED":
        svc.retire_plan_version(
            actor=approver,
            version=active,
            last_day=p0.RETIRE_LAST_DAY,
            reason="synthetic retirement",
        )
    plan = version(active.pk)
    assert plan.status == request.param
    return plan


# --- installed objects and the reverse migration ----------------------------------------------


def test_the_expected_triggers_are_installed_with_the_expected_events():
    rows = sql(
        "select c.relname, t.tgname, t.tgtype from pg_trigger t "
        "join pg_class c on c.oid = t.tgrelid where not t.tgisinternal and "
        "c.relname = any(%s)",
        [list(PROTECTED)],
    )
    found = {(r[0], r[1]): r[2] for r in rows}
    ROW_GUARD = 1 | 2 | 4 | 8 | 16  # row level, BEFORE, INSERT, DELETE, UPDATE
    TRUNCATE_GUARD = 2 | 32  # statement level, BEFORE, TRUNCATE
    for table, name in ROW_TRIGGERS.items():
        assert found[(table, name)] == ROW_GUARD, (table, name)
    for table, name in TRUNCATE_TRIGGERS.items():
        assert found[(table, name)] == TRUNCATE_GUARD, (table, name)
    assert len(found) == 8


def test_reverse_drops_exactly_what_0016_created_and_forward_restores_it():
    everything_before = {
        (r[0], r[1])
        for r in sql(
            "select c.relname, t.tgname from pg_trigger t join pg_class c on c.oid = t.tgrelid "
            "where not t.tgisinternal"
        )
    }
    functions = [
        "performance_plan_locked",
        "performance_plan_version_guard",
        "performance_plan_child_guard",
        "performance_plan_config_no_truncate",
    ]

    def existing_functions():
        return {
            r[0] for r in sql("select proname from pg_proc where proname = any(%s)", [functions])
        }

    assert existing_functions() == set(functions)
    for statement in M0016.REVERSE_STATEMENTS:
        ddl(statement)
    everything_after = {
        (r[0], r[1])
        for r in sql(
            "select c.relname, t.tgname from pg_trigger t join pg_class c on c.oid = t.tgrelid "
            "where not t.tgisinternal"
        )
    }
    created = set(ROW_TRIGGERS.items()) | set(TRUNCATE_TRIGGERS.items())
    assert everything_before - everything_after == {(t, n) for t, n in created}
    assert everything_after == everything_before - created  # nothing unrelated dropped
    assert existing_functions() == set()
    for statement in M0016.FORWARD_STATEMENTS:
        ddl(statement)
    restored = {
        (r[0], r[1])
        for r in sql(
            "select c.relname, t.tgname from pg_trigger t join pg_class c on c.oid = t.tgrelid "
            "where not t.tgisinternal"
        )
    }
    assert restored == everything_before and existing_functions() == set(functions)


def test_the_precheck_is_read_only_and_clean_on_a_normal_database():
    assert M0016.problems(KPIWeightVersion, KPIWeight) == []
    M0016.precheck(django_apps, None)  # does not raise


def test_the_precheck_reports_activated_parameter_plans_without_digests(active):
    line = first_line(active)
    ddl(f"ALTER TABLE {LINE} DISABLE TRIGGER {ROW_TRIGGERS[LINE]}")  # only to forge the state
    set_params(line.pk)
    found = M0016.problems(KPIWeightVersion, KPIWeight)
    assert any("no line digest" in f for f in found)
    assert any("no plan digest or manifest" in f for f in found)
    with pytest.raises(RuntimeError, match="nothing was changed"):
        M0016.precheck(django_apps, None)
    assert KPIWeightVersion.objects.filter(pk=active.pk, status="ACTIVE").exists()  # unchanged


# --- DRAFT versions and their children stay editable ------------------------------------------


def test_a_draft_version_can_be_edited_by_sql_and_by_queryset_update(draft):
    allowed(
        "UPDATE performance_weight_version SET name = name || ' (edited)' WHERE id = %s", [draft.pk]
    )
    KPIWeightVersion.objects.filter(pk=draft.pk).update(name="renamed by queryset update")
    assert version(draft.pk).name == "renamed by queryset update"


def test_draft_lines_components_and_rules_can_be_inserted_updated_and_deleted(draft):
    accuracy = KPI.objects.get(code="ACCURACY").pk
    line_id = allowed(*copy_row(LINE, first_line(draft).pk, kpi_id=accuracy))[0][0]
    component_id = allowed(*copy_row(COMPONENT, first_component(draft).pk, plan_line_id=line_id))[
        0
    ][0]
    rule_id = allowed(*copy_row(RULE, first_rule(draft).pk, code="ZZ_TRIGGER_COPY"))[0][0]
    allowed("UPDATE performance_kpi_weight SET display_name = 'edited' WHERE id = %s", [line_id])
    allowed("UPDATE performance_kpi_component SET label = 'edited' WHERE id = %s", [component_id])
    allowed("UPDATE performance_deduction_rule SET name = 'edited' WHERE id = %s", [rule_id])
    allowed("DELETE FROM performance_kpi_component WHERE id = %s", [component_id])
    allowed("DELETE FROM performance_kpi_weight WHERE id = %s", [line_id])
    allowed("DELETE FROM performance_deduction_rule WHERE id = %s", [rule_id])


def test_an_empty_draft_version_can_be_deleted(draft):
    allowed(
        "DELETE FROM performance_kpi_component WHERE plan_line_id IN "
        "(SELECT id FROM performance_kpi_weight WHERE weight_version_id = %s)",
        [draft.pk],
    )
    allowed("DELETE FROM performance_kpi_weight WHERE weight_version_id = %s", [draft.pk])
    allowed("DELETE FROM performance_deduction_rule WHERE plan_version_id = %s", [draft.pk])
    allowed("DELETE FROM performance_weight_version WHERE id = %s", [draft.pk])
    assert not KPIWeightVersion.objects.filter(pk=draft.pk).exists()


# --- version inserts --------------------------------------------------------------------------


def test_a_kra_version_can_only_be_inserted_as_an_empty_draft(draft):
    allowed(
        *copy_row(
            VERSION, draft.pk, version=91, status="DRAFT", params_digest="", params_manifest="{}"
        )
    )
    refused(*copy_row(VERSION, draft.pk, version=92, status="ACTIVE"), fragment="empty DRAFT")
    refused(*copy_row(VERSION, draft.pk, version=93, status="RETIRED"))
    refused(*copy_row(VERSION, draft.pk, version=94, status="DRAFT", params_digest=FAKE_DIGEST))
    refused(
        *copy_row(VERSION, draft.pk, version=95, status="DRAFT", params_manifest='{"RM_R08": "x"}')
    )


# --- ACTIVE and RETIRED versions --------------------------------------------------------------


def test_an_active_version_refuses_direct_edits_deletes_and_status_changes(active):
    base = "UPDATE performance_weight_version SET {} WHERE id = %s"
    for change in [
        "name = name || 'x'",
        "effective_from = effective_from + 1",
        "params_digest = 'x'",
        'params_manifest = \'{"a": "b"}\'::jsonb',
        "status = 'DRAFT'",
        "calculation_model = 'LEGACY_WEIGHTED'",
        "activated_at = now()",
        "effective_to = effective_from + 5",
        "status = 'RETIRED', retired_at = now(), name = name || 'x'",
        "status = 'RETIRED', activated_at = now()",
        "status = 'RETIRED', params_digest = 'x'",
        "status = 'RETIRED', calculation_model = 'LEGACY_WEIGHTED'",
    ]:
        refused(base.format(change), [active.pk])
    refused(
        "DELETE FROM performance_weight_version WHERE id = %s", [active.pk], fragment="only a DRAFT"
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        KPIWeightVersion.objects.filter(pk=active.pk).update(name="queryset update bypass")
    assert version(active.pk).status == "ACTIVE" and version(active.pk).name == active.name


def test_an_update_that_changes_nothing_is_allowed_on_an_active_version(active):
    allowed("UPDATE performance_weight_version SET name = name WHERE id = %s", [active.pk])


def test_an_active_version_can_be_retired_changing_only_the_lifecycle_columns(active):
    allowed(
        "UPDATE performance_weight_version SET status = 'RETIRED', effective_to = %s, "
        "retired_at = now(), retire_reason = 'synthetic' WHERE id = %s",
        [p0.RETIRE_LAST_DAY, active.pk],
    )
    retired = version(active.pk)
    assert (retired.status, retired.effective_to) == ("RETIRED", p0.RETIRE_LAST_DAY)


def test_a_retired_version_refuses_every_change_and_delete(active, approver):
    svc.retire_plan_version(
        actor=approver, version=active, last_day=p0.RETIRE_LAST_DAY, reason="synthetic retirement"
    )
    base = "UPDATE performance_weight_version SET {} WHERE id = %s"
    for change in [
        "name = name || 'x'",
        "retire_reason = 'changed'",
        "status = 'ACTIVE'",
        "status = 'DRAFT'",
        "params_digest = 'x'",
        "effective_to = effective_to - 1",
    ]:
        refused(base.format(change), [active.pk])
    refused("DELETE FROM performance_weight_version WHERE id = %s", [active.pk])
    assert version(active.pk).status == "RETIRED"


# --- children of ACTIVE / RETIRED versions ----------------------------------------------------


CHILD_CASES = [
    (LINE, "UPDATE performance_kpi_weight SET display_name = 'x' WHERE id = %s", first_line),
    (COMPONENT, "UPDATE performance_kpi_component SET label = 'x' WHERE id = %s", first_component),
    (RULE, "UPDATE performance_deduction_rule SET name = 'x' WHERE id = %s", first_rule),
]


@pytest.mark.parametrize("table, update, pick", CHILD_CASES, ids=["line", "component", "rule"])
def test_children_of_a_locked_version_refuse_update_delete_and_queryset_bypass(
    locked, table, update, pick
):
    child = pick(locked)
    before = row_counts(locked)
    refused(update, [child.pk], fragment="never changes")
    refused(f"DELETE FROM {table} WHERE id = %s", [child.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        type(child).objects.filter(pk=child.pk).update(
            **{
                LINE: {"display_name": "bypass"},
                COMPONENT: {"label": "bypass"},
                RULE: {"name": "bypass"},
            }[table]
        )
    # a line still has components, so Django's own PROTECT may stop the queryset delete first
    with pytest.raises((IntegrityError, ProtectedError)), transaction.atomic():
        type(child).objects.filter(pk=child.pk).delete()
    assert row_counts(locked) == before


def test_children_cannot_be_inserted_into_a_locked_version(locked):
    accuracy = KPI.objects.get(code="ACCURACY").pk
    refused(*copy_row(LINE, first_line(locked).pk, kpi_id=accuracy), fragment="never changes")
    refused(*copy_row(COMPONENT, first_component(locked).pk))
    refused(*copy_row(RULE, first_rule(locked).pk, code="ZZ_TRIGGER_COPY"))


# --- moving children cannot bypass the guard --------------------------------------------------


def test_a_line_cannot_be_moved_out_of_or_into_a_locked_version(locked, draft):
    locked_line = first_line(locked)
    draft_line = draft.weights.get(kpi=locked_line.kpi)
    refused(
        "UPDATE performance_kpi_weight SET weight_version_id = %s WHERE id = %s",
        [draft.pk, locked_line.pk],
    )
    refused(
        "UPDATE performance_kpi_weight SET weight_version_id = %s WHERE id = %s",
        [locked.pk, draft_line.pk],
    )
    assert KPIWeight.objects.get(pk=locked_line.pk).weight_version_id == locked.pk
    assert KPIWeight.objects.get(pk=draft_line.pk).weight_version_id == draft.pk


def test_a_component_cannot_be_moved_to_or_from_a_line_of_a_locked_version(locked, draft):
    locked_line = first_line(locked)
    draft_line = draft.weights.get(kpi=locked_line.kpi)
    locked_component = locked_line.components.get()
    draft_component = draft_line.components.get()
    refused(
        "UPDATE performance_kpi_component SET plan_line_id = %s WHERE id = %s",
        [draft_line.pk, locked_component.pk],
    )
    refused(
        "UPDATE performance_kpi_component SET plan_line_id = %s WHERE id = %s",
        [locked_line.pk, draft_component.pk],
    )
    assert KPIComponent.objects.get(pk=draft_component.pk).plan_line_id == draft_line.pk


def test_a_deduction_rule_cannot_be_moved_into_or_out_of_a_locked_version(locked, draft):
    locked_rule = first_rule(locked)
    draft_rule = DeductionRule.objects.get(plan_version=draft, code=locked_rule.code)
    refused(
        "UPDATE performance_deduction_rule SET plan_version_id = %s WHERE id = %s",
        [draft.pk, locked_rule.pk],
    )
    refused(
        "UPDATE performance_deduction_rule SET plan_version_id = %s WHERE id = %s",
        [locked.pk, draft_rule.pk],
    )
    assert DeductionRule.objects.get(pk=draft_rule.pk).plan_version_id == draft.pk


# --- the conditional parameter-integrity presence rule ----------------------------------------


ACTIVATE = "UPDATE performance_weight_version SET status = 'ACTIVE' WHERE id = %s"


def test_a_plan_without_parameters_activates_directly_with_empty_digests(prepared):
    allowed(ACTIVATE, [prepared.pk])
    plan = version(prepared.pk)
    assert plan.status == "ACTIVE" and plan.params_digest == "" and plan.params_manifest == {}


def test_a_parameter_bearing_plan_cannot_be_activated_without_every_digest(prepared):
    line_id = p0.r08_line(prepared).pk
    set_params(line_id)
    # nothing at all
    refused(ACTIVATE, [prepared.pk], fragment="needs the plan digest")
    # version digest and manifest present, but the parameter-bearing line has no digest
    allowed(
        "UPDATE performance_weight_version SET params_digest = %s, "
        "params_manifest = %s::jsonb WHERE id = %s",
        [FAKE_DIGEST, MANIFEST, prepared.pk],
    )
    refused(ACTIVATE, [prepared.pk])
    # line digest and manifest present, plan digest missing
    allowed(
        "UPDATE performance_kpi_weight SET params_digest = %s WHERE id = %s", [FAKE_DIGEST, line_id]
    )
    allowed("UPDATE performance_weight_version SET params_digest = '' WHERE id = %s", [prepared.pk])
    refused(ACTIVATE, [prepared.pk])
    # line digest and plan digest present, manifest missing
    allowed(
        "UPDATE performance_weight_version SET params_digest = %s, "
        "params_manifest = '{}'::jsonb WHERE id = %s",
        [FAKE_DIGEST, prepared.pk],
    )
    refused(ACTIVATE, [prepared.pk])
    assert version(prepared.pk).status == "DRAFT"


def test_any_non_empty_parameter_object_counts_as_parameter_bearing(prepared):
    set_params(p0.r08_line(prepared).pk, value="[]")  # odd, but not the empty object
    refused(ACTIVATE, [prepared.pk])
    assert version(prepared.pk).status == "DRAFT"


def test_presence_of_digest_manifest_and_line_digest_passes_without_proving_correctness(prepared):
    line_id = p0.r08_line(prepared).pk
    set_params(line_id)
    allowed(
        "UPDATE performance_kpi_weight SET params_digest = %s WHERE id = %s", [FAKE_DIGEST, line_id]
    )
    allowed(
        "UPDATE performance_weight_version SET params_digest = %s, "
        "params_manifest = %s::jsonb WHERE id = %s",
        [FAKE_DIGEST, MANIFEST, prepared.pk],
    )
    allowed(ACTIVATE, [prepared.pk])  # the database only checked that they are present
    assert version(prepared.pk).status == "ACTIVE"
    # ... and the application-side integrity report is what catches a digest that is not real
    (row,) = [r for r in params_integrity.report("RM_KRA") if r["version_id"] == prepared.pk]
    assert row["ok"] is False
    assert "stored line digest does not match" in "\n".join(row["problems"])


def test_a_draft_cannot_be_retired_directly_or_become_a_legacy_version(prepared):
    refused(
        "UPDATE performance_weight_version SET status = 'RETIRED' WHERE id = %s",
        [prepared.pk],
        fragment="can only be activated",
    )
    refused(
        "UPDATE performance_weight_version SET status = 'ACTIVE', "
        "calculation_model = 'LEGACY_WEIGHTED' WHERE id = %s",
        [prepared.pk],
    )
    assert version(prepared.pk).status == "DRAFT"


def test_the_digests_written_by_the_application_pass_the_database_rule(
    prepared, recorder, approver
):
    p0.record_r08(prepared, recorder)
    plan = svc.activate_plan_version(actor=approver, version=prepared)  # triggers installed
    assert plan.status == "ACTIVE" and plan.params_digest and plan.params_manifest
    assert p0.r08_line(version(plan.pk)).params_digest


# --- legacy configurations stay untouched -----------------------------------------------------


def legacy():
    return KPIWeightVersion.objects.get(configuration="OPERATIONS", version=1)


def test_legacy_versions_and_lines_are_not_governed_by_the_kra_triggers():
    plan = legacy()
    assert (plan.calculation_model, plan.status) == ("LEGACY_WEIGHTED", "ACTIVE")
    allowed(
        "UPDATE performance_weight_version SET name = name || ' (edited)' WHERE id = %s", [plan.pk]
    )
    allowed(
        "UPDATE performance_kpi_weight SET display_name = 'edited' WHERE weight_version_id = %s",
        [plan.pk],
    )
    allowed(*copy_row(VERSION, plan.pk, version=94, status="ACTIVE"))  # a legacy insert is free


def test_end_weight_version_still_works_on_a_legacy_active_version(approver):
    plan = legacy()
    ended = services.end_weight_version(actor=approver, version=plan, last_day=date(2030, 12, 31))
    assert version(ended.pk).effective_to == date(2030, 12, 31)


def test_the_approved_legacy_retirement_still_works(approver):
    plan = legacy()
    svc.retire_plan_version(
        actor=approver,
        version=plan,
        last_day=date(2030, 12, 31),
        reason="synthetic legacy retirement",
    )
    assert version(plan.pk).status == "RETIRED"


def test_a_legacy_version_cannot_be_turned_into_a_kra_version_once_activated():
    refused(
        "UPDATE performance_weight_version SET calculation_model = 'KRA_POINTS' WHERE id = %s",
        [legacy().pk],
        fragment="never changes",
    )


# --- TRUNCATE ---------------------------------------------------------------------------------


@pytest.mark.parametrize("table", PROTECTED)
def test_truncate_is_refused_on_every_protected_table(table):
    # The test session switches these guards OFF for its own transaction=True flushes
    # (conftest NEW_TRUNCATE_GUARDS); switch this one on inside the test's rolled-back transaction.
    ddl(f"ALTER TABLE {table} ENABLE TRIGGER {TRUNCATE_TRIGGERS[table]}")
    refused(
        f"TRUNCATE {table} CASCADE", fragment="KRA plan configuration tables are never truncated"
    )
    assert KPIWeightVersion.objects.exists() and KPIWeight.objects.exists()


# --- ordinary application workflows are unaffected --------------------------------------------


def test_activation_retirement_and_clone_work_with_the_triggers_installed(
    prepared, recorder, approver, hr
):
    p0.record_r08(prepared, recorder)
    active = svc.activate_plan_version(actor=approver, version=prepared)
    clone = svc.clone_plan_version(actor=hr, version=active)  # DRAFT, empty digests
    assert (clone.status, clone.params_digest, clone.params_manifest) == ("DRAFT", "", {})
    assert not clone.weights.exclude(params_digest="").exists()
    svc.retire_plan_version(
        actor=approver, version=active, last_day=p0.RETIRE_LAST_DAY, reason="synthetic changeover"
    )
    assert version(active.pk).status == "RETIRED"
    svc.update_plan_version(actor=hr, version=clone, effective_from=date(2027, 1, 1))
    assert version(clone.pk).effective_from == date(2027, 1, 1)  # the clone is editable
    svc.update_plan_line(actor=hr, line=first_line(clone), display_name="synthetic edit")


def test_a_database_owner_can_still_switch_a_trigger_off_which_is_a_documented_limit(active):
    ddl(f"ALTER TABLE {VERSION} DISABLE TRIGGER {ROW_TRIGGERS[VERSION]}")
    allowed(
        "UPDATE performance_weight_version SET name = 'edited with the guard switched off' "
        "WHERE id = %s",
        [active.pk],
    )
