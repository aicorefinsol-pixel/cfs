"""Redemption management (2 Nov 2026): database-level integrity.

- redemptions_request_event / redemptions_execution_event: append-only (no UPDATE, DELETE or
  TRUNCATE), the same guard the CRM history tables use.
- redemptions_request: never deleted or truncated; client, RM, RM assignment, source and initiator
  are frozen; new rows start SUBMITTED; only the transitions of `transitions.py` are possible and
  rejected / cancelled / closed rows are final; the approved amount is write-once; the requested
  amount, product, prior authorization and approval decision are frozen once the request leaves
  SUBMITTED / RETURNED; a request cannot be CLOSED while an execution is still RECORDED, nor
  CANCELLED once an execution is RECORDED or VERIFIED.
- redemptions_execution: never deleted or truncated; amount, date, reference, submitter and
  evidence are frozen; new rows start RECORDED and only on an APPROVED request; the amounts that
  RECORDED and VERIFIED executions reserve can never exceed the approved amount (the parent row is
  locked FOR UPDATE, so simultaneous inserts are serialised); only RECORDED -> VERIFIED | REJECTED
  and VERIFIED -> VOIDED are possible and the verification decision is frozen.
Additive: no existing table is touched. Reverse drops only these guards.
"""

import importlib

from django.db import migrations

_append_only = importlib.import_module("apps.crm.migrations.0001_initial")._append_only

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"

REQUEST_FORWARD = f"""
CREATE FUNCTION redemptions_request_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'redemptions_request rows cannot be deleted' {RAISE};
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'SUBMITTED' THEN
            RAISE EXCEPTION 'a redemption request starts as SUBMITTED' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.client_id IS DISTINCT FROM OLD.client_id OR NEW.rm_id IS DISTINCT FROM OLD.rm_id
       OR NEW.rm_assignment_id IS DISTINCT FROM OLD.rm_assignment_id
       OR NEW.source IS DISTINCT FROM OLD.source
       OR NEW.initiated_by_id IS DISTINCT FROM OLD.initiated_by_id
       OR NEW.initiated_at IS DISTINCT FROM OLD.initiated_at THEN
        RAISE EXCEPTION 'redemptions_request identity columns are immutable' {RAISE};
    END IF;
    IF OLD.status IN ('REJECTED', 'CANCELLED', 'CLOSED') THEN
        RAISE EXCEPTION 'a % redemption request is final', OLD.status {RAISE};
    END IF;
    IF OLD.approved_amount IS NOT NULL AND NEW.approved_amount IS DISTINCT FROM OLD.approved_amount THEN
        RAISE EXCEPTION 'the approved amount is write-once' {RAISE};
    END IF;
    IF OLD.status NOT IN ('SUBMITTED', 'RETURNED') AND (
           NEW.requested_amount IS DISTINCT FROM OLD.requested_amount
           OR NEW.product_category_id IS DISTINCT FROM OLD.product_category_id
           OR NEW.request_date IS DISTINCT FROM OLD.request_date
           OR NEW.prior_auth_ref IS DISTINCT FROM OLD.prior_auth_ref
           OR NEW.prior_auth_date IS DISTINCT FROM OLD.prior_auth_date) THEN
        RAISE EXCEPTION 'the request content is frozen once it left SUBMITTED / RETURNED' {RAISE};
    END IF;
    IF OLD.status = 'APPROVED' AND (
           NEW.decided_by_id IS DISTINCT FROM OLD.decided_by_id
           OR NEW.decided_at IS DISTINCT FROM OLD.decided_at
           OR NEW.decision_note IS DISTINCT FROM OLD.decision_note
           OR NEW.decision_ref IS DISTINCT FROM OLD.decision_ref) THEN
        RAISE EXCEPTION 'the approval decision is frozen' {RAISE};
    END IF;
    IF NEW.status = OLD.status AND OLD.status = 'APPROVED' THEN
        RAISE EXCEPTION 'an approved request changes only by closing or cancelling it' {RAISE};
    END IF;
    IF NEW.status <> OLD.status AND NOT (
           (OLD.status = 'SUBMITTED' AND NEW.status IN ('APPROVED', 'RETURNED', 'REJECTED', 'CANCELLED'))
        OR (OLD.status = 'RETURNED' AND NEW.status IN ('SUBMITTED', 'CANCELLED'))
        OR (OLD.status = 'APPROVED' AND NEW.status IN ('CLOSED', 'CANCELLED'))) THEN
        RAISE EXCEPTION 'redemption request cannot move from % to %', OLD.status, NEW.status {RAISE};
    END IF;
    IF NEW.status = 'CLOSED' AND EXISTS (
           SELECT 1 FROM redemptions_execution WHERE request_id = OLD.id AND status = 'RECORDED') THEN
        RAISE EXCEPTION 'a request with a RECORDED execution cannot be closed' {RAISE};
    END IF;
    IF NEW.status = 'CANCELLED' AND OLD.status = 'APPROVED' AND EXISTS (
           SELECT 1 FROM redemptions_execution
           WHERE request_id = OLD.id AND status IN ('RECORDED', 'VERIFIED')) THEN
        RAISE EXCEPTION 'a request with a RECORDED or VERIFIED execution cannot be cancelled' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER redemptions_request_guard BEFORE INSERT OR UPDATE OR DELETE ON redemptions_request
    FOR EACH ROW EXECUTE FUNCTION redemptions_request_guard();
CREATE FUNCTION redemptions_request_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'redemptions_request rows cannot be truncated' {RAISE};
END $$;
CREATE TRIGGER redemptions_request_no_truncate BEFORE TRUNCATE ON redemptions_request
    FOR EACH STATEMENT EXECUTE FUNCTION redemptions_request_no_truncate();
"""
REQUEST_REVERSE = """
DROP TRIGGER redemptions_request_no_truncate ON redemptions_request;
DROP FUNCTION redemptions_request_no_truncate();
DROP TRIGGER redemptions_request_guard ON redemptions_request;
DROP FUNCTION redemptions_request_guard();
"""

