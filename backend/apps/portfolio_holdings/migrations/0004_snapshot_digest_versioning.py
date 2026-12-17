"""Portfolio Phase 2A (Nov 2026): the content digest is versioned.

Why. The digest of 0002 (version 1) joins its fields with '|' and its rows with a newline, so a text
field that itself contains '|' or a newline can make two different contents hash alike. Version 2
length-prefixes every field and states the number of rows of every section, so the encoding is
unambiguous.

What changes (and what does not).
  - Column: portfolio_holdings_snapshot.digest_version (1 = the 0002 encoding, 2 = the new one). Every
    EXISTING row keeps 1; its stored digest is preserved and still verifies exactly as before.
  - Functions: portfolio_holdings_snapshot_digest_v1(bigint) is the 0002 function body unchanged
    (built from the 0002 module text, asserted); portfolio_holdings_snapshot_digest_v2(bigint) is new;
    portfolio_holdings_snapshot_digest(bigint) keeps its name and becomes a DISPATCHER that reads the
    snapshot's own digest_version, so the completeness trigger and the verification check need no
    change.
  - portfolio_holdings_snapshot_guard(): CREATE OR REPLACE with the 0003 text plus exactly three
    additions (asserted below): a new draft starts with digest_version 2; an UPDATE cannot change
    digest_version except at submission; the submission computes the v2 digest and stamps 2.
A snapshot submitted before this migration keeps version 1 until it is returned to DRAFT and
resubmitted; a snapshot submitted after it is version 2.

Reverse: restores the 0003 guard text and drops the new functions and the column, but ONLY when no
snapshot has digest_version = 2 (owner-approved, data-based safeguard): the v2 digests stored in
rows could no longer be verified by the restored (v1-only) function. Otherwise it refuses BEFORE
anything is changed. It never reads a setting or a feature flag; recovery is fix-forward or a restore
from backup. The forward behaviour is unchanged.
"""

import importlib

from django.db import migrations, models

_PREV = importlib.import_module(
    "apps.portfolio_holdings.migrations.0003_baseline_without_pilot_requirement"
)
_BASE = importlib.import_module("apps.portfolio_holdings.migrations.0002_integrity_triggers")
RAISE = _BASE.RAISE


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:60]!r}"
    return text.replace(old, new)


# --- the version-1 digest: the 0002 function, renamed, otherwise identical ------------------------

_V1_HEADER_OLD = "CREATE FUNCTION portfolio_holdings_snapshot_digest(p_snapshot bigint) RETURNS text"
_start = _BASE.FORWARD.index(_V1_HEADER_OLD)
_end = _BASE.FORWARD.index("$$;", _BASE.FORWARD.index("$$", _start) + 2) + len("$$;")
_V1_OLD_TEXT = _BASE.FORWARD[_start:_end]
DIGEST_V1 = _replace_once(
    _V1_OLD_TEXT,
    _V1_HEADER_OLD,
    "CREATE FUNCTION portfolio_holdings_snapshot_digest_v1(p_snapshot bigint) RETURNS text",
)

# --- the version-2 digest: every field length-prefixed, every section counted ----------------------

