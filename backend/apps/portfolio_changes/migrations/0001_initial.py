"""Portfolio Phase 1 (Nov 2026): the Investment Product Master and its audit events.

ADDITIVE: two new tables; no existing table, row, constraint or trigger is touched. The model
also defines the permission portfolio_changes.manage_products (granted by accounts 0021).

Besides the table definitions this migration adds, as CHECK constraints (they cannot be expressed
as Django constraints without model state that would have to be mirrored), the format and
non-blank rules of the product and event columns, and the unique (product, version) key of the
event table. The integrity triggers - frozen identity columns, write-once event creation by the
database itself, append-only events, no delete / truncate - are in migration 0002.

Reverse refuses (changing nothing) once any product exists, so history is never lost.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

CHECKS = r"""
ALTER TABLE portfolio_changes_product
    ADD CONSTRAINT portfolio_product_code_chk CHECK (code ~ '^[A-Z0-9_]{3,30}$'),
    ADD CONSTRAINT portfolio_product_type_chk CHECK (product_type ~ '^[A-Z0-9_]{2,30}$'),
    ADD CONSTRAINT portfolio_product_name_chk CHECK (btrim(name) <> ''),
    ADD CONSTRAINT portfolio_product_provider_chk CHECK (btrim(provider) <> ''),
    ADD CONSTRAINT portfolio_product_plan_chk CHECK (plan = '' OR plan ~ '^[A-Z0-9_]{1,30}$'),
    ADD CONSTRAINT portfolio_product_option_chk
        CHECK ("option" = '' OR "option" ~ '^[A-Z0-9_]{1,30}$'),
    ADD CONSTRAINT portfolio_product_reason_chk CHECK (btrim(last_reason) <> ''),
    ADD CONSTRAINT portfolio_product_version_chk CHECK (version >= 1);
ALTER TABLE portfolio_changes_product_event
    ADD CONSTRAINT portfolio_product_event_reason_chk CHECK (btrim(reason) <> ''),
    ADD CONSTRAINT portfolio_product_event_version_chk CHECK (version >= 1),
    ADD CONSTRAINT portfolio_product_event_action_chk
        CHECK (action IN ('CREATED', 'UPDATED', 'DEACTIVATED', 'REACTIVATED'));
CREATE UNIQUE INDEX portfolio_product_event_version_uniq
    ON portfolio_changes_product_event (product_id, version);
"""
CHECKS_REVERSE = """
DROP INDEX portfolio_product_event_version_uniq;
ALTER TABLE portfolio_changes_product_event
    DROP CONSTRAINT portfolio_product_event_action_chk,
    DROP CONSTRAINT portfolio_product_event_version_chk,
    DROP CONSTRAINT portfolio_product_event_reason_chk;
ALTER TABLE portfolio_changes_product
    DROP CONSTRAINT portfolio_product_version_chk,
    DROP CONSTRAINT portfolio_product_reason_chk,
    DROP CONSTRAINT portfolio_product_option_chk,
    DROP CONSTRAINT portfolio_product_plan_chk,
    DROP CONSTRAINT portfolio_product_provider_chk,
    DROP CONSTRAINT portfolio_product_name_chk,
    DROP CONSTRAINT portfolio_product_type_chk,
    DROP CONSTRAINT portfolio_product_code_chk;
"""


def refuse_reverse_with_data(apps, schema_editor):
    if apps.get_model("portfolio_changes", "InvestmentProduct").objects.exists():
        raise RuntimeError(
            "portfolio_changes 0001 cannot be reversed: Product Master entries exist. Nothing was "
            "changed. Fix forward, or restore a backup."
        )


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        # Minimal on purpose: only what the foreign keys need.
        ("crm", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='InvestmentProduct',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=30, unique=True)),
                ('name', models.CharField(max_length=200)),
                ('product_type', models.CharField(max_length=30)),
                ('provider', models.CharField(max_length=200)),
                ('plan', models.CharField(blank=True, default='', max_length=30)),
                ('option', models.CharField(blank=True, default='', max_length=30)),
                ('exit_load_disclosure', models.TextField(blank=True, default='')),
                ('is_active', models.BooleanField(default=True)),
                ('version', models.PositiveIntegerField(default=1)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('last_reason', models.TextField()),
                ('category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to='crm.productcategory')),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('updated_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'portfolio_changes_product',
                'ordering': ['code'],
                'default_permissions': (),
                'permissions': [('manage_products', 'Create, edit and deactivate Product Master entries (Admin; never the Boss)')],
            },
        ),
        migrations.CreateModel(
            name='InvestmentProductEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('version', models.PositiveIntegerField()),
                ('action', models.CharField(choices=[('CREATED', 'Created'), ('UPDATED', 'Updated'), ('DEACTIVATED', 'Deactivated'), ('REACTIVATED', 'Reactivated')], max_length=12)),
                ('reason', models.TextField()),
                ('snapshot_old', models.JSONField(blank=True, null=True)),
                ('snapshot_new', models.JSONField()),
                ('created_at', models.DateTimeField()),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('product', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='events', to='portfolio_changes.investmentproduct')),
            ],
            options={
                'db_table': 'portfolio_changes_product_event',
                'ordering': ['product_id', 'version'],
                'default_permissions': (),
            },
        ),
        migrations.RunSQL(CHECKS, CHECKS_REVERSE),
        # Last on purpose: a reverse runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
