"""Package 0: database-level protection of KRA plan configuration (PostgreSQL triggers).

The model guards (KPIWeightVersion / KPIWeight / KPIComponent / DeductionRule save() and
delete()) only protect the ORM. QuerySet.update(), bulk operations and raw SQL skipped them.
This migration enforces the same rules in the database, for KRA plans ONLY
(calculation_model = 'KRA_POINTS'); legacy weight versions, including the legacy
end_weight_version / retirement workflow, are never touched.

performance_weight_version (BEFORE INSERT OR UPDATE OR DELETE, per row)
- INSERT: a KRA version is created as an empty DRAFT (no digest, no manifest) - the create and
  clone workflows;
- UPDATE of a DRAFT: free, except it can only become ACTIVE (never RETIRED directly), cannot
  become a non-KRA version, and DRAFT -> ACTIVE needs the parameter-integrity PRESENCE below;
- UPDATE of an ACTIVE row: only the one retirement - status RETIRED plus the lifecycle columns
  (effective_to, retired_by, retired_at, retire_reason); everything else, including the
  digests, the manifest and the activation columns, must be identical;
- UPDATE of a RETIRED row: refused; DELETE: DRAFT only; a non-draft version never changes its
  calculation model.
Parameter-integrity presence (DRAFT -> ACTIVE): when any line has non-empty metric_params, the
version needs a non-empty params_digest and params_manifest and every such line a non-empty
params_digest. A plan without parameters keeps activating with empty digests. The database
checks PRESENCE only; it does not recompute or vouch for any digest (that is the application's
canonical SHA-256 and the read-only integrity report).

performance_kpi_weight, performance_kpi_component, performance_deduction_rule
(BEFORE INSERT OR UPDATE OR DELETE, per row): refused whenever the parent KRA version is not a
DRAFT. An UPDATE checks BOTH the old and the new parent, so a row cannot be moved into or out of a
protected plan.

BEFORE TRUNCATE (per statement) on all four tables: refused.

What this does not do: it does not know who the application user is (permissions, recorder /
activator separation and the decision-register check stay in the services), it cannot stop a
database owner or superuser from disabling a trigger, and it does not protect DRAFT rows.

Forward: a read-only precheck (nothing is changed or rewritten), then the functions, then the
triggers. Reverse: drops exactly the triggers and functions created here; no data changes.
"""

from django.db import migrations
from django.db.models import Q

VERSION = "performance_weight_version"
LINE = "performance_kpi_weight"
COMPONENT = "performance_kpi_component"
RULE = "performance_deduction_rule"
CHILDREN = (LINE, COMPONENT, RULE)
PROTECTED = (VERSION, *CHILDREN)

VERSION_TRIGGER = "performance_weight_version_guard"
CHILD_TRIGGERS = {
    LINE: "performance_kpi_weight_plan_guard",
    COMPONENT: "performance_kpi_component_plan_guard",
    RULE: "performance_deduction_rule_plan_guard",
}
TRUNCATE_TRIGGERS = {table: f"{table}_no_truncate" for table in PROTECTED}

FN_LOCKED = "performance_plan_locked"
FN_VERSION = "performance_plan_version_guard"
FN_CHILD = "performance_plan_child_guard"
FN_TRUNCATE = "performance_plan_config_no_truncate"

LOCKED_FUNCTION = f"""
CREATE FUNCTION {FN_LOCKED}(version_id bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT COALESCE(
        (SELECT v.calculation_model = 'KRA_POINTS' AND v.status <> 'DRAFT'
           FROM {VERSION} v WHERE v.id = version_id),
        false)
$$
"""

VERSION_FUNCTION = f"""
CREATE FUNCTION {FN_VERSION}() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    has_params boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.calculation_model = 'KRA_POINTS'
           AND (NEW.status <> 'DRAFT' OR NEW.params_digest <> ''
                OR NEW.params_manifest <> '{{}}'::jsonb) THEN
            RAISE EXCEPTION 'a KRA plan version is created as an empty DRAFT'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF OLD.calculation_model = 'KRA_POINTS' AND OLD.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'only a DRAFT KRA plan version can be deleted'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN OLD;
    END IF;
    -- UPDATE. Legacy (non-KRA) versions are not governed here.
    IF OLD.calculation_model <> 'KRA_POINTS' AND NEW.calculation_model <> 'KRA_POINTS' THEN
        RETURN NEW;
    END IF;
    IF OLD.calculation_model <> NEW.calculation_model AND OLD.status <> 'DRAFT' THEN
        RAISE EXCEPTION 'the calculation model of an activated plan version never changes'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.status = 'DRAFT' THEN
        IF NEW.status = 'DRAFT' THEN
            RETURN NEW;
        END IF;
        IF NEW.status <> 'ACTIVE' OR NEW.calculation_model <> 'KRA_POINTS' THEN
            RAISE EXCEPTION 'a DRAFT KRA plan version can only be activated, as a KRA plan'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        SELECT EXISTS (SELECT 1 FROM {LINE} l
                        WHERE l.weight_version_id = OLD.id
                          AND l.metric_params <> '{{}}'::jsonb) INTO has_params;
        IF has_params THEN
            IF NEW.params_digest = '' OR NEW.params_manifest = '{{}}'::jsonb
               OR EXISTS (SELECT 1 FROM {LINE} l
                           WHERE l.weight_version_id = OLD.id
                             AND l.metric_params <> '{{}}'::jsonb
                             AND l.params_digest = '') THEN
                RAISE EXCEPTION 'activating a plan with metric parameters needs the plan digest, '
                                'the manifest and a digest on every parameter-bearing line'
                    USING ERRCODE = 'integrity_constraint_violation';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status = 'ACTIVE' THEN
        IF NEW.status = 'ACTIVE' AND to_jsonb(NEW) = to_jsonb(OLD) THEN
            RETURN NEW;  -- an update that changes nothing
        END IF;
        IF NEW.status = 'RETIRED'
           AND NEW.activated_by_id IS NOT DISTINCT FROM OLD.activated_by_id
           AND NEW.activated_at IS NOT DISTINCT FROM OLD.activated_at
           AND (to_jsonb(NEW) - ARRAY['status', 'effective_to', 'retired_by_id', 'retired_at',
                                      'retire_reason'])
             = (to_jsonb(OLD) - ARRAY['status', 'effective_to', 'retired_by_id', 'retired_at',
                                      'retire_reason']) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'an ACTIVE KRA plan version can only be retired (lifecycle columns only)'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RAISE EXCEPTION 'a RETIRED KRA plan version never changes'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
"""

