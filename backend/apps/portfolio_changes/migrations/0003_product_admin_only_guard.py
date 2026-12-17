"""Portfolio Phase 1 (Nov 2026), D-16: the Product Master is Admin-managed - database guard.

Replaces ONE function, portfolio_changes_product_guard(), with CREATE OR REPLACE FUNCTION. The
trigger that calls it, the tables, the columns, the constraints and every other function are
untouched, and no row is changed. Nothing here selects a user, grants a permission or moves a role.

What the guard adds. Besides the checks of migration 0002 (an active actor, not a Boss holder,
the per-operation actor and reason, the identity and version rules), the NAMED actor of every
creation and change must now ALSO:
  - belong to the Admin group, and
  - hold the portfolio_changes.manage_products permission through a group it belongs to.
Possession of the permission alone never lets a non-Admin write, and Admin membership alone is not
enough without the permission. Boss is still refused first (a Boss always also holds Admin).

Limit - read it as written, do not read more into it: the actor is a transaction-local setting
that the caller sets (see 0002). The database checks the state and groups of the NAMED user; it
cannot authenticate the human who is connected, and it cannot stop a SQL-capable session with
write privileges from naming a real, eligible Admin. The write-privilege boundary and application
credential isolation are a separate matter. The service (access.can_manage_products) is where the
authenticated actor is established. The database check reads group permissions only; a permission
granted directly to a user, or the superuser flag, does not count here (and the service refuses
both unless the user is also an Admin-group member).

Reverse: restores the migration-0002 text of the function (the weaker guard that does not need an
Admin actor) - but ONLY when no Product Master record exists. The owner approved this safeguard
(a data-based condition, never a feature-flag one): if any product or any product event exists,
the reversal refuses BEFORE the weaker guard is restored, and changes nothing. Recovery is then
fix-forward (a new forward migration) or a restore from backup. The forward behaviour above is
unchanged."""

from django.db import migrations

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"

FORWARD = f"""
CREATE OR REPLACE FUNCTION portfolio_changes_product_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    mutable_changed boolean;
    active_changed boolean;
    ctx_actor text;
    ctx_reason text;
    v_actor bigint;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_product rows cannot be deleted' {RAISE};
    END IF;
    -- the operation's own actor and reason: read, then cleared at once so they are used once
    ctx_actor := coalesce(current_setting('portfolio_changes.actor_id', true), '');
    ctx_reason := coalesce(current_setting('portfolio_changes.reason', true), '');
    PERFORM set_config('portfolio_changes.actor_id', '', true);
    PERFORM set_config('portfolio_changes.reason', '', true);
    IF ctx_actor !~ '^[0-9]{{1,18}}$' THEN
        RAISE EXCEPTION 'a product change needs its own actor (portfolio_changes.actor_id)' {RAISE};
    END IF;
    IF ctx_reason !~ '[^[:space:]]' THEN
        RAISE EXCEPTION 'a product change needs its own reason (portfolio_changes.reason)' {RAISE};
    END IF;
    v_actor := ctx_actor::bigint;
    IF NOT EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = v_actor AND u.is_active) THEN
        RAISE EXCEPTION 'a product change needs an active user as its actor' {RAISE};
    END IF;
    IF EXISTS (
           SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
           WHERE ug.user_id = v_actor AND g.name = 'Boss') THEN
        RAISE EXCEPTION 'a Boss holder cannot change the Product Master' {RAISE};
    END IF;
    -- D-16: the Product Master is Admin-managed. The named actor must be an Admin-group member ...
    IF NOT EXISTS (
           SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
           WHERE ug.user_id = v_actor AND g.name = 'Admin') THEN
        RAISE EXCEPTION 'a product change needs an Admin actor' {RAISE};
    END IF;
    -- ... and must hold manage_products through one of the groups it belongs to.
    IF NOT EXISTS (
           SELECT 1
             FROM accounts_user_groups ug
             JOIN auth_group_permissions gp ON gp.group_id = ug.group_id
             JOIN auth_permission p ON p.id = gp.permission_id
             JOIN django_content_type ct ON ct.id = p.content_type_id
            WHERE ug.user_id = v_actor
              AND ct.app_label = 'portfolio_changes' AND p.codename = 'manage_products') THEN
        RAISE EXCEPTION 'a product change needs the manage_products permission' {RAISE};
    END IF;
    NEW.updated_by_id := v_actor;
    NEW.last_reason := ctx_reason;
    IF TG_OP = 'INSERT' THEN
        IF NEW.version <> 1 THEN
            RAISE EXCEPTION 'a product starts at version 1' {RAISE};
        END IF;
        IF NEW.created_by_id IS DISTINCT FROM v_actor THEN
            RAISE EXCEPTION 'the creator of a product is the actor of its creation' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.code IS DISTINCT FROM OLD.code
       OR NEW.product_type IS DISTINCT FROM OLD.product_type
       OR NEW.category_id IS DISTINCT FROM OLD.category_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW."plan" IS DISTINCT FROM OLD."plan"
       OR NEW."option" IS DISTINCT FROM OLD."option"
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'the identity columns of a product are immutable' {RAISE};
    END IF;
    mutable_changed := NEW.name IS DISTINCT FROM OLD.name
        OR NEW.exit_load_disclosure IS DISTINCT FROM OLD.exit_load_disclosure;
    active_changed := NEW.is_active IS DISTINCT FROM OLD.is_active;
    IF NOT (mutable_changed OR active_changed) THEN
        RAISE EXCEPTION 'a product update must change a mutable field' {RAISE};
    END IF;
    IF mutable_changed AND active_changed THEN
        RAISE EXCEPTION 'is_active changes alone (deactivate or reactivate)' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'the product version must increase by exactly 1' {RAISE};
    END IF;
    RETURN NEW;
END $$;
"""

