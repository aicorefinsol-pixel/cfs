"""Release B (30 Oct 2026): portfolio reviews become change PROPOSALS with a Boss stage and an
Admin final decision. Schema only - no existing row is changed.

- PortfolioReview: statuses RECOMMENDED (Boss recommended, awaiting the Admin) and RETURNED
  (back to the proposer for a correction) added (max_length 10 -> 12); the open-review rule now
  covers DRAFT / SUBMITTED / RECOMMENDED / RETURNED; the decided-check covers the new statuses.
  The clients 0003 guard (a decided review never changes) is unchanged.
- PortfolioReviewRevision: one round of proposed changes; editable while DRAFT, frozen once
  SUBMITTED; never deleted (trigger).
- PortfolioProposalLine: one proposed metric change with its reason; only written while its
  revision is a DRAFT (trigger).
- PortfolioReviewDecision: append-only Boss / Admin decisions (trigger). A decision is never
  taken by the proposer or a submitter of the revision, and an Admin final decision is never
  taken by a holder of the Boss role (trigger; the service checks the same and more).
- New permission clients.recommend_portfolio_review (granted to Boss by accounts 0019).
Every new table is also protected against TRUNCATE. Reverse: drops the guards, the tables and the
new constraints and restores the previous ones; refused while any revision or decision exists
(that history would be lost - restore a backup instead) or while a review is RECOMMENDED or
RETURNED (the previous schema cannot hold those statuses).
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

REVISION_GUARD = """
CREATE FUNCTION clients_portfolio_revision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio review revisions are never deleted'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF OLD.status <> 'DRAFT' THEN
        RAISE EXCEPTION 'a submitted portfolio review revision is immutable'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.review_id <> OLD.review_id OR NEW.number <> OLD.number
       OR NEW.created_by_id <> OLD.created_by_id OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'the review, number and creator of a revision never change'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER clients_portfolio_revision_guard BEFORE UPDATE OR DELETE
    ON clients_portfolio_review_revision FOR EACH ROW
    EXECUTE FUNCTION clients_portfolio_revision_guard();

CREATE FUNCTION clients_portfolio_proposal_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    parent_status text;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.revision_id <> OLD.revision_id THEN
        RAISE EXCEPTION 'a proposal line never moves to another revision'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT status INTO parent_status FROM clients_portfolio_review_revision
        WHERE id = CASE WHEN TG_OP = 'INSERT' THEN NEW.revision_id ELSE OLD.revision_id END;
    IF parent_status IS DISTINCT FROM 'DRAFT' THEN
        RAISE EXCEPTION 'proposal lines change only while their revision is a draft'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER clients_portfolio_proposal_line_guard BEFORE INSERT OR UPDATE OR DELETE
    ON clients_portfolio_proposal_line FOR EACH ROW
    EXECUTE FUNCTION clients_portfolio_proposal_line_guard();

CREATE FUNCTION clients_portfolio_decision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
CREATE TRIGGER clients_portfolio_decision_guard BEFORE INSERT OR UPDATE OR DELETE
    ON clients_portfolio_review_decision FOR EACH ROW
    EXECUTE FUNCTION clients_portfolio_decision_guard();

CREATE FUNCTION clients_portfolio_workflow_no_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is never truncated', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END $$;
CREATE TRIGGER clients_portfolio_review_revision_no_truncate BEFORE TRUNCATE
    ON clients_portfolio_review_revision FOR EACH STATEMENT
    EXECUTE FUNCTION clients_portfolio_workflow_no_truncate();
CREATE TRIGGER clients_portfolio_proposal_line_no_truncate BEFORE TRUNCATE
    ON clients_portfolio_proposal_line FOR EACH STATEMENT
    EXECUTE FUNCTION clients_portfolio_workflow_no_truncate();
CREATE TRIGGER clients_portfolio_review_decision_no_truncate BEFORE TRUNCATE
    ON clients_portfolio_review_decision FOR EACH STATEMENT
    EXECUTE FUNCTION clients_portfolio_workflow_no_truncate();
