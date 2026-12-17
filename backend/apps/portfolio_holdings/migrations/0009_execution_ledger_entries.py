"""Portfolio Package 3 (Nov 2026): the holdings ledger learns to record a successful Operations
EXECUTION, and a position may carry a product the RM entered by name.

ADDITIVE. No row of Packages 1 and 2 changes and nothing is deleted.

  portfolio_holdings_position       product becomes NULLABLE: a product the RM typed in by name has no
                                    Product Master record and never gets one. Such a position carries
                                    manual_product_name (+ its lower-case key). A CHECK allows exactly
                                    one of the two; identity stays (client, product, kind, key) with a
                                    second partial unique index for the by-name positions.
  portfolio_holdings_ledger_entry   new entry type EXECUTION. An execution entry REPLACES the previous
                                    current entry of its position (`supersedes`); `closed` marks a
                                    position that was fully switched out; `source_task_id` names the
                                    Operations task (no foreign key: the task tables come later in the
                                    migration graph). One entry per (task, position).

The ledger guard is replaced (CREATE OR REPLACE, from its previous text plus asserted changes) so that
an execution entry is written only from inside a trigger, only on a VERIFIED baseline of the same
client, and only on top of a current, unreversed entry; and so that a REVERSAL may cancel a current
OPENING or EXECUTION entry. portfolio_holdings_post_baseline() is replaced so that a REBASELINE
cancels EVERY current entry of the client (openings and executions), not only the openings of the
baseline it replaces.

Reverse: restores the previous guard and posting functions and constraints, but ONLY when no
EXECUTION entry, no closed entry and no by-name position exists (data-based safeguard); otherwise it
refuses before anything is changed. It never reads a setting or a feature flag.
"""

import importlib
import re

import django.db.models.deletion
from django.db import migrations, models

_M6 = importlib.import_module("apps.portfolio_holdings.migrations.0006_positions_ledger")
_M8 = importlib.import_module(
    "apps.portfolio_holdings.migrations.0008_verified_zero_and_atomic_posting"
)
RAISE = _M6.RAISE


def _function(sql, name):
    """The text of one function as CREATE OR REPLACE (read from an earlier migration)."""
    match = re.search(
        rf"CREATE (?:OR REPLACE )?FUNCTION {name}\(.*?END \$\$;", sql, flags=re.S
    )
    assert match, name
    return match.group(0).replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


LEDGER_GUARD_OLD = _function(_M6.FORWARD, "portfolio_holdings_ledger_guard")
POST_BASELINE_OLD = _function(_M8.NEW_FUNCTIONS, "portfolio_holdings_post_baseline")

LEDGER_GUARD_NEW = _replace_once(
    _replace_once(
        LEDGER_GUARD_OLD,
        "    IF NEW.entry_type = 'REVERSAL' THEN\n",
        "    IF NEW.entry_type = 'EXECUTION' THEN\n"
        "        IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot s\n"
        "                        WHERE s.id = NEW.snapshot_id AND s.status = 'VERIFIED') THEN\n"
        "            RAISE EXCEPTION 'an execution posts on the current verified baseline' " + RAISE + ";\n"
        "        END IF;\n"
        "        IF NEW.supersedes_id IS NOT NULL THEN\n"
        "            SELECT * INTO o FROM portfolio_holdings_ledger_entry WHERE id = NEW.supersedes_id;\n"
        "            IF NOT FOUND OR o.entry_type NOT IN ('OPENING', 'EXECUTION')\n"
        "               OR o.position_id <> NEW.position_id OR o.client_id <> NEW.client_id\n"
        "               OR EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry r\n"
        "                           WHERE r.reverses_id = o.id) THEN\n"
        "                RAISE EXCEPTION 'an execution replaces the current, unreversed entry of its "
        "own position' " + RAISE + ";\n"
        "            END IF;\n"
        "        END IF;\n"
        "        IF EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry e\n"
        "                    WHERE e.position_id = NEW.position_id AND e.entry_type IN ('OPENING', 'EXECUTION')\n"
        "                      AND e.id IS DISTINCT FROM NEW.supersedes_id\n"
        "                      AND NOT e.closed\n"
        "                      AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry r\n"
        "                                       WHERE r.reverses_id = e.id)\n"
        "                      AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry x\n"
        "                                       WHERE x.supersedes_id = e.id)) THEN\n"
        "            RAISE EXCEPTION 'an execution must replace the current entry of its position' "
        + RAISE + ";\n"
        "        END IF;\n"
        "    END IF;\n"
        "    IF NEW.entry_type = 'REVERSAL' THEN\n",
    ),
    "        IF NOT FOUND OR o.entry_type <> 'OPENING' OR o.client_id <> NEW.client_id\n",
    "        IF NOT FOUND OR o.entry_type NOT IN ('OPENING', 'EXECUTION') OR o.closed\n"
    "           OR o.client_id <> NEW.client_id\n"
    "           OR EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry x WHERE x.supersedes_id = o.id)\n",
)

