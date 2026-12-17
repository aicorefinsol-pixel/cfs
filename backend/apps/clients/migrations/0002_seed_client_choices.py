"""Seeds the Client Type and Potential lists (approved D-20, 18 Oct: the workbook values; this
REPLACES the earlier Stage B proposal Individual / Professional / Business Owner / HNI /
Ultra HNI / NRI and Low / Medium / High / Strategic). Admin can rename, reorder or deactivate
them (clients.manage_client_options). get_or_create only; reverse removes unreferenced seeds."""

from django.db import migrations

CLIENT_TYPES = ["Retail", "Mass Affluent", "HNI", "HUF", "Corporate", "NRI", "Minor"]
POTENTIAL = ["High", "Medium", "Low"]


def _code(label):
    return label.upper().replace(" ", "_")


def seed(apps, schema_editor):
    Choice = apps.get_model("clients", "ClientChoice")
    for kind, labels in (("CLIENT_TYPE", CLIENT_TYPES), ("POTENTIAL", POTENTIAL)):
        for order, label in enumerate(labels, start=1):
            Choice.objects.get_or_create(kind=kind, code=_code(label),
                                         defaults={"label": label, "sort_order": order})


def unseed(apps, schema_editor):
    Choice = apps.get_model("clients", "ClientChoice")
    Client = apps.get_model("clients", "Client")
    used = set(Client.objects.values_list("client_type_id", flat=True)) | set(
        Client.objects.values_list("potential_id", flat=True))
    for kind, labels in (("CLIENT_TYPE", CLIENT_TYPES), ("POTENTIAL", POTENTIAL)):
        Choice.objects.filter(kind=kind, code__in=[_code(x) for x in labels]).exclude(
            pk__in=used)._raw_delete(schema_editor.connection.alias)


class Migration(migrations.Migration):
    dependencies = [("clients", "0001_initial")]

    operations = [migrations.RunPython(seed, unseed)]
