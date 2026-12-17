"""Portfolio holdings baseline, Phase 2A (Nov 2026): the database guards of the snapshot tables.
ADDITIVE: triggers and functions only - no table, column or row is changed.

1. portfolio_holdings_snapshot_guard (BEFORE INSERT / UPDATE / DELETE, every row of a snapshot):
   - DELETE is refused.
   - The actor and the reason of EVERY creation and change are per-operation inputs carried by two
     transaction-local settings the caller sets immediately before its INSERT / UPDATE:
         set_config('portfolio_holdings.actor_id', '<user id>', true)
         set_config('portfolio_holdings.reason',   '<reason>',   true)
     The guard reads them, CLEARS BOTH AT ONCE (one operation's values can never serve a later
     statement), validates them and OVERWRITES updated_by / last_reason from them. A statement
     without them, or with a blank or malformed one, is refused; so is an actor that is not an
     ACTIVE user, that holds the Admin or Boss role, or that has no linked ACTIVE employee. A
     statement that changes a second snapshot row finds no context left and is refused.
   - State machine (nothing else is allowed): creation as DRAFT for a PILOT client (actor = maker,
     source date not in the future, number assigned here, INITIAL only before any verified
     baseline, REBASELINE only over the client's current VERIFIED baseline); DRAFT -> DRAFT only to
     change the source date (maker); DRAFT -> PENDING (the database computes the content digest);
     PENDING -> DRAFT (returned: digest and submitter cleared; not by the maker or submitter);
     PENDING -> VERIFIED (verifier is neither maker nor submitter; the digest the verifier saw
     equals the submitted one and the content still hashes to it); PENDING -> REJECTED (same
     independence); DRAFT -> WITHDRAWN (maker); VERIFIED -> SUPERSEDED (only while its REBASELINE
     successor is PENDING). Version rises by exactly 1 on every change.
2. portfolio_holdings_snapshot_event_writer (AFTER INSERT / UPDATE): the DATABASE writes the audit
   event of every creation and change, in the same statement, from the row. A direct INSERT into
   the event table is refused (pg_trigger_depth() < 2); events are append-only.
3. portfolio_holdings_snapshot_completeness (DEFERRED constraint trigger on the snapshot): at
   COMMIT, a PENDING or VERIFIED snapshot must be complete: at least one line or mandate line;
   source date not in the future; every UNITS line has lots whose units and values add up EXACTLY
   to its total units and reported value; a DISPLAY_VALUE line has no lots; no lot is acquired
   after the valuation date; every FREE_CONFIRMED or LOCKED_UNTIL lot has CURRENT evidence (not
   superseded) that references it; every mandate line asserts it was active on the source date,
   starts on or before it, ends (if at all) after it, and has CURRENT evidence; and the content
   still hashes to the submitted digest. A SUPERSEDED snapshot needs a VERIFIED successor.
4. Child guards: lines, lots and mandate lines change only while their snapshot is a DRAFT (so a
   PENDING, VERIFIED or terminal snapshot is frozen; a returned snapshot is editable again); the
   identifier key and the SIP provider / reference keys are computed here; a mandate reference
   claimed by another client's live snapshot is refused. Evidence is INSERT-only, only while the
   snapshot is a DRAFT; a superseding row has the same target and kind and the next version.
5. TRUNCATE of every snapshot-side table is refused; pilot rows and import batches are never
   deleted; a pilot row changes only ACTIVE -> ENDED.

Limits - guarantees against ordinary SQL, not against everything:
- The settings are NOT proof of the real human identity. A session with direct SQL access can set
  them and name any eligible user; the database then records that user.
- The database checks the verifier is a different person, an active user with a linked active
  employee who is not an Admin or Boss. It does NOT read the configurable department list
  (DEPARTMENT_PORTFOLIO_VERIFIERS) or the Admin's DEPARTMENT / ASSIGNED rule: the services enforce
  those.
- pg_trigger_depth() does not authenticate WHICH trigger inserted an event.
- A superuser or the table owner can disable triggers (ALTER TABLE ... DISABLE TRIGGER,
  session_replication_role = replica); nothing in the database can prevent that.
- Transaction-local settings follow savepoints (see portfolio_changes 0002).
- NUMERIC(p, s) columns round a raw SQL literal that has too many decimals; the ORM field
  (fields.ExactDecimalField) refuses it instead.
Reverse drops these triggers and functions only."""

from django.db import migrations

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"
WS = r"E' \t\r\n\f\v'"  # the ASCII whitespace set btrim() is given (the same set the code uses)
T = "portfolio_holdings_"

