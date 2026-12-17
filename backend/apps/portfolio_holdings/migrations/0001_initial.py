"""Portfolio holdings baseline, Phase 2A (Nov 2026): the snapshot-side tables.

ADDITIVE: eight new tables (pilot allow-list, import batch, baseline snapshot, line, lot, SIP
mandate line, evidence, event); no existing table, row, constraint or trigger is touched. The
model also defines the permissions approve_pilot_scope and resolve_baseline_escalations (granted
to the Admin group by accounts 0022).

Besides the table definitions this migration adds, as CHECK constraints (SQL here, not Django
constraints), the shape rules the database can know: status and kind sets, the status / actor /
digest consistency of a snapshot, verifier independence, identifier key = the value with outer
ASCII whitespace trimmed, UNITS only for FOLIO, lot lock-in state versus date, exactly one
evidence target, and so on. Partial UNIQUE indexes are model constraints. The integrity triggers
(per-operation actor and reason, state machine, immutability, append-only evidence and events,
the deferred completeness check, TRUNCATE guards) are in migration 0002.

Holdings positions, the holdings ledger, SIP mandate records and escalations are NOT created
here (later phases).

Reverse refuses (changing nothing) once any row exists in these tables, so snapshot history is
never lost."""


import apps.portfolio_holdings.fields
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

WS = r"E' \t\r\n\f\v'"  # the ASCII whitespace set btrim() is given (the same set the code uses)

