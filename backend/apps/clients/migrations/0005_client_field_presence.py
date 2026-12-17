"""R16 (29 Oct 2026): append-only client field-presence history, with a baseline.

1. Creates clients_field_presence (clients.ClientFieldPresence): client, field key, present /
   missing, the previous state seen by the writer, source, actor, server time. It never holds a
   field VALUE (no PAN, mobile, e-mail or name).
2. Database guard: rows can be inserted, never updated, deleted or truncated (the clients 0001
   append-only pattern).
3. Baseline: one BASELINE row per tracked field for every client that exists now, recorded at
   THIS MIGRATION'S TIME (not at onboarding). It is only what is observable now; earlier states
   are unknown and are never back-filled, so a month whose cutoff is before this migration
   cannot be measured by R16 (N/A FIELD_HISTORY_UNAVAILABLE). Presence has exactly the R16
   meaning (clients.field_history.presence, copied here so later code changes cannot alter this
   migration): a non-empty value; client type / potential set; KYC status not UNKNOWN.

No existing row is changed. Reverse: refused when any non-baseline row exists (that tracked
history would be destroyed - restore a backup instead); otherwise drops the guard and the table.
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models
from django.utils import timezone

TABLE = "clients_field_presence"
FN = f"{TABLE}_append_only"
GUARD_FORWARD = f"""
CREATE FUNCTION {FN}() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '{TABLE} rows are append-only' USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER {TABLE}_no_change BEFORE UPDATE OR DELETE ON {TABLE}
    FOR EACH ROW EXECUTE FUNCTION {FN}();
CREATE TRIGGER {TABLE}_no_truncate BEFORE TRUNCATE ON {TABLE}
    FOR EACH STATEMENT EXECUTE FUNCTION {FN}();
"""
GUARD_REVERSE = f"""
DROP TRIGGER {TABLE}_no_truncate ON {TABLE};
DROP TRIGGER {TABLE}_no_change ON {TABLE};
DROP FUNCTION {FN}();
"""

FIELDS = {  # field key -> client attribute (presence = truthy); kyc_status: not UNKNOWN
    "name": "name",
    "mobile": "mobile_normalized",
    "pan": "pan",
    "email": "email",
    "city": "city",
    "client_type": "client_type_id",
    "potential": "potential_id",
    "kyc_status": "kyc_status",
}


def _present(client, key):
    value = getattr(client, FIELDS[key])
    if key == "kyc_status":
        return value != "UNKNOWN"
    return bool(value)


def baseline(apps, schema_editor):
    Client = apps.get_model("clients", "Client")
    Presence = apps.get_model("clients", "ClientFieldPresence")
    if Presence.objects.exists():
        return  # never a second baseline
    now = timezone.now()  # the observation time: this migration, not onboarding
    batch = []
    for client in Client.objects.order_by("pk").iterator(chunk_size=500):
        for key in FIELDS:
            batch.append(Presence(client_id=client.pk, field=key, present=_present(client, key),
                                  was_present=None, source="BASELINE", actor=None,
                                  recorded_at=now))
        if len(batch) >= 4000:
            Presence.objects.bulk_create(batch)
            batch = []
    if batch:
        Presence.objects.bulk_create(batch)


def refuse_losing_history(apps, schema_editor):
    Presence = apps.get_model("clients", "ClientFieldPresence")
    tracked = Presence.objects.exclude(source="BASELINE").count()
    if tracked:
        raise RuntimeError(
            f"clients 0005 reverse: {tracked} tracked field-presence row(s) exist; reversing "
            "would destroy that history. Nothing was changed. Restore a database backup instead."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0004_rejection_reason_constraint"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ClientFieldPresence",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("field", models.CharField(choices=[
                    ("name", "Name"), ("mobile", "Mobile"), ("pan", "PAN"), ("email", "E-mail"),
                    ("city", "City"), ("client_type", "Client type"), ("potential", "Potential"),
                    ("kyc_status", "KYC status recorded")], max_length=16)),
                ("present", models.BooleanField()),
                ("was_present", models.BooleanField(blank=True, null=True)),
                ("source", models.CharField(choices=[
                    ("BASELINE", "Baseline at tracking start (clients 0005)"),
                    ("CONVERSION", "Client created by conversion"),
                    ("UPDATE", "Client details updated"),
                    ("KYC", "KYC status recorded")], max_length=12)),
                ("recorded_at", models.DateTimeField(default=django.utils.timezone.now,
                                                     editable=False)),
                ("actor", models.ForeignKey(blank=True, null=True,
                                            on_delete=django.db.models.deletion.PROTECT,
                                            related_name="+", to=settings.AUTH_USER_MODEL)),
                ("client", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="field_presence",
                                             to="clients.client")),
            ],
            options={
                "db_table": "clients_field_presence",
                "ordering": ["client_id", "field", "recorded_at", "id"],
                "default_permissions": (),
                "indexes": [models.Index(fields=["client", "field", "recorded_at"],
                                         name="clients_presence_lookup_idx")],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("field__in", (
                            "name", "mobile", "pan", "email", "city", "client_type",
                            "potential", "kyc_status"))),
                        name="clients_presence_field_chk"),
                    models.CheckConstraint(
                        condition=models.Q(("source__in", [
                            "BASELINE", "CONVERSION", "UPDATE", "KYC"])),
                        name="clients_presence_source_chk"),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(("source__in", ["BASELINE", "CONVERSION"]),
                                     ("was_present__isnull", True)),
                            models.Q(("source__in", ["UPDATE", "KYC"]),
                                     ("was_present__isnull", False),
                                     models.Q(("was_present", models.F("present")),
                                              _negated=True)),
                            _connector="OR"),
                        name="clients_presence_transition_chk"),
                ],
            },
        ),
        migrations.RunSQL(GUARD_FORWARD, GUARD_REVERSE),
        migrations.RunPython(baseline, refuse_losing_history),
    ]
