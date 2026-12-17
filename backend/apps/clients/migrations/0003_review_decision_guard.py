"""Round 3 (19 Oct 2026, WS-B): an APPROVED or REJECTED portfolio review is final.

clients/portfolio.decide_review is the only transition into APPROVED / REJECTED and no code
changes a decided review afterwards; the database now refuses any UPDATE of a decided review
(its snapshot values were already immutable, and reviews were already never deleted:
clients 0001). DRAFT -> SUBMITTED -> APPROVED/REJECTED is unchanged.

No row is changed by this migration (trigger only). Reverse: drops the trigger and function.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION clients_portfolio_review_decided_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status IN ('APPROVED', 'REJECTED') THEN
        RAISE EXCEPTION 'a decided portfolio review cannot be changed'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER clients_portfolio_review_decided_guard BEFORE UPDATE ON clients_portfolio_review
    FOR EACH ROW EXECUTE FUNCTION clients_portfolio_review_decided_guard();
"""

REVERSE = """
DROP TRIGGER clients_portfolio_review_decided_guard ON clients_portfolio_review;
DROP FUNCTION clients_portfolio_review_decided_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("clients", "0002_seed_client_choices")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
