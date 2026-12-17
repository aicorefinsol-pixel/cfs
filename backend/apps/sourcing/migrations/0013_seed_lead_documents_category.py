from django.db import migrations


def seed(apps, schema_editor):
    Category = apps.get_model("tasks", "TaskCategory")
    Category.objects.get_or_create(code="LEAD_DOCUMENTS", defaults={"name": "Lead document collection", "is_active": True})


def unseed(apps, schema_editor):
    Category = apps.get_model("tasks", "TaskCategory")
    Task = apps.get_model("tasks", "Task")
    cat = Category.objects.filter(code="LEAD_DOCUMENTS").first()
    if cat is not None and not Task.objects.filter(category=cat).exists():
        cat.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("sourcing", "0012_goal_planning_kyc_rm_document_request"),
        ("tasks", "0016_history_append_only"),
    ]
    operations = [migrations.RunPython(seed, unseed)]
