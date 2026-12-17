"""Portfolio Package 2 (Nov 2026): product-level verified holdings - positions, the opening ledger and
the posting record. The owner's model is deliberately simple: a product, an OPTIONAL amount, its verified
status and its source baseline; no units, no holding lots, no per-lot entries.

  portfolio_holdings_position       one per (client, product, identifier kind, identifier key) -
                                    Package 1's natural identity, nothing new.
  portfolio_holdings_ledger_entry   the APPEND-ONLY ledger: one OPENING entry per position and baseline
                                    (amount NULL when the source gave none - never zero) and REVERSAL
                                    entries (a rebaseline cancelling exactly one opening entry of the
                                    baseline it replaces).
  portfolio_holdings_posting        one row per posted baseline (the duplicate-posting guard).

ADDITIVE, with one deliberate Package 1 adaptation: portfolio_holdings_snapshot_line.reported_value
becomes NULLABLE (the amount is optional now). Every Package 1 row keeps its value; that column was the
only structure that forced an amount. The lot and unit structures of Package 1 are kept as dormant
legacy data and are neither required nor posted. A CHECK allows a missing amount only on a
DISPLAY_VALUE line.

Nobody writes the new tables directly. Migration 0008 installs the trigger that posts a baseline in the
same transaction as its verification; the guards below refuse any statement made outside a trigger
(pg_trigger_depth() < 2), every UPDATE and every DELETE, and TRUNCATE.

Precision. Ledger values are plain NUMERIC (no scale) with a CHECK that the value equals its rounded form
(2 decimals): a raw SQL literal with more decimals is REFUSED, never silently rounded.

Reverse: drops the guards and the three tables ONLY when all are empty and no snapshot line has a missing
amount (data-based safeguard); otherwise it refuses before anything is changed. It never reads a setting
or a feature flag.
"""

import apps.portfolio_holdings.fields
import django.db.models.deletion
from django.db import migrations, models

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"
WS = r"E' \t\r\n\f\v'"  # the ASCII whitespace set btrim() is given (the same set Package 1 uses)

