"""Two in-app notification kinds for Insurance work (assigned / needs verification
management). Choices only: no table, column or row changes."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0010_insurance_renewal_kinds"),
    ]

    operations = [
        migrations.AlterField(
            model_name="notification",
            name="kind",
            field=models.CharField(
                choices=[
                    ("SLA_WARNING", "SLA warning (50%)"),
                    ("SLA_CRITICAL", "SLA critical (75%)"),
                    ("SLA_OVERDUE", "SLA overdue (100%)"),
                    ("SCHEDULE_WARNING", "Scheduled responsibility not generated"),
                    ("OVERDUE_REASON", "Overdue reason needed"),
                    ("OVERDUE_REVIEW", "Overdue reason submitted — review needed"),
                    ("TASK_REASSIGNED", "Task moved to a new responsibility owner"),
                    ("TASK_GENERATED", "New scheduled task assigned to you"),
                    ("FOLLOWUP_DUE", "Lead follow-up due"),
                    ("PORTFOLIO_UPDATE", "Portfolio update pending after a redemption"),
                    ("REDEMPTION", "Redemption request or execution update"),
                    ("LEAVE_REQUEST", "Leave request submitted or awaiting review"),
                    ("LEAVE_DECISION", "Leave request decided or revoked"),
                    ("LEAVE_REMINDER", "Leave request still pending"),
                    ("LEAVE_ESCALATE", "Leave request has no eligible reviewer"),
                    ("INS_RENEWAL_DUE", "Insurance renewal reminder"),
                    ("INS_RENEWAL_CASE", "Insurance renewal case assigned"),
                    ("INS_RENEWAL_FLAG", "Insurance renewal needs an owner"),
                    ("INS_WORK", "Insurance verification work assigned"),
                    ("INS_WORK_FLAG", "Insurance verification work needs attention"),
                ],
                max_length=16,
            ),
        ),
    ]
