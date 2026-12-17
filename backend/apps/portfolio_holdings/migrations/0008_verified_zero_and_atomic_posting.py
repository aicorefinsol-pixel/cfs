"""Portfolio Package 2 (Nov 2026): the no-holdings declaration (VERIFIED_ZERO) and the ATOMIC posting
of a verified baseline.

1. VERIFIED_ZERO. A new snapshot-evidence kind, NO_HOLDINGS, is the Maker's explicit "the client holds
   nothing" assertion (its reference text names the supporting source). It is append-only, versioned,
   hashed into the content digest like every other evidence row, and its author is recorded. Database
   rules: it is snapshot-level only; a snapshot with a current declaration can hold no line and no
   mandate line (the line, mandate and evidence guards refuse it, both ways); and the deferred
   completeness check accepts an otherwise empty snapshot ONLY with a current declaration. An empty
   snapshot WITHOUT one is still refused: a blank snapshot is never zero.

2. ATOMIC POSTING. portfolio_holdings_post_baseline(snapshot) is called by the AFTER UPDATE trigger
   portfolio_holdings_snapshot_post when a snapshot goes PENDING -> VERIFIED, inside the very statement
   that verifies it. In one transaction it creates the positions, ONE product-level opening ledger entry
   per position (amount optional, never fabricated; no lots, no units), the SIP mandate masters and their
   opening movements, and the posting record; for a REBASELINE it first appends a reversal of every
   opening entry of the baseline it replaces and closes that baseline's SIP movements. If anything
   fails the verification fails with it. A DEFERRED constraint trigger additionally requires every
   VERIFIED or SUPERSEDED snapshot to have its posting record at COMMIT. Postings are keyed uniquely
   (one per snapshot, one opening per position and snapshot), so a duplicate verification cannot post twice.

3. HISTORY. Snapshots that are already VERIFIED or SUPERSEDED are posted by this migration, oldest first,
   with the same function (so a rebaseline chain replays exactly). A historical snapshot with incomplete
   provenance (Package 1) is posted too, and its postings carry provenance INCOMPLETE_HISTORICAL; nothing
   is ever marked complete. A snapshot that is not already verified is never posted here.

No official financial-metric table is read or written. The forward behaviour of Package 1 is unchanged
except the three guard functions and the completeness function replaced below, each built from its
previous text with asserted additions.

Reverse: restores the previous guard, completeness and evidence-kind definitions and drops the posting
trigger and functions, but ONLY when no posting record and no no-holdings declaration exists
(data-based safeguard); otherwise it refuses before anything is changed. It never reads a setting or a
feature flag.
"""

import importlib

from django.db import migrations, models

_M5 = importlib.import_module(
    "apps.portfolio_holdings.migrations.0005_authorship_independence_mandate_ownership"
)
RAISE = _M5.RAISE


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


# --- guards: the previous text plus asserted additions ----------------------------------------------------

COMPLETENESS_OLD = _M5._old_function("portfolio_holdings_snapshot_completeness")
COMPLETENESS_NEW = _replace_once(
    COMPLETENESS_OLD,
    "    IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_line WHERE snapshot_id = s.id)\n"
    "       AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_mandate WHERE snapshot_id = s.id) THEN\n"
    "        RAISE EXCEPTION 'a submitted baseline has at least one line or mandate line' "
    + RAISE
    + ";\n    END IF;\n",
    "    IF portfolio_holdings_has_declaration(s.id) THEN\n"
    "        IF EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_line WHERE snapshot_id = s.id)\n"
    "           OR EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_mandate WHERE snapshot_id = s.id) THEN\n"
    "            RAISE EXCEPTION 'a snapshot that declares no holdings has no lines or mandate lines' "
    + RAISE
    + ";\n        END IF;\n"
    "    ELSIF NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_line WHERE snapshot_id = s.id)\n"
    "       AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_mandate WHERE snapshot_id = s.id) THEN\n"
    "        RAISE EXCEPTION 'a submitted baseline has at least one line or mandate line, or a "
    "no-holdings declaration' "
    + RAISE
    + ";\n    END IF;\n",
)

