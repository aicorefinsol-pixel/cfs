"""Portfolio Package 3 (Nov 2026): the database rules of the product-change workflow.

Everything here is a CHECK constraint, a trigger function or a trigger; no table, column or row
changes. The rules are enforced by the DATABASE, not only by the services and the screens:

  line      portfolio_changes_line_guard      a section changes only while its revision is a DRAFT; it
                                              belongs to the client's own current holding of the right
                                              asset class; its product and category are active.
  task      portfolio_changes_task_guard      a task is created only for a line of the latest submitted
                                              revision of an APPROVED review, as PENDING; it is
                                              executed once (PENDING -> EXECUTED, nothing else ever
                                              changes); the executor is an eligible OPS employee (active
                                              login, active employee of the OPS department, never an
                                              Admin or Boss holder) who took no part in the review.
            portfolio_changes_post_execution  AFTER the task becomes EXECUTED, in the same statement:
                                              the product-level ledger entries of portfolio_holdings
                                              0009 (existing side reduced or closed, recommended side
                                              opened or increased; a missing amount stays NULL).
            portfolio_changes_task_review_check  (deferred) every EXECUTED task has its review record.
  review    portfolio_changes_review_guard    PENDING -> SATISFACTORY | EXCEPTION_RAISED once; the
                                              reviewer is an eligible OPS employee and is NEVER the
                                              executor; remarks are mandatory (evidence too for an
                                              exception); a decision is frozen.
  escalation portfolio_changes_escalation_guard OPEN -> RESOLVED once, by an active Admin who is not a
                                              Boss holder and took no part in the review, execution or
                                              decision; it changes no other record.
  mandate   portfolio_changes_mandate_guard   three independent stages (sending, registration,
                                              activation), each set once, in that order, each with its
                                              own actor and reference; registration is by a different
                                              person than sending.
  events    portfolio_changes_event_guard     append-only.
  every new table is protected against TRUNCATE.

Limits: the actor identity is a column written by the service, so a session with direct SQL access
could name any eligible user (as for the baseline); the OPS department is the approved authority
boundary and is checked here by its code; the live ASSIGNED-mode rule is checked by the services.

Reverse drops these triggers, functions and constraints, but ONLY when no line, task, event, review,
escalation or mandate task exists (data-based safeguard); otherwise it refuses before anything is
changed. It never reads a setting or a feature flag."""

from django.db import migrations

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"