FORWARD = rf"""
ALTER TABLE portfolio_holdings_position
    ADD CONSTRAINT pholdings_position_kind_chk
        CHECK (identifier_kind IN ('FOLIO', 'ACCOUNT', 'POLICY', 'LOAN')),
    ADD CONSTRAINT pholdings_position_class_chk CHECK (
        (identifier_kind = 'LOAN' AND asset_class = 'LIABILITY')
        OR (identifier_kind = 'POLICY' AND asset_class = 'INSURANCE')
        OR (identifier_kind IN ('FOLIO', 'ACCOUNT') AND asset_class = 'INVESTMENT')),
    ADD CONSTRAINT pholdings_position_key_chk CHECK (
        btrim(identifier_value, {WS}) <> '' AND identifier_key = btrim(identifier_value, {WS}));

ALTER TABLE portfolio_holdings_snapshot_line
    ADD CONSTRAINT pholdings_line_missing_amount_chk CHECK (
        reported_value IS NOT NULL OR holding_basis = 'DISPLAY_VALUE');

ALTER TABLE portfolio_holdings_ledger_entry
    ADD CONSTRAINT pholdings_ledger_type_chk CHECK (entry_type IN ('OPENING', 'REVERSAL')),
    ADD CONSTRAINT pholdings_ledger_reversal_chk CHECK (
        (entry_type = 'OPENING' AND reverses_id IS NULL AND reversal_reason = '')
        OR (entry_type = 'REVERSAL' AND reverses_id IS NOT NULL AND btrim(reversal_reason) <> '')),
    ADD CONSTRAINT pholdings_ledger_kind_chk CHECK (
        (asset_class = 'INVESTMENT' AND value_kind = 'CURRENT_VALUE')
        OR (asset_class = 'INSURANCE' AND value_kind = 'INSURANCE_COVER')
        OR (asset_class = 'LIABILITY' AND value_kind = 'LOAN_OUTSTANDING')),
    ADD CONSTRAINT pholdings_ledger_amount_chk CHECK (
        value IS NULL OR (value >= 0 AND value = round(value, 2) AND value < 10000000000000000)),
    ADD CONSTRAINT pholdings_ledger_provenance_chk
        CHECK (provenance IN ('COMPLETE', 'INCOMPLETE_HISTORICAL')),
    ADD CONSTRAINT pholdings_ledger_evidence_chk CHECK (jsonb_typeof(evidence) = 'array');

ALTER TABLE portfolio_holdings_posting
    ADD CONSTRAINT pholdings_posting_provenance_chk
        CHECK (provenance IN ('COMPLETE', 'INCOMPLETE_HISTORICAL'));

CREATE FUNCTION portfolio_holdings_ledger_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    o portfolio_holdings_ledger_entry%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'portfolio_holdings_ledger_entry rows are append-only' {RAISE};
    END IF;
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'ledger entries are written only by the baseline posting' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_position p
                    WHERE p.id = NEW.position_id AND p.client_id = NEW.client_id
                      AND p.asset_class = NEW.asset_class) THEN
        RAISE EXCEPTION 'an entry belongs to the position of its own client and asset class' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_snapshot s
                    WHERE s.id = NEW.snapshot_id AND s.client_id = NEW.client_id
                      AND s.status IN ('VERIFIED', 'SUPERSEDED')) THEN
        RAISE EXCEPTION 'an entry comes from a verified baseline of the same client' {RAISE};
    END IF;
    IF NEW.entry_type = 'REVERSAL' THEN
        SELECT * INTO o FROM portfolio_holdings_ledger_entry WHERE id = NEW.reverses_id;
        IF NOT FOUND OR o.entry_type <> 'OPENING' OR o.client_id <> NEW.client_id
           OR o.position_id <> NEW.position_id
           OR o.value IS DISTINCT FROM NEW.value
           OR o.value_kind <> NEW.value_kind THEN
            RAISE EXCEPTION 'a reversal cancels exactly one opening entry, amount for amount' {RAISE};
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER portfolio_holdings_ledger_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_ledger_entry FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_ledger_guard();
CREATE TRIGGER portfolio_holdings_position_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_position FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_append_only_from_trigger();
CREATE TRIGGER portfolio_holdings_posting_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_posting FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_append_only_from_trigger();

CREATE TRIGGER portfolio_holdings_ledger_entry_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_ledger_entry FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();
CREATE TRIGGER portfolio_holdings_position_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_position FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();
CREATE TRIGGER portfolio_holdings_posting_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_posting FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();
"""