CHECKS = rf"""
ALTER TABLE portfolio_holdings_pilot_client
    ADD CONSTRAINT pholdings_pilot_ref_chk CHECK (btrim(approval_ref) <> ''),
    ADD CONSTRAINT pholdings_pilot_status_chk CHECK (status IN ('ACTIVE', 'ENDED'));

ALTER TABLE portfolio_holdings_snapshot
    ADD CONSTRAINT pholdings_snapshot_status_chk
        CHECK (status IN ('DRAFT', 'PENDING', 'VERIFIED', 'REJECTED', 'WITHDRAWN', 'SUPERSEDED')),
    ADD CONSTRAINT pholdings_snapshot_kind_chk CHECK (
        (kind = 'INITIAL' AND supersedes_id IS NULL)
        OR (kind = 'REBASELINE' AND supersedes_id IS NOT NULL)),
    ADD CONSTRAINT pholdings_snapshot_number_chk CHECK (number >= 1 AND version >= 1),
    ADD CONSTRAINT pholdings_snapshot_reason_chk CHECK (btrim(last_reason) <> ''),
    ADD CONSTRAINT pholdings_snapshot_digest_chk CHECK (
        (content_digest = '' OR content_digest ~ '^[0-9a-f]{{64}}$')
        AND (verified_digest = '' OR verified_digest ~ '^[0-9a-f]{{64}}$')),
    ADD CONSTRAINT pholdings_snapshot_state_chk CHECK (
        (status = 'DRAFT' AND content_digest = '' AND verified_digest = ''
            AND submitted_by_id IS NULL AND submitted_at IS NULL
            AND verified_by_id IS NULL AND verified_at IS NULL)
        OR (status = 'PENDING' AND content_digest <> '' AND verified_digest = ''
            AND submitted_by_id IS NOT NULL AND submitted_at IS NOT NULL
            AND verified_by_id IS NULL AND verified_at IS NULL)
        OR (status IN ('VERIFIED', 'SUPERSEDED') AND content_digest <> ''
            AND verified_digest = content_digest
            AND submitted_by_id IS NOT NULL AND submitted_at IS NOT NULL
            AND verified_by_id IS NOT NULL AND verified_at IS NOT NULL)
        OR (status = 'REJECTED' AND content_digest <> ''
            AND submitted_by_id IS NOT NULL AND submitted_at IS NOT NULL
            AND verified_by_id IS NULL AND verified_at IS NULL)
        OR (status = 'WITHDRAWN' AND content_digest = '' AND verified_digest = ''
            AND submitted_by_id IS NULL AND verified_by_id IS NULL)),
    ADD CONSTRAINT pholdings_snapshot_independence_chk CHECK (
        verified_by_id IS NULL
        OR (verified_by_id <> created_by_id AND verified_by_id <> submitted_by_id));

ALTER TABLE portfolio_holdings_snapshot_line
    ADD CONSTRAINT pholdings_line_kind_chk
        CHECK (identifier_kind IN ('FOLIO', 'ACCOUNT', 'POLICY', 'LOAN')),
    ADD CONSTRAINT pholdings_line_basis_chk CHECK (holding_basis IN ('UNITS', 'DISPLAY_VALUE')),
    ADD CONSTRAINT pholdings_line_key_chk CHECK (
        btrim(identifier_value, {WS}) <> '' AND identifier_key = btrim(identifier_value, {WS})),
    ADD CONSTRAINT pholdings_line_value_chk CHECK (reported_value >= 0),
    ADD CONSTRAINT pholdings_line_units_chk CHECK (
        (holding_basis = 'UNITS' AND identifier_kind = 'FOLIO'
            AND total_units IS NOT NULL AND total_units > 0)
        OR (holding_basis = 'DISPLAY_VALUE' AND total_units IS NULL));

ALTER TABLE portfolio_holdings_snapshot_lot
    ADD CONSTRAINT pholdings_lot_no_chk CHECK (lot_no >= 1),
    ADD CONSTRAINT pholdings_lot_amount_chk CHECK (units > 0 AND value >= 0),
    ADD CONSTRAINT pholdings_lot_lock_in_chk CHECK (
        lock_in_state IN ('FREE_CONFIRMED', 'LOCKED_UNTIL', 'UNKNOWN')
        AND ((lock_in_state = 'LOCKED_UNTIL') = (lock_in_until IS NOT NULL)));

ALTER TABLE portfolio_holdings_snapshot_mandate
    ADD CONSTRAINT pholdings_mandate_ref_chk CHECK (
        btrim(mandate_reference, {WS}) <> ''
        AND reference_key = btrim(mandate_reference, {WS}) AND btrim(provider_key) <> ''),
    ADD CONSTRAINT pholdings_mandate_amount_chk CHECK (amount > 0),
    ADD CONSTRAINT pholdings_mandate_text_chk CHECK (
        btrim(frequency_code) <> '' AND btrim(source_status) <> ''),
    ADD CONSTRAINT pholdings_mandate_dates_chk CHECK (end_date IS NULL OR end_date > start_date);

ALTER TABLE portfolio_holdings_snapshot_evidence
    ADD CONSTRAINT pholdings_evidence_target_chk
        CHECK (num_nonnulls(snapshot_id, line_id, lot_id, mandate_line_id) = 1),
    ADD CONSTRAINT pholdings_evidence_kind_chk
        CHECK (kind IN ('STATEMENT', 'CUSTODIAN_RECORD', 'OTHER')),
    ADD CONSTRAINT pholdings_evidence_text_chk CHECK (btrim(reference) <> ''),
    ADD CONSTRAINT pholdings_evidence_version_chk
        CHECK (version >= 1 AND ((supersedes_id IS NULL) = (version = 1)));

ALTER TABLE portfolio_holdings_snapshot_event
    ADD CONSTRAINT pholdings_event_action_chk CHECK (action IN (
        'CREATED', 'REVISED', 'SUBMITTED', 'RETURNED', 'VERIFIED', 'REJECTED', 'WITHDRAWN',
        'SUPERSEDED')),
    ADD CONSTRAINT pholdings_event_status_chk CHECK (
        to_status IN ('DRAFT', 'PENDING', 'VERIFIED', 'REJECTED', 'WITHDRAWN', 'SUPERSEDED')),
    ADD CONSTRAINT pholdings_event_reason_chk CHECK (btrim(reason) <> '' AND version >= 1),
    ADD CONSTRAINT pholdings_event_digest_chk CHECK (
        content_digest = '' OR content_digest ~ '^[0-9a-f]{{64}}$');
"""