_NO_CONTENT_WITH_DECLARATION = (
    "    IF TG_OP = 'INSERT' AND portfolio_holdings_has_declaration(v_snapshot) THEN\n"
    "        RAISE EXCEPTION 'a snapshot that declares no holdings has no lines or mandate lines' "
    + RAISE
    + ";\n    END IF;\n"
)
LINE_OLD, MANDATE_OLD, EVIDENCE_OLD = _M5.LINE_NEW, _M5.MANDATE_NEW, _M5.EVIDENCE_NEW
LINE_NEW = _replace_once(
    LINE_OLD, _M5._record("LINE"), _M5._record("LINE") + _NO_CONTENT_WITH_DECLARATION
)
MANDATE_NEW = _replace_once(
    MANDATE_OLD, _M5._record("MANDATE"), _M5._record("MANDATE") + _NO_CONTENT_WITH_DECLARATION
)
EVIDENCE_NEW = _replace_once(
    EVIDENCE_OLD,
    "    IF NEW.supersedes_id IS NOT NULL THEN\n",
    "    IF NEW.kind = 'NO_HOLDINGS' THEN\n"
    "        IF NEW.snapshot_id IS NULL THEN\n"
    "            RAISE EXCEPTION 'a no-holdings declaration is made for the snapshot itself' "
    + RAISE
    + ";\n        END IF;\n"
    "        IF EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_line WHERE snapshot_id = NEW.snapshot_id)\n"
    "           OR EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_mandate\n"
    "                       WHERE snapshot_id = NEW.snapshot_id) THEN\n"
    "            RAISE EXCEPTION 'a snapshot with lines or mandate lines cannot declare no holdings' "
    + RAISE
    + ";\n        END IF;\n    END IF;\n"
    "    IF NEW.supersedes_id IS NOT NULL THEN\n",
)

# --- the new functions -------------------------------------------------------------------------------------

