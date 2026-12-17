"""Redemption management (2 Nov 2026): requests, externally executed redemptions and their
append-only event history. ADDITIVE: four new tables, no existing table or row is touched.

Besides the table definitions this migration adds, as CHECK constraints (they cannot be expressed
as Django constraints), the execution-reference rule - ASCII allowlist, single spaces, 1-60
characters, `reference_key` = lower(reference) - and the minimum length of an exception reason.
The integrity triggers (append-only events, frozen identity columns, allowed transitions,
write-once approved amount, reservation limit) are in migration 0002.
Reverse refuses (changing nothing) once any redemption request exists, so history is never lost.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


REFERENCE_REGEX = "^[A-Za-z0-9./_:#-]+( [A-Za-z0-9./_:#-]+)*$"
CHECKS = """
ALTER TABLE redemptions_execution
    ADD CONSTRAINT redemptions_exec_reference_chk
        CHECK (reference ~ '__REGEX__' AND char_length(reference) BETWEEN 1 AND 60),
    ADD CONSTRAINT redemptions_exec_key_chk CHECK (reference_key = lower(reference));
ALTER TABLE redemptions_request_event
    ADD CONSTRAINT redemptions_reqev_exception_reason_chk
        CHECK (exception_kind = '' OR char_length(btrim(exception_reason)) >= 10);
ALTER TABLE redemptions_execution_event
    ADD CONSTRAINT redemptions_exev_exception_reason_chk
        CHECK (exception_kind = '' OR char_length(btrim(exception_reason)) >= 10);