"""

REVISION_GUARD_REVERSE = """
DROP TRIGGER clients_portfolio_review_decision_no_truncate ON clients_portfolio_review_decision;
DROP TRIGGER clients_portfolio_proposal_line_no_truncate ON clients_portfolio_proposal_line;
DROP TRIGGER clients_portfolio_review_revision_no_truncate ON clients_portfolio_review_revision;
DROP FUNCTION clients_portfolio_workflow_no_truncate();
DROP TRIGGER clients_portfolio_decision_guard ON clients_portfolio_review_decision;
DROP FUNCTION clients_portfolio_decision_guard();
DROP TRIGGER clients_portfolio_proposal_line_guard ON clients_portfolio_proposal_line;
DROP FUNCTION clients_portfolio_proposal_line_guard();
DROP TRIGGER clients_portfolio_revision_guard ON clients_portfolio_review_revision;
DROP FUNCTION clients_portfolio_revision_guard();
"""


def refuse_losing_history(apps, schema_editor):
    Revision = apps.get_model("clients", "PortfolioReviewRevision")
    Decision = apps.get_model("clients", "PortfolioReviewDecision")
    Review = apps.get_model("clients", "PortfolioReview")
    revisions, decisions = Revision.objects.count(), Decision.objects.count()
    new_status = Review.objects.filter(status__in=["RECOMMENDED", "RETURNED"]).count()
    if revisions or decisions or new_status:
        raise RuntimeError(
            f"clients 0006 reverse: {revisions} revision(s), {decisions} decision(s) and "
            f"{new_status} recommended/returned review(s) exist; reversing would lose that "
            "history. Nothing was changed - restore a backup instead.")



class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0005_client_field_presence"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="PortfolioProposalLine",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "metric",
                    models.CharField(
                        choices=[
                            ("AUM", "AUM"),
                            ("SIP", "SIP (per month)"),
                            ("INSURANCE_PREMIUM", "Insurance premium (per year)"),
                            ("LOAN_SANCTIONED", "Loan sanctioned"),
                            ("LOAN_OUTSTANDING", "Loan outstanding"),
                        ],
                        max_length=20,
                    ),
                ),
                ("old_state", models.CharField(blank=True, default="", max_length=16)),
                (
                    "old_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=18, null=True
                    ),
                ),
                ("old_as_of_date", models.DateField(blank=True, null=True)),
                (
                    "old_source_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=18, null=True
                    ),
                ),
                (
                    "old_source_frequency",
                    models.CharField(blank=True, default="", max_length=12),
                ),
                (
                    "new_state",
                    models.CharField(
                        choices=[
                            ("KNOWN", "Known"),
                            ("UNKNOWN", "Unknown"),
                            ("NOT_APPLICABLE", "Not applicable"),
                        ],
                        max_length=16,
                    ),
                ),
                (
                    "new_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=18, null=True
                    ),
                ),
                ("new_as_of_date", models.DateField()),
                (
                    "new_source_amount",
                    models.DecimalField(
                        blank=True, decimal_places=2, max_digits=18, null=True
                    ),
                ),
                (
                    "new_source_frequency",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("MONTHLY", "Monthly"),
                            ("QUARTERLY", "Quarterly"),
                            ("HALF_YEARLY", "Half-yearly"),
                            ("ANNUAL", "Annual"),
                        ],
                        default="",
                        max_length=12,
                    ),
                ),
                ("reason", models.TextField()),
                (
                    "evidence_reference",
                    models.CharField(blank=True, default="", max_length=500),
                ),
            ],
            options={
                "db_table": "clients_portfolio_proposal_line",
                "ordering": ["revision", "metric"],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="PortfolioReviewDecision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "stage",
                    models.CharField(
                        choices=[
                            ("BOSS", "Boss review"),
                            ("ADMIN", "Admin final decision"),
                        ],
                        max_length=8,
                    ),
                ),
                (
                    "action",
                    models.CharField(
                        choices=[
                            ("RECOMMEND", "Recommend to Admin"),
                            ("RETURN", "Return to the proposer"),
                            ("APPROVE", "Approve (final)"),
                            ("REJECT", "Reject (final)"),
                        ],
                        max_length=10,
                    ),
                ),
                ("comment", models.TextField()),
                ("recommendation", models.TextField(blank=True, default="")),
                ("field_comments", models.JSONField(blank=True, default=dict)),
                ("observed_portfolio_version", models.BigIntegerField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "clients_portfolio_review_decision",
                "ordering": ["review", "created_at", "id"],
                "default_permissions": (),
            },
        ),
        migrations.CreateModel(
            name="PortfolioReviewRevision",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("number", models.PositiveIntegerField()),
                (
                    "status",
                    models.CharField(
                        choices=[("DRAFT", "Draft"), ("SUBMITTED", "Submitted")],
                        default="DRAFT",
                        max_length=10,
                    ),
                ),
                ("notes", models.TextField(blank=True, default="")),
                ("confirms_no_change", models.BooleanField(default=False)),
                (
                    "base_portfolio_version",
                    models.BigIntegerField(blank=True, null=True),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("submitted_at", models.DateTimeField(blank=True, null=True)),
                ("version", models.PositiveIntegerField(default=1)),
            ],
            options={
                "db_table": "clients_portfolio_review_revision",
                "ordering": ["review", "number"],
                "default_permissions": (),
            },
        ),
        migrations.AlterModelOptions(
            name="client",
            options={
                "default_permissions": (),
                "ordering": ["-id"],
                "permissions": [
                    ("work_own_clients", "See and work the clients assigned to me"),
                    ("view_all_clients", "See every client"),
                    ("manage_all_clients", "Edit any client, including mobile and PAN"),
                    (
                        "reassign_client",
                        "Reassign a client to another Relationship Manager",
                    ),
                    ("deactivate_client", "Deactivate and reactivate clients"),
                    (
                        "override_duplicate_mobile",
                        "Approve a single-use duplicate-mobile conversion",
                    ),
                    (
                        "approve_portfolio_review",
                        "Approve or reject a submitted portfolio review",
                    ),
                    (
                        "recommend_portfolio_review",
                        "Recommend or return a submitted portfolio review (Boss stage)",
                    ),
                    (
                        "manage_client_options",
                        "Manage the Client Type and Potential lists",
                    ),
                    ("update_kyc", "Record a client's KYC status"),
                ],
            },
        ),
        migrations.RemoveConstraint(
            model_name="portfolioreview",
            name="clients_one_open_review",
        ),
        migrations.RemoveConstraint(
            model_name="portfolioreview",
            name="clients_review_decided_chk",
        ),
        migrations.AlterField(
            model_name="portfolioreview",
            name="status",
            field=models.CharField(
                choices=[
                    ("DRAFT", "Draft"),
                    ("SUBMITTED", "Submitted (awaiting Boss review)"),
                    ("RECOMMENDED", "Recommended (awaiting Admin final decision)"),
                    ("RETURNED", "Returned for correction"),
                    ("APPROVED", "Approved"),
                    ("REJECTED", "Rejected"),
                ],
                default="DRAFT",
                max_length=12,
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreview",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("status__in", ["DRAFT", "SUBMITTED", "RECOMMENDED", "RETURNED"])
                ),
                fields=("client",),
                name="clients_one_open_review_v2",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreview",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("decided_at__isnull", True),
                        ("decided_by__isnull", True),
                        (
                            "status__in",
                            ["DRAFT", "SUBMITTED", "RECOMMENDED", "RETURNED"],
                        ),
                    ),
                    models.Q(
                        ("decided_at__isnull", False),
                        ("decided_by__isnull", False),
                        ("status__in", ["APPROVED", "REJECTED"]),
                    ),
                    _connector="OR",
                ),
                name="clients_review_decided_chk_v2",
            ),
        ),
        migrations.AddField(
            model_name="portfolioreviewdecision",
            name="actor",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="portfolioreviewdecision",
            name="review",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="decisions",
                to="clients.portfolioreview",
            ),
        ),
        migrations.AddField(
            model_name="portfolioreviewrevision",
            name="created_by",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="portfolioreviewrevision",
            name="review",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="revisions",
                to="clients.portfolioreview",
            ),
        ),
        migrations.AddField(
            model_name="portfolioreviewrevision",
            name="submitted_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="portfolioreviewdecision",
            name="revision",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="decisions",
                to="clients.portfolioreviewrevision",
            ),
        ),
        migrations.AddField(
            model_name="portfolioproposalline",
            name="revision",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="lines",
                to="clients.portfolioreviewrevision",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreviewrevision",
            constraint=models.UniqueConstraint(
                fields=("review", "number"), name="clients_revision_number_uniq"
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreviewrevision",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "DRAFT")),
                fields=("review",),
                name="clients_revision_one_draft",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreviewrevision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("base_portfolio_version__isnull", True),
                        ("status", "DRAFT"),
                        ("submitted_at__isnull", True),
                        ("submitted_by__isnull", True),
                    ),
                    models.Q(
                        ("base_portfolio_version__isnull", False),
                        ("status", "SUBMITTED"),
                        ("submitted_at__isnull", False),
                        ("submitted_by__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="clients_revision_submitted_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreviewdecision",
            constraint=models.CheckConstraint(
                condition=models.Q(("comment", ""), _negated=True),
                name="clients_decision_comment_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreviewdecision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("action__in", ["RECOMMEND", "RETURN"]), ("stage", "BOSS")
                    ),
                    models.Q(
                        ("action__in", ["APPROVE", "RETURN", "REJECT"]),
                        ("stage", "ADMIN"),
                    ),
                    _connector="OR",
                ),
                name="clients_decision_stage_action_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioreviewdecision",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("action", "RETURN"), _negated=True),
                    models.Q(("recommendation", ""), _negated=True),
                    _connector="OR",
                ),
                name="clients_decision_return_recommendation_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioproposalline",
            constraint=models.UniqueConstraint(
                fields=("revision", "metric"), name="clients_proposal_one_per_metric"
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioproposalline",
            constraint=models.CheckConstraint(
                condition=models.Q(("reason", ""), _negated=True),
                name="clients_proposal_reason_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioproposalline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("new_amount__gte", 0),
                        ("new_amount__isnull", False),
                        ("new_state", "KNOWN"),
                    ),
                    models.Q(
                        models.Q(("new_state", "KNOWN"), _negated=True),
                        ("new_amount__isnull", True),
                    ),
                    _connector="OR",
                ),
                name="clients_proposal_state_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioproposalline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("new_source_amount__isnull", True),
                        ("new_source_frequency", ""),
                    ),
                    models.Q(
                        ("new_source_amount__isnull", False),
                        models.Q(("new_source_frequency", ""), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="clients_proposal_source_chk",
            ),
        ),
        migrations.RunSQL(REVISION_GUARD, REVISION_GUARD_REVERSE),
        # Last, so that on reverse it runs FIRST and refuses before anything is changed.
        migrations.RunPython(migrations.RunPython.noop, refuse_losing_history),
    ]