POST_BASELINE_NEW = _replace_once(
    _replace_once(
        POST_BASELINE_OLD,
        "        (client_id, product_id, identifier_kind, identifier_value, identifier_key, asset_class,\n"
        "         first_snapshot_id, created_at)\n"
        "    SELECT DISTINCT ON (l.product_id, l.identifier_kind, l.identifier_key)\n"
        "           s.client_id, l.product_id, l.identifier_kind,",
        "        (client_id, product_id, manual_product_name, manual_product_key, identifier_kind,\n"
        "         identifier_value, identifier_key, asset_class, first_snapshot_id, created_at)\n"
        "    SELECT DISTINCT ON (l.product_id, l.identifier_kind, l.identifier_key)\n"
        "           s.client_id, l.product_id, '', '', l.identifier_kind,",
    ),
    "         WHERE o.snapshot_id = s.supersedes_id AND o.entry_type = 'OPENING'\n"
    "           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry r WHERE r.reverses_id = o.id)\n",
    "         WHERE o.client_id = s.client_id AND o.entry_type IN ('OPENING', 'EXECUTION')\n"
    "           AND NOT o.closed\n"
    "           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry r WHERE r.reverses_id = o.id)\n"
    "           AND NOT EXISTS (SELECT 1 FROM portfolio_holdings_ledger_entry x WHERE x.supersedes_id = o.id)\n",
)

FORWARD = f"""
-- the earlier posting functions insert these tables without the new columns: give them DATABASE
-- defaults (Django drops its own defaults after a migration)
ALTER TABLE portfolio_holdings_ledger_entry ALTER COLUMN closed SET DEFAULT false;
ALTER TABLE portfolio_holdings_position
    ALTER COLUMN manual_product_name SET DEFAULT '',
    ALTER COLUMN manual_product_key SET DEFAULT '';

ALTER TABLE portfolio_holdings_position
    ADD CONSTRAINT pholdings_position_product_chk CHECK (
        (product_id IS NOT NULL AND manual_product_name = '' AND manual_product_key = '')
        OR (product_id IS NULL AND btrim(manual_product_name) <> ''
            AND manual_product_key = lower(btrim(manual_product_name))));

ALTER TABLE portfolio_holdings_ledger_entry
    DROP CONSTRAINT pholdings_ledger_type_chk,
    DROP CONSTRAINT pholdings_ledger_reversal_chk;
ALTER TABLE portfolio_holdings_ledger_entry
    ADD CONSTRAINT pholdings_ledger_type_chk
        CHECK (entry_type IN ('OPENING', 'REVERSAL', 'EXECUTION')),
    ADD CONSTRAINT pholdings_ledger_reversal_chk CHECK (
        (entry_type IN ('OPENING', 'EXECUTION') AND reverses_id IS NULL AND reversal_reason = '')
        OR (entry_type = 'REVERSAL' AND reverses_id IS NOT NULL AND btrim(reversal_reason) <> '')),
    ADD CONSTRAINT pholdings_ledger_execution_chk CHECK (
        (entry_type = 'EXECUTION' AND source_task_id IS NOT NULL)
        OR (entry_type <> 'EXECUTION' AND source_task_id IS NULL AND supersedes_id IS NULL
            AND NOT closed)),
    ADD CONSTRAINT pholdings_ledger_closed_chk CHECK (NOT closed OR value IS NULL);

{LEDGER_GUARD_NEW}

{POST_BASELINE_NEW}
"""

