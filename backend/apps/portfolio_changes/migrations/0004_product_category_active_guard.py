"""Portfolio Phase 1 (Nov 2026), D-09: a NEW product needs an ACTIVE category - database guard.

Adds ONE trigger function and ONE trigger (BEFORE INSERT on the product table). It refuses an INSERT
whose category is inactive. It is deliberately INSERT-only:
  - an UPDATE is not touched, so an existing product keeps working after its category is later
    deactivated (the category is an identity column and never changes);
  - the CRM product-category workflow (apps.crm, manage_crm_options) is not changed in any way;
  - the product guard function of 0002 / 0003, the tables, the columns and every row are untouched.
The service (create_product) refuses first with a field error; this trigger is the database backstop
for a statement that bypasses the service. Nothing here selects a user or changes a permission.

Reverse drops the trigger and the function (the INSERT-time rule disappears; no data is touched), but
ONLY when no Product Master product exists (owner-approved, data-based safeguard): reversing would
remove the inactive-category INSERT protection from a table that already holds products. If any
product exists the reversal refuses BEFORE anything is dropped; recovery is fix-forward or a restore
from backup. It never reads a setting or a feature flag. The forward behaviour is unchanged.
"""

from django.db import migrations

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"

FORWARD = f"""
CREATE FUNCTION portfolio_changes_product_category_active() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM crm_product_category c WHERE c.id = NEW.category_id AND c.is_active) THEN
        RAISE EXCEPTION 'a new product needs an active product category' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_changes_product_category_active BEFORE INSERT
    ON portfolio_changes_product FOR EACH ROW
    EXECUTE FUNCTION portfolio_changes_product_category_active();
"""

REVERSE = """
DROP TRIGGER portfolio_changes_product_category_active ON portfolio_changes_product;
DROP FUNCTION portfolio_changes_product_category_active();
"""


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any Product Master product record exists."""
    if apps.get_model("portfolio_changes", "InvestmentProduct").objects.order_by().exists():
        raise RuntimeError(
            "portfolio_changes 0004 cannot be reversed: Product Master products exist, and "
            "reversing would remove the inactive-category INSERT protection. Nothing was changed. "
            "Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0003_product_admin_only_guard"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