""".replace("__REGEX__", REFERENCE_REGEX)
CHECKS_REVERSE = """
ALTER TABLE redemptions_execution_event DROP CONSTRAINT redemptions_exev_exception_reason_chk;
ALTER TABLE redemptions_request_event DROP CONSTRAINT redemptions_reqev_exception_reason_chk;
ALTER TABLE redemptions_execution DROP CONSTRAINT redemptions_exec_key_chk;
ALTER TABLE redemptions_execution DROP CONSTRAINT redemptions_exec_reference_chk;
"""


def refuse_reverse_with_data(apps, schema_editor):
    Request = apps.get_model("redemptions", "RedemptionRequest")
    if Request.objects.exists():
        raise RuntimeError(
            "redemptions 0001 cannot be reversed: redemption requests exist. Nothing was "
            "changed. Disable the module and fix forward, or restore a backup."
        )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        # Minimal on purpose: only what the foreign keys need (all exist since the 0001 migrations).
        ("clients", "0001_initial"),
        ("crm", "0001_initial"),
        ("org", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='RedemptionExecution',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('amount', models.DecimalField(decimal_places=2, max_digits=18)),
                ('execution_date', models.DateField()),
                ('reference', models.CharField(max_length=60)),
                ('reference_key', models.CharField(max_length=60)),
                ('evidence_note', models.CharField(blank=True, default='', max_length=300)),
                ('status', models.CharField(choices=[('RECORDED', 'Recorded, awaiting verification'), ('VERIFIED', 'Verified'), ('REJECTED', 'Rejected'), ('VOIDED', 'Voided after verification')], default='RECORDED', max_length=10)),
                ('submitted_at', models.DateTimeField(auto_now_add=True)),
                ('verified_at', models.DateTimeField(blank=True, null=True)),
                ('decision_note', models.TextField(blank=True, default='')),
                ('decision_ref', models.CharField(blank=True, default='', max_length=300)),
                ('voided_at', models.DateTimeField(blank=True, null=True)),
                ('void_reason', models.TextField(blank=True, default='')),
                ('version', models.PositiveIntegerField(default=1)),
                ('submitted_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('verified_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('voided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'redemptions_execution',
                'ordering': ['execution_date', 'id'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='RedemptionRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('source', models.CharField(choices=[('RM_REQUEST', 'Requested by the relationship manager'), ('OPS_ON_BEHALF', 'Recorded by Operations for the client'), ('OPS_RECORDED_EXECUTED', 'Already executed externally (prior authorization)')], max_length=24)),
                ('requested_amount', models.DecimalField(decimal_places=2, max_digits=18)),
                ('approved_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=18, null=True)),
                ('request_date', models.DateField()),
                ('note', models.CharField(blank=True, default='', max_length=300)),
                ('prior_auth_ref', models.CharField(blank=True, default='', max_length=300)),
                ('prior_auth_date', models.DateField(blank=True, null=True)),
                ('status', models.CharField(choices=[('SUBMITTED', 'Awaiting approval'), ('RETURNED', 'Returned for correction'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected'), ('CANCELLED', 'Cancelled'), ('CLOSED', 'Closed')], default='SUBMITTED', max_length=10)),
                ('initiated_at', models.DateTimeField(auto_now_add=True)),
                ('decided_at', models.DateTimeField(blank=True, null=True)),
                ('decision_note', models.TextField(blank=True, default='')),
                ('decision_ref', models.CharField(blank=True, default='', max_length=300)),
                ('closed_at', models.DateTimeField(blank=True, null=True)),
                ('close_reason', models.TextField(blank=True, default='')),
                ('version', models.PositiveIntegerField(default=1)),
                ('client', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='redemption_requests', to='clients.client')),
                ('closed_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('decided_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('initiated_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('product_category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.productcategory')),
                ('rm', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='org.employee')),
                ('rm_assignment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='clients.clientassignment')),
            ],
            options={
                'db_table': 'redemptions_request',
                'ordering': ['-initiated_at', '-id'],
                'default_permissions': (),
            },
        ),
        migrations.CreateModel(
            name='RedemptionExecutionEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(max_length=40)),
                ('from_status', models.CharField(blank=True, default='', max_length=10)),
                ('to_status', models.CharField(blank=True, default='', max_length=10)),
                ('reason', models.TextField(blank=True, default='')),
                ('reference', models.CharField(blank=True, default='', max_length=300)),
                ('snapshot_old', models.JSONField(blank=True, null=True)),
                ('snapshot_new', models.JSONField(blank=True, null=True)),
                ('exception_kind', models.CharField(blank=True, choices=[('INITIATOR_APPROVER', 'Initiator Approver'), ('APPROVER_VERIFIER', 'Approver Verifier'), ('RECORDER_VERIFIER', 'Recorder Verifier'), ('VERIFIER_VOIDER', 'Verifier Voider')], default='', max_length=24)),
                ('exception_reason', models.TextField(blank=True, default='')),
                ('exception_reference', models.CharField(blank=True, default='', max_length=300)),
                ('eligible_count', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('execution', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='redemptions.redemptionexecution')),
                ('request', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='redemptions.redemptionrequest')),
            ],
            options={
                'db_table': 'redemptions_execution_event',
                'ordering': ['created_at', 'id'],
                'abstract': False,
                'default_permissions': (),
            },
        ),
        migrations.AddField(
            model_name='redemptionexecution',
            name='request',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='executions', to='redemptions.redemptionrequest'),
        ),
        migrations.CreateModel(
            name='RedemptionRequestEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(max_length=40)),
                ('from_status', models.CharField(blank=True, default='', max_length=10)),
                ('to_status', models.CharField(blank=True, default='', max_length=10)),
                ('reason', models.TextField(blank=True, default='')),
                ('reference', models.CharField(blank=True, default='', max_length=300)),
                ('snapshot_old', models.JSONField(blank=True, null=True)),
                ('snapshot_new', models.JSONField(blank=True, null=True)),
                ('exception_kind', models.CharField(blank=True, choices=[('INITIATOR_APPROVER', 'Initiator Approver'), ('APPROVER_VERIFIER', 'Approver Verifier'), ('RECORDER_VERIFIER', 'Recorder Verifier'), ('VERIFIER_VOIDER', 'Verifier Voider')], default='', max_length=24)),
                ('exception_reason', models.TextField(blank=True, default='')),
                ('exception_reference', models.CharField(blank=True, default='', max_length=300)),
                ('eligible_count', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('request', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='redemptions.redemptionrequest')),
            ],
            options={
                'db_table': 'redemptions_request_event',
                'ordering': ['created_at', 'id'],
                'abstract': False,
                'default_permissions': (),
            },
        ),
        migrations.AddIndex(
            model_name='redemptionrequest',
            index=models.Index(fields=['client', 'status'], name='redemptions_req_client_idx'),
        ),
        migrations.AddIndex(
            model_name='redemptionrequest',
            index=models.Index(fields=['rm', 'status'], name='redemptions_req_rm_idx'),
        ),
        migrations.AddIndex(
            model_name='redemptionrequest',
            index=models.Index(fields=['status', 'initiated_at'], name='redemptions_req_status_idx'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequest',
            constraint=models.CheckConstraint(condition=models.Q(('requested_amount__gt', 0), models.Q(('approved_amount__isnull', True), models.Q(('approved_amount__gt', 0), ('approved_amount__lte', models.F('requested_amount'))), _connector='OR')), name='redemptions_req_amount_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status__in', ['SUBMITTED', 'RETURNED', 'REJECTED']), _negated=True), ('approved_amount__isnull', True), _connector='OR'), name='redemptions_req_unapproved_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status__in', ['APPROVED', 'CLOSED']), _negated=True), models.Q(('approved_amount__isnull', False), ('decided_by__isnull', False), ('decided_at__isnull', False)), _connector='OR'), name='redemptions_req_approved_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status__in', ['RETURNED', 'REJECTED']), _negated=True), models.Q(('decision_note', ''), _negated=True), _connector='OR'), name='redemptions_req_decision_note_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status__in', ['CLOSED', 'CANCELLED']), _negated=True), models.Q(models.Q(('close_reason', ''), _negated=True), ('closed_by__isnull', False), ('closed_at__isnull', False)), _connector='OR'), name='redemptions_req_closed_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequest',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('source', 'OPS_RECORDED_EXECUTED'), _negated=True), models.Q(models.Q(('prior_auth_ref', ''), _negated=True), ('prior_auth_date__isnull', False)), _connector='OR'), name='redemptions_req_prior_auth_chk'),
        ),
        migrations.AddIndex(
            model_name='redemptionexecutionevent',
            index=models.Index(fields=['execution', 'created_at'], name='redemptions_exev_exec_idx'),
        ),
        migrations.AddIndex(
            model_name='redemptionexecutionevent',
            index=models.Index(fields=['request', 'created_at'], name='redemptions_exev_request_idx'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecutionevent',
            constraint=models.CheckConstraint(condition=models.Q(('exception_kind', ''), ('exception_kind__in', ['INITIATOR_APPROVER', 'APPROVER_VERIFIER', 'RECORDER_VERIFIER', 'VERIFIER_VOIDER']), _connector='OR'), name='redemptions_exev_exception_kind_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecutionevent',
            constraint=models.CheckConstraint(condition=models.Q(('exception_kind', ''), models.Q(models.Q(('exception_reason', ''), _negated=True), models.Q(('exception_reference', ''), _negated=True), ('eligible_count__isnull', False)), _connector='OR'), name='redemptions_exev_exception_fields_chk'),
        ),
        migrations.AddIndex(
            model_name='redemptionexecution',
            index=models.Index(fields=['request', 'status'], name='redemptions_exec_request_idx'),
        ),
        migrations.AddIndex(
            model_name='redemptionexecution',
            index=models.Index(fields=['status', 'execution_date'], name='redemptions_exec_date_idx'),
        ),
        migrations.AddIndex(
            model_name='redemptionexecution',
            index=models.Index(fields=['verified_at'], name='redemptions_exec_verified_idx'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecution',
            constraint=models.UniqueConstraint(condition=models.Q(('status__in', ['RECORDED', 'VERIFIED'])), fields=('reference_key',), name='redemptions_exec_ref_active_unique'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecution',
            constraint=models.CheckConstraint(condition=models.Q(('amount__gt', 0)), name='redemptions_exec_amount_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecution',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'RECORDED'), _negated=True), models.Q(('verified_at__isnull', True), ('voided_at__isnull', True)), _connector='OR'), name='redemptions_exec_recorded_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecution',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'VERIFIED'), _negated=True), models.Q(('verified_by__isnull', False), ('verified_at__isnull', False), ('voided_at__isnull', True)), _connector='OR'), name='redemptions_exec_verified_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecution',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'REJECTED'), _negated=True), models.Q(('verified_by__isnull', False), ('verified_at__isnull', False), models.Q(('decision_note', ''), _negated=True)), _connector='OR'), name='redemptions_exec_rejected_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionexecution',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('status', 'VOIDED'), _negated=True), models.Q(('verified_by__isnull', False), ('verified_at__isnull', False), ('voided_by__isnull', False), ('voided_at__isnull', False), models.Q(('void_reason', ''), _negated=True)), _connector='OR'), name='redemptions_exec_voided_chk'),
        ),
        migrations.AddIndex(
            model_name='redemptionrequestevent',
            index=models.Index(fields=['request', 'created_at'], name='redemptions_reqev_request_idx'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequestevent',
            constraint=models.CheckConstraint(condition=models.Q(('exception_kind', ''), ('exception_kind__in', ['INITIATOR_APPROVER', 'APPROVER_VERIFIER', 'RECORDER_VERIFIER', 'VERIFIER_VOIDER']), _connector='OR'), name='redemptions_reqev_exception_kind_chk'),
        ),
        migrations.AddConstraint(
            model_name='redemptionrequestevent',
            constraint=models.CheckConstraint(condition=models.Q(('exception_kind', ''), models.Q(models.Q(('exception_reason', ''), _negated=True), models.Q(('exception_reference', ''), _negated=True), ('eligible_count__isnull', False)), _connector='OR'), name='redemptions_reqev_exception_fields_chk'),
        ),
        migrations.RunSQL(CHECKS, CHECKS_REVERSE),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