DIGEST_V2 = """
CREATE FUNCTION portfolio_holdings_dg(p_text text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
SELECT CASE WHEN p_text IS NULL THEN '-' ELSE char_length(p_text)::text || ':' || p_text END
$$;

CREATE FUNCTION portfolio_holdings_snapshot_digest_v2(p_snapshot bigint) RETURNS text
LANGUAGE sql AS $$
SELECT encode(sha256(convert_to(concat_ws(chr(10),
    'V2',
    (SELECT 'S|' || portfolio_holdings_dg(s.client_id::text) || portfolio_holdings_dg(s.kind)
            || portfolio_holdings_dg(to_char(s.source_as_of_date, 'YYYY-MM-DD'))
            || portfolio_holdings_dg(s.supersedes_id::text)
       FROM portfolio_holdings_snapshot s WHERE s.id = p_snapshot),
    (SELECT 'LC|' || count(*) FROM portfolio_holdings_snapshot_line l
      WHERE l.snapshot_id = p_snapshot),
    (SELECT coalesce(string_agg('L|' || portfolio_holdings_dg(l.product_id::text)
            || portfolio_holdings_dg(l.identifier_kind) || portfolio_holdings_dg(l.identifier_key)
            || portfolio_holdings_dg(l.identifier_value) || portfolio_holdings_dg(l.holding_basis)
            || portfolio_holdings_dg(l.reported_value::text)
            || portfolio_holdings_dg(l.total_units::text), chr(10)
            ORDER BY l.product_id, l.identifier_kind, l.identifier_key), '')
       FROM portfolio_holdings_snapshot_line l WHERE l.snapshot_id = p_snapshot),
    (SELECT 'TC|' || count(*) FROM portfolio_holdings_snapshot_lot t
       JOIN portfolio_holdings_snapshot_line l ON l.id = t.line_id WHERE l.snapshot_id = p_snapshot),
    (SELECT coalesce(string_agg('T|' || portfolio_holdings_dg(l.product_id::text)
            || portfolio_holdings_dg(l.identifier_kind) || portfolio_holdings_dg(l.identifier_key)
            || portfolio_holdings_dg(t.lot_no::text) || portfolio_holdings_dg(t.units::text)
            || portfolio_holdings_dg(t.value::text)
            || portfolio_holdings_dg(to_char(t.acquired_on, 'YYYY-MM-DD'))
            || portfolio_holdings_dg(t.lock_in_state)
            || portfolio_holdings_dg(to_char(t.lock_in_until, 'YYYY-MM-DD')), chr(10)
            ORDER BY l.product_id, l.identifier_kind, l.identifier_key, t.lot_no), '')
       FROM portfolio_holdings_snapshot_lot t
       JOIN portfolio_holdings_snapshot_line l ON l.id = t.line_id
      WHERE l.snapshot_id = p_snapshot),
    (SELECT 'MC|' || count(*) FROM portfolio_holdings_snapshot_mandate m
      WHERE m.snapshot_id = p_snapshot),
    (SELECT coalesce(string_agg('M|' || portfolio_holdings_dg(m.product_id::text)
            || portfolio_holdings_dg(m.provider_key) || portfolio_holdings_dg(m.reference_key)
            || portfolio_holdings_dg(m.mandate_reference) || portfolio_holdings_dg(m.amount::text)
            || portfolio_holdings_dg(m.frequency_code) || portfolio_holdings_dg(m.frequency_label)
            || portfolio_holdings_dg(to_char(m.start_date, 'YYYY-MM-DD'))
            || portfolio_holdings_dg(to_char(m.end_date, 'YYYY-MM-DD'))
            || portfolio_holdings_dg(m.source_status)
            || portfolio_holdings_dg(m.active_as_of_asserted::text), chr(10)
            ORDER BY m.provider_key, m.reference_key), '')
       FROM portfolio_holdings_snapshot_mandate m WHERE m.snapshot_id = p_snapshot),
    (SELECT 'EC|' || count(*) FROM (
         SELECT e.id FROM portfolio_holdings_snapshot_evidence e
           LEFT JOIN portfolio_holdings_snapshot_line l ON l.id = e.line_id
           LEFT JOIN portfolio_holdings_snapshot_lot t ON t.id = e.lot_id
           LEFT JOIN portfolio_holdings_snapshot_line lp ON lp.id = t.line_id
           LEFT JOIN portfolio_holdings_snapshot_mandate m ON m.id = e.mandate_line_id
          WHERE NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot_evidence n
                             WHERE n.supersedes_id = e.id)
            AND COALESCE(e.snapshot_id, l.snapshot_id, lp.snapshot_id, m.snapshot_id) = p_snapshot
       ) c),
    (SELECT coalesce(string_agg('E|' || portfolio_holdings_dg(x.target)
            || portfolio_holdings_dg(x.kind) || portfolio_holdings_dg(x.version::text)
            || portfolio_holdings_dg(x.reference), chr(10)
            ORDER BY x.target, x.kind, x.version, x.reference), '')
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
"""