NEW_FUNCTIONS = f"""
CREATE FUNCTION portfolio_holdings_has_declaration(p_snapshot bigint)
RETURNS boolean LANGUAGE sql STABLE AS $$
SELECT EXISTS (
    SELECT 1 FROM portfolio_holdings_snapshot_evidence e
     WHERE e.snapshot_id = p_snapshot AND e.kind = 'NO_HOLDINGS'
       AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_evidence n
                        WHERE n.supersedes_id = e.id))
$$;

CREATE FUNCTION portfolio_holdings_evidence_refs(p_snapshot bigint, p_line bigint)
RETURNS jsonb LANGUAGE sql STABLE AS $$
SELECT coalesce(jsonb_agg(jsonb_build_object(
           'target', x.target, 'kind', x.kind, 'version', x.version, 'reference', x.reference)
           ORDER BY x.target, x.kind, x.version, x.reference), '[]'::jsonb)
  FROM (SELECT CASE WHEN e.lot_id IS NOT NULL THEN 'LOT'
                    WHEN e.line_id IS NOT NULL THEN 'LINE' ELSE 'SNAPSHOT' END AS target,
               e.kind, e.version, e.reference
          FROM portfolio_holdings_snapshot_evidence e
         WHERE (e.line_id = p_line OR e.snapshot_id = p_snapshot
                OR e.lot_id IN (SELECT t.id FROM portfolio_holdings_snapshot_lot t WHERE t.line_id = p_line))
           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_evidence n
                            WHERE n.supersedes_id = e.id)) x
$$;

CREATE FUNCTION portfolio_holdings_post_baseline(p_snapshot bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    s portfolio_holdings_snapshot%ROWTYPE;
    v_prov text;
    v_zero boolean;
    v_expected integer;
    v_joined integer;
    v_entries integer;
BEGIN
    SELECT * INTO s FROM portfolio_holdings_snapshot WHERE id = p_snapshot;
    IF NOT FOUND OR s.status NOT IN ('VERIFIED', 'SUPERSEDED') THEN
        RAISE EXCEPTION 'only a verified baseline is posted' {RAISE};
    END IF;
    IF EXISTS (SELECT 1 FROM portfolio_holdings_posting WHERE snapshot_id = p_snapshot) THEN
        RAISE EXCEPTION 'this baseline was already posted' {RAISE};
    END IF;
    v_prov := CASE WHEN portfolio_holdings_authorship_unknown(p_snapshot)
                   THEN 'INCOMPLETE_HISTORICAL' ELSE 'COMPLETE' END;
    v_zero := portfolio_holdings_has_declaration(p_snapshot);
    IF v_zero AND (EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_line WHERE snapshot_id = p_snapshot)
                   OR EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_mandate
                               WHERE snapshot_id = p_snapshot)) THEN
        RAISE EXCEPTION 'a snapshot that declares no holdings has no lines or mandate lines' {RAISE};
    END IF;

    IF s.kind = 'REBASELINE' THEN
        -- the new baseline replaces the old one: cancel what the old one opened (append-only)
        INSERT INTO portfolio_holdings_ledger_entry
            (client_id, position_id, snapshot_id, entry_type, reverses_id, reversal_reason,
             asset_class, value_kind, value, provenance, evidence, created_at)
        SELECT o.client_id, o.position_id, p_snapshot, 'REVERSAL', o.id, 'BASELINE_SUPERSEDED',
               o.asset_class, o.value_kind, o.value, v_prov, o.evidence, now()
          FROM portfolio_holdings_ledger_entry o
         WHERE o.snapshot_id = s.supersedes_id AND o.entry_type = 'OPENING'
           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry r WHERE r.reverses_id = o.id)
         ORDER BY o.id;
        INSERT INTO portfolio_holdings_sip_movement
            (mandate_id, movement_type, snapshot_id, source_mandate_line_id, amount, frequency_code,
             frequency_label, start_date, end_date, source_status, created_at)
        SELECT m.mandate_id, 'CLOSED_BY_REBASELINE', p_snapshot, NULL, NULL, '', '', NULL, NULL, '',
               now()
          FROM portfolio_holdings_sip_movement m
         WHERE m.snapshot_id = s.supersedes_id AND m.movement_type = 'OPENING'
           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_sip_movement c
                            WHERE c.mandate_id = m.mandate_id
                              AND c.movement_type = 'CLOSED_BY_REBASELINE' AND c.id > m.id)
         ORDER BY m.id;
    END IF;

    INSERT INTO portfolio_holdings_position
        (client_id, product_id, identifier_kind, identifier_value, identifier_key, asset_class,
         first_snapshot_id, created_at)
    SELECT DISTINCT ON (l.product_id, l.identifier_kind, l.identifier_key)
           s.client_id, l.product_id, l.identifier_kind, l.identifier_value, l.identifier_key,
           CASE l.identifier_kind WHEN 'LOAN' THEN 'LIABILITY' WHEN 'POLICY' THEN 'INSURANCE'
                ELSE 'INVESTMENT' END,
           p_snapshot, now()
      FROM portfolio_holdings_snapshot_line l
     WHERE l.snapshot_id = p_snapshot
     ORDER BY l.product_id, l.identifier_kind, l.identifier_key
    ON CONFLICT (client_id, product_id, identifier_kind, identifier_key) DO NOTHING;

    -- ONE product-level opening entry per position. The amount is the baseline line's reported amount
    -- and stays NULL when the source gave none (nothing is fabricated, nothing becomes zero). Units and
    -- lots of a historical line stay in the snapshot; they are not posted.
    INSERT INTO portfolio_holdings_ledger_entry
        (client_id, position_id, snapshot_id, entry_type, reverses_id, reversal_reason, asset_class,
         value_kind, value, provenance, evidence, created_at)
    SELECT s.client_id, pos.id, p_snapshot, 'OPENING', NULL, '', pos.asset_class,
           CASE pos.asset_class WHEN 'LIABILITY' THEN 'LOAN_OUTSTANDING'
                WHEN 'INSURANCE' THEN 'INSURANCE_COVER' ELSE 'CURRENT_VALUE' END,
           l.reported_value, v_prov, portfolio_holdings_evidence_refs(p_snapshot, l.id), now()
      FROM portfolio_holdings_snapshot_line l
      JOIN portfolio_holdings_position pos
        ON pos.client_id = s.client_id AND pos.product_id = l.product_id
       AND pos.identifier_kind = l.identifier_kind AND pos.identifier_key = l.identifier_key
     WHERE l.snapshot_id = p_snapshot
     ORDER BY l.id;

    -- SIP mandates: the master is keyed by Package 1's permanent ownership record
    SELECT count(*) INTO v_expected
      FROM portfolio_holdings_snapshot_mandate WHERE snapshot_id = p_snapshot;
    IF EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_mandate m
                 JOIN portfolio_holdings_mandate_owner o
                   ON o.provider_key = m.provider_key AND o.reference_key = m.reference_key
                WHERE m.snapshot_id = p_snapshot AND o.client_id <> s.client_id) THEN
        RAISE EXCEPTION 'a mandate reference of this baseline is owned by another client' {RAISE};
    END IF;
    INSERT INTO portfolio_holdings_sip_mandate
        (client_id, owner_id, product_id, provider_key, reference_key, mandate_reference,
         first_snapshot_id, created_at)
    SELECT s.client_id, o.id, m.product_id, m.provider_key, m.reference_key, m.mandate_reference,
           p_snapshot, now()
      FROM portfolio_holdings_snapshot_mandate m
      JOIN portfolio_holdings_mandate_owner o
        ON o.provider_key = m.provider_key AND o.reference_key = m.reference_key
     WHERE m.snapshot_id = p_snapshot
     ORDER BY m.id
    ON CONFLICT (owner_id) DO NOTHING;
    INSERT INTO portfolio_holdings_sip_movement
        (mandate_id, movement_type, snapshot_id, source_mandate_line_id, amount, frequency_code,
         frequency_label, start_date, end_date, source_status, created_at)
    SELECT sm.id, 'OPENING', p_snapshot, m.id, m.amount, m.frequency_code, m.frequency_label,
           m.start_date, m.end_date, m.source_status, now()
      FROM portfolio_holdings_snapshot_mandate m
      JOIN portfolio_holdings_mandate_owner o
        ON o.provider_key = m.provider_key AND o.reference_key = m.reference_key
      JOIN portfolio_holdings_sip_mandate sm ON sm.owner_id = o.id
     WHERE m.snapshot_id = p_snapshot
     ORDER BY m.id;
    GET DIAGNOSTICS v_joined = ROW_COUNT;
    IF v_joined <> v_expected THEN
        RAISE EXCEPTION 'every mandate reference of a verified baseline has its first-submission owner' {RAISE};
    END IF;

    SELECT count(*) INTO v_entries FROM portfolio_holdings_ledger_entry
     WHERE snapshot_id = p_snapshot AND entry_type = 'OPENING';
    INSERT INTO portfolio_holdings_posting
        (snapshot_id, client_id, declared_zero, entry_count, provenance, posted_at)
    VALUES (p_snapshot, s.client_id, v_zero, v_entries, v_prov, now());
END $$;

CREATE FUNCTION portfolio_holdings_snapshot_post() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'PENDING' AND NEW.status = 'VERIFIED' THEN
        PERFORM portfolio_holdings_post_baseline(NEW.id);
    END IF;
    RETURN NULL;
END $$;

CREATE FUNCTION portfolio_holdings_posting_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IN ('VERIFIED', 'SUPERSEDED') AND NOT EXISTS (
           SELECT 1 FROM portfolio_holdings_posting p WHERE p.snapshot_id = NEW.id) THEN
        RAISE EXCEPTION 'a verified baseline is posted in the same transaction as its verification' {RAISE};
    END IF;
    RETURN NULL;
END $$;
"""

