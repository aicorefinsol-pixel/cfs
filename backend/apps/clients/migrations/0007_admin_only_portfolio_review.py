"""30 Oct 2026 (owner decision): the portfolio review is an ADMIN-ONLY workflow - a non-Boss Admin
recommends / returns a submitted proposal and approves / returns / rejects a recommended one (the
same Admin may do both); the Boss has no authority. Forward-only schema change; no row is read,
changed or deleted.

- Decision stage/action CHECK: ADMIN may now also RECOMMEND. The new constraint
  (clients_decision_stage_action_chk_v2) is a superset of the old one, so every existing row
  satisfies it; it is added BEFORE the old one is dropped, so the table is never unguarded.
  Existing BOSS-stage rows stay exactly as they are and stay readable.
- Decision guard trigger (CREATE OR REPLACE; the trigger stays attached): the proposer / submitter
  rule, the submitted-revision rule and the append-only rule are unchanged; the Boss rule now
  refuses a Boss holder at ANY stage (it only refused the ADMIN stage before); and a NEW decision
  can no longer be BOSS-stage (BOSS-stage rows are history). UPDATE / DELETE stay refused.
- Label-only changes (choices / permission description): no database effect.
Reverse: restores the previous guard and CHECK; refused while any ADMIN-stage RECOMMEND decision
exists (the previous schema cannot hold it - restore a backup instead).
"""

from django.db import migrations, models

NEW_GUARD = """
CREATE OR REPLACE FUNCTION clients_portfolio_decision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'portfolio review decisions are append-only'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.stage = 'BOSS' THEN
        RAISE EXCEPTION 'portfolio review decisions are taken at the ADMIN stage; BOSS-stage rows are history'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.revision_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clients_portfolio_review_revision r
        WHERE r.id = NEW.revision_id AND r.review_id = NEW.review_id
          AND r.status = 'SUBMITTED') THEN
        RAISE EXCEPTION 'a decision refers to a submitted revision of the same review'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM clients_portfolio_review_revision r
               WHERE r.review_id = NEW.review_id
                 AND (r.created_by_id = NEW.actor_id OR r.submitted_by_id = NEW.actor_id))
       OR EXISTS (SELECT 1 FROM clients_portfolio_review v
                  WHERE v.id = NEW.review_id
                    AND (v.created_by_id = NEW.actor_id OR v.submitted_by_id = NEW.actor_id)) THEN
        RAISE EXCEPTION 'the proposer or submitter of a portfolio review cannot decide it'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF EXISTS (
        SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
        WHERE ug.user_id = NEW.actor_id AND g.name = 'Boss') THEN
        RAISE EXCEPTION 'a Boss holder has no authority in portfolio reviews'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
"""

# The 0006 body, verbatim.
OLD_GUARD = """
CREATE OR REPLACE FUNCTION clients_portfolio_decision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'portfolio review decisions are append-only'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.revision_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clients_portfolio_review_revision r
        WHERE r.id = NEW.revision_id AND r.review_id = NEW.review_id
          AND r.status = 'SUBMITTED') THEN
        RAISE EXCEPTION 'a decision refers to a submitted revision of the same review'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM clients_portfolio_review_revision r
               WHERE r.review_id = NEW.review_id
                 AND (r.created_by_id = NEW.actor_id OR r.submitted_by_id = NEW.actor_id))
       OR EXISTS (SELECT 1 FROM clients_portfolio_review v
                  WHERE v.id = NEW.review_id
                    AND (v.created_by_id = NEW.actor_id OR v.submitted_by_id = NEW.actor_id)) THEN
        RAISE EXCEPTION 'the proposer or submitter of a portfolio review cannot decide it'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.stage = 'ADMIN' AND EXISTS (
        SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
        WHERE ug.user_id = NEW.actor_id AND g.name = 'Boss') THEN
        RAISE EXCEPTION 'a Boss holder cannot take the final portfolio decision'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
"""


def refuse_losing_history(apps, schema_editor):
    Decision = apps.get_model("clients", "PortfolioReviewDecision")
    admin_recommendations = Decision.objects.filter(stage="ADMIN", action="RECOMMEND").count()
    if admin_recommendations:
        raise RuntimeError(
            f"clients 0007 reverse: {admin_recommendations} ADMIN-stage RECOMMEND decision(s) "
            "exist; the previous schema cannot hold them. Nothing was changed - restore a backup "
            "instead.")


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0006_portfolio_review_workflow"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="client",
            options={
                "default_permissions": (),
                "ordering": ["-id"],
                "permissions": [
                    ("work_own_clients", "See and work the clients assigned to me"),
                    ("view_all_clients", "See every client"),
                    ("manage_all_clients", "Edit any client, including mobile and PAN"),
                    ("reassign_client", "Reassign a client to another Relationship Manager"),
                    ("deactivate_client", "Deactivate and reactivate clients"),
                    ("override_duplicate_mobile",
                     "Approve a single-use duplicate-mobile conversion"),
                    ("approve_portfolio_review",
                     "Approve or reject a submitted portfolio review"),
                    ("recommend_portfolio_review",
                     "Recommend or return a submitted portfolio review (Admin)"),
                    ("manage_client_options", "Manage the Client Type and Potential lists"),
                    ("update_kyc", "Record a client's KYC status"),
                ],
            },
        ),
        migrations.AlterField(
            model_name="portfolioreview",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "Draft"),
                    ("SUBMITTED", "Submitted (awaiting Admin recommendation)"),
                    ("RECOMMENDED", "Recommended (awaiting Admin final decision)"),
                    ("RETURNED", "Returned for correction"),
                    ("APPROVED", "Approved"),
                    ("REJECTED", "Rejected"),
                ],
                default="DRAFT",
                max_length=12,
            ),
        ),
        migrations.AlterField(
            model_name="portfolioreviewdecision",
            name="action",
            field=models.CharField(
                choices=[
                    ("RECOMMEND", "Recommend for final decision"),
                    ("RETURN", "Return to the proposer"),
                    ("APPROVE", "Approve (final)"),
                    ("REJECT", "Reject (final)"),
                ],
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="portfolioreviewdecision",
            name="stage",
            field=models.CharField(
                choices=[("BOSS", "Boss review (historical)"), ("ADMIN", "Admin decision")],
                max_length=8,
            ),
        ),
        # Add the wider CHECK first, then drop the old one: never unguarded.
        migrations.AddConstraint(
            model_name="portfolioreviewdecision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("action__in", ["RECOMMEND", "RETURN"]), ("stage", "BOSS")),
                    models.Q(
                        ("action__in", ["RECOMMEND", "APPROVE", "RETURN", "REJECT"]),
                        ("stage", "ADMIN"),
                    ),
                    _connector="OR",
                ),
                name="clients_decision_stage_action_chk_v2",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="portfolioreviewdecision",
            name="clients_decision_stage_action_chk",
        ),
        migrations.RunSQL(NEW_GUARD, OLD_GUARD),
        # Last, so that on reverse it runs FIRST and refuses before anything is changed.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_history),
    ]