FORWARD = f"""
-- ---------------------------------------------------------------- CHECK constraints
ALTER TABLE portfolio_changes_task
    ADD CONSTRAINT pchanges_task_status_chk CHECK (
        (status = 'PENDING' AND executed_by_id IS NULL AND executed_at IS NULL
            AND execution_date IS NULL AND closure = '' AND executed_amount IS NULL
            AND identifier_kind = '' AND identifier_value = '' AND identifier_key = ''
            AND execution_evidence = '' AND execution_remarks = '')
        OR (status = 'EXECUTED' AND executed_by_id IS NOT NULL AND executed_at IS NOT NULL
            AND execution_date IS NOT NULL AND btrim(identifier_value) <> ''
            AND btrim(execution_evidence) <> '')),
    ADD CONSTRAINT pchanges_task_closure_chk CHECK (closure IN ('', 'FULL', 'PARTIAL')),
    ADD CONSTRAINT pchanges_task_kind_chk
        CHECK (identifier_kind IN ('', 'FOLIO', 'ACCOUNT', 'POLICY', 'LOAN')),
    ADD CONSTRAINT pchanges_task_amount_chk CHECK (executed_amount IS NULL OR executed_amount >= 0);

ALTER TABLE portfolio_changes_exec_review
    ADD CONSTRAINT pchanges_review_status_chk CHECK (
        (status = 'PENDING' AND reviewer_id IS NULL AND reviewed_at IS NULL AND remarks = ''
            AND evidence_reference = '')
        OR (status IN ('SATISFACTORY', 'EXCEPTION_RAISED') AND reviewer_id IS NOT NULL
            AND reviewed_at IS NOT NULL AND btrim(remarks) <> ''
            AND (status = 'SATISFACTORY' OR btrim(evidence_reference) <> '')));

ALTER TABLE portfolio_changes_escalation
    ADD CONSTRAINT pchanges_escalation_status_chk CHECK (
        (status = 'OPEN' AND resolved_by_id IS NULL AND resolved_at IS NULL AND resolution_note = '')
        OR (status = 'RESOLVED' AND resolved_by_id IS NOT NULL AND resolved_at IS NOT NULL
            AND btrim(resolution_note) <> ''));

ALTER TABLE portfolio_changes_mandate_task
    ADD CONSTRAINT pchanges_mandate_note_chk CHECK (btrim(requirement_note) <> ''),
    ADD CONSTRAINT pchanges_mandate_sent_chk CHECK (
        (sent_at IS NULL AND sent_by_id IS NULL AND sent_reference = '')
        OR (sent_at IS NOT NULL AND sent_by_id IS NOT NULL AND btrim(sent_reference) <> '')),
    ADD CONSTRAINT pchanges_mandate_registered_chk CHECK (
        (registered_at IS NULL AND registered_by_id IS NULL AND registered_reference = '')
        OR (registered_at IS NOT NULL AND registered_by_id IS NOT NULL
            AND btrim(registered_reference) <> '')),
    ADD CONSTRAINT pchanges_mandate_activated_chk CHECK (
        (activated_at IS NULL AND activated_by_id IS NULL AND activated_reference = '')
        OR (activated_at IS NOT NULL AND activated_by_id IS NOT NULL
            AND btrim(activated_reference) <> '')),
    ADD CONSTRAINT pchanges_mandate_order_chk CHECK (
        (registered_at IS NULL OR sent_at IS NOT NULL)
        AND (activated_at IS NULL OR registered_at IS NOT NULL)),
    ADD CONSTRAINT pchanges_mandate_two_people_chk CHECK (
        registered_by_id IS NULL OR registered_by_id <> sent_by_id);

-- ---------------------------------------------------------------- eligibility helpers
CREATE FUNCTION portfolio_changes_check_ops_actor(p_actor bigint) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = p_actor AND u.is_active) THEN
        RAISE EXCEPTION 'an Operations action needs an active login' {RAISE};
    END IF;
    IF EXISTS (SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
                WHERE ug.user_id = p_actor AND g.name IN ('Admin', 'Boss')) THEN
        RAISE EXCEPTION 'an Admin or a Boss holder never executes or reviews Portfolio work' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM org_employee e JOIN org_department d ON d.id = e.department_id
                    WHERE e.user_id = p_actor AND e.is_active AND d.code = 'OPS') THEN
        RAISE EXCEPTION 'only an active employee of the OPS department acts on Portfolio work' {RAISE};
    END IF;
END $$;

CREATE FUNCTION portfolio_changes_involved(p_review bigint, p_user bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
SELECT EXISTS (SELECT 1 FROM clients_portfolio_review r
                WHERE r.id = p_review AND p_user IN (r.created_by_id, r.submitted_by_id, r.decided_by_id))
    OR EXISTS (SELECT 1 FROM clients_portfolio_review_revision v
                WHERE v.review_id = p_review AND p_user IN (v.created_by_id, v.submitted_by_id))
$$;

-- ---------------------------------------------------------------- section (line) guard
CREATE FUNCTION portfolio_changes_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_rev clients_portfolio_review_revision%ROWTYPE;
    v_client bigint;
    v_class text;
    v_pos_class text;
    v_pos_client bigint;
BEGIN
    IF TG_OP = 'DELETE' THEN
        SELECT * INTO v_rev FROM clients_portfolio_review_revision WHERE id = OLD.revision_id;
        IF v_rev.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'a section of a submitted revision is never removed' {RAISE};
        END IF;
        RETURN OLD;
    END IF;
    SELECT * INTO v_rev FROM clients_portfolio_review_revision WHERE id = NEW.revision_id;
    IF NOT FOUND OR v_rev.status <> 'DRAFT' THEN
        RAISE EXCEPTION 'the sections change only while their revision is a draft' {RAISE};
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.revision_id <> OLD.revision_id THEN
        RAISE EXCEPTION 'a section never moves to another revision' {RAISE};
    END IF;
    IF v_rev.confirms_no_change THEN
        RAISE EXCEPTION 'a Nothing Changes revision has no sections' {RAISE};
    END IF;
    IF EXISTS (SELECT 1 FROM clients_portfolio_proposal_line pl WHERE pl.revision_id = NEW.revision_id) THEN
        RAISE EXCEPTION 'a revision holds either official-metric lines or product sections, not both' {RAISE};
    END IF;
    SELECT client_id INTO v_client FROM clients_portfolio_review WHERE id = v_rev.review_id;
    v_class := CASE NEW.area WHEN 'INSURANCE_PREMIUM_COVER' THEN 'INSURANCE'
                   WHEN 'LOAN_SANCTIONED' THEN 'LIABILITY' WHEN 'LOAN_OUTSTANDING' THEN 'LIABILITY'
                   ELSE 'INVESTMENT' END;
    IF NEW.existing_position_id IS NOT NULL THEN
        SELECT client_id, asset_class INTO v_pos_client, v_pos_class
          FROM portfolio_holdings_position WHERE id = NEW.existing_position_id;
        IF v_pos_client IS DISTINCT FROM v_client OR v_pos_class IS DISTINCT FROM v_class THEN
            RAISE EXCEPTION 'the existing product is a holding of this client in the same asset class' {RAISE};
        END IF;
    END IF;
    IF NEW.product_id IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM portfolio_changes_product p WHERE p.id = NEW.product_id AND p.is_active) THEN
        RAISE EXCEPTION 'the recommended product must be an active Product Master product' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM crm_product_category c WHERE c.id = NEW.category_id AND c.is_active) THEN
        RAISE EXCEPTION 'the product category must be active' {RAISE};
    END IF;
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------- task guard
CREATE FUNCTION portfolio_changes_task_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    l portfolio_changes_line%ROWTYPE;
    r clients_portfolio_review%ROWTYPE;
    v_latest integer;
    v_rev_number integer;
    v_class text;
    v_existing_value boolean;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_task rows are never deleted' {RAISE};
    END IF;
    SELECT * INTO l FROM portfolio_changes_line WHERE id = NEW.line_id;
    SELECT * INTO r FROM clients_portfolio_review WHERE id = NEW.portfolio_review_id;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PENDING' OR NEW.version <> 1 THEN
            RAISE EXCEPTION 'a task starts pending' {RAISE};
        END IF;
        IF NOT FOUND OR r.status <> 'APPROVED' OR r.client_id <> NEW.client_id THEN
            RAISE EXCEPTION 'a task is created only for an approved review of the same client' {RAISE};
        END IF;
        SELECT max(number) INTO v_latest FROM clients_portfolio_review_revision
         WHERE review_id = r.id AND status = 'SUBMITTED';
        SELECT v.number INTO v_rev_number FROM clients_portfolio_review_revision v
         WHERE v.id = l.revision_id AND v.review_id = r.id;
        IF v_rev_number IS DISTINCT FROM v_latest THEN
            RAISE EXCEPTION 'a task comes from the latest submitted revision of the approved review' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    -- UPDATE
    IF OLD.status <> 'PENDING' OR NEW.status <> 'EXECUTED' THEN
        RAISE EXCEPTION 'a task is executed once (PENDING to EXECUTED); nothing else changes' {RAISE};
    END IF;
    IF NEW.line_id <> OLD.line_id OR NEW.portfolio_review_id <> OLD.portfolio_review_id
       OR NEW.client_id <> OLD.client_id OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'the identity of a task never changes' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'a task change raises its version by one' {RAISE};
    END IF;
    PERFORM portfolio_changes_check_ops_actor(NEW.executed_by_id);
    IF portfolio_changes_involved(NEW.portfolio_review_id, NEW.executed_by_id) THEN
        RAISE EXCEPTION 'whoever proposed, submitted or decided the review cannot execute it' {RAISE};
    END IF;
    v_class := CASE l.area WHEN 'INSURANCE_PREMIUM_COVER' THEN 'INSURANCE'
                   WHEN 'LOAN_SANCTIONED' THEN 'LIABILITY' WHEN 'LOAN_OUTSTANDING' THEN 'LIABILITY'
                   ELSE 'INVESTMENT' END;
    IF NEW.identifier_kind NOT IN (CASE v_class WHEN 'INVESTMENT' THEN 'FOLIO' ELSE 'X' END,
                                   CASE v_class WHEN 'INVESTMENT' THEN 'ACCOUNT' ELSE 'X' END,
                                   CASE v_class WHEN 'INSURANCE' THEN 'POLICY' ELSE 'X' END,
                                   CASE v_class WHEN 'LIABILITY' THEN 'LOAN' ELSE 'X' END) THEN
        RAISE EXCEPTION 'the identifier kind does not fit the area' {RAISE};
    END IF;
    IF NEW.identifier_key <> btrim(NEW.identifier_value) THEN
        RAISE EXCEPTION 'the identifier key is the trimmed identifier' {RAISE};
    END IF;
    v_existing_value := l.existing_position_id IS NOT NULL
        AND l.area IN ('LUMP_SUM', 'INSURANCE_PREMIUM_COVER', 'LOAN_OUTSTANDING');
    IF v_existing_value AND NEW.closure NOT IN ('FULL', 'PARTIAL') THEN
        RAISE EXCEPTION 'replacing an existing product is recorded as full or partial' {RAISE};
    END IF;
    IF NOT v_existing_value AND NEW.closure <> '' THEN
        RAISE EXCEPTION 'a full or partial replacement applies only to an existing product' {RAISE};
    END IF;
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------- the execution posting
CREATE FUNCTION portfolio_changes_post_execution() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    l portfolio_changes_line%ROWTYPE;
    v_snap bigint;
    v_value_area boolean;
    v_area_class text;
    v_new_class text;
    v_old portfolio_holdings_ledger_entry%ROWTYPE;
    v_cur portfolio_holdings_ledger_entry%ROWTYPE;
    v_pos bigint;
    v_value numeric;
    v_evidence jsonb;
    v_key text;
    v_has boolean;
BEGIN
    IF NOT (OLD.status = 'PENDING' AND NEW.status = 'EXECUTED') THEN
        RETURN NULL;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('pholdings_client:' || NEW.client_id::text, 0));
    SELECT * INTO l FROM portfolio_changes_line WHERE id = NEW.line_id;
    SELECT s.id INTO v_snap
      FROM portfolio_holdings_snapshot s
      JOIN portfolio_holdings_posting p ON p.snapshot_id = s.id
     WHERE s.client_id = NEW.client_id AND s.status = 'VERIFIED'
     ORDER BY s.id DESC LIMIT 1;
    IF v_snap IS NULL THEN
        RAISE EXCEPTION 'an execution needs a verified holdings baseline' {RAISE};
    END IF;
    v_value_area := l.area IN ('LUMP_SUM', 'INSURANCE_PREMIUM_COVER', 'LOAN_OUTSTANDING');
    v_area_class := CASE l.area WHEN 'INSURANCE_PREMIUM_COVER' THEN 'INSURANCE'
                        WHEN 'LOAN_SANCTIONED' THEN 'LIABILITY' WHEN 'LOAN_OUTSTANDING' THEN 'LIABILITY'
                        ELSE 'INVESTMENT' END;
    v_evidence := jsonb_build_array(jsonb_build_object(
        'target', 'TASK', 'kind', 'EXECUTION', 'version', 1, 'reference', NEW.execution_evidence));

    -- the EXISTING side (only for an area whose executions change a holding amount)
    IF l.existing_position_id IS NOT NULL AND v_value_area THEN
        SELECT * INTO v_old FROM portfolio_holdings_ledger_entry e
         WHERE e.position_id = l.existing_position_id AND e.entry_type IN ('OPENING', 'EXECUTION')
           AND NOT e.closed
           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry r WHERE r.reverses_id = e.id)
           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry x WHERE x.supersedes_id = e.id)
         ORDER BY e.id DESC LIMIT 1 FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'the existing holding is no longer current' {RAISE};
        END IF;
        IF l.existing_entry_id IS NOT NULL AND v_old.id <> l.existing_entry_id THEN
            RAISE EXCEPTION 'the existing holding changed after the review was submitted' {RAISE};
        END IF;
        IF NEW.closure = 'FULL' THEN
            v_value := NULL;
        ELSIF v_old.value IS NULL OR NEW.executed_amount IS NULL THEN
            v_value := NULL;  -- the remainder is unavailable: nothing is fabricated
        ELSIF NEW.executed_amount >= v_old.value THEN
            RAISE EXCEPTION 'the executed amount exceeds or equals the existing holding: record a full replacement' {RAISE};
        ELSE
            v_value := v_old.value - NEW.executed_amount;
        END IF;
        INSERT INTO portfolio_holdings_ledger_entry
            (client_id, position_id, snapshot_id, entry_type, reverses_id, reversal_reason,
             asset_class, value_kind, value, supersedes_id, closed, source_task_id, provenance,
             evidence, created_at)
        VALUES (NEW.client_id, l.existing_position_id, v_snap, 'EXECUTION', NULL, '',
                v_old.asset_class, v_old.value_kind, v_value, v_old.id, NEW.closure = 'FULL',
                NEW.id, 'COMPLETE', v_evidence, now());
    END IF;

    -- the RECOMMENDED side: the position of the recommended product under the identifier given
    v_new_class := CASE NEW.identifier_kind WHEN 'LOAN' THEN 'LIABILITY' WHEN 'POLICY' THEN 'INSURANCE'
                       ELSE 'INVESTMENT' END;
    IF v_new_class <> v_area_class THEN
        RAISE EXCEPTION 'the identifier does not fit the area' {RAISE};
    END IF;
    IF l.product_id IS NOT NULL THEN
        SELECT id INTO v_pos FROM portfolio_holdings_position
         WHERE client_id = NEW.client_id AND product_id = l.product_id
           AND identifier_kind = NEW.identifier_kind AND identifier_key = NEW.identifier_key;
    ELSE
        v_key := lower(btrim(l.manual_product_name));
        SELECT id INTO v_pos FROM portfolio_holdings_position
         WHERE client_id = NEW.client_id AND product_id IS NULL AND manual_product_key = v_key
           AND identifier_kind = NEW.identifier_kind AND identifier_key = NEW.identifier_key;
    END IF;
    IF v_pos IS NULL THEN
        INSERT INTO portfolio_holdings_position
            (client_id, product_id, manual_product_name, manual_product_key, identifier_kind,
             identifier_value, identifier_key, asset_class, first_snapshot_id, created_at)
        VALUES (NEW.client_id, l.product_id,
                CASE WHEN l.product_id IS NULL THEN btrim(l.manual_product_name) ELSE '' END,
                CASE WHEN l.product_id IS NULL THEN lower(btrim(l.manual_product_name)) ELSE '' END,
                NEW.identifier_kind, NEW.identifier_value, NEW.identifier_key, v_new_class,
                v_snap, now())
        RETURNING id INTO v_pos;
    END IF;
    IF v_pos = l.existing_position_id THEN
        RAISE EXCEPTION 'the recommended product must differ from the existing product' {RAISE};
    END IF;
    SELECT * INTO v_cur FROM portfolio_holdings_ledger_entry e
     WHERE e.position_id = v_pos AND e.entry_type IN ('OPENING', 'EXECUTION')
       AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry r WHERE r.reverses_id = e.id)
       AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry x WHERE x.supersedes_id = e.id)
     ORDER BY e.id DESC LIMIT 1 FOR UPDATE;
    v_has := FOUND;
    IF v_has AND NOT v_cur.closed AND NOT v_value_area THEN
        NULL;  -- a SIP or a loan sanction into a product already held changes no holding amount
    ELSE
        IF v_value_area THEN
            IF v_has AND NOT v_cur.closed THEN
                IF v_cur.value IS NULL OR NEW.executed_amount IS NULL THEN
                    v_value := NULL;  -- the new total is unavailable: nothing is fabricated
                ELSE
                    v_value := v_cur.value + NEW.executed_amount;
                END IF;
            ELSE
                v_value := NEW.executed_amount;  -- may be NULL (unavailable), never zero
            END IF;
        ELSE
            v_value := NULL;  -- the product appears among the holdings with no amount
        END IF;
        INSERT INTO portfolio_holdings_ledger_entry
            (client_id, position_id, snapshot_id, entry_type, reverses_id, reversal_reason,
             asset_class, value_kind, value, supersedes_id, closed, source_task_id, provenance,
             evidence, created_at)
        VALUES (NEW.client_id, v_pos, v_snap, 'EXECUTION', NULL, '', v_new_class,
                CASE v_new_class WHEN 'LIABILITY' THEN 'LOAN_OUTSTANDING'
                     WHEN 'INSURANCE' THEN 'INSURANCE_COVER' ELSE 'CURRENT_VALUE' END,
                v_value, CASE WHEN v_has THEN v_cur.id ELSE NULL END, FALSE, NEW.id, 'COMPLETE',
                v_evidence, now());
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION portfolio_changes_task_review_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status = 'EXECUTED' AND NOT EXISTS (
           SELECT 1 FROM portfolio_changes_exec_review r WHERE r.task_id = NEW.id) THEN
        RAISE EXCEPTION 'an executed task has its independent review record' {RAISE};
    END IF;
    RETURN NULL;
END $$;

-- ---------------------------------------------------------------- independent review guard
CREATE FUNCTION portfolio_changes_review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    t portfolio_changes_task%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_exec_review rows are never deleted' {RAISE};
    END IF;
    SELECT * INTO t FROM portfolio_changes_task WHERE id = NEW.task_id;
    IF TG_OP = 'INSERT' THEN
        IF NOT FOUND OR t.status <> 'EXECUTED' OR NEW.status <> 'PENDING' OR NEW.version <> 1 THEN
            RAISE EXCEPTION 'a review record opens, pending, for an executed task' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'PENDING' OR NEW.status NOT IN ('SATISFACTORY', 'EXCEPTION_RAISED') THEN
        RAISE EXCEPTION 'a review is decided once; a decision is frozen' {RAISE};
    END IF;
    IF NEW.task_id <> OLD.task_id OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'the identity of a review never changes' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'a review change raises its version by one' {RAISE};
    END IF;
    IF NEW.reviewer_id = t.executed_by_id THEN
        RAISE EXCEPTION 'the reviewer is never the executor' {RAISE};
    END IF;
    PERFORM portfolio_changes_check_ops_actor(NEW.reviewer_id);
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------- escalation guard
CREATE FUNCTION portfolio_changes_escalation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rv portfolio_changes_exec_review%ROWTYPE;
    t portfolio_changes_task%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_escalation rows are never deleted' {RAISE};
    END IF;
    SELECT * INTO rv FROM portfolio_changes_exec_review WHERE id = NEW.exec_review_id;
    IF TG_OP = 'INSERT' THEN
        IF NOT FOUND OR rv.status <> 'PENDING' OR NEW.status <> 'OPEN' OR NEW.version <> 1 THEN
            RAISE EXCEPTION 'an escalation opens, open, for a review that is still pending' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'OPEN' OR NEW.status <> 'RESOLVED' THEN
        RAISE EXCEPTION 'an escalation is resolved once' {RAISE};
    END IF;
    IF NEW.exec_review_id <> OLD.exec_review_id OR NEW.reason_code <> OLD.reason_code
       OR NEW.opened_at <> OLD.opened_at THEN
        RAISE EXCEPTION 'the identity of an escalation never changes' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'an escalation change raises its version by one' {RAISE};
    END IF;
    SELECT * INTO t FROM portfolio_changes_task WHERE id = rv.task_id;
    IF NOT EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = NEW.resolved_by_id AND u.is_active)
       OR NOT EXISTS (SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
                       WHERE ug.user_id = NEW.resolved_by_id AND g.name = 'Admin')
       OR EXISTS (SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
                   WHERE ug.user_id = NEW.resolved_by_id AND g.name = 'Boss') THEN
        RAISE EXCEPTION 'only an active Admin who is not a Boss holder resolves an escalation' {RAISE};
    END IF;
    IF NEW.resolved_by_id = t.executed_by_id
       OR portfolio_changes_involved(t.portfolio_review_id, NEW.resolved_by_id) THEN
        RAISE EXCEPTION 'an uninvolved Admin resolves an escalation' {RAISE};
    END IF;
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------- mandate task guard
CREATE FUNCTION portfolio_changes_mandate_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_changes integer := 0;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_mandate_task rows are never deleted' {RAISE};
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.version <> 1 OR NEW.sent_at IS NOT NULL OR NEW.registered_at IS NOT NULL
           OR NEW.activated_at IS NOT NULL THEN
            RAISE EXCEPTION 'a mandate task starts with no stage done' {RAISE};
        END IF;
        PERFORM portfolio_changes_check_ops_actor(NEW.created_by_id);
        RETURN NEW;
    END IF;
    IF NEW.task_id <> OLD.task_id OR NEW.requirement_note <> OLD.requirement_note
       OR NEW.created_by_id <> OLD.created_by_id OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'the identity of a mandate task never changes' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'a mandate task change raises its version by one' {RAISE};
    END IF;
    IF OLD.sent_at IS NOT NULL AND (NEW.sent_at IS DISTINCT FROM OLD.sent_at
           OR NEW.sent_by_id IS DISTINCT FROM OLD.sent_by_id
           OR NEW.sent_reference IS DISTINCT FROM OLD.sent_reference)
       OR OLD.registered_at IS NOT NULL AND (NEW.registered_at IS DISTINCT FROM OLD.registered_at
           OR NEW.registered_by_id IS DISTINCT FROM OLD.registered_by_id
           OR NEW.registered_reference IS DISTINCT FROM OLD.registered_reference)
       OR OLD.activated_at IS NOT NULL AND (NEW.activated_at IS DISTINCT FROM OLD.activated_at
           OR NEW.activated_by_id IS DISTINCT FROM OLD.activated_by_id
           OR NEW.activated_reference IS DISTINCT FROM OLD.activated_reference) THEN
        RAISE EXCEPTION 'a recorded mandate stage is never changed' {RAISE};
    END IF;
    IF OLD.sent_at IS NULL AND NEW.sent_at IS NOT NULL THEN
        v_changes := v_changes + 1;
        PERFORM portfolio_changes_check_ops_actor(NEW.sent_by_id);
    END IF;
    IF OLD.registered_at IS NULL AND NEW.registered_at IS NOT NULL THEN
        v_changes := v_changes + 1;
        PERFORM portfolio_changes_check_ops_actor(NEW.registered_by_id);
    END IF;
    IF OLD.activated_at IS NULL AND NEW.activated_at IS NOT NULL THEN
        v_changes := v_changes + 1;
        PERFORM portfolio_changes_check_ops_actor(NEW.activated_by_id);
    END IF;
    IF v_changes <> 1 THEN
        RAISE EXCEPTION 'one mandate stage is recorded at a time' {RAISE};
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION portfolio_changes_event_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'portfolio_changes_event rows are append-only' {RAISE};
END $$;

-- ---------------------------------------------------------------- triggers
CREATE TRIGGER portfolio_changes_line_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_changes_line FOR EACH ROW EXECUTE FUNCTION portfolio_changes_line_guard();
CREATE TRIGGER portfolio_changes_task_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_changes_task FOR EACH ROW EXECUTE FUNCTION portfolio_changes_task_guard();
CREATE TRIGGER portfolio_changes_post_execution AFTER UPDATE
    ON portfolio_changes_task FOR EACH ROW EXECUTE FUNCTION portfolio_changes_post_execution();
CREATE CONSTRAINT TRIGGER portfolio_changes_task_review_check AFTER INSERT OR UPDATE
    ON portfolio_changes_task DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION portfolio_changes_task_review_check();
CREATE TRIGGER portfolio_changes_review_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_changes_exec_review FOR EACH ROW EXECUTE FUNCTION portfolio_changes_review_guard();
CREATE TRIGGER portfolio_changes_escalation_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_changes_escalation FOR EACH ROW EXECUTE FUNCTION portfolio_changes_escalation_guard();
CREATE TRIGGER portfolio_changes_mandate_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_changes_mandate_task FOR EACH ROW EXECUTE FUNCTION portfolio_changes_mandate_guard();
CREATE TRIGGER portfolio_changes_event_guard BEFORE UPDATE OR DELETE
    ON portfolio_changes_event FOR EACH ROW EXECUTE FUNCTION portfolio_changes_event_guard();

CREATE TRIGGER portfolio_changes_line_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_line FOR EACH STATEMENT EXECUTE FUNCTION portfolio_changes_no_truncate();
CREATE TRIGGER portfolio_changes_task_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_task FOR EACH STATEMENT EXECUTE FUNCTION portfolio_changes_no_truncate();
CREATE TRIGGER portfolio_changes_event_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_event FOR EACH STATEMENT EXECUTE FUNCTION portfolio_changes_no_truncate();
CREATE TRIGGER portfolio_changes_exec_review_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_exec_review FOR EACH STATEMENT EXECUTE FUNCTION portfolio_changes_no_truncate();
CREATE TRIGGER portfolio_changes_escalation_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_escalation FOR EACH STATEMENT EXECUTE FUNCTION portfolio_changes_no_truncate();
CREATE TRIGGER portfolio_changes_mandate_task_no_truncate BEFORE TRUNCATE
    ON portfolio_changes_mandate_task FOR EACH STATEMENT EXECUTE FUNCTION portfolio_changes_no_truncate();
"""

