"""Leave Phase 1: the four initial leave TYPES (reference data only).

Seeds CL, SL, EL and LWP with stable codes. No policy, entitlement, accrual, notice or limit is
created: those are the business owners' values, entered later as DRAFT policy versions. LWP is
seeded with generates_balance = False (it never creates a paid balance; a CHECK enforces it).
Idempotent: an existing type is left exactly as it is. Reverse removes only these four rows, and
only those no policy refers to.
"""

from django.db import migrations

TYPES = (
    ("CL", "Casual Leave", True, 10),
    ("SL", "Sick Leave", True, 20),
    ("EL", "Earned Leave", True, 30),
    ("LWP", "Leave Without Pay", False, 40),
)


def seed(apps, schema_editor):
    LeaveType = apps.get_model("leave", "LeaveType")
    for code, name, generates_balance, order in TYPES:
        LeaveType.objects.get_or_create(
            code=code, defaults={"name": name, "generates_balance": generates_balance,
                                 "sort_order": order})


def unseed(apps, schema_editor):
    LeaveType = apps.get_model("leave", "LeaveType")
    Policy = apps.get_model("leave", "LeavePolicyVersion")
    used = set(Policy.objects.values_list("leave_type_id", flat=True))
    LeaveType.objects.filter(code__in=[t[0] for t in TYPES]).exclude(pk__in=used).delete()


class Migration(migrations.Migration):

    dependencies = [("leave", "0001_initial")]

    operations = [migrations.RunPython(seed, unseed)]
