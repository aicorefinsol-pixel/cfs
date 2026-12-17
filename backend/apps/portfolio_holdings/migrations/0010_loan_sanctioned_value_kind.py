"""Portfolio Package 3 follow-up (Nov 2026): a SANCTIONED loan amount is its own kind of value.

Until now a loan holding could only carry LOAN_OUTSTANDING, so a successful "Loan Sanctioned"
execution was posted as an outstanding balance - wrong: an outstanding amount is never derived from a
sanction. This migration adds the value kind LOAN_SANCTIONED (still a LIABILITY, never an investment):

  * the CHECK pholdings_ledger_kind_chk now allows LIABILITY entries of either loan kind;
  * the ledger guard is replaced (CREATE OR REPLACE, from its 0009 text plus asserted changes) so an
    execution entry replaces the current entry of ITS OWN value kind: one loan position can hold a
    sanctioned amount and an outstanding amount side by side, each with its own chain.

ADDITIVE; no row changes. Reverse restores the previous check and guard, but ONLY when no
LOAN_SANCTIONED ledger entry exists (data-based safeguard); otherwise it refuses before anything is
changed. It never reads a setting or a feature flag."""

import importlib

from django.db import migrations, models

_M9 = importlib.import_module("apps.portfolio_holdings.migrations.0009_execution_ledger_entries")
RAISE = _M9.RAISE


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


LEDGER_GUARD_OLD = _M9.LEDGER_GUARD_NEW
LEDGER_GUARD_NEW = _replace_once(
    _replace_once(
        LEDGER_GUARD_OLD,
        "               OR o.position_id <> NEW.position_id OR o.client_id <> NEW.client_id\n",
        "               OR o.position_id <> NEW.position_id OR o.client_id <> NEW.client_id\n"
        "               OR o.value_kind <> NEW.value_kind\n",
    ),
    "                      AND NOT e.closed\n",
    "                      AND NOT e.closed AND e.value_kind = NEW.value_kind\n",
)

FORWARD = f"""
ALTER TABLE portfolio_holdings_ledger_entry DROP CONSTRAINT pholdings_ledger_kind_chk;
ALTER TABLE portfolio_holdings_ledger_entry
    ADD CONSTRAINT pholdings_ledger_kind_chk CHECK (
        (asset_class = 'INVESTMENT' AND value_kind = 'CURRENT_VALUE')
        OR (asset_class = 'INSURANCE' AND value_kind = 'INSURANCE_COVER')
        OR (asset_class = 'LIABILITY' AND value_kind IN ('LOAN_OUTSTANDING', 'LOAN_SANCTIONED')));

{LEDGER_GUARD_NEW}
"""

REVERSE = f"""
{LEDGER_GUARD_OLD}

ALTER TABLE portfolio_holdings_ledger_entry DROP CONSTRAINT pholdings_ledger_kind_chk;
ALTER TABLE portfolio_holdings_ledger_entry
    ADD CONSTRAINT pholdings_ledger_kind_chk CHECK (
        (asset_class = 'INVESTMENT' AND value_kind = 'CURRENT_VALUE')
        OR (asset_class = 'INSURANCE' AND value_kind = 'INSURANCE_COVER')
        OR (asset_class = 'LIABILITY' AND value_kind = 'LOAN_OUTSTANDING'));
"""


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any sanctioned-loan ledger entry exists."""
    count = (
        apps.get_model("portfolio_holdings", "LedgerEntry")
        .objects.order_by()
        .filter(value_kind="LOAN_SANCTIONED")
        .count()
    )
    if count:
        raise RuntimeError(
            f"portfolio_holdings 0010 cannot be reversed: {count} sanctioned-loan ledger entry(ies) "
            "exist, and reversing would reject or mislabel them. Nothing was changed. Fix forward "
            "with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_holdings", "0009_execution_ledger_entries"),
    ]

    operations = [
        migrations.AlterField(
            model_name="ledgerentry",
            name="value_kind",
            field=models.CharField(
                choices=[
                    ("CURRENT_VALUE", "Current value"),
                    ("INSURANCE_COVER", "Insurance cover"),
                    ("LOAN_OUTSTANDING", "Loan outstanding"),
                    ("LOAN_SANCTIONED", "Loan sanctioned"),
                ],
                max_length=16,
            ),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
