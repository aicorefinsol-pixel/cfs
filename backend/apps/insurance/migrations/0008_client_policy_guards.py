from django.db import migrations

FORWARD = """
CREATE TRIGGER insurance_client_event_append_only
    BEFORE UPDATE OR DELETE ON insurance_client_event
    FOR EACH ROW EXECUTE FUNCTION insurance_block_mutation();

CREATE TRIGGER insurance_policy_event_append_only
    BEFORE UPDATE OR DELETE ON insurance_policy_event
    FOR EACH ROW EXECUTE FUNCTION insurance_block_mutation();
"""

REVERSE = """
DROP TRIGGER insurance_policy_event_append_only ON insurance_policy_event;
DROP TRIGGER insurance_client_event_append_only ON insurance_client_event;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("insurance", "0007_insuranceclient_insuranceclientevent_and_more"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
    ]