DISPATCHER = """
CREATE OR REPLACE FUNCTION portfolio_holdings_snapshot_digest(p_snapshot bigint) RETURNS text
LANGUAGE sql AS $$
SELECT CASE s.digest_version
         WHEN 1 THEN portfolio_holdings_snapshot_digest_v1(s.id)
         WHEN 2 THEN portfolio_holdings_snapshot_digest_v2(s.id)
       END
  FROM portfolio_holdings_snapshot s WHERE s.id = p_snapshot
$$;
"""

# --- the snapshot guard: the 0003 text plus three asserted additions -----------------------------------

_G = _PREV._NEW_FUNCTION
_G = _replace_once(
    _G,
    "        NEW.content_digest := '';\n        NEW.verified_digest := '';\n        RETURN NEW;\n    END IF;\n",
    "        NEW.content_digest := '';\n        NEW.verified_digest := '';\n"
    "        NEW.digest_version := 2;\n        RETURN NEW;\n    END IF;\n",
)
_G = _replace_once(
    _G,
    "        RAISE EXCEPTION 'the snapshot version must increase by exactly 1' " + RAISE + ";\n    END IF;\n",
    "        RAISE EXCEPTION 'the snapshot version must increase by exactly 1' " + RAISE + ";\n    END IF;\n"
    "    NEW.digest_version := OLD.digest_version;  -- only a submission changes it\n",
)
_G = _replace_once(
    _G,
    "            v_digest := portfolio_holdings_snapshot_digest(OLD.id);\n",
    "            v_digest := portfolio_holdings_snapshot_digest_v2(OLD.id);\n"
    "            NEW.digest_version := 2;\n",
)
GUARD_FUNCTION = _G

FORWARD = DIGEST_V1 + "\n" + DIGEST_V2 + DISPATCHER + "\n" + GUARD_FUNCTION + "\n"

# Reverse: the dispatcher goes back to the single (v1) 0002 function body; the guard to 0003 text.
_V1_RESTORED_AS_MAIN = _V1_OLD_TEXT.replace(
    "CREATE FUNCTION portfolio_holdings_snapshot_digest(",
    "CREATE OR REPLACE FUNCTION portfolio_holdings_snapshot_digest(",
)
REVERSE = (
    _PREV.FORWARD  # the 0003 guard text (CREATE OR REPLACE)
    + "\n"
    + _V1_RESTORED_AS_MAIN
    + "\nDROP FUNCTION portfolio_holdings_snapshot_digest_v2(bigint);"
    + "\nDROP FUNCTION portfolio_holdings_dg(text);"
    + "\nDROP FUNCTION portfolio_holdings_snapshot_digest_v1(bigint);\n"
)


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any snapshot carries a version-2 content digest."""
    Snapshot = apps.get_model("portfolio_holdings", "BaselineSnapshot")
    count = Snapshot.objects.order_by().filter(digest_version=2).count()
    if count:
        raise RuntimeError(
            f"portfolio_holdings 0004 cannot be reversed: {count} snapshot(s) carry a version-2 "
            "content digest that the restored function could not verify. Nothing was changed. "
            "Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_holdings", "0003_baseline_without_pilot_requirement"),
    ]

    operations = [
        migrations.AddField(
            model_name="baselinesnapshot",
            name="digest_version",
            field=models.PositiveSmallIntegerField(default=1),
        ),
        migrations.RunSQL(
            "ALTER TABLE portfolio_holdings_snapshot "
            "ADD CONSTRAINT pholdings_snapshot_digest_version_chk CHECK (digest_version IN (1, 2));",
            "ALTER TABLE portfolio_holdings_snapshot "
            "DROP CONSTRAINT pholdings_snapshot_digest_version_chk;",
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
