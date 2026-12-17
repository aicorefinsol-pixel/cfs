"""Loan P4: the communication log (LN-22) and the Wednesday reviews are append-only."""

from django.db import migrations

GUARDS = """
CREATE TRIGGER sourcing_loan_log_append_only BEFORE UPDATE OR DELETE ON sourcing_loan_log
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_loan_review_append_only BEFORE UPDATE OR DELETE ON sourcing_loan_review
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_loan_review_line_append_only BEFORE UPDATE OR DELETE ON sourcing_loan_review_line
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_mutation();
CREATE TRIGGER sourcing_loan_case_no_delete BEFORE DELETE ON sourcing_loan_case
    FOR EACH ROW EXECUTE FUNCTION sourcing_block_delete();
"""
UNGUARDS = """
DROP TRIGGER sourcing_loan_case_no_delete ON sourcing_loan_case;
DROP TRIGGER sourcing_loan_review_line_append_only ON sourcing_loan_review_line;
DROP TRIGGER sourcing_loan_review_append_only ON sourcing_loan_review;
DROP TRIGGER sourcing_loan_log_append_only ON sourcing_loan_log;
"""


class Migration(migrations.Migration):
    dependencies = [("sourcing", "0007_loan_p4")]
    operations = [migrations.RunSQL(GUARDS, UNGUARDS)]