NEW_TRIGGERS = """
CREATE TRIGGER portfolio_holdings_snapshot_post AFTER UPDATE
    ON portfolio_holdings_snapshot FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_snapshot_post();
CREATE CONSTRAINT TRIGGER portfolio_holdings_posting_check
    AFTER UPDATE ON portfolio_holdings_snapshot
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_posting_check();
"""

EVIDENCE_KIND_NEW = """
ALTER TABLE portfolio_holdings_snapshot_evidence
    DROP CONSTRAINT pholdings_evidence_kind_chk,
    ADD CONSTRAINT pholdings_evidence_kind_chk
        CHECK (kind IN ('STATEMENT', 'CUSTODIAN_RECORD', 'OTHER', 'NO_HOLDINGS'));
"""
EVIDENCE_KIND_OLD = """
ALTER TABLE portfolio_holdings_snapshot_evidence
    DROP CONSTRAINT pholdings_evidence_kind_chk,
    ADD CONSTRAINT pholdings_evidence_kind_chk
        CHECK (kind IN ('STATEMENT', 'CUSTODIAN_RECORD', 'OTHER'));
"""

# Posts the baselines that are ALREADY verified, oldest first, with the same function. The posting
# happens inside a trigger (a temporary queue table), because the ledger guards refuse any write made
# outside a trigger. The queue and its trigger are dropped in the same statement list.
BACKFILL = """
CREATE TEMP TABLE portfolio_holdings_post_queue (snapshot_id bigint) ON COMMIT DROP;
CREATE FUNCTION portfolio_holdings_post_queue_run() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM portfolio_holdings_post_baseline(NEW.snapshot_id);
    RETURN NEW;
END $$;
CREATE TRIGGER portfolio_holdings_post_queue_run AFTER INSERT
    ON portfolio_holdings_post_queue FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_post_queue_run();
INSERT INTO portfolio_holdings_post_queue
    SELECT id FROM portfolio_holdings_snapshot
     WHERE status IN ('VERIFIED', 'SUPERSEDED') ORDER BY verified_at, id;
DROP TRIGGER portfolio_holdings_post_queue_run ON portfolio_holdings_post_queue;
DROP FUNCTION portfolio_holdings_post_queue_run();
"""

