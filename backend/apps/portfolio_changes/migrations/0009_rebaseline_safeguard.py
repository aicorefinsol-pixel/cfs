"""Portfolio Package 3 (Nov 2026): the Rebaseline / Operations safeguard.

  portfolio_changes_line.baseline_snapshot_id   the verified baseline a section was submitted against.
                                                Accept All refuses when a rebaseline replaced it.
  portfolio_holdings_post_baseline()            (CREATE OR REPLACE, from its 0009 text plus an asserted
                                                addition) a REBASELINE takes the client-level advisory
                                                lock (the one Accept All and every execution take) and
                                                is REFUSED while any Operations task of the client is not
                                                yet EXECUTED. An executed task whose independent review is
                                                still pending does not block it: execution and review
                                                are separate states.

The function lives in this (portfolio_changes) migration because it reads the task table, which
exists only from 0005 on. No table, trigger or row changes.

Reverse restores the previous function and drops the column, but ONLY when no section has a recorded
baseline (data-based safeguard); otherwise it refuses before anything is changed. It never reads a
setting or a feature flag."""

import importlib

from django.db import migrations, models


_H9 = importlib.import_module("apps.portfolio_holdings.migrations.0009_execution_ledger_entries")
RAISE = _H9.RAISE


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


POST_BASELINE_OLD = _H9.POST_BASELINE_NEW
POST_BASELINE_NEW = _replace_once(
    POST_BASELINE_OLD,
    "    IF s.kind = 'REBASELINE' THEN\n        -- the new baseline replaces the old one",
    "    IF s.kind = 'REBASELINE' THEN\n"
    "        PERFORM pg_advisory_xact_lock(hashtextextended('pholdings_client:' || s.client_id::text, 0));\n"
    "        IF EXISTS (SELECT 1 FROM portfolio_changes_task t\n"
    "                    WHERE t.client_id = s.client_id AND t.status <> 'EXECUTED') THEN\n"
    "            RAISE EXCEPTION 'a rebaseline waits until the Operations tasks of this client have been "
    "executed' " + RAISE + ";\n"
    "        END IF;\n"
    "    END IF;\n"
    "    IF s.kind = 'REBASELINE' THEN\n        -- the new baseline replaces the old one",
)
FORWARD_STATEMENTS = [POST_BASELINE_NEW]
REVERSE_STATEMENTS = [POST_BASELINE_OLD]
FORWARD = POST_BASELINE_NEW  # the text the precheck compares the function with


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any section records the baseline it was submitted against."""
    count = (
        apps.get_model("portfolio_changes", "ProductChangeLine")
        .objects.order_by()
        .filter(baseline_snapshot_id__isnull=False)
        .count()
    )
    if count:
        raise RuntimeError(
            f"portfolio_changes 0009 cannot be reversed: {count} section(s) record the baseline they "
            "were submitted against. Nothing was changed. Fix forward with a new migration, or "
            "restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0008_redemption_and_sip_stop_actions"),
    ]

    operations = [
        migrations.AddField(
            model_name="productchangeline",
            name="baseline_snapshot_id",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
