# Generated for recurring insurance premium instalments (30 Dec 2026).
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("insurance", "0019_insurance_type_set_health_general_life_other"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PremiumInstallment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("sequence", models.PositiveIntegerField()),
                ("due_date", models.DateField()),
                ("amount_due", models.DecimalField(decimal_places=2, max_digits=14)),
                ("status", models.CharField(choices=[("PENDING", "Pending"), ("UNVERIFIED", "Legacy payment needs verification"), ("PAID", "Paid"), ("VOID", "Void")], default="PENDING", max_length=12)),
                ("paid_on", models.DateField(blank=True, null=True)),
                ("payment_reference", models.CharField(blank=True, default="", max_length=120)),
                ("payment_notes", models.TextField(blank=True, default="")),
                ("version", models.PositiveIntegerField(default=1)),
                ("schedule_version", models.PositiveIntegerField(default=1)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("paid_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("term", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="premium_installments", to="insurance.insurancepolicyterm")),
            ],
            options={"db_table": "insurance_premium_installment", "ordering": ["term_id", "sequence"], "default_permissions": ()},
        ),
        migrations.CreateModel(
            name="PremiumInstallmentReminder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("milestone", models.PositiveSmallIntegerField()),
                ("schedule_version", models.PositiveIntegerField(default=1)),
                ("outcome", models.CharField(choices=[("SENT", "Sent"), ("SKIPPED", "Skipped")], max_length=8)),
                ("detail", models.CharField(blank=True, default="", max_length=200)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("installment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="reminders", to="insurance.premiuminstallment")),
                ("recipient", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"db_table": "insurance_premium_installment_reminder", "ordering": ["installment_id", "-milestone"], "default_permissions": ()},
        ),
        migrations.AddConstraint(model_name="premiuminstallment", constraint=models.UniqueConstraint(fields=("term", "sequence"), name="ins_prem_inst_term_seq_uniq")),
        migrations.AddConstraint(model_name="premiuminstallment", constraint=models.CheckConstraint(condition=models.Q(("amount_due__gte", 0)), name="ins_prem_inst_amount_nonneg")),
        migrations.AddConstraint(model_name="premiuminstallment", constraint=models.CheckConstraint(condition=models.Q(("status__in", ["PENDING", "UNVERIFIED", "PAID", "VOID"])), name="ins_prem_inst_status_chk")),
        migrations.AddConstraint(model_name="premiuminstallment", constraint=models.CheckConstraint(condition=(models.Q(("status", "PAID"), ("paid_on__isnull", False), ("paid_by__isnull", False)) | (~models.Q(("status", "PAID")) & models.Q(("paid_on__isnull", True), ("paid_by__isnull", True)))), name="ins_prem_inst_paid_evidence_chk")),
        migrations.AddConstraint(model_name="premiuminstallmentreminder", constraint=models.UniqueConstraint(fields=("installment", "milestone", "schedule_version"), name="ins_prem_reminder_inst_ms_ver_uniq")),
        migrations.AddConstraint(model_name="premiuminstallmentreminder", constraint=models.CheckConstraint(condition=models.Q(("milestone__in", [30, 15, 7, 1, 0])), name="ins_prem_reminder_milestone_chk")),
        migrations.AddConstraint(model_name="premiuminstallmentreminder", constraint=models.CheckConstraint(condition=models.Q(("outcome__in", ["SENT", "SKIPPED"])), name="ins_prem_reminder_outcome_chk")),
        migrations.AddIndex(model_name="premiuminstallment", index=models.Index(fields=["status", "due_date", "id"], name="ins_prem_inst_due_idx")),
        migrations.AddIndex(model_name="premiuminstallment", index=models.Index(fields=["term", "status"], name="ins_prem_inst_term_status_idx")),
        migrations.AddIndex(model_name="premiuminstallmentreminder", index=models.Index(fields=["milestone", "created_at"], name="ins_prem_reminder_ms_idx")),
    ]
