"""Portfolio Package 2 (Nov 2026): the SIP Mandate Master and its append-only movements. ADDITIVE: two
new tables, their CHECK constraints and database guards.

  portfolio_holdings_sip_mandate   one identity per provider/reference. It points at Package 1's
                                   permanent ownership record (MandateReferenceOwner, one-to-one) - it is
                                   NOT a second ownership registry.
  portfolio_holdings_sip_movement  append-only: the OPENING taken from a verified baseline's mandate line
                                   (monthly contribution and the provider-supplied details, exactly as
                                   recorded) and, when a rebaseline replaces it, a CLOSED_BY_REBASELINE.

SIP separation. A SIP movement has no key to the holdings ledger and the ledger has none to a mandate; a
contribution amount is never a holding value. Nobody writes these tables directly: migration 0008's
posting trigger does, in the same transaction as the baseline verification. The guards refuse any
statement made outside a trigger, every UPDATE and DELETE, and TRUNCATE.

Reverse: drops the guards and the two tables, but ONLY when both are empty (data-based safeguard);
otherwise it refuses before anything is changed. It never reads a setting or a feature flag.
"""

import apps.portfolio_holdings.fields
import django.db.models.deletion
from django.db import migrations, models

RAISE = "USING ERRCODE = 'integrity_constraint_violation'"
WS = r"E' \t\r\n\f\v'"

FORWARD = rf"""
ALTER TABLE portfolio_holdings_sip_mandate
    ADD CONSTRAINT pholdings_sipm_key_chk CHECK (
        btrim(provider_key) <> '' AND btrim(mandate_reference, {WS}) <> ''
        AND reference_key = btrim(mandate_reference, {WS}));

ALTER TABLE portfolio_holdings_sip_movement
    ADD CONSTRAINT pholdings_sipmv_type_chk
        CHECK (movement_type IN ('OPENING', 'CLOSED_BY_REBASELINE')),
    ADD CONSTRAINT pholdings_sipmv_shape_chk CHECK (
        (movement_type = 'OPENING' AND amount IS NOT NULL AND amount > 0
            AND source_mandate_line_id IS NOT NULL AND btrim(frequency_code) <> ''
            AND start_date IS NOT NULL AND btrim(source_status) <> '')
        OR (movement_type = 'CLOSED_BY_REBASELINE' AND amount IS NULL
            AND source_mandate_line_id IS NULL)),
    ADD CONSTRAINT pholdings_sipmv_amount_chk CHECK (
        amount IS NULL OR (amount = round(amount, 2) AND amount < 10000000000000000)),
    ADD CONSTRAINT pholdings_sipmv_dates_chk CHECK (
        end_date IS NULL OR start_date IS NULL OR end_date > start_date);

CREATE FUNCTION portfolio_holdings_sip_movement_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'portfolio_holdings_sip_movement rows are append-only' {RAISE};
    END IF;
    IF pg_trigger_depth() < 2 THEN
        RAISE EXCEPTION 'SIP movements are written only by the baseline posting' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_sip_mandate m
                     JOIN portfolio_holdings_snapshot s ON s.id = NEW.snapshot_id
                    WHERE m.id = NEW.mandate_id AND s.client_id = m.client_id
                      AND s.status IN ('VERIFIED', 'SUPERSEDED')) THEN
        RAISE EXCEPTION 'a SIP movement comes from a verified baseline of the mandate''s client' {RAISE};
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER portfolio_holdings_sip_movement_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_sip_movement FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_sip_movement_guard();
CREATE TRIGGER portfolio_holdings_sip_mandate_guard BEFORE INSERT OR UPDATE OR DELETE
    ON portfolio_holdings_sip_mandate FOR EACH ROW
    EXECUTE FUNCTION portfolio_holdings_append_only_from_trigger();
CREATE TRIGGER portfolio_holdings_sip_movement_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_sip_movement FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();
CREATE TRIGGER portfolio_holdings_sip_mandate_no_truncate BEFORE TRUNCATE
    ON portfolio_holdings_sip_mandate FOR EACH STATEMENT
    EXECUTE FUNCTION portfolio_holdings_no_truncate();
"""

REVERSE = """
DROP TRIGGER portfolio_holdings_sip_mandate_no_truncate ON portfolio_holdings_sip_mandate;
DROP TRIGGER portfolio_holdings_sip_movement_no_truncate ON portfolio_holdings_sip_movement;
DROP TRIGGER portfolio_holdings_sip_mandate_guard ON portfolio_holdings_sip_mandate;
DROP TRIGGER portfolio_holdings_sip_movement_guard ON portfolio_holdings_sip_movement;
DROP FUNCTION portfolio_holdings_sip_movement_guard();
"""


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any SIP mandate or movement record exists."""
    found = []
    for model_name, label in (
        ("SipMandateMovement", "SIP movement(s)"),
        ("SipMandate", "SIP mandate(s)"),
    ):
        count = apps.get_model("portfolio_holdings", model_name).objects.order_by().count()
        if count:
            found.append(f"{count} {label}")
    if found:
        raise RuntimeError(
            "portfolio_holdings 0007 cannot be reversed: " + ", ".join(found) + " exist, and "
            "reversing would destroy the SIP mandate master and its movement history. Nothing "
            "was changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_holdings", "0006_positions_ledger"),
    ]

    operations = [
        migrations.CreateModel(
            name="SipMandate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("provider_key", models.CharField(max_length=200)),
                ("reference_key", models.CharField(max_length=120)),
                ("mandate_reference", models.CharField(max_length=120)),
                ("first_snapshot_id", models.BigIntegerField()),
                ("created_at", models.DateTimeField()),
                ("client", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="clients.client")),
                ("owner", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name="sip_mandate", to="portfolio_holdings.mandatereferenceowner")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="portfolio_changes.investmentproduct")),
            ],
            options={"db_table": "portfolio_holdings_sip_mandate", "ordering": ["id"], "default_permissions": ()},
        ),
        migrations.CreateModel(
            name="SipMandateMovement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("movement_type", models.CharField(choices=[("OPENING", "Opening (from a verified baseline)"), ("CLOSED_BY_REBASELINE", "Closed by a rebaseline")], max_length=24)),
                ("amount", apps.portfolio_holdings.fields.UncappedExactDecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ("frequency_code", models.CharField(blank=True, default="", max_length=40)),
                ("frequency_label", models.CharField(blank=True, default="", max_length=80)),
                ("start_date", models.DateField(blank=True, null=True)),
                ("end_date", models.DateField(blank=True, null=True)),
                ("source_status", models.CharField(blank=True, default="", max_length=80)),
                ("created_at", models.DateTimeField()),
                ("mandate", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="movements", to="portfolio_holdings.sipmandate")),
                ("snapshot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to="portfolio_holdings.baselinesnapshot")),
                ("source_mandate_line", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="portfolio_holdings.snapshotmandateline")),
            ],
            options={"db_table": "portfolio_holdings_sip_movement", "ordering": ["id"], "default_permissions": ()},
        ),
        migrations.AddConstraint(
            model_name="sipmandatemovement",
            constraint=models.UniqueConstraint(fields=("mandate", "snapshot", "movement_type"), name="pholdings_sip_movement_once_per_baseline"),
        ),
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