# The function exactly as migration 0002 installed it (the guard without the Admin requirement).
REVERSE = f"""
CREATE OR REPLACE FUNCTION portfolio_changes_product_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    mutable_changed boolean;
    active_changed boolean;
    ctx_actor text;
    ctx_reason text;
    v_actor bigint;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_product rows cannot be deleted' {RAISE};
    END IF;
    -- the operation's own actor and reason: read, then cleared at once so they are used once
    ctx_actor := coalesce(current_setting('portfolio_changes.actor_id', true), '');
    ctx_reason := coalesce(current_setting('portfolio_changes.reason', true), '');
    PERFORM set_config('portfolio_changes.actor_id', '', true);
    PERFORM set_config('portfolio_changes.reason', '', true);
    IF ctx_actor !~ '^[0-9]{{1,18}}$' THEN
        RAISE EXCEPTION 'a product change needs its own actor (portfolio_changes.actor_id)' {RAISE};
    END IF;
    IF ctx_reason !~ '[^[:space:]]' THEN
        RAISE EXCEPTION 'a product change needs its own reason (portfolio_changes.reason)' {RAISE};
    END IF;
    v_actor := ctx_actor::bigint;
    IF NOT EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = v_actor AND u.is_active) THEN
        RAISE EXCEPTION 'a product change needs an active user as its actor' {RAISE};
    END IF;
    IF EXISTS (
           SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
           WHERE ug.user_id = v_actor AND g.name = 'Boss') THEN
        RAISE EXCEPTION 'a Boss holder cannot change the Product Master' {RAISE};
    END IF;
    NEW.updated_by_id := v_actor;
    NEW.last_reason := ctx_reason;
    IF TG_OP = 'INSERT' THEN
        IF NEW.version <> 1 THEN
            RAISE EXCEPTION 'a product starts at version 1' {RAISE};
        END IF;
        IF NEW.created_by_id IS DISTINCT FROM v_actor THEN
            RAISE EXCEPTION 'the creator of a product is the actor of its creation' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.code IS DISTINCT FROM OLD.code
       OR NEW.product_type IS DISTINCT FROM OLD.product_type
       OR NEW.category_id IS DISTINCT FROM OLD.category_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW."plan" IS DISTINCT FROM OLD."plan"
       OR NEW."option" IS DISTINCT FROM OLD."option"
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'the identity columns of a product are immutable' {RAISE};
    END IF;
    mutable_changed := NEW.name IS DISTINCT FROM OLD.name
        OR NEW.exit_load_disclosure IS DISTINCT FROM OLD.exit_load_disclosure;
    active_changed := NEW.is_active IS DISTINCT FROM OLD.is_active;
    IF NOT (mutable_changed OR active_changed) THEN
        RAISE EXCEPTION 'a product update must change a mutable field' {RAISE};
    END IF;
    IF mutable_changed AND active_changed THEN
        RAISE EXCEPTION 'is_active changes alone (deactivate or reactivate)' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'the product version must increase by exactly 1' {RAISE};
    END IF;
    RETURN NEW;
END $$;
"""


def refuse_reverse_with_data(apps, schema_editor):
    """Refuses the reversal while any Product Master product or event record exists. Data-based:
    it reads rows, never a setting or a feature flag. It is the LAST operation of this migration,
    so on a reversal it runs FIRST, before the SQL restores the weaker guard."""
    products = apps.get_model("portfolio_changes", "InvestmentProduct")
    events = apps.get_model("portfolio_changes", "InvestmentProductEvent")
    if products.objects.exists() or events.objects.exists():
        raise RuntimeError(
            "portfolio_changes 0003 cannot be reversed: Product Master product or event "
            "records exist, and reversing would restore the weaker authorization guard. Nothing "
            "was changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0002_integrity_triggers"),
        ("accounts", "0021_manage_products_permission"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reverse runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