REVERSE = """
DROP TRIGGER portfolio_holdings_posting_no_truncate ON portfolio_holdings_posting;
DROP TRIGGER portfolio_holdings_position_no_truncate ON portfolio_holdings_position;
DROP TRIGGER portfolio_holdings_ledger_entry_no_truncate ON portfolio_holdings_ledger_entry;
DROP TRIGGER portfolio_holdings_posting_guard ON portfolio_holdings_posting;
DROP TRIGGER portfolio_holdings_position_guard ON portfolio_holdings_position;
DROP TRIGGER portfolio_holdings_ledger_guard ON portfolio_holdings_ledger_entry;
DROP FUNCTION portfolio_holdings_ledger_guard();
ALTER TABLE portfolio_holdings_snapshot_line DROP CONSTRAINT pholdings_line_missing_amount_chk;
"""


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any position, ledger entry or posting record, or any amount-less line, exists."""
    found = []
    for model_name, label in (
        ("LedgerEntry", "ledger entry(ies)"),
        ("HoldingsPosting", "baseline posting(s)"),
        ("HoldingPosition", "position(s)"),
    ):
        count = apps.get_model("portfolio_holdings", model_name).objects.order_by().count()
        if count:
            found.append(f"{count} {label}")
    missing = (
        apps.get_model("portfolio_holdings", "SnapshotLine")
        .objects.order_by()
        .filter(reported_value__isnull=True)
        .count()
    )
    if missing:
        found.append(f"{missing} baseline line(s) without an amount")
    if found:
        raise RuntimeError(
            "portfolio_holdings 0006 cannot be reversed: " + ", ".join(found) + " exist, and "
            "reversing would destroy the verified holdings and the append-only ledger. Nothing "
            "was changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0008_one_terminal_decision_per_review"),
        ("portfolio_changes", "0004_product_category_active_guard"),
        ("portfolio_holdings", "0005_authorship_independence_mandate_ownership"),
    ]

    operations = [
        migrations.CreateModel(
            name="HoldingPosition",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("identifier_kind", models.CharField(choices=[("FOLIO", "Folio"), ("ACCOUNT", "Account"), ("POLICY", "Policy"), ("LOAN", "Loan")], max_length=10)),
                ("identifier_value", models.CharField(max_length=120)),
                ("identifier_key", models.CharField(max_length=120)),
                ("asset_class", models.CharField(choices=[("INVESTMENT", "Investment"), ("INSURANCE", "Insurance"), ("LIABILITY", "Liability")], max_length=10)),
                ("first_snapshot_id", models.BigIntegerField()),
                ("created_at", models.DateTimeField()),
                ("client", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="clients.client")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="portfolio_changes.investmentproduct")),
            ],
            options={"db_table": "portfolio_holdings_position", "ordering": ["id"], "default_permissions": ()},
        ),
        migrations.CreateModel(
            name="HoldingsPosting",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("declared_zero", models.BooleanField()),
                ("entry_count", models.PositiveIntegerField()),
                ("provenance", models.CharField(choices=[("COMPLETE", "Complete"), ("INCOMPLETE_HISTORICAL", "Incomplete (historical)")], max_length=22)),
                ("posted_at", models.DateTimeField()),
                ("client", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="clients.client")),
                ("snapshot", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="posting", to="portfolio_holdings.baselinesnapshot")),
            ],
            options={"db_table": "portfolio_holdings_posting", "ordering": ["id"], "default_permissions": ()},
        ),
        migrations.CreateModel(
            name="LedgerEntry",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("entry_type", models.CharField(choices=[("OPENING", "Opening"), ("REVERSAL", "Reversal")], max_length=8)),
                ("reversal_reason", models.CharField(blank=True, default="", max_length=30)),
                ("asset_class", models.CharField(choices=[("INVESTMENT", "Investment"), ("INSURANCE", "Insurance"), ("LIABILITY", "Liability")], max_length=10)),
                ("value_kind", models.CharField(choices=[("CURRENT_VALUE", "Current value"), ("INSURANCE_COVER", "Insurance cover"), ("LOAN_OUTSTANDING", "Loan outstanding")], max_length=16)),
                ("value", apps.portfolio_holdings.fields.UncappedExactDecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ("provenance", models.CharField(choices=[("COMPLETE", "Complete"), ("INCOMPLETE_HISTORICAL", "Incomplete (historical)")], max_length=22)),
                ("evidence", models.JSONField(default=list)),
                ("created_at", models.DateTimeField()),
                ("client", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="clients.client")),
                ("position", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="ledger_entries", to="portfolio_holdings.holdingposition")),
                ("reverses", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reversed_by", to="portfolio_holdings.ledgerentry")),
                ("snapshot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="ledger_entries", to="portfolio_holdings.baselinesnapshot")),
            ],
            options={"db_table": "portfolio_holdings_ledger_entry", "ordering": ["id"], "default_permissions": ()},
        ),
        migrations.AddConstraint(
            model_name="holdingposition",
            constraint=models.UniqueConstraint(fields=("client", "product", "identifier_kind", "identifier_key"), name="pholdings_position_identity_uniq"),
        ),
        migrations.AddConstraint(
            model_name="ledgerentry",
            constraint=models.UniqueConstraint(condition=models.Q(("entry_type", "OPENING")), fields=("snapshot", "position"), name="pholdings_ledger_one_opening_per_position"),
        ),
        migrations.AlterField(
            model_name="snapshotline",
            name="reported_value",
            field=apps.portfolio_holdings.fields.ExactDecimalField(blank=True, decimal_places=2, max_digits=18, null=True),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
