"""Seeds product categories (D-14 list; kpi_bucket maps them to R01-R04: PMS / AIF / bonds
lumpsums count in R02 per policy R02) and activity kinds (workbook daily-call-log types;
'Telephonic' is a MODE that is never counted as a meeting). Admin-editable. get_or_create only."""

from django.db import migrations

CATEGORIES = [
    ("SIP", "SIP (mutual fund)", "SIP"),
    ("LUMPSUM_MF", "Lumpsum (mutual fund)", "LUMPSUM"),
    ("PMS", "PMS", "LUMPSUM"),
    ("AIF", "AIF", "LUMPSUM"),
    ("BONDS", "Bonds / fixed income", "LUMPSUM"),
    ("HEALTH_INS", "Health insurance", "INSURANCE"),
    ("LIFE_INS", "Life insurance", "INSURANCE"),
    ("LOAN", "Loan", "LOAN"),
    ("OTHER", "Other", "NONE"),
]
KINDS = [
    # code, name, is_meeting, is_call
    ("PHONE_CALL", "Phone call", False, True),
    ("WHATSAPP_FOLLOWUP", "WhatsApp follow-up", False, False),
    ("MEETING_NEW", "Meeting - new business", True, False),
    ("MEETING_EXISTING", "Meeting - existing client", True, False),
    ("PORTFOLIO_REVIEW_MEETING", "Portfolio review meeting", True, False),
    ("CORPORATE_MEETING", "Corporate meeting", True, False),
    ("REFERRAL_MEETING", "Referral meeting", True, False),
]


def seed(apps, schema_editor):
    Category = apps.get_model("crm", "ProductCategory")
    Kind = apps.get_model("crm", "ActivityKind")
    for order, (code, name, bucket) in enumerate(CATEGORIES, start=1):
        Category.objects.get_or_create(code=code, defaults={"name": name, "kpi_bucket": bucket,
                                                            "sort_order": order})
    for order, (code, name, meeting, call) in enumerate(KINDS, start=1):
        Kind.objects.get_or_create(code=code, defaults={"name": name, "is_meeting": meeting,
                                                        "is_call": call, "sort_order": order})


class Migration(migrations.Migration):
    dependencies = [("crm", "0001_initial")]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
