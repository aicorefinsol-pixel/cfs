"""Portfolio Phase 1 (Nov 2026): the database guards of the Product Master. ADDITIVE: triggers and
functions only - no table, column or row is changed.

1. portfolio_changes_product_guard (BEFORE INSERT / UPDATE / DELETE, every row):
   - DELETE is refused.
   - The actor and the reason of EVERY creation and change are per-operation inputs, carried by two
     transaction-local settings that the caller sets immediately before its INSERT / UPDATE:
         set_config('portfolio_changes.actor_id', '<user id>', true)
         set_config('portfolio_changes.reason',   '<reason>',   true)
     The guard reads them, CLEARS BOTH AT ONCE (so one operation's values can never serve a
     later statement), validates them and then OVERWRITES updated_by_id and last_reason of the
     row with them. A statement without the settings, or with a blank or malformed one, is
     refused; so is an actor that is not an ACTIVE user or that holds the Boss role.
   - The settings are consumed by the first row of a statement, so a statement that would write
     two or more rows is refused at its second row (and so rolled back whole): one operation
     names one actor and one reason for exactly one product row.
   - A creation starts at version 1 and its creator (created_by_id) must be the actor.
   - An UPDATE may never change an identity column (code, product_type, category, provider, plan,
     option, created_by, created_at). It must change name / exit_load_disclosure (together or
     alone) OR is_active (alone, never together with the others), and it must raise version by
     exactly 1.
2. portfolio_changes_product_event_writer (AFTER INSERT / UPDATE, every row): the DATABASE writes
   the audit event of the creation or change itself, in the same statement, from the row (actor =
   updated_by, reason = last_reason - both just set from the operation's settings - version, old
   and new snapshots of name, exit_load_disclosure and is_active). The event and the change commit
   or roll back together; a statement that fails leaves neither.
3. portfolio_changes_product_event_guard (BEFORE INSERT / UPDATE / DELETE): events are append-only
   (UPDATE and DELETE refused) and an INSERT is accepted only when it is made from INSIDE another
   trigger (pg_trigger_depth() >= 2), that is, by the writer above. A direct INSERT into the event
   table runs at depth 1 and is refused. The event version must equal the product's current
   version.
4. TRUNCATE of both tables is refused.

Limits - these are guarantees against ordinary SQL, not against everything:
- The settings are NOT proof of the real human identity. A session with direct SQL access can set
  them and name any active non-Boss user; the database then records that user. The database
  guarantees only that every change names a valid actor and a non-blank reason of its own, and that
  neither can be inherited from an earlier change. Do not read it as protection against actor
  impersonation by an arbitrary SQL session, the table owner or a superuser.
- pg_trigger_depth() does not authenticate WHICH trigger inserted the event (any trigger function
  that inserted an event would pass the gate); it only refuses statements issued directly.
- A database superuser or the table owner can disable triggers (ALTER TABLE ... DISABLE TRIGGER,
  session_replication_role = replica); nothing in the database can prevent that.
- Transaction-local settings follow savepoints: if a caller sets them, rolls back to an earlier
  savepoint and goes on, the earlier values may still be in force. Every operation sets its own
  values straight before its statement (services._change / create_product), so none is reused.
Reverse drops these triggers and functions only.
"""

from django.db import migrations

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"

FORWARD = f"""
CREATE FUNCTION portfolio_changes_product_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER portfolio_changes_product_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_changes_product FOR EACH ROW
    EXECUTE FUNCTION portfolio_changes_product_guard();

CREATE FUNCTION portfolio_changes_product_event_writer() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    event_action text;
    old_snapshot jsonb;
BEGIN
    IF TG_OP = 'INSERT' THEN
        event_action := 'CREATED';
        old_snapshot := NULL;
    ELSE
        IF NEW.is_active IS DISTINCT FROM OLD.is_active THEN
            event_action := CASE WHEN NEW.is_active THEN 'REACTIVATED' ELSE 'DEACTIVATED' END;
        ELSE
            event_action := 'UPDATED';
        END IF;
        old_snapshot := jsonb_build_object(
            'name', OLD.name,
            'exit_load_disclosure', OLD.exit_load_disclosure,
            'is_active', OLD.is_active);
    END IF;
    INSERT INTO portfolio_changes_product_event
        (product_id, version, action, actor_id, reason, snapshot_old, snapshot_new, created_at)
    VALUES (NEW.id, NEW.version, event_action, NEW.updated_by_id, NEW.last_reason, old_snapshot,
            jsonb_build_object(
                'name', NEW.name,
                'exit_load_disclosure', NEW.exit_load_disclosure,
                'is_active', NEW.is_active),
            now());
    RETURN NULL;
END $$;
CREATE TRIGGER portfolio_changes_product_event_writer AFTER INSERT OR UPDATE
    ON portfolio_changes_product FOR EACH ROW
    EXECUTE FUNCTION portfolio_changes_product_event_writer();

CREATE FUNCTION portfolio_changes_product_event_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    current_version integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'portfolio_changes_product_event rows are append-only' {RAISE};
    END IF;
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'product events are written only by the product trigger' {RAISE};
    END IF;
    SELECT version INTO current_version FROM portfolio_changes_product WHERE id = NEW.product_id;
    IF current_version IS DISTINCT FROM NEW.version THEN
        RAISE EXCEPTION 'the event version does not match the product version' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_changes_product_event_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_changes_product_event FOR EACH ROW
    EXECUTE FUNCTION portfolio_changes_product_event_guard();

CREATE FUNCTION portfolio_changes_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is never truncated', TG_TABLE_NAME {RAISE};
END $$;
CREATE TRIGGER portfolio_changes_product_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_product FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_changes_no_truncate();
CREATE TRIGGER portfolio_changes_product_event_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_product_event FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_changes_no_truncate();
"""

REVERSE = """
DROP TRIGGER portfolio_changes_product_event_no_truncate ON portfolio_changes_product_event;
DROP TRIGGER portfolio_changes_product_no_truncate ON portfolio_changes_product;
DROP FUNCTION portfolio_changes_no_truncate();
DROP TRIGGER portfolio_changes_product_event_guard ON portfolio_changes_product_event;
DROP FUNCTION portfolio_changes_product_event_guard();
DROP TRIGGER portfolio_changes_product_event_writer ON portfolio_changes_product;
DROP FUNCTION portfolio_changes_product_event_writer();
DROP TRIGGER portfolio_changes_product_guard ON portfolio_changes_product;
DROP FUNCTION portfolio_changes_product_guard();
"""


def refuse_reverse_with_data(apps, schema_editor):
    """REVERSE-ONLY safeguard (D-08, Option A). The forward operation above is unchanged. Reversing
    this migration drops the database guards and the audit writer; it is refused while any Product
    Master product or event record exists (a data-based condition, never a feature-flag one), before
    anything is dropped. Recovery is then fix-forward or a restore from backup."""
    products = apps.get_model("portfolio_changes", "InvestmentProduct")
    events = apps.get_model("portfolio_changes", "InvestmentProductEvent")
    if products.objects.exists() or events.objects.exists():
        raise RuntimeError(
            "portfolio_changes 0002 cannot be reversed: Product Master product or event records "
            "exist, and reversing would drop their database guards and audit writer. Nothing was "
            "changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: on a reversal it runs first, before the guards are dropped.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
