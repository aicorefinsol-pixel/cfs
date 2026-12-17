"""Separate DM-lead pipeline lifecycle (Dec 2026, step 2).

* crm_opportunity.stage widens to 24 characters and gains NOT_INTERESTED_PENDING, NOT_INTERESTED
  and CONVERTED. Client opportunities keep OPEN / WON / LOST untouched.
* Existing DM_LEAD rows are mapped to their lifecycle (LOST -> NOT_INTERESTED, WON or an OPEN row
  that already carries the client -> CONVERTED, an OPEN row whose lead has a pending closure
  request -> NOT_INTERESTED_PENDING). Nothing is deleted; history rows are not rewritten.
* Database guards: a DM lead can never be WON/LOST, a client opportunity can never take a lead
  state, and a lead has at most one live (OPEN / pending) pipeline parent.

Additive and reversible (the reverse maps the states back and restores the old constraint)."""

from django.db import migrations, models
from django.db.models import Q
from django.utils import timezone

CONVERTED_MARK = "Converted to client (lifecycle migration)"


def forward(apps, schema_editor):
    Opp = apps.get_model("crm", "Opportunity")
    Closure = apps.get_model("leads", "LeadClosureRequest")
    now = timezone.now()
    dm = Opp.objects.filter(pipeline_origin="DM_LEAD")
    dm.filter(stage="LOST").update(stage="NOT_INTERESTED")
    dm.filter(stage="WON").update(stage="CONVERTED")
    dm.filter(stage="OPEN", client__isnull=False).update(
        stage="CONVERTED", closed_at=now, close_reason=CONVERTED_MARK
    )
    pending_leads = Closure.objects.filter(status="PENDING").values("lead_id")
    dm.filter(stage="OPEN", lead_id__in=pending_leads).update(stage="NOT_INTERESTED_PENDING")


def backward(apps, schema_editor):
    Opp = apps.get_model("crm", "Opportunity")
    dm = Opp.objects.filter(pipeline_origin="DM_LEAD")
    dm.filter(stage="NOT_INTERESTED_PENDING").update(stage="OPEN")
    dm.filter(stage="NOT_INTERESTED").update(stage="LOST")
    dm.filter(stage="CONVERTED", close_reason=CONVERTED_MARK).update(
        stage="OPEN", closed_at=None, close_reason=""
    )
    dm.filter(stage="CONVERTED").update(stage="WON")


class Migration(migrations.Migration):

    dependencies = [
        ("crm", "0006_rm_pipeline"),
        ("leads", "0006_lead_call_correction"),
    ]

    operations = [
        migrations.AlterField(
            model_name="opportunity",
            name="stage",
            field=models.CharField(
                choices=[
                    ("OPEN", "Open"),
                    ("WON", "Won (closed)"),
                    ("LOST", "Lost"),
                    ("NOT_INTERESTED_PENDING", "Not interested (pending approval)"),
                    ("NOT_INTERESTED", "Not interested"),
                    ("CONVERTED", "Converted to client"),
                ],
                default="OPEN",
                max_length=24,
            ),
        ),
        # Append-only history table: widening a column is a schema change, not a row update. The
        # reverse is a deliberate no-op (history rows written after this migration may be longer).
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="opportunitystagechange",
                    name="old_stage",
                    field=models.CharField(blank=True, default="", max_length=24),
                ),
                migrations.AlterField(
                    model_name="opportunitystagechange",
                    name="new_stage",
                    field=models.CharField(
                        choices=[
                            ("OPEN", "Open"),
                            ("WON", "Won (closed)"),
                            ("LOST", "Lost"),
                            ("NOT_INTERESTED_PENDING", "Not interested (pending approval)"),
                            ("NOT_INTERESTED", "Not interested"),
                            ("CONVERTED", "Converted to client"),
                        ],
                        max_length=24,
                    ),
                ),
            ],
            database_operations=[
                migrations.RunSQL(
                    "ALTER TABLE crm_opportunity_stage_change "
                    "ALTER COLUMN old_stage TYPE varchar(24), ALTER COLUMN new_stage TYPE varchar(24);",
                    reverse_sql=migrations.RunSQL.noop,
                ),
            ],
        ),
        migrations.RemoveConstraint(model_name="opportunity", name="crm_opportunity_closed_chk"),
        migrations.RunPython(forward, backward),
        migrations.AddConstraint(
            model_name="opportunity",
            constraint=models.CheckConstraint(
                condition=(
                    (Q(stage__in=["OPEN", "NOT_INTERESTED_PENDING"]) & Q(closed_at__isnull=True))
                    | (~Q(stage__in=["OPEN", "NOT_INTERESTED_PENDING"]) & Q(closed_at__isnull=False))
                ),
                name="crm_opportunity_closed_v2_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="opportunity",
            constraint=models.CheckConstraint(
                condition=(
                    (
                        Q(pipeline_origin="DM_LEAD")
                        & Q(stage__in=["OPEN", "NOT_INTERESTED_PENDING", "NOT_INTERESTED", "CONVERTED"])
                    )
                    | (~Q(pipeline_origin="DM_LEAD") & Q(stage__in=["OPEN", "WON", "LOST"]))
                ),
                name="crm_opportunity_lifecycle_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="opportunity",
            constraint=models.UniqueConstraint(
                fields=["lead"],
                condition=Q(pipeline_origin="DM_LEAD", stage__in=["OPEN", "NOT_INTERESTED_PENDING"]),
                name="crm_opp_one_active_per_lead",
            ),
        ),
    ]