FORWARD = (
    NEW_FUNCTIONS
    + EVIDENCE_KIND_NEW
    + "\n".join([COMPLETENESS_NEW, LINE_NEW, MANDATE_NEW, EVIDENCE_NEW])
    + "\n"
    + NEW_TRIGGERS
    + BACKFILL
)

REVERSE = (
    "DROP TRIGGER portfolio_holdings_posting_check ON portfolio_holdings_snapshot;\n"
    "DROP TRIGGER portfolio_holdings_snapshot_post ON portfolio_holdings_snapshot;\n"
    + "\n".join([COMPLETENESS_OLD, LINE_OLD, MANDATE_OLD, EVIDENCE_OLD])
    + "\n"
    + EVIDENCE_KIND_OLD
    + """
DROP FUNCTION portfolio_holdings_posting_check();
DROP FUNCTION portfolio_holdings_snapshot_post();
DROP FUNCTION portfolio_holdings_post_baseline(bigint);
DROP FUNCTION portfolio_holdings_evidence_refs(bigint, bigint);
DROP FUNCTION portfolio_holdings_has_declaration(bigint);
"""
)


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any posting record or no-holdings declaration exists."""
    found = []
    postings = apps.get_model("portfolio_holdings", "HoldingsPosting").objects.order_by().count()
    if postings:
        found.append(f"{postings} baseline posting(s)")
    declarations = (
        apps.get_model("portfolio_holdings", "SnapshotEvidence")
        .objects.order_by()
        .filter(kind="NO_HOLDINGS")
        .count()
    )
    if declarations:
        found.append(f"{declarations} no-holdings declaration(s)")
    if found:
        raise RuntimeError(
            "portfolio_holdings 0008 cannot be reversed: " + ", ".join(found) + " exist, and "
            "reversing would remove the atomic posting protection of verified baselines. Nothing "
            "was changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    atomic = True  # the posting backfill and every function / trigger change are ONE transaction

    dependencies = [
        ("portfolio_holdings", "0007_sip_mandate_master"),
    ]

    operations = [
        migrations.AlterField(
            model_name="snapshotevidence",
            name="kind",
            field=models.CharField(
                choices=[
                    ("STATEMENT", "Statement"),
                    ("CUSTODIAN_RECORD", "Custodian record"),
                    ("OTHER", "Other"),
                    ("NO_HOLDINGS", "No-holdings declaration"),
                ],
                max_length=16,
            ),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