REVERSE = f"""
{LEDGER_GUARD_OLD}

{POST_BASELINE_OLD}

ALTER TABLE portfolio_holdings_ledger_entry
    DROP CONSTRAINT pholdings_ledger_closed_chk,
    DROP CONSTRAINT pholdings_ledger_execution_chk,
    DROP CONSTRAINT pholdings_ledger_reversal_chk,
    DROP CONSTRAINT pholdings_ledger_type_chk;
ALTER TABLE portfolio_holdings_ledger_entry
    ADD CONSTRAINT pholdings_ledger_type_chk CHECK (entry_type IN ('OPENING', 'REVERSAL')),
    ADD CONSTRAINT pholdings_ledger_reversal_chk CHECK (
        (entry_type = 'OPENING' AND reverses_id IS NULL AND reversal_reason = '')
        OR (entry_type = 'REVERSAL' AND reverses_id IS NOT NULL AND btrim(reversal_reason) <> ''));
ALTER TABLE portfolio_holdings_position DROP CONSTRAINT pholdings_position_product_chk;
ALTER TABLE portfolio_holdings_ledger_entry ALTER COLUMN closed DROP DEFAULT;
ALTER TABLE portfolio_holdings_position
    ALTER COLUMN manual_product_name DROP DEFAULT,
    ALTER COLUMN manual_product_key DROP DEFAULT;
"""


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any execution entry, closed entry or by-name position exists."""
    found = []
    entries = apps.get_model("portfolio_holdings", "LedgerEntry").objects.order_by()
    executions = entries.filter(entry_type="EXECUTION").count()
    if executions:
        found.append(f"{executions} execution ledger entry(ies)")
    manual = (
        apps.get_model("portfolio_holdings", "HoldingPosition")
        .objects.order_by()
        .filter(product__isnull=True)
        .count()
    )
    if manual:
        found.append(f"{manual} position(s) of a product entered by name")
    if found:
        raise RuntimeError(
            "portfolio_holdings 0009 cannot be reversed: " + ", ".join(found) + " exist, and "
            "reversing would destroy the executed holdings history. Nothing was changed. Fix "
            "forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_holdings", "0008_verified_zero_and_atomic_posting"),
    ]

    operations = [
        migrations.AlterField(
            model_name="holdingposition",
            name="product",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="portfolio_changes.investmentproduct",
            ),
        ),
        migrations.AddField(
            model_name="holdingposition",
            name="manual_product_name",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="holdingposition",
            name="manual_product_key",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="ledgerentry",
            name="supersedes",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="superseded_by",
                to="portfolio_holdings.ledgerentry",
            ),
        ),
        migrations.AddField(
            model_name="ledgerentry",
            name="closed",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="ledgerentry",
            name="source_task_id",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="ledgerentry",
            name="entry_type",
            field=models.CharField(
                choices=[("OPENING", "Opening"), ("REVERSAL", "Reversal"), ("EXECUTION", "Execution")],
                max_length=9,
            ),
        ),
        migrations.AddConstraint(
            model_name="holdingposition",
            constraint=models.UniqueConstraint(
                condition=models.Q(("product__isnull", True)),
                fields=("client", "manual_product_key", "identifier_kind", "identifier_key"),
                name="pholdings_position_manual_uniq",
            ),
        ),
        migrations.AddConstraint(
            model_name="ledgerentry",
            constraint=models.UniqueConstraint(
                condition=models.Q(("source_task_id__isnull", False)),
                fields=("source_task_id", "position"),
                name="pholdings_ledger_one_per_task_position",
            ),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