FORWARD = rf"""
CREATE FUNCTION portfolio_holdings_check_actor(p_actor bigint) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = p_actor AND u.is_active) THEN
        RAISE EXCEPTION 'a baseline operation needs an active user as its actor' {RAISE};
    END IF;
    IF EXISTS (
           SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
           WHERE ug.user_id = p_actor AND g.name IN ('Admin', 'Boss')) THEN
        RAISE EXCEPTION 'an Admin or a Boss holder cannot make or verify a baseline' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM org_employee e WHERE e.user_id = p_actor AND e.is_active) THEN
        RAISE EXCEPTION 'a baseline operation needs a linked active employee as its actor' {RAISE};
    END IF;
END $$;

CREATE FUNCTION portfolio_holdings_take_context(OUT out_actor bigint, OUT out_reason text)
LANGUAGE plpgsql AS $$
DECLARE
    ctx_actor text;
    ctx_reason text;
BEGIN
    ctx_actor := coalesce(current_setting('portfolio_holdings.actor_id', true), '');
    ctx_reason := coalesce(current_setting('portfolio_holdings.reason', true), '');
    PERFORM set_config('portfolio_holdings.actor_id', '', true);
    PERFORM set_config('portfolio_holdings.reason', '', true);
    IF ctx_actor !~ '^[0-9]{{1,18}}$' THEN
        RAISE EXCEPTION 'a baseline operation needs its own actor (portfolio_holdings.actor_id)' {RAISE};
    END IF;
    IF ctx_reason !~ '[^[:space:]]' THEN
        RAISE EXCEPTION 'a baseline operation needs its own reason (portfolio_holdings.reason)' {RAISE};
    END IF;
    out_actor := ctx_actor::bigint;
    out_reason := ctx_reason;
    PERFORM portfolio_holdings_check_actor(out_actor);
END $$;

CREATE FUNCTION portfolio_holdings_snapshot_digest(p_snapshot bigint) RETURNS text
LANGUAGE sql AS $$
SELECT encode(sha256(convert_to(concat_ws(chr(10),
    (SELECT 'S|' || s.client_id || '|' || s.kind || '|' || to_char(s.source_as_of_date, 'YYYY-MM-DD')
            || '|' || coalesce(s.supersedes_id::text, '')
       FROM portfolio_holdings_snapshot s WHERE s.id = p_snapshot),
    (SELECT coalesce(string_agg('L|' || l.product_id || '|' || l.identifier_kind || '|'
            || l.identifier_key || '|' || l.identifier_value || '|' || l.holding_basis || '|'
            || l.reported_value || '|' || coalesce(l.total_units::text, ''), chr(10)
            ORDER BY l.product_id, l.identifier_kind, l.identifier_key), '')
       FROM portfolio_holdings_snapshot_line l WHERE l.snapshot_id = p_snapshot),
    (SELECT coalesce(string_agg('T|' || l.product_id || '|' || l.identifier_kind || '|'
            || l.identifier_key || '|' || t.lot_no || '|' || t.units || '|' || t.value || '|'
            || to_char(t.acquired_on, 'YYYY-MM-DD') || '|' || t.lock_in_state || '|'
            || coalesce(to_char(t.lock_in_until, 'YYYY-MM-DD'), ''), chr(10)
            ORDER BY l.product_id, l.identifier_kind, l.identifier_key, t.lot_no), '')
       FROM portfolio_holdings_snapshot_lot t
       JOIN portfolio_holdings_snapshot_line l ON l.id = t.line_id
      WHERE l.snapshot_id = p_snapshot),
    (SELECT coalesce(string_agg('M|' || m.product_id || '|' || m.provider_key || '|'
            || m.reference_key || '|' || m.mandate_reference || '|' || m.amount || '|'
            || m.frequency_code || '|' || m.frequency_label || '|'
            || to_char(m.start_date, 'YYYY-MM-DD') || '|'
            || coalesce(to_char(m.end_date, 'YYYY-MM-DD'), '') || '|' || m.source_status || '|'
            || m.active_as_of_asserted::text, chr(10)
            ORDER BY m.provider_key, m.reference_key), '')
       FROM portfolio_holdings_snapshot_mandate m WHERE m.snapshot_id = p_snapshot),
    (SELECT coalesce(string_agg('E|' || x.target || '|' || x.kind || '|' || x.version || '|'
            || x.reference, chr(10) ORDER BY x.target, x.kind, x.version, x.reference), '')
       FROM (
         SELECT CASE
                  WHEN e.snapshot_id IS NOT NULL THEN 'S'
                  WHEN e.line_id IS NOT NULL THEN 'L:' || l.product_id || ':' || l.identifier_kind
                       || ':' || l.identifier_key
                  WHEN e.lot_id IS NOT NULL THEN 'T:' || lp.product_id || ':' || lp.identifier_kind
                       || ':' || lp.identifier_key || ':' || t.lot_no
                  ELSE 'M:' || m.provider_key || ':' || m.reference_key
                END AS target, e.kind, e.version, e.reference
           FROM portfolio_holdings_snapshot_evidence e
           LEFT JOIN portfolio_holdings_snapshot_line l ON l.id = e.line_id
           LEFT JOIN portfolio_holdings_snapshot_lot t ON t.id = e.lot_id
           LEFT JOIN portfolio_holdings_snapshot_line lp ON lp.id = t.line_id
           LEFT JOIN portfolio_holdings_snapshot_mandate m ON m.id = e.mandate_line_id
          WHERE NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_evidence n
                             WHERE n.supersedes_id = e.id)
            AND COALESCE(e.snapshot_id, l.snapshot_id, lp.snapshot_id, m.snapshot_id) = p_snapshot
       ) x)
), 'UTF8')), 'hex')
$$;

CREATE FUNCTION portfolio_holdings_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_actor bigint;
    v_reason text;
    v_today date;
    v_digest text;
    v_succ portfolio_holdings_snapshot%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'baseline snapshots cannot be deleted' {RAISE};
    END IF;
    SELECT c.out_actor, c.out_reason INTO v_actor, v_reason
      FROM portfolio_holdings_take_context() c;
    v_today := (now() AT TIME ZONE 'Asia/Kolkata')::date;
    NEW.updated_by_id := v_actor;
    NEW.last_reason := v_reason;

    IF TG_OP = 'INSERT' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('pholdings_client:' || NEW.client_id::text, 0));
        IF NEW.status <> 'DRAFT' THEN
            RAISE EXCEPTION 'a baseline snapshot starts as a DRAFT' {RAISE};
        END IF;
        IF NEW.created_by_id IS DISTINCT FROM v_actor THEN
            RAISE EXCEPTION 'the maker of a snapshot is the actor of its creation' {RAISE};
        END IF;
        IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_pilot_client p
                        WHERE p.client_id = NEW.client_id AND p.status = 'ACTIVE') THEN
            RAISE EXCEPTION 'a baseline draft exists only for a pilot client' {RAISE};
        END IF;
        IF NEW.source_as_of_date > v_today THEN
            RAISE EXCEPTION 'the source date cannot be in the future' {RAISE};
        END IF;
        IF NEW.kind = 'INITIAL' THEN
            IF EXISTS (SELECT 1 FROM portfolio_holdings_snapshot s
                        WHERE s.client_id = NEW.client_id AND s.status IN ('VERIFIED', 'SUPERSEDED')) THEN
                RAISE EXCEPTION 'a client with a verified baseline is rebaselined, not started again' {RAISE};
            END IF;
        ELSIF NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot s
                           WHERE s.id = NEW.supersedes_id AND s.client_id = NEW.client_id
                             AND s.status = 'VERIFIED') THEN
            RAISE EXCEPTION 'a rebaseline supersedes the current verified baseline of the same client' {RAISE};
        END IF;
        NEW.number := coalesce((SELECT max(s.number) FROM portfolio_holdings_snapshot s
                                 WHERE s.client_id = NEW.client_id), 0) + 1;
        NEW.version := 1;
        NEW.submitted_by_id := NULL;
        NEW.submitted_at := NULL;
        NEW.verified_by_id := NULL;
        NEW.verified_at := NULL;
        NEW.content_digest := '';
        NEW.verified_digest := '';
        RETURN NEW;
    END IF;

    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.client_id IS DISTINCT FROM OLD.client_id
       OR NEW.number IS DISTINCT FROM OLD.number
       OR NEW.kind IS DISTINCT FROM OLD.kind
       OR NEW.supersedes_id IS DISTINCT FROM OLD.supersedes_id
       OR NEW.import_batch_id IS DISTINCT FROM OLD.import_batch_id
       OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'the identity columns of a snapshot are immutable' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'the snapshot version must increase by exactly 1' {RAISE};
    END IF;

    IF OLD.status = 'DRAFT' AND NEW.status = 'DRAFT' THEN
        IF NEW.source_as_of_date IS NOT DISTINCT FROM OLD.source_as_of_date THEN
            RAISE EXCEPTION 'a revision must change the source date' {RAISE};
        END IF;
        IF v_actor <> OLD.created_by_id THEN
            RAISE EXCEPTION 'only the maker revises a draft' {RAISE};
        END IF;
        IF NEW.source_as_of_date > v_today THEN
            RAISE EXCEPTION 'the source date cannot be in the future' {RAISE};
        END IF;
    ELSE
        IF NEW.source_as_of_date IS DISTINCT FROM OLD.source_as_of_date THEN
            RAISE EXCEPTION 'the source date changes only while the snapshot is a draft' {RAISE};
        END IF;
        IF OLD.status = 'DRAFT' AND NEW.status = 'PENDING' THEN
            IF NEW.source_as_of_date > v_today THEN
                RAISE EXCEPTION 'the source date cannot be in the future' {RAISE};
            END IF;
            v_digest := portfolio_holdings_snapshot_digest(OLD.id);
            NEW.submitted_by_id := v_actor;
            NEW.submitted_at := now();
            NEW.content_digest := v_digest;
            NEW.verified_by_id := NULL;
            NEW.verified_at := NULL;
            NEW.verified_digest := '';
        ELSIF OLD.status = 'PENDING' AND NEW.status = 'DRAFT' THEN
            IF v_actor IN (OLD.created_by_id, OLD.submitted_by_id) THEN
                RAISE EXCEPTION 'the maker or submitter cannot return their own snapshot' {RAISE};
            END IF;
            NEW.submitted_by_id := NULL;
            NEW.submitted_at := NULL;
            NEW.verified_by_id := NULL;
            NEW.verified_at := NULL;
            NEW.content_digest := '';
            NEW.verified_digest := '';
        ELSIF OLD.status = 'PENDING' AND NEW.status = 'VERIFIED' THEN
            IF v_actor IN (OLD.created_by_id, OLD.submitted_by_id) THEN
                RAISE EXCEPTION 'the maker or submitter cannot verify their own snapshot' {RAISE};
            END IF;
            IF portfolio_holdings_snapshot_digest(OLD.id) <> OLD.content_digest THEN
                RAISE EXCEPTION 'the content changed after it was submitted' {RAISE};
            END IF;
            IF NEW.verified_digest IS DISTINCT FROM OLD.content_digest THEN
                RAISE EXCEPTION 'the verifier must have seen the submitted content (digest)' {RAISE};
            END IF;
            IF OLD.kind = 'REBASELINE' AND NOT EXISTS (
                   SELECT 1 FROM portfolio_holdings_snapshot p
                    WHERE p.id = OLD.supersedes_id AND p.status = 'SUPERSEDED') THEN
                RAISE EXCEPTION 'the superseded baseline must be marked superseded first' {RAISE};
            END IF;
            NEW.submitted_by_id := OLD.submitted_by_id;
            NEW.submitted_at := OLD.submitted_at;
            NEW.content_digest := OLD.content_digest;
            NEW.verified_by_id := v_actor;
            NEW.verified_at := now();
        ELSIF OLD.status = 'PENDING' AND NEW.status = 'REJECTED' THEN
            IF v_actor IN (OLD.created_by_id, OLD.submitted_by_id) THEN
                RAISE EXCEPTION 'the maker or submitter cannot reject their own snapshot' {RAISE};
            END IF;
            NEW.submitted_by_id := OLD.submitted_by_id;
            NEW.submitted_at := OLD.submitted_at;
            NEW.content_digest := OLD.content_digest;
            NEW.verified_by_id := NULL;
            NEW.verified_at := NULL;
            NEW.verified_digest := '';
        ELSIF OLD.status = 'DRAFT' AND NEW.status = 'WITHDRAWN' THEN
            IF v_actor <> OLD.created_by_id THEN
                RAISE EXCEPTION 'only the maker withdraws a draft' {RAISE};
            END IF;
            NEW.submitted_by_id := NULL;
            NEW.submitted_at := NULL;
            NEW.verified_by_id := NULL;
            NEW.verified_at := NULL;
            NEW.content_digest := '';
            NEW.verified_digest := '';
        ELSIF OLD.status = 'VERIFIED' AND NEW.status = 'SUPERSEDED' THEN
            SELECT * INTO v_succ FROM portfolio_holdings_snapshot x
             WHERE x.supersedes_id = OLD.id AND x.status = 'PENDING';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'a verified baseline is superseded only by a pending rebaseline' {RAISE};
            END IF;
            IF v_actor IN (v_succ.created_by_id, v_succ.submitted_by_id) THEN
                RAISE EXCEPTION 'the maker or submitter of the rebaseline cannot supersede' {RAISE};
            END IF;
            NEW.submitted_by_id := OLD.submitted_by_id;
            NEW.submitted_at := OLD.submitted_at;
            NEW.content_digest := OLD.content_digest;
            NEW.verified_by_id := OLD.verified_by_id;
            NEW.verified_at := OLD.verified_at;
            NEW.verified_digest := OLD.verified_digest;
        ELSE
            RAISE EXCEPTION 'this snapshot status change is not allowed (% to %)', OLD.status, NEW.status {RAISE};
        END IF;
    END IF;
    IF OLD.status = 'DRAFT' AND NEW.status = 'DRAFT' THEN
        NEW.submitted_by_id := NULL;
        NEW.submitted_at := NULL;
        NEW.verified_by_id := NULL;
        NEW.verified_at := NULL;
        NEW.content_digest := '';
        NEW.verified_digest := '';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_snapshot_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_snapshot FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_snapshot_guard();

CREATE FUNCTION portfolio_holdings_snapshot_event_writer() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_action text;
    v_from text;
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_action := 'CREATED';
        v_from := '';
    ELSE
        v_from := OLD.status;
        v_action := CASE
            WHEN OLD.status = 'DRAFT' AND NEW.status = 'DRAFT' THEN 'REVISED'
            WHEN OLD.status = 'DRAFT' AND NEW.status = 'PENDING' THEN 'SUBMITTED'
            WHEN OLD.status = 'PENDING' AND NEW.status = 'DRAFT' THEN 'RETURNED'
            WHEN OLD.status = 'PENDING' AND NEW.status = 'VERIFIED' THEN 'VERIFIED'
            WHEN OLD.status = 'PENDING' AND NEW.status = 'REJECTED' THEN 'REJECTED'
            WHEN OLD.status = 'DRAFT' AND NEW.status = 'WITHDRAWN' THEN 'WITHDRAWN'
            WHEN OLD.status = 'VERIFIED' AND NEW.status = 'SUPERSEDED' THEN 'SUPERSEDED'
        END;
    END IF;
    INSERT INTO portfolio_holdings_snapshot_event
        (snapshot_id, version, action, from_status, to_status, actor_id, reason, content_digest,
         created_at)
    VALUES (NEW.id, NEW.version, v_action, v_from, NEW.status, NEW.updated_by_id, NEW.last_reason,
            NEW.content_digest, now());
    RETURN NULL;
END $$;
CREATE TRIGGER portfolio_holdings_snapshot_event_writer AFTER INSERT OR UPDATE
    ON portfolio_holdings_snapshot FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_snapshot_event_writer();

CREATE FUNCTION portfolio_holdings_snapshot_event_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    current_version integer;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'portfolio_holdings_snapshot_event rows are append-only' {RAISE};
    END IF;
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'snapshot events are written only by the snapshot trigger' {RAISE};
    END IF;
    SELECT version INTO current_version FROM portfolio_holdings_snapshot WHERE id = NEW.snapshot_id;
    IF current_version IS DISTINCT FROM NEW.version THEN
        RAISE EXCEPTION 'the event version does not match the snapshot version' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_snapshot_event_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_snapshot_event FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_snapshot_event_guard();

CREATE FUNCTION portfolio_holdings_snapshot_completeness() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    s portfolio_holdings_snapshot%ROWTYPE;
    v_today date;
BEGIN
    SELECT * INTO s FROM portfolio_holdings_snapshot WHERE id = NEW.id;
    v_today := (now() AT TIME ZONE 'Asia/Kolkata')::date;
    IF s.status = 'SUPERSEDED' THEN
        IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot x
                        WHERE x.supersedes_id = s.id AND x.status = 'VERIFIED') THEN
            RAISE EXCEPTION 'a superseded baseline needs a verified successor' {RAISE};
        END IF;
        RETURN NULL;
    END IF;
    IF s.status NOT IN ('PENDING', 'VERIFIED') THEN
        RETURN NULL;
    END IF;
    IF s.status = 'VERIFIED' AND s.kind = 'REBASELINE' AND NOT EXISTS (
           SELECT 1 FROM portfolio_holdings_snapshot p
            WHERE p.id = s.supersedes_id AND p.status = 'SUPERSEDED') THEN
        RAISE EXCEPTION 'a verified rebaseline needs its predecessor superseded' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_line WHERE snapshot_id = s.id)
       AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_mandate WHERE snapshot_id = s.id) THEN
        RAISE EXCEPTION 'a submitted baseline has at least one line or mandate line' {RAISE};
    END IF;
    IF s.source_as_of_date > v_today THEN
        RAISE EXCEPTION 'the source date cannot be in the future' {RAISE};
    END IF;
    IF EXISTS (
        SELECT 1 FROM portfolio_holdings_snapshot_line l
         WHERE l.snapshot_id = s.id AND l.holding_basis = 'UNITS' AND (
               NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_lot t WHERE t.line_id = l.id)
               OR (SELECT sum(t.units) FROM portfolio_holdings_snapshot_lot t
                    WHERE t.line_id = l.id) <> l.total_units
               OR (SELECT sum(t.value) FROM portfolio_holdings_snapshot_lot t
                    WHERE t.line_id = l.id) <> l.reported_value)) THEN
        RAISE EXCEPTION 'the lots of a UNITS line add up exactly to its total units and reported value' {RAISE};
    END IF;
    IF EXISTS (
        SELECT 1 FROM portfolio_holdings_snapshot_line l
         WHERE l.snapshot_id = s.id AND l.holding_basis = 'DISPLAY_VALUE'
           AND EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_lot t WHERE t.line_id = l.id)) THEN
        RAISE EXCEPTION 'a display-value line has no lots' {RAISE};
    END IF;
    IF EXISTS (
        SELECT 1 FROM portfolio_holdings_snapshot_lot t
          JOIN portfolio_holdings_snapshot_line l ON l.id = t.line_id
         WHERE l.snapshot_id = s.id AND t.acquired_on > s.source_as_of_date) THEN
        RAISE EXCEPTION 'a lot cannot be acquired after the valuation date' {RAISE};
    END IF;
    IF EXISTS (
        SELECT 1 FROM portfolio_holdings_snapshot_lot t
          JOIN portfolio_holdings_snapshot_line l ON l.id = t.line_id
         WHERE l.snapshot_id = s.id AND t.lock_in_state IN ('FREE_CONFIRMED', 'LOCKED_UNTIL')
           AND NOT EXISTS (
               SELECT 1 FROM portfolio_holdings_snapshot_evidence e
                WHERE e.lot_id = t.id AND NOT EXISTS (
                      SELECT 1 FROM portfolio_holdings_snapshot_evidence n
                       WHERE n.supersedes_id = e.id))) THEN
        RAISE EXCEPTION 'a free or locked lot needs current lock-in evidence that references it' {RAISE};
    END IF;
    IF EXISTS (
        SELECT 1 FROM portfolio_holdings_snapshot_mandate m
         WHERE m.snapshot_id = s.id AND (
               NOT m.active_as_of_asserted
               OR m.start_date > s.source_as_of_date
               OR (m.end_date IS NOT NULL AND m.end_date <= s.source_as_of_date)
               OR NOT EXISTS (
                   SELECT 1 FROM portfolio_holdings_snapshot_evidence e
                    WHERE e.mandate_line_id = m.id AND NOT EXISTS (
                          SELECT 1 FROM portfolio_holdings_snapshot_evidence n
                           WHERE n.supersedes_id = e.id)))) THEN
        RAISE EXCEPTION 'a mandate line asserts it was active on the source date, with dates and current evidence' {RAISE};
    END IF;
    IF portfolio_holdings_snapshot_digest(s.id) <> s.content_digest THEN
        RAISE EXCEPTION 'the content changed after it was submitted' {RAISE};
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER portfolio_holdings_snapshot_completeness
    AFTER INSERT OR UPDATE ON portfolio_holdings_snapshot
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_snapshot_completeness();

CREATE FUNCTION portfolio_holdings_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_snapshot bigint;
    v_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_snapshot := OLD.snapshot_id;
    ELSE
        v_snapshot := NEW.snapshot_id;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.snapshot_id IS DISTINCT FROM OLD.snapshot_id THEN
        RAISE EXCEPTION 'a line never moves to another snapshot' {RAISE};
    END IF;
    SELECT s.status INTO v_status FROM portfolio_holdings_snapshot s
     WHERE s.id = v_snapshot FOR SHARE;
    IF v_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION 'the content of a snapshot changes only while it is a draft' {RAISE};
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    NEW.identifier_key := btrim(NEW.identifier_value, {WS});
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_line_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_snapshot_line FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_line_guard();

CREATE FUNCTION portfolio_holdings_lot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_line bigint;
    v_snapshot bigint;
    v_basis text;
    v_status text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_line := OLD.line_id;
    ELSE
        v_line := NEW.line_id;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.line_id IS DISTINCT FROM OLD.line_id THEN
        RAISE EXCEPTION 'a lot never moves to another line' {RAISE};
    END IF;
    SELECT l.snapshot_id, l.holding_basis INTO v_snapshot, v_basis
      FROM portfolio_holdings_snapshot_line l WHERE l.id = v_line;
    SELECT s.status INTO v_status FROM portfolio_holdings_snapshot s
     WHERE s.id = v_snapshot FOR SHARE;
    IF v_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION 'the content of a snapshot changes only while it is a draft' {RAISE};
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    IF v_basis <> 'UNITS' THEN
        RAISE EXCEPTION 'only a UNITS line has lots' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_lot_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_snapshot_lot FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_lot_guard();

CREATE FUNCTION portfolio_holdings_mandate_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_snapshot bigint;
    v_client bigint;
    v_status text;
    v_provider text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_snapshot := OLD.snapshot_id;
    ELSE
        v_snapshot := NEW.snapshot_id;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.snapshot_id IS DISTINCT FROM OLD.snapshot_id THEN
        RAISE EXCEPTION 'a mandate line never moves to another snapshot' {RAISE};
    END IF;
    SELECT s.status, s.client_id INTO v_status, v_client FROM portfolio_holdings_snapshot s
     WHERE s.id = v_snapshot FOR SHARE;
    IF v_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION 'the content of a snapshot changes only while it is a draft' {RAISE};
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    SELECT p.provider INTO v_provider FROM portfolio_changes_product p WHERE p.id = NEW.product_id;
    NEW.provider_key := upper(regexp_replace(btrim(v_provider, {WS}), '[ \t\r\n\f\v]+', ' ', 'g'));
    NEW.reference_key := btrim(NEW.mandate_reference, {WS});
    PERFORM pg_advisory_xact_lock(
        hashtextextended('pholdings_mandate:' || NEW.provider_key || '|' || NEW.reference_key, 0));
    IF EXISTS (
        SELECT 1 FROM portfolio_holdings_snapshot_mandate o
          JOIN portfolio_holdings_snapshot os ON os.id = o.snapshot_id
         WHERE o.provider_key = NEW.provider_key AND o.reference_key = NEW.reference_key
           AND os.client_id <> v_client
           AND os.status IN ('DRAFT', 'PENDING', 'VERIFIED', 'SUPERSEDED')) THEN
        RAISE EXCEPTION 'this mandate reference is already claimed by another client for this provider' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_mandate_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_snapshot_mandate FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_mandate_guard();

CREATE FUNCTION portfolio_holdings_evidence_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_snapshot bigint;
    v_status text;
    prior portfolio_holdings_snapshot_evidence%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'portfolio_holdings_snapshot_evidence rows are append-only' {RAISE};
    END IF;
    v_snapshot := coalesce(
        NEW.snapshot_id,
        (SELECT l.snapshot_id FROM portfolio_holdings_snapshot_line l WHERE l.id = NEW.line_id),
        (SELECT l.snapshot_id FROM portfolio_holdings_snapshot_lot t
           JOIN portfolio_holdings_snapshot_line l ON l.id = t.line_id WHERE t.id = NEW.lot_id),
        (SELECT m.snapshot_id FROM portfolio_holdings_snapshot_mandate m
          WHERE m.id = NEW.mandate_line_id));
    SELECT s.status INTO v_status FROM portfolio_holdings_snapshot s
     WHERE s.id = v_snapshot FOR SHARE;
    IF v_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION 'evidence is added only while the snapshot is a draft' {RAISE};
    END IF;
    PERFORM portfolio_holdings_check_actor(NEW.created_by_id);
    IF NEW.supersedes_id IS NOT NULL THEN
        SELECT * INTO prior FROM portfolio_holdings_snapshot_evidence WHERE id = NEW.supersedes_id;
        IF NOT FOUND
           OR prior.snapshot_id IS DISTINCT FROM NEW.snapshot_id
           OR prior.line_id IS DISTINCT FROM NEW.line_id
           OR prior.lot_id IS DISTINCT FROM NEW.lot_id
           OR prior.mandate_line_id IS DISTINCT FROM NEW.mandate_line_id THEN
            RAISE EXCEPTION 'a superseding evidence row has the same target as the one it supersedes' {RAISE};
        END IF;
        IF prior.kind <> NEW.kind THEN
            RAISE EXCEPTION 'a superseding evidence row has the same kind as the one it supersedes' {RAISE};
        END IF;
        IF NEW.version <> prior.version + 1 THEN
            RAISE EXCEPTION 'a superseding evidence row is the next version' {RAISE};
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_evidence_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_snapshot_evidence FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_evidence_guard();

CREATE FUNCTION portfolio_holdings_pilot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'pilot clients are ended, never deleted' {RAISE};
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.client_id IS DISTINCT FROM OLD.client_id
       OR NEW.approval_ref IS DISTINCT FROM OLD.approval_ref
       OR NEW.approved_by_id IS DISTINCT FROM OLD.approved_by_id
       OR NEW.approved_at IS DISTINCT FROM OLD.approved_at THEN
        RAISE EXCEPTION 'a pilot client row changes only its status' {RAISE};
    END IF;
    IF NOT (OLD.status = 'ACTIVE' AND NEW.status = 'ENDED') THEN
        RAISE EXCEPTION 'a pilot client can only go from ACTIVE to ENDED' {RAISE};
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_pilot_guard BEFORE UPDATE OR DELETE
    ON portfolio_holdings_pilot_client FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_pilot_guard();

CREATE FUNCTION portfolio_holdings_no_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are never deleted', TG_TABLE_NAME {RAISE};
END $$;
CREATE TRIGGER portfolio_holdings_import_batch_no_delete BEFORE DELETE
    ON portfolio_holdings_import_batch FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_no_delete();

CREATE FUNCTION portfolio_holdings_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is never truncated', TG_TABLE_NAME {RAISE};
END $$;
"""