CHILD_FUNCTION = f"""
CREATE FUNCTION {FN_CHILD}() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    old_parent bigint;
    new_parent bigint;
BEGIN
    IF TG_TABLE_NAME = '{LINE}' THEN
        IF TG_OP <> 'INSERT' THEN old_parent := OLD.weight_version_id; END IF;
        IF TG_OP <> 'DELETE' THEN new_parent := NEW.weight_version_id; END IF;
    ELSIF TG_TABLE_NAME = '{COMPONENT}' THEN
        IF TG_OP <> 'INSERT' THEN
            SELECT l.weight_version_id INTO old_parent FROM {LINE} l WHERE l.id = OLD.plan_line_id;
        END IF;
        IF TG_OP <> 'DELETE' THEN
            SELECT l.weight_version_id INTO new_parent FROM {LINE} l WHERE l.id = NEW.plan_line_id;
        END IF;
    ELSE
        IF TG_OP <> 'INSERT' THEN old_parent := OLD.plan_version_id; END IF;
        IF TG_OP <> 'DELETE' THEN new_parent := NEW.plan_version_id; END IF;
    END IF;
    IF (old_parent IS NOT NULL AND {FN_LOCKED}(old_parent))
       OR (new_parent IS NOT NULL AND {FN_LOCKED}(new_parent)) THEN
        RAISE EXCEPTION 'the configuration of an ACTIVE or RETIRED KRA plan version never changes'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$
"""

TRUNCATE_FUNCTION = f"""
CREATE FUNCTION {FN_TRUNCATE}() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'KRA plan configuration tables are never truncated'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
"""

FORWARD_STATEMENTS = [
    LOCKED_FUNCTION,
    VERSION_FUNCTION,
    CHILD_FUNCTION,
    TRUNCATE_FUNCTION,
    f"CREATE TRIGGER {VERSION_TRIGGER} BEFORE INSERT OR UPDATE OR DELETE ON {VERSION} "
    f"FOR EACH ROW EXECUTE FUNCTION {FN_VERSION}()",
    *[f"CREATE TRIGGER {name} BEFORE INSERT OR UPDATE OR DELETE ON {table} "
      f"FOR EACH ROW EXECUTE FUNCTION {FN_CHILD}()" for table, name in CHILD_TRIGGERS.items()],
    *[f"CREATE TRIGGER {name} BEFORE TRUNCATE ON {table} "
      f"FOR EACH STATEMENT EXECUTE FUNCTION {FN_TRUNCATE}()"
      for table, name in TRUNCATE_TRIGGERS.items()],
]

REVERSE_STATEMENTS = [
    *[f"DROP TRIGGER {name} ON {table}" for table, name in TRUNCATE_TRIGGERS.items()],
    *[f"DROP TRIGGER {name} ON {table}" for table, name in CHILD_TRIGGERS.items()],
    f"DROP TRIGGER {VERSION_TRIGGER} ON {VERSION}",
    f"DROP FUNCTION {FN_TRUNCATE}()",
    f"DROP FUNCTION {FN_CHILD}()",
    f"DROP FUNCTION {FN_VERSION}()",
    f"DROP FUNCTION {FN_LOCKED}(bigint)",
]


def problems(Version, Line) -> list[str]:
    """Read-only: existing activated KRA plans that already contain parameters without the
    digests the new rule asks for (only possible through direct SQL). Also used by the tests."""
    found = []
    params_lines = (Line.objects.filter(weight_version__calculation_model="KRA_POINTS")
                    .exclude(weight_version__status="DRAFT").exclude(metric_params={}))
    missing_line_digest = params_lines.filter(params_digest="")
    ids = list(missing_line_digest.order_by("pk").values_list("pk", flat=True)[:20])
    if ids:
        found.append(f"activated plan lines with parameters but no line digest: ids {ids}")
    version_ids = set(params_lines.values_list("weight_version_id", flat=True))
    bad_versions = list(
        Version.objects.filter(pk__in=version_ids)
        .filter(Q(params_digest="") | Q(params_manifest={}))
        .order_by("pk").values_list("pk", flat=True)[:20])
    if bad_versions:
        found.append(f"activated plans with parameters but no plan digest or manifest: "
                     f"ids {bad_versions}")
    return found


def precheck(apps, schema_editor):
    found = problems(apps.get_model("performance", "KPIWeightVersion"),
                     apps.get_model("performance", "KPIWeight"))
    if found:
        raise RuntimeError(
            "performance 0016: existing activated KRA plans break the parameter-integrity rule "
            "and need a human decision first (nothing was changed): " + "; ".join(found))


class Migration(migrations.Migration):

    dependencies = [
        ("performance", "0015_record_kpi_business_decision_permission"),
    ]

    operations = [
        migrations.RunPython(precheck, migrations.RunPython.noop),
        migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS),
    ]