EXECUTION_FORWARD = f"""
CREATE FUNCTION redemptions_execution_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_status text;
    parent_approved numeric;
    reserved numeric;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'redemptions_execution rows cannot be deleted' {RAISE};
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'RECORDED' THEN
            RAISE EXCEPTION 'an execution starts as RECORDED' {RAISE};
        END IF;
        SELECT status, approved_amount INTO parent_status, parent_approved
        FROM redemptions_request WHERE id = NEW.request_id FOR UPDATE;
        IF NOT FOUND OR parent_status <> 'APPROVED' OR parent_approved IS NULL THEN
            RAISE EXCEPTION 'an execution can be recorded only on an APPROVED request' {RAISE};
        END IF;
        SELECT COALESCE(SUM(amount), 0) INTO reserved FROM redemptions_execution
        WHERE request_id = NEW.request_id AND status IN ('RECORDED', 'VERIFIED');
        IF reserved + NEW.amount > parent_approved THEN
            RAISE EXCEPTION 'the executions would exceed the approved amount' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.request_id IS DISTINCT FROM OLD.request_id OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.execution_date IS DISTINCT FROM OLD.execution_date
       OR NEW.reference IS DISTINCT FROM OLD.reference
       OR NEW.reference_key IS DISTINCT FROM OLD.reference_key
       OR NEW.evidence_note IS DISTINCT FROM OLD.evidence_note
       OR NEW.submitted_by_id IS DISTINCT FROM OLD.submitted_by_id
       OR NEW.submitted_at IS DISTINCT FROM OLD.submitted_at THEN
        RAISE EXCEPTION 'redemptions_execution identity columns are immutable' {RAISE};
    END IF;
    IF NEW.status = OLD.status OR NOT (
           (OLD.status = 'RECORDED' AND NEW.status IN ('VERIFIED', 'REJECTED'))
        OR (OLD.status = 'VERIFIED' AND NEW.status = 'VOIDED')) THEN
        RAISE EXCEPTION 'execution cannot move from % to %', OLD.status, NEW.status {RAISE};
    END IF;
    IF OLD.status = 'VERIFIED' AND (
           NEW.verified_by_id IS DISTINCT FROM OLD.verified_by_id
           OR NEW.verified_at IS DISTINCT FROM OLD.verified_at
           OR NEW.decision_note IS DISTINCT FROM OLD.decision_note
           OR NEW.decision_ref IS DISTINCT FROM OLD.decision_ref) THEN
        RAISE EXCEPTION 'the verification decision is frozen' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER redemptions_execution_guard BEFORE INSERT OR UPDATE OR DELETE ON redemptions_execution
    FOR EACH ROW EXECUTE FUNCTION redemptions_execution_guard();
CREATE FUNCTION redemptions_execution_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'redemptions_execution rows cannot be truncated' {RAISE};
END $$;
CREATE TRIGGER redemptions_execution_no_truncate BEFORE TRUNCATE ON redemptions_execution
    FOR EACH STATEMENT EXECUTE FUNCTION redemptions_execution_no_truncate();
"""
EXECUTION_REVERSE = """
DROP TRIGGER redemptions_execution_no_truncate ON redemptions_execution;
DROP FUNCTION redemptions_execution_no_truncate();
DROP TRIGGER redemptions_execution_guard ON redemptions_execution;
DROP FUNCTION redemptions_execution_guard();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("redemptions", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(*_append_only("redemptions_request_event")),
        migrations.RunSQL(*_append_only("redemptions_execution_event")),
        migrations.RunSQL(REQUEST_FORWARD, REQUEST_REVERSE),
        migrations.RunSQL(EXECUTION_FORWARD, EXECUTION_REVERSE),
    ]
