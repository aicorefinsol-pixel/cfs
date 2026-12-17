"""Guards for the unified-lead tables.

- sourcing_stage_sla: a stage occurrence keeps its start, due time, cycle, clock and the employee who
  held it; only the completion / overdue facts may be filled in, and only once. Never deleted.
- sourcing_sla_reason, sourcing_payment_event, sourcing_work_credit: append-only.
- sourcing_quotation: never deleted; the quoted facts cannot be edited, only the client's decision
  (and the share time) may be recorded.
- sourcing_proposal, sourcing_payment: never deleted.
Existing prospects keep workflow STANDARD (their old stages), so history is unchanged.
"""

from django.db import migrations

GUARDS = """
CREATE FUNCTION sourcing_sla_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'stage clocks cannot be deleted';
    END IF;
    IF NEW.prospect_id IS DISTINCT FROM OLD.prospect_id OR NEW.stage IS DISTINCT FROM OLD.stage
       OR NEW.cycle IS DISTINCT FROM OLD.cycle OR NEW.started_at IS DISTINCT FROM OLD.started_at
       OR NEW.due_at IS DISTINCT FROM OLD.due_at OR NEW.seconds IS DISTINCT FROM OLD.seconds
       OR NEW.clock IS DISTINCT FROM OLD.clock
       OR (OLD.employee_id IS NOT NULL AND NEW.employee_id IS DISTINCT FROM OLD.employee_id) THEN
        RAISE EXCEPTION 'a stage clock keeps its start, due time and owner';
    END IF;
    IF OLD.completed_at IS NOT NULL AND (NEW.completed_at IS DISTINCT FROM OLD.completed_at
       OR NEW.completed_by_id IS DISTINCT FROM OLD.completed_by_id OR NEW.met IS DISTINCT FROM OLD.met) THEN
        RAISE EXCEPTION 'a completed stage clock cannot be changed';
    END IF;
    IF OLD.overdue_at IS NOT NULL AND NEW.overdue_at IS DISTINCT FROM OLD.overdue_at THEN
        RAISE EXCEPTION 'the overdue fact cannot be erased';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER sourcing_stage_sla_guard BEFORE UPDATE OR DELETE ON sourcing_stage_sla
    FOR EACH ROW EXECUTE FUNCTION sourcing_sla_guard();

CREATE FUNCTION sourcing_quotation_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'quotations cannot be deleted';
    END IF;
    IF NEW.prospect_id IS DISTINCT FROM OLD.prospect_id OR NEW.version_no IS DISTINCT FROM OLD.version_no
       OR NEW.insurer IS DISTINCT FROM OLD.insurer OR NEW.premium IS DISTINCT FROM OLD.premium
       OR NEW.prepared_at IS DISTINCT FROM OLD.prepared_at OR NEW.prepared_by_id IS DISTINCT FROM OLD.prepared_by_id
       OR NEW.details IS DISTINCT FROM OLD.details OR NEW.insurance_type IS DISTINCT FROM OLD.insurance_type THEN
        RAISE EXCEPTION 'a quotation cannot be edited: prepare a new version';
    END IF;
    IF OLD.decision <> 'PENDING' AND (NEW.decision IS DISTINCT FROM OLD.decision
       OR NEW.decided_at IS DISTINCT FROM OLD.decided_at) THEN
        RAISE EXCEPTION 'the client decision on a quotation is recorded once';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER sourcing_quotation_guard BEFORE UPDATE OR DELETE ON sourcing_quotation
    FOR EACH ROW EXECUTE FUNCTION sourcing_quotation_guard();

CREATE TRIGGER sourcing_sla_reason_append_only BEFORE UPDATE OR DELETE ON sourcing_sla_reason
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_payment_event_append_only BEFORE UPDATE OR DELETE ON sourcing_payment_event
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_work_credit_append_only BEFORE UPDATE OR DELETE ON sourcing_work_credit
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_proposal_no_delete BEFORE DELETE ON sourcing_proposal
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
CREATE TRIGGER sourcing_payment_no_delete BEFORE DELETE ON sourcing_payment
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
"""

UNGUARDS = """
DROP TRIGGER sourcing_payment_no_delete ON sourcing_payment;
DROP TRIGGER sourcing_proposal_no_delete ON sourcing_proposal;
DROP TRIGGER sourcing_work_credit_append_only ON sourcing_work_credit;
DROP TRIGGER sourcing_payment_event_append_only ON sourcing_payment_event;
DROP TRIGGER sourcing_sla_reason_append_only ON sourcing_sla_reason;
DROP TRIGGER sourcing_quotation_guard ON sourcing_quotation;
DROP FUNCTION sourcing_quotation_guard();
DROP TRIGGER sourcing_stage_sla_guard ON sourcing_stage_sla;
DROP FUNCTION sourcing_sla_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("sourcing", "0005_unified_leads")]
    operations = [migrations.RunSQL(GUARDS, UNGUARDS)]
