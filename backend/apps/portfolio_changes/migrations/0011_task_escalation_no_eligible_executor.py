"""Portfolio Package 3 (Nov 2026): the NO_ELIGIBLE_EXECUTOR escalation.

An approved Operations task that has nobody eligible to execute it stays PENDING (never discarded,
cancelled, claimed or assigned) and gets an Admin-visible escalation.

  portfolio_changes_escalation.task_id     the escalated task (a NO_ELIGIBLE_EXECUTOR escalation);
  ...exec_review_id                        now nullable (a NO_ELIGIBLE_REVIEWER escalation keeps it);
  pchanges_escalation_target_chk           exactly one target, matching the reason code;
  pchanges_escalation_one_open_task        one open escalation per task;
  portfolio_changes_escalation_guard()     (CREATE OR REPLACE) both kinds; resolved once by an active
                                           Admin who is not a Boss holder, holds
                                           clients.approve_portfolio_review and is not involved in the
                                           review. It writes nothing else: no task, holdings or
                                           permission change, no execution authority for anyone.

Reverse restores the previous function and drops the column, but ONLY when no executor escalation
exists (data-based safeguard); otherwise it refuses before anything is changed."""

import importlib

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


_M6 = importlib.import_module("apps.portfolio_changes.migrations.0006_product_change_guards")
RAISE = _M6.RAISE
APPROVE_PERMISSION = """
    IF NOT (EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = NEW.resolved_by_id AND u.is_superuser)
            OR EXISTS (SELECT 1 FROM accounts_user_user_permissions up
                         JOIN auth_permission p ON p.id = up.permission_id
                         JOIN django_content_type ct ON ct.id = p.content_type_id
                        WHERE up.user_id = NEW.resolved_by_id
                          AND ct.app_label = 'clients' AND p.codename = 'approve_portfolio_review')
            OR EXISTS (SELECT 1 FROM accounts_user_groups ug
                         JOIN auth_group_permissions gp ON gp.group_id = ug.group_id
                         JOIN auth_permission p ON p.id = gp.permission_id
                         JOIN django_content_type ct ON ct.id = p.content_type_id
                        WHERE ug.user_id = NEW.resolved_by_id
                          AND ct.app_label = 'clients' AND p.codename = 'approve_portfolio_review')) THEN
        RAISE EXCEPTION 'an escalation is resolved by a holder of clients.approve_portfolio_review' {RAISE};
    END IF;
""".replace("{RAISE}", RAISE)

ESCALATION_GUARD_NEW = f"""
CREATE OR REPLACE FUNCTION portfolio_changes_escalation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    rv portfolio_changes_exec_review%ROWTYPE;
    t portfolio_changes_task%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_escalation rows are never deleted' {RAISE};
    END IF;
    IF NEW.exec_review_id IS NOT NULL THEN
        SELECT * INTO rv FROM portfolio_changes_exec_review WHERE id = NEW.exec_review_id;
        SELECT * INTO t FROM portfolio_changes_task WHERE id = rv.task_id;
    ELSE
        SELECT * INTO t FROM portfolio_changes_task WHERE id = NEW.task_id;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'OPEN' OR NEW.version <> 1 THEN
            RAISE EXCEPTION 'an escalation opens, open' {RAISE};
        END IF;
        IF NEW.exec_review_id IS NOT NULL THEN
            IF rv.id IS NULL OR rv.status <> 'PENDING' THEN
                RAISE EXCEPTION 'an escalation opens, open, for a review that is still pending' {RAISE};
            END IF;
        ELSIF t.id IS NULL OR t.status <> 'PENDING' THEN
            RAISE EXCEPTION 'an executor escalation opens for a task that is still pending' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'OPEN' OR NEW.status <> 'RESOLVED' THEN
        RAISE EXCEPTION 'an escalation is resolved once' {RAISE};
    END IF;
    IF NEW.exec_review_id IS DISTINCT FROM OLD.exec_review_id OR NEW.task_id IS DISTINCT FROM OLD.task_id
       OR NEW.reason_code <> OLD.reason_code OR NEW.opened_at <> OLD.opened_at THEN
        RAISE EXCEPTION 'the identity of an escalation never changes' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'an escalation change raises its version by one' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = NEW.resolved_by_id AND u.is_active)
       OR NOT EXISTS (SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
                       WHERE ug.user_id = NEW.resolved_by_id AND g.name = 'Admin')
       OR EXISTS (SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
                   WHERE ug.user_id = NEW.resolved_by_id AND g.name = 'Boss') THEN
        RAISE EXCEPTION 'only an active Admin who is not a Boss holder resolves an escalation' {RAISE};
    END IF;
    {APPROVE_PERMISSION}
    IF NEW.resolved_by_id = t.executed_by_id
       OR portfolio_changes_involved(t.portfolio_review_id, NEW.resolved_by_id) THEN
        RAISE EXCEPTION 'an uninvolved Admin resolves an escalation' {RAISE};
    END IF;
    RETURN NEW;
END $$;
"""

ESCALATION_GUARD_OLD = _M6.FORWARD[
    _M6.FORWARD.index("CREATE FUNCTION portfolio_changes_escalation_guard()"):
]
ESCALATION_GUARD_OLD = ESCALATION_GUARD_OLD[: ESCALATION_GUARD_OLD.index("END $$;") + len("END $$;")]
ESCALATION_GUARD_OLD = ESCALATION_GUARD_OLD.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)

STATEMENTS = [
    """
ALTER TABLE portfolio_changes_escalation
    ADD CONSTRAINT pchanges_escalation_target_chk CHECK (
        (exec_review_id IS NOT NULL AND task_id IS NULL AND reason_code = 'NO_ELIGIBLE_REVIEWER')
        OR (exec_review_id IS NULL AND task_id IS NOT NULL AND reason_code = 'NO_ELIGIBLE_EXECUTOR'))
""",
    ESCALATION_GUARD_NEW,
]
REVERSE_STATEMENTS = [
    ESCALATION_GUARD_OLD,
    "ALTER TABLE portfolio_changes_escalation DROP CONSTRAINT pchanges_escalation_target_chk",
]
FORWARD = "\n\n".join(STATEMENTS)


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any executor escalation exists."""
    count = (
        apps.get_model("portfolio_changes", "PortfolioEscalation")
        .objects.order_by()
        .filter(task__isnull=False)
        .count()
    )
    if count:
        raise RuntimeError(
            f"portfolio_changes 0011 cannot be reversed: {count} executor escalation(s) exist. Nothing "
            "was changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0010_cancellation_retry_and_positive_amounts"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="portfolioescalation",
            name="task",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="escalations",
                to="portfolio_changes.productchangetask",
            ),
        ),
        migrations.AlterField(
            model_name="portfolioescalation",
            name="exec_review",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="escalations",
                to="portfolio_changes.executionreview",
            ),
        ),
        migrations.AddConstraint(
            model_name="portfolioescalation",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "OPEN")),
                fields=("task",),
                name="pchanges_escalation_one_open_task",
            ),
        ),
        migrations.RunSQL(STATEMENTS, REVERSE_STATEMENTS),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
