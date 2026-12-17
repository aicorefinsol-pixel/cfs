"""DB-level guards (source employee permanent, history append-only, targets versioned) and the
initial common quarterly targets I15-I18 (effective from Q4 2026, Admin-adjustable)."""

from datetime import date
from decimal import Decimal

from django.db import migrations

GUARDS = """
CREATE FUNCTION sourcing_block_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END $$;

CREATE FUNCTION sourcing_block_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'rows of % cannot be deleted', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END $$;

CREATE FUNCTION sourcing_protect_prospect() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.source_employee_id IS DISTINCT FROM OLD.source_employee_id THEN
        RAISE EXCEPTION 'the original source employee can never change'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.product IS DISTINCT FROM OLD.product THEN
        RAISE EXCEPTION 'the product of a sourced prospect can never change'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION sourcing_protect_credit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.source_employee_id IS DISTINCT FROM OLD.source_employee_id THEN
        RAISE EXCEPTION 'the original source employee can never change'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.prospect_id IS DISTINCT FROM OLD.prospect_id
       OR NEW.product IS DISTINCT FROM OLD.product THEN
        RAISE EXCEPTION 'a credit cannot move to another prospect or product'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER sourcing_prospect_identity BEFORE UPDATE ON sourcing_prospect
    FOR EACH ROW EXECUTE FUNCTION sourcing_protect_prospect();
CREATE TRIGGER sourcing_prospect_no_delete BEFORE DELETE ON sourcing_prospect
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
CREATE TRIGGER sourcing_credit_identity BEFORE UPDATE ON sourcing_credit
    FOR EACH ROW EXECUTE FUNCTION sourcing_protect_credit();
CREATE TRIGGER sourcing_credit_no_delete BEFORE DELETE ON sourcing_credit
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
CREATE TRIGGER sourcing_event_append_only BEFORE UPDATE OR DELETE ON sourcing_prospect_event
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_target_append_only BEFORE UPDATE OR DELETE ON sourcing_common_target
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_finalization_append_only BEFORE UPDATE OR DELETE ON sourcing_quarter_finalization
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
"""

UNGUARDS = """
DROP TRIGGER sourcing_finalization_append_only ON sourcing_quarter_finalization;
DROP TRIGGER sourcing_target_append_only ON sourcing_common_target;
DROP TRIGGER sourcing_event_append_only ON sourcing_prospect_event;
DROP TRIGGER sourcing_credit_no_delete ON sourcing_credit;
DROP TRIGGER sourcing_credit_identity ON sourcing_credit;
DROP TRIGGER sourcing_prospect_no_delete ON sourcing_prospect;
DROP TRIGGER sourcing_prospect_identity ON sourcing_prospect;
DROP FUNCTION sourcing_protect_credit();
DROP FUNCTION sourcing_protect_prospect();
DROP FUNCTION sourcing_block_delete();
DROP FUNCTION sourcing_block_mutation();
"""

INITIAL = [
    # code, target, minimum average ticket
    ("I15", Decimal("30000"), None),  # first-year premium, INR per quarter
    ("I16", Decimal("30000"), None),  # monthly SIP instalment value, INR per quarter
    ("I17", Decimal("1"), Decimal("2000000")),  # disbursed loans per quarter; average >= 20 lakh
    ("I18", Decimal("300000"), None),  # lump sum, INR per quarter
]


def seed(apps, schema_editor):
    Target = apps.get_model("sourcing", "CommonTarget")
    for code, value, ticket in INITIAL:
        Target.objects.get_or_create(
            code=code,
            version=1,
            defaults={
                "effective_from": date(2026, 10, 1),
                "target_value": value,
                "min_average_ticket": ticket,
                "weight": Decimal("0.125"),
                "reason": "Initial value",
            },
        )


class Migration(migrations.Migration):
    dependencies = [("sourcing", "0001_initial")]

    operations = [
        migrations.RunSQL(GUARDS, UNGUARDS),
        # the seed runs after the guards: inserts are allowed, and the reverse path just leaves the
        # rows (an append-only table cannot be emptied), which is why reverse is a no-op
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