TABLES = (
    "portfolio_holdings_pilot_client",
    "portfolio_holdings_import_batch",
    "portfolio_holdings_snapshot",
    "portfolio_holdings_snapshot_line",
    "portfolio_holdings_snapshot_lot",
    "portfolio_holdings_snapshot_mandate",
    "portfolio_holdings_snapshot_evidence",
    "portfolio_holdings_snapshot_event",
)
TRUNCATE_FORWARD = "\n".join(
    f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} FOR EACH STATEMENT "
    "EXECUTE FUNCTION portfolio_holdings_no_truncate();"
    for table in TABLES
)

TRIGGERS = (
    ("portfolio_holdings_snapshot_guard", "portfolio_holdings_snapshot"),
    ("portfolio_holdings_snapshot_event_writer", "portfolio_holdings_snapshot"),
    ("portfolio_holdings_snapshot_completeness", "portfolio_holdings_snapshot"),
    ("portfolio_holdings_snapshot_event_guard", "portfolio_holdings_snapshot_event"),
    ("portfolio_holdings_line_guard", "portfolio_holdings_snapshot_line"),
    ("portfolio_holdings_lot_guard", "portfolio_holdings_snapshot_lot"),
    ("portfolio_holdings_mandate_guard", "portfolio_holdings_snapshot_mandate"),
    ("portfolio_holdings_evidence_guard", "portfolio_holdings_snapshot_evidence"),
    ("portfolio_holdings_pilot_guard", "portfolio_holdings_pilot_client"),
    ("portfolio_holdings_import_batch_no_delete", "portfolio_holdings_import_batch"),
    *((f"{table}_no_truncate", table) for table in TABLES),
)
FUNCTIONS = (
    "portfolio_holdings_snapshot_guard",
    "portfolio_holdings_snapshot_event_writer",
    "portfolio_holdings_snapshot_completeness",
    "portfolio_holdings_snapshot_event_guard",
    "portfolio_holdings_line_guard",
    "portfolio_holdings_lot_guard",
    "portfolio_holdings_mandate_guard",
    "portfolio_holdings_evidence_guard",
    "portfolio_holdings_pilot_guard",
    "portfolio_holdings_no_delete",
    "portfolio_holdings_no_truncate",
)
REVERSE = (
    "\n".join(f"DROP TRIGGER {name} ON {table};" for name, table in reversed(TRIGGERS))
    + "\n"
    + "\n".join(f"DROP FUNCTION {name}();" for name in reversed(FUNCTIONS))
    + """
DROP FUNCTION portfolio_holdings_snapshot_digest(bigint);
DROP FUNCTION portfolio_holdings_take_context();
DROP FUNCTION portfolio_holdings_check_actor(bigint);
"""
)


