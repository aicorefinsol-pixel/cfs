"""I-05 (18 Oct, round 2): an incentive plan's slabs and minimums can change only while the plan
is DRAFT - enforced in the database as well as in the services, so an ACTIVE or RETIRED plan's
figures (which statements were calculated with) can never be rewritten, even by direct SQL.
Changing an active plan means a new DRAFT version (services.new_plan_version).

Data-neutral: creates a function and triggers only; the reverse drops them."""

from django.db import migrations

FORWARD = """
CREATE FUNCTION incentives_values_draft_only() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE plan_status text;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.plan_id IS DISTINCT FROM OLD.plan_id THEN
        RAISE EXCEPTION '% rows cannot move to another plan', TG_TABLE_NAME
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT status INTO plan_status FROM incentives_plan
        WHERE id = (CASE WHEN TG_OP = 'DELETE' THEN OLD.plan_id ELSE NEW.plan_id END);
    IF plan_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION 'incentive values of a % plan are frozen; create a new version', plan_status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER incentives_slab_draft_only BEFORE INSERT OR UPDATE OR DELETE ON incentives_slab
    FOR EACH ROW EXECUTE FUNCTION incentives_values_draft_only();
CREATE TRIGGER incentives_minimum_draft_only BEFORE INSERT OR UPDATE OR DELETE ON incentives_minimum
    FOR EACH ROW EXECUTE FUNCTION incentives_values_draft_only();
"""
REVERSE = """
DROP TRIGGER incentives_minimum_draft_only ON incentives_minimum;
DROP TRIGGER incentives_slab_draft_only ON incentives_slab;
DROP FUNCTION incentives_values_draft_only();
"""


class Migration(migrations.Migration):
    dependencies = [("incentives", "0002_seed_rm_incentive_draft")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
