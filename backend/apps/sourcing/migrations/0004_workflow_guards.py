"""Guards for the interactive workflow tables + stage backfill of existing prospects.

Append-only: calls, assignment history, documents, Loan client history. Never deleted: follow-ups,
evidence, Loan clients. Reuses the sourcing_block_mutation / sourcing_block_delete functions of 0002.
"""

from django.db import migrations

GUARDS = """
CREATE TRIGGER sourcing_contact_append_only BEFORE UPDATE OR DELETE ON sourcing_contact
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_assignment_append_only BEFORE UPDATE OR DELETE ON sourcing_assignment
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_document_append_only BEFORE UPDATE OR DELETE ON sourcing_document
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER loan_client_event_append_only BEFORE UPDATE OR DELETE ON loan_client_event
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_followup_no_delete BEFORE DELETE ON sourcing_followup
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
CREATE TRIGGER sourcing_evidence_no_delete BEFORE DELETE ON sourcing_evidence
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
CREATE TRIGGER loan_client_no_delete BEFORE DELETE ON loan_client
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
"""

UNGUARDS = """
DROP TRIGGER loan_client_no_delete ON loan_client;
DROP TRIGGER sourcing_evidence_no_delete ON sourcing_evidence;
DROP TRIGGER sourcing_followup_no_delete ON sourcing_followup;
DROP TRIGGER loan_client_event_append_only ON loan_client_event;
DROP TRIGGER sourcing_document_append_only ON sourcing_document;
DROP TRIGGER sourcing_assignment_append_only ON sourcing_assignment;
DROP TRIGGER sourcing_contact_append_only ON sourcing_contact;
"""


def backfill_stage(apps, schema_editor):
    P = apps.get_model("sourcing", "SourcedProspect")
    P.objects.filter(status="COMPLETED").update(stage="VERIFIED")
    P.objects.filter(status__in=["ASSIGNED", "IN_PROGRESS"]).update(stage="ASSIGNED")


class Migration(migrations.Migration):
    dependencies = [("sourcing", "0003_workflow_models")]
    operations = [
        migrations.RunSQL(GUARDS, UNGUARDS),
        migrations.RunPython(backfill_stage, migrations.RunPython.noop),
    ]