PROTECTED_MODELS = (
    "PilotClient",
    "BaselineImportBatch",
    "BaselineSnapshot",
    "SnapshotLine",
    "SnapshotLineLot",
    "SnapshotMandateLine",
    "SnapshotEvidence",
    "SnapshotEvent",
)


def refuse_reverse_with_data(apps, schema_editor):
    """REVERSE-ONLY safeguard (D-07, Option A). The forward operation above is unchanged. Reversing
    this migration drops the snapshot integrity triggers, the immutability guards, the event writer
    and the digest function; it is refused while ANY Portfolio Holdings record exists (a data-based
    condition, never a feature-flag one), before anything is dropped. Recovery is then fix-forward
    or a restore from backup."""
    for name in PROTECTED_MODELS:
        if apps.get_model("portfolio_holdings", name).objects.exists():
            raise RuntimeError(
                "portfolio_holdings 0002 cannot be reversed: Portfolio Holdings data exists "
                f"({name}) and reversing would drop its integrity guards. Nothing was changed. "
                "Fix forward with a new migration, or restore a backup."
            )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_holdings", "0001_initial"),
        ("org", "0006_employee_date_of_leaving"),
    ]

    operations = [
        migrations.RunSQL(FORWARD + TRUNCATE_FORWARD, REVERSE),
        # Last on purpose: on a reversal it runs first, before any guard is dropped.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