REVERSE = """
DROP TRIGGER portfolio_changes_mandate_task_no_truncate ON portfolio_changes_mandate_task;
DROP TRIGGER portfolio_changes_escalation_no_truncate ON portfolio_changes_escalation;
DROP TRIGGER portfolio_changes_exec_review_no_truncate ON portfolio_changes_exec_review;
DROP TRIGGER portfolio_changes_event_no_truncate ON portfolio_changes_event;
DROP TRIGGER portfolio_changes_task_no_truncate ON portfolio_changes_task;
DROP TRIGGER portfolio_changes_line_no_truncate ON portfolio_changes_line;
DROP TRIGGER portfolio_changes_event_guard ON portfolio_changes_event;
DROP TRIGGER portfolio_changes_mandate_guard ON portfolio_changes_mandate_task;
DROP TRIGGER portfolio_changes_escalation_guard ON portfolio_changes_escalation;
DROP TRIGGER portfolio_changes_review_guard ON portfolio_changes_exec_review;
DROP TRIGGER portfolio_changes_task_review_check ON portfolio_changes_task;
DROP TRIGGER portfolio_changes_post_execution ON portfolio_changes_task;
DROP TRIGGER portfolio_changes_task_guard ON portfolio_changes_task;
DROP TRIGGER portfolio_changes_line_guard ON portfolio_changes_line;
DROP FUNCTION portfolio_changes_event_guard();
DROP FUNCTION portfolio_changes_mandate_guard();
DROP FUNCTION portfolio_changes_escalation_guard();
DROP FUNCTION portfolio_changes_review_guard();
DROP FUNCTION portfolio_changes_task_review_check();
DROP FUNCTION portfolio_changes_post_execution();
DROP FUNCTION portfolio_changes_task_guard();
DROP FUNCTION portfolio_changes_line_guard();
DROP FUNCTION portfolio_changes_involved(bigint, bigint);
DROP FUNCTION portfolio_changes_check_ops_actor(bigint);
ALTER TABLE portfolio_changes_mandate_task
    DROP CONSTRAINT pchanges_mandate_two_people_chk, DROP CONSTRAINT pchanges_mandate_order_chk,
    DROP CONSTRAINT pchanges_mandate_activated_chk, DROP CONSTRAINT pchanges_mandate_registered_chk,
    DROP CONSTRAINT pchanges_mandate_sent_chk, DROP CONSTRAINT pchanges_mandate_note_chk;
ALTER TABLE portfolio_changes_escalation DROP CONSTRAINT pchanges_escalation_status_chk;
ALTER TABLE portfolio_changes_exec_review DROP CONSTRAINT pchanges_review_status_chk;
ALTER TABLE portfolio_changes_task
    DROP CONSTRAINT pchanges_task_amount_chk, DROP CONSTRAINT pchanges_task_kind_chk,
    DROP CONSTRAINT pchanges_task_closure_chk, DROP CONSTRAINT pchanges_task_status_chk;
"""

PROTECTED = (
    "ProductChangeLine", "ProductChangeTask", "TaskEvent", "ExecutionReview",
    "PortfolioEscalation", "MandateTask",
)


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any product-change record exists."""
    found = []
    for name in PROTECTED:
        count = apps.get_model("portfolio_changes", name).objects.order_by().count()
        if count:
            found.append(f"{count} {name} record(s)")
    if found:
        raise RuntimeError(
            "portfolio_changes 0006 cannot be reversed: " + ", ".join(found) + " exist, and "
            "reversing would remove the integrity rules that protect them. Nothing was changed. "
            "Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0005_product_change_models"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