PROTECTED_TABLES = (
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
    """Reversing would drop these tables: refuse (changing nothing) while any of them has rows."""
    for name in PROTECTED_TABLES:
        if apps.get_model("portfolio_holdings", name).objects.exists():
            raise RuntimeError(
                "portfolio_holdings 0001 cannot be reversed: the snapshot tables hold data "
                f"({name}). Nothing was changed."
            )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('clients', '0008_one_terminal_decision_per_review'),
        ('portfolio_changes', '0002_integrity_triggers'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='BaselineImportBatch',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('file_digest', models.CharField(blank=True, default='', max_length=64)),
                ('source_note', models.CharField(blank=True, default='', max_length=300)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'portfolio_holdings_import_batch',
                'ordering': ['-id'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='BaselineSnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('number', models.PositiveIntegerField(default=1)),
                ('kind', models.CharField(choices=[('INITIAL', 'Initial baseline'), ('REBASELINE', 'Rebaseline')], max_length=10)),
                ('status', models.CharField(choices=[('DRAFT', 'Draft'), ('PENDING', 'Pending verification'), ('VERIFIED', 'Verified'), ('REJECTED', 'Rejected'), ('WITHDRAWN', 'Withdrawn'), ('SUPERSEDED', 'Superseded')], default='DRAFT', max_length=10)),
                ('source_as_of_date', models.DateField()),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('submitted_at', models.DateTimeField(blank=True, null=True)),
                ('verified_at', models.DateTimeField(blank=True, null=True)),
                ('content_digest', models.CharField(blank=True, default='', max_length=64)),
                ('verified_digest', models.CharField(blank=True, default='', max_length=64)),
                ('version', models.PositiveIntegerField(default=1)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('last_reason', models.TextField()),
                ('client', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='clients.client')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('import_batch', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='portfolio_holdings.baselineimportbatch')),
                ('submitted_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('supersedes', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='superseded_by', to='portfolio_holdings.baselinesnapshot')),
                ('updated_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('verified_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'portfolio_holdings_snapshot',
                'ordering': ['client', 'number'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='PilotClient',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('approval_ref', models.CharField(max_length=300)),
                ('approved_at', models.DateTimeField(auto_now_add=True)),
                ('status', models.CharField(choices=[('ACTIVE', 'Active'), ('ENDED', 'Ended')], default='ACTIVE', max_length=10)),
                ('approved_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('client', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='clients.client')),
            ],
            options={
                'db_table': 'portfolio_holdings_pilot_client',
                'ordering': ['id'],
                'permissions': [('approve_pilot_scope', 'Add or end a client in the portfolio baseline pilot (Admin; never the Boss)'), ('resolve_baseline_escalations', 'Acknowledge or manually resolve a baseline escalation (Admin; never the Boss)')],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='SnapshotEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('version', models.PositiveIntegerField()),
                ('action', models.CharField(choices=[('CREATED', 'Created'), ('REVISED', 'Revised'), ('SUBMITTED', 'Submitted for verification'), ('RETURNED', 'Returned to draft'), ('VERIFIED', 'Verified'), ('REJECTED', 'Rejected'), ('WITHDRAWN', 'Withdrawn'), ('SUPERSEDED', 'Superseded')], max_length=10)),
                ('from_status', models.CharField(blank=True, default='', max_length=10)),
                ('to_status', models.CharField(max_length=10)),
                ('reason', models.TextField()),
                ('content_digest', models.CharField(blank=True, default='', max_length=64)),
                ('created_at', models.DateTimeField()),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('snapshot', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='portfolio_holdings.baselinesnapshot')),
            ],
            options={
                'db_table': 'portfolio_holdings_snapshot_event',
                'ordering': ['snapshot', 'version'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='SnapshotLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('identifier_kind', models.CharField(choices=[('FOLIO', 'Folio'), ('ACCOUNT', 'Account'), ('POLICY', 'Policy'), ('LOAN', 'Loan')], max_length=10)),
                ('identifier_value', models.CharField(max_length=120)),
                ('identifier_key', models.CharField(max_length=120)),
                ('holding_basis', models.CharField(choices=[('UNITS', 'Units'), ('DISPLAY_VALUE', 'Display value only')], max_length=13)),
                ('reported_value', apps.portfolio_holdings.fields.ExactDecimalField(decimal_places=2, max_digits=18)),
                ('total_units', apps.portfolio_holdings.fields.ExactDecimalField(blank=True, decimal_places=4, max_digits=20, null=True)),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='portfolio_changes.investmentproduct')),
                ('snapshot', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lines', to='portfolio_holdings.baselinesnapshot')),
            ],
            options={
                'db_table': 'portfolio_holdings_snapshot_line',
                'ordering': ['snapshot', 'id'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='SnapshotLineLot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('lot_no', models.PositiveSmallIntegerField()),
                ('units', apps.portfolio_holdings.fields.ExactDecimalField(decimal_places=4, max_digits=20)),
                ('value', apps.portfolio_holdings.fields.ExactDecimalField(decimal_places=2, max_digits=18)),
                ('acquired_on', models.DateField()),
                ('lock_in_state', models.CharField(choices=[('FREE_CONFIRMED', 'Free (confirmed by evidence)'), ('LOCKED_UNTIL', 'Locked until a date'), ('UNKNOWN', 'Unknown')], max_length=14)),
                ('lock_in_until', models.DateField(blank=True, null=True)),
                ('line', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='lots', to='portfolio_holdings.snapshotline')),
            ],
            options={
                'db_table': 'portfolio_holdings_snapshot_lot',
                'ordering': ['line', 'lot_no'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='SnapshotMandateLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('provider_key', models.CharField(max_length=200)),
                ('mandate_reference', models.CharField(max_length=120)),
                ('reference_key', models.CharField(max_length=120)),
                ('amount', apps.portfolio_holdings.fields.ExactDecimalField(decimal_places=2, max_digits=18)),
                ('frequency_code', models.CharField(max_length=40)),
                ('frequency_label', models.CharField(blank=True, default='', max_length=80)),
                ('start_date', models.DateField()),
                ('end_date', models.DateField(blank=True, null=True)),
                ('source_status', models.CharField(max_length=80)),
                ('active_as_of_asserted', models.BooleanField(default=False)),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='portfolio_changes.investmentproduct')),
                ('snapshot', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='mandate_lines', to='portfolio_holdings.baselinesnapshot')),
            ],
            options={
                'db_table': 'portfolio_holdings_snapshot_mandate',
                'ordering': ['snapshot', 'id'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='SnapshotEvidence',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('STATEMENT', 'Statement'), ('CUSTODIAN_RECORD', 'Custodian record'), ('OTHER', 'Other')], max_length=16)),
                ('reference', models.CharField(max_length=300)),
                ('version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('snapshot', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='evidence', to='portfolio_holdings.baselinesnapshot')),
                ('supersedes', models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='superseded_by', to='portfolio_holdings.snapshotevidence')),
                ('line', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='evidence', to='portfolio_holdings.snapshotline')),
                ('lot', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='evidence', to='portfolio_holdings.snapshotlinelot')),
                ('mandate_line', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='evidence', to='portfolio_holdings.snapshotmandateline')),
            ],
            options={
                'db_table': 'portfolio_holdings_snapshot_evidence',
                'ordering': ['id'],
                'default_permissions': (),
            },
        ),
        migrations.AddConstraint(
            model_name='baselinesnapshot',
            constraint=models.UniqueConstraint(fields=('client', 'number'), name='pholdings_snapshot_client_number_uniq'),
        ),
        migrations.AddConstraint(
            model_name='baselinesnapshot',
            constraint=models.UniqueConstraint(condition=models.Q(('status__in', ['DRAFT', 'PENDING'])), fields=('client',), name='pholdings_snapshot_one_open'),
        ),
        migrations.AddConstraint(
            model_name='baselinesnapshot',
            constraint=models.UniqueConstraint(condition=models.Q(('status', 'VERIFIED')), fields=('client',), name='pholdings_snapshot_one_verified'),
        ),
        migrations.AddConstraint(
            model_name='snapshotevent',
            constraint=models.UniqueConstraint(fields=('snapshot', 'version'), name='pholdings_event_version_uniq'),
        ),
        migrations.AddConstraint(
            model_name='snapshotline',
            constraint=models.UniqueConstraint(fields=('snapshot', 'product', 'identifier_kind', 'identifier_key'), name='pholdings_line_identity_uniq'),
        ),
        migrations.AddConstraint(
            model_name='snapshotlinelot',
            constraint=models.UniqueConstraint(fields=('line', 'lot_no'), name='pholdings_lot_no_uniq'),
        ),
        migrations.AddConstraint(
            model_name='snapshotmandateline',
            constraint=models.UniqueConstraint(fields=('snapshot', 'provider_key', 'reference_key'), name='pholdings_mandate_ref_uniq'),
        ),
        migrations.RunSQL(CHECKS, migrations.RunSQL.noop),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
