"""Redemption Phase 4 (2 Nov 2026): event-link integrity and deferred enforcement of the
single-person exceptions. ADDITIVE: triggers only - no table, column, index or row is changed.

1. redemptions_execution_event.request_id must equal the request of the execution the event
   belongs to (the column is a denormalised copy).
2. Constraint triggers, DEFERRED to COMMIT, so a raw SQL statement or a service bug cannot slip a
   same-person decision past the rules. At commit the transaction must contain the matching
   exception event (exception_kind) whenever:
   - the decision on an execution (verify or reject) was taken by the person who recorded it
     (RECORDER_VERIFIER) or by the person who approved the request (APPROVER_VERIFIER);
   - an execution was voided by the person who verified it (VERIFIER_VOIDER);
   - an approved request was approved by the person who initiated it (INITIATOR_APPROVER).
Reverse drops these triggers and functions only.
"""

from django.db import migrations

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"

FORWARD = f"""
CREATE FUNCTION redemptions_execution_event_link() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE parent_request bigint;
BEGIN
    SELECT request_id INTO parent_request FROM redemptions_execution WHERE id = NEW.execution_id;
    IF parent_request IS DISTINCT FROM NEW.request_id THEN
        RAISE EXCEPTION 'the event request does not match the request of its execution' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER redemptions_execution_event_link BEFORE INSERT ON redemptions_execution_event
    FOR EACH ROW EXECUTE FUNCTION redemptions_execution_event_link();

CREATE FUNCTION redemptions_execution_independence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE approver bigint;
BEGIN
    IF NEW.verified_by_id IS NOT NULL THEN
        IF NEW.verified_by_id = NEW.submitted_by_id AND NOT EXISTS (
               SELECT 1 FROM redemptions_execution_event
               WHERE execution_id = NEW.id AND exception_kind = 'RECORDER_VERIFIER') THEN
            RAISE EXCEPTION 'the recorder decided their own execution without a recorded exception' {RAISE};
        END IF;
        SELECT decided_by_id INTO approver FROM redemptions_request WHERE id = NEW.request_id;
        IF NEW.verified_by_id = approver AND NOT EXISTS (
               SELECT 1 FROM redemptions_execution_event
               WHERE execution_id = NEW.id AND exception_kind = 'APPROVER_VERIFIER') THEN
            RAISE EXCEPTION 'the approver decided an execution without a recorded exception' {RAISE};
        END IF;
    END IF;
    IF NEW.voided_by_id IS NOT NULL AND NEW.voided_by_id = NEW.verified_by_id AND NOT EXISTS (
           SELECT 1 FROM redemptions_execution_event
           WHERE execution_id = NEW.id AND exception_kind = 'VERIFIER_VOIDER') THEN
        RAISE EXCEPTION 'the verifier voided their own verification without a recorded exception' {RAISE};
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER redemptions_execution_independence
    AFTER INSERT OR UPDATE ON redemptions_execution
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION redemptions_execution_independence();

CREATE FUNCTION redemptions_request_independence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.approved_amount IS NOT NULL AND NEW.decided_by_id = NEW.initiated_by_id AND NOT EXISTS (
           SELECT 1 FROM redemptions_request_event
           WHERE request_id = NEW.id AND exception_kind = 'INITIATOR_APPROVER') THEN
        RAISE EXCEPTION 'the initiator approved their own request without a recorded exception' {RAISE};
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER redemptions_request_independence
    AFTER INSERT OR UPDATE ON redemptions_request
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION redemptions_request_independence();
"""

REVERSE = """
DROP TRIGGER redemptions_request_independence ON redemptions_request;
DROP FUNCTION redemptions_request_independence();
DROP TRIGGER redemptions_execution_independence ON redemptions_execution;
DROP FUNCTION redemptions_execution_independence();
DROP TRIGGER redemptions_execution_event_link ON redemptions_execution_event;
DROP FUNCTION redemptions_execution_event_link();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("redemptions", "0002_integrity_triggers"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
    ]
