"""N5 (27 Oct 2026): HR verification of IAP session evidence.

- crm_iap_session_decision: one decision per session (VERIFIED / REJECTED with a reason),
  append-only (database trigger) - a decision is never changed;
- crm_iap_session.corrects: a new session filed to correct a rejected one (once);
- permission crm.verify_iap_session (granted to HR by accounts 0015).
Additive: no existing row is touched. Reverse refuses while any decision or correction exists,
so recorded HR decisions are never dropped silently.
"""

import importlib

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

_append_only = importlib.import_module("apps.crm.migrations.0001_initial")._append_only


def refuse_reverse_with_data(apps, schema_editor):
    Decision = apps.get_model("crm", "IapSessionDecision")
    Session = apps.get_model("crm", "IapSession")
    if Decision.objects.exists() or Session.objects.filter(corrects__isnull=False).exists():
        raise RuntimeError(
            "crm 0004 cannot be reversed: HR decisions or corrected IAP sessions exist."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0003_rejection_reason_constraint"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="iapsession",
            options={
                "default_permissions": (),
                "ordering": ["-held_on", "-id"],
                "permissions": [
                    (
                        "verify_iap_session",
                        "Verify or reject the evidence of RM IAP sessions (HR)",
                    )
                ],
            },
        ),
        migrations.AddField(
            model_name="iapsession",
            name="corrects",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="correction",
                to="crm.iapsession",
            ),
        ),
        migrations.CreateModel(
            name="IapSessionDecision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "decision",
                    models.CharField(
                        choices=[
                            ("VERIFIED", "Evidence verified by HR"),
                            ("REJECTED", "Evidence rejected by HR"),
                        ],
                        max_length=10,
                    ),
                ),
                ("reason", models.TextField(blank=True, default="")),
                ("decided_at", models.DateTimeField(auto_now_add=True)),
                (
                    "decided_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "session",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="decision",
                        to="crm.iapsession",
                    ),
                ),
            ],
            options={
                "db_table": "crm_iap_session_decision",
                "ordering": ["decided_at", "id"],
                "default_permissions": (),
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("decision", "REJECTED"), _negated=True),
                            models.Q(("reason", ""), _negated=True),
                            _connector="OR",
                        ),
                        name="crm_iap_decision_reason_chk",
                    )
                ],
            },
        ),
        migrations.RunSQL(*_append_only("crm_iap_session_decision")),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
