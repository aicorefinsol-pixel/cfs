"""Portfolio Package 3 (Nov 2026): cancellation and retry of Operations tasks, strictly positive amounts.

  portfolio_changes_task.status        gains CANCELLED. Only through an APPROVED cancellation request;
                                       the task row, its events and every other record are kept (nothing
                                       is deleted, a cancelled task is never reactivated).
  portfolio_changes_task.retry_of_id   a FRESH task that retries a cancelled one (it still came from a new
                                       review and a new whole-review Accept All).
  portfolio_changes_line.retry_of_task a section that proposes the retry.
  portfolio_changes_cancellation       the request: reason mandatory; decided once by an active, authorized,
                                       uninvolved Admin who is neither the requester nor a Boss.
  pchanges_task_amount_chk             executed_amount is NULL (not available) or strictly > 0.
  portfolio_changes_task_guard         (CREATE OR REPLACE, from its 0008 text plus asserted additions)
                                       PENDING -> CANCELLED needs an APPROVED request; PENDING -> EXECUTED is
                                       refused while a cancellation request is pending.
  portfolio_holdings_post_baseline()   (CREATE OR REPLACE, from its 0009 text) a cancelled task no longer
                                       blocks a rebaseline.

Reverse restores the previous texts, but ONLY when no cancellation request, cancelled task or retry link
exists (data-based safeguard); otherwise it refuses before anything is changed. It never reads a setting
or a feature flag."""

import importlib

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


_M8 = importlib.import_module("apps.portfolio_changes.migrations.0008_redemption_and_sip_stop_actions")
_M9 = importlib.import_module("apps.portfolio_changes.migrations.0009_rebaseline_safeguard")
RAISE = _M8.RAISE


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


TASK_GUARD_OLD = _M8.TASK_GUARD_NEW
POST_BASELINE_OLD = _M9.POST_BASELINE_NEW

TASK_GUARD_NEW = _replace_once(
    _replace_once(
        _replace_once(
            TASK_GUARD_OLD,
            "        RETURN NEW;\n    END IF;\n    -- UPDATE\n    IF OLD.status <> 'PENDING' OR NEW.status <> 'EXECUTED' THEN\n",
            "        IF NEW.retry_of_id IS NOT NULL AND NOT EXISTS (\n"
            "               SELECT 1 FROM portfolio_changes_task o\n"
            "                WHERE o.id = NEW.retry_of_id AND o.status = 'CANCELLED'\n"
            "                  AND o.client_id = NEW.client_id) THEN\n"
            "            RAISE EXCEPTION 'a retry follows a cancelled task of the same client' " + RAISE + ";\n"
            "        END IF;\n"
            "        RETURN NEW;\n    END IF;\n    -- UPDATE\n"
            "    IF NEW.retry_of_id IS DISTINCT FROM OLD.retry_of_id THEN\n"
            "        RAISE EXCEPTION 'the retry link of a task never changes' " + RAISE + ";\n"
            "    END IF;\n"
            "    IF OLD.status = 'PENDING' AND NEW.status = 'CANCELLED' THEN\n"
            "        IF NEW.line_id <> OLD.line_id OR NEW.portfolio_review_id <> OLD.portfolio_review_id\n"
            "           OR NEW.client_id <> OLD.client_id OR NEW.created_at <> OLD.created_at THEN\n"
            "            RAISE EXCEPTION 'the identity of a task never changes' " + RAISE + ";\n"
            "        END IF;\n"
            "        IF NEW.version <> OLD.version + 1 THEN\n"
            "            RAISE EXCEPTION 'a task change raises its version by one' " + RAISE + ";\n"
            "        END IF;\n"
            "        IF NOT EXISTS (SELECT 1 FROM portfolio_changes_cancellation c\n"
            "                        WHERE c.task_id = NEW.id AND c.status = 'APPROVED') THEN\n"
            "            RAISE EXCEPTION 'a task is cancelled only through an approved cancellation request' "
            + RAISE + ";\n"
            "        END IF;\n"
            "        RETURN NEW;\n"
            "    END IF;\n"
            "    IF OLD.status <> 'PENDING' OR NEW.status <> 'EXECUTED' THEN\n",
        ),
        "    PERFORM portfolio_changes_check_ops_actor(NEW.executed_by_id);\n",
        "    PERFORM portfolio_changes_check_ops_actor(NEW.executed_by_id);\n"
        "    IF EXISTS (SELECT 1 FROM portfolio_changes_cancellation c\n"
        "                WHERE c.task_id = NEW.id AND c.status = 'PENDING') THEN\n"
        "        RAISE EXCEPTION 'a task with a pending cancellation request is not executed' " + RAISE + ";\n"
        "    END IF;\n",
    ),
    "    SELECT * INTO l FROM portfolio_changes_line WHERE id = NEW.line_id;\n",
    "    SELECT * INTO l FROM portfolio_changes_line WHERE id = NEW.line_id;\n",
)

POST_BASELINE_NEW = _replace_once(
    POST_BASELINE_OLD,
    "t.client_id = s.client_id AND t.status <> 'EXECUTED')",
    "t.client_id = s.client_id AND t.status NOT IN ('EXECUTED', 'CANCELLED'))",
)

CANCELLATION_GUARD = f"""
CREATE FUNCTION portfolio_changes_cancellation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    t portfolio_changes_task%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'portfolio_changes_cancellation rows are never deleted' {RAISE};
    END IF;
    SELECT * INTO t FROM portfolio_changes_task WHERE id = NEW.task_id;
    PERFORM pg_advisory_xact_lock(hashtextextended('pholdings_client:' || t.client_id::text, 0));
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'PENDING' OR NEW.version <> 1 OR NEW.decided_by_id IS NOT NULL
           OR NEW.decided_at IS NOT NULL OR NEW.decision_note <> '' THEN
            RAISE EXCEPTION 'a cancellation request starts pending' {RAISE};
        END IF;
        IF t.status <> 'PENDING' THEN
            RAISE EXCEPTION 'only a pending task can be cancelled' {RAISE};
        END IF;
        PERFORM portfolio_changes_check_ops_actor(NEW.requested_by_id);
        IF portfolio_changes_involved(t.portfolio_review_id, NEW.requested_by_id) THEN
            RAISE EXCEPTION 'whoever proposed, submitted or decided the review cannot act on its tasks' {RAISE};
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status <> 'PENDING' OR NEW.status NOT IN ('APPROVED', 'REJECTED') THEN
        RAISE EXCEPTION 'a cancellation request is decided once' {RAISE};
    END IF;
    IF NEW.task_id <> OLD.task_id OR NEW.requested_by_id <> OLD.requested_by_id
       OR NEW.reason <> OLD.reason OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'the identity of a cancellation request never changes' {RAISE};
    END IF;
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'a cancellation change raises its version by one' {RAISE};
    END IF;
    IF NOT EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = NEW.decided_by_id AND u.is_active)
       OR NOT EXISTS (SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
                       WHERE ug.user_id = NEW.decided_by_id AND g.name = 'Admin')
       OR EXISTS (SELECT 1 FROM accounts_user_groups ug JOIN auth_group g ON g.id = ug.group_id
                   WHERE ug.user_id = NEW.decided_by_id AND g.name = 'Boss') THEN
        RAISE EXCEPTION 'only an active Admin who is not a Boss holder decides a cancellation' {RAISE};
    END IF;
    -- the same authority the service checks (user.has_perm): clients.approve_portfolio_review,
    -- held directly, through a group, or by a superuser
    IF NOT (EXISTS (SELECT 1 FROM accounts_user u WHERE u.id = NEW.decided_by_id AND u.is_superuser)
            OR EXISTS (SELECT 1 FROM accounts_user_user_permissions up
                         JOIN auth_permission p ON p.id = up.permission_id
                         JOIN django_content_type ct ON ct.id = p.content_type_id
                        WHERE up.user_id = NEW.decided_by_id
                          AND ct.app_label = 'clients' AND p.codename = 'approve_portfolio_review')
            OR EXISTS (SELECT 1 FROM accounts_user_groups ug
                         JOIN auth_group_permissions gp ON gp.group_id = ug.group_id
                         JOIN auth_permission p ON p.id = gp.permission_id
                         JOIN django_content_type ct ON ct.id = p.content_type_id
                        WHERE ug.user_id = NEW.decided_by_id
                          AND ct.app_label = 'clients' AND p.codename = 'approve_portfolio_review')) THEN
        RAISE EXCEPTION 'a cancellation is decided by a holder of clients.approve_portfolio_review' {RAISE};
    END IF;
    IF NEW.decided_by_id = NEW.requested_by_id
       OR portfolio_changes_involved(t.portfolio_review_id, NEW.decided_by_id) THEN
        RAISE EXCEPTION 'an uninvolved Admin other than the requester decides a cancellation' {RAISE};
    END IF;
    IF NEW.status = 'APPROVED' AND t.status <> 'PENDING' THEN
        RAISE EXCEPTION 'only a pending task can be cancelled' {RAISE};
    END IF;
    RETURN NEW;
END $$;
"""

STATEMENTS = [
    # strictly positive: NULL means "not available"; zero is never a monetary execution
    "ALTER TABLE portfolio_changes_task DROP CONSTRAINT pchanges_task_amount_chk",
    "ALTER TABLE portfolio_changes_task ADD CONSTRAINT pchanges_task_amount_chk "
    "CHECK (executed_amount IS NULL OR executed_amount > 0)",
    "ALTER TABLE portfolio_changes_task DROP CONSTRAINT pchanges_task_status_chk",
    """
ALTER TABLE portfolio_changes_task
    ADD CONSTRAINT pchanges_task_status_chk CHECK (
        (status = 'PENDING' AND executed_by_id IS NULL AND executed_at IS NULL
            AND execution_date IS NULL AND closure = '' AND executed_amount IS NULL
            AND identifier_kind = '' AND identifier_value = '' AND identifier_key = ''
            AND execution_evidence = '' AND execution_remarks = '')
        OR (status = 'CANCELLED' AND executed_by_id IS NULL AND executed_at IS NULL
            AND execution_date IS NULL AND closure = '' AND executed_amount IS NULL
            AND identifier_kind = '' AND identifier_value = '' AND identifier_key = ''
            AND execution_evidence = '' AND execution_remarks = '')
        OR (status = 'EXECUTED' AND executed_by_id IS NOT NULL AND executed_at IS NOT NULL
            AND execution_date IS NOT NULL AND btrim(execution_evidence) <> ''))
""",
    """
ALTER TABLE portfolio_changes_cancellation
    ADD CONSTRAINT pchanges_cancel_status_chk CHECK (
        (status = 'PENDING' AND decided_by_id IS NULL AND decided_at IS NULL AND decision_note = '')
        OR (status IN ('APPROVED', 'REJECTED') AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL
            AND btrim(decision_note) <> '')),
    ADD CONSTRAINT pchanges_cancel_reason_chk CHECK (btrim(reason) <> '')
""",
    TASK_GUARD_NEW,
    POST_BASELINE_NEW,
    CANCELLATION_GUARD,
    "CREATE TRIGGER portfolio_changes_cancellation_guard BEFORE INSERT OR UPDATE OR DELETE "
    "ON portfolio_changes_cancellation FOR EACH ROW EXECUTE FUNCTION portfolio_changes_cancellation_guard()",
    "CREATE TRIGGER portfolio_changes_cancellation_no_truncate BEFORE TRUNCATE "
    "ON portfolio_changes_cancellation FOR EACH STATEMENT EXECUTE FUNCTION portfolio_changes_no_truncate()",
]
REVERSE_STATEMENTS = [
    "DROP TRIGGER portfolio_changes_cancellation_no_truncate ON portfolio_changes_cancellation",
    "DROP TRIGGER portfolio_changes_cancellation_guard ON portfolio_changes_cancellation",
    "DROP FUNCTION portfolio_changes_cancellation_guard()",
    POST_BASELINE_OLD,
    TASK_GUARD_OLD,
    "ALTER TABLE portfolio_changes_cancellation DROP CONSTRAINT pchanges_cancel_reason_chk, "
    "DROP CONSTRAINT pchanges_cancel_status_chk",
    "ALTER TABLE portfolio_changes_task DROP CONSTRAINT pchanges_task_status_chk",
    _M8.STATUS_CHK_NEW_ADD,
    "ALTER TABLE portfolio_changes_task DROP CONSTRAINT pchanges_task_amount_chk",
    "ALTER TABLE portfolio_changes_task ADD CONSTRAINT pchanges_task_amount_chk "
    "CHECK (executed_amount IS NULL OR executed_amount >= 0)",
]
FORWARD = "\n\n".join(STATEMENTS)


def refuse_forward_with_zero_amounts(apps, schema_editor):
    """The strictly-positive rule cannot be added over an existing zero amount: fix the data first."""
    count = (
        apps.get_model("portfolio_changes", "ProductChangeTask")
        .objects.order_by()
        .filter(executed_amount__lte=0)
        .count()
    )
    if count:
        raise RuntimeError(
            f"portfolio_changes 0010 cannot be applied: {count} task(s) record a zero executed amount. "
            "Nothing was changed. Correct them first (a missing amount is NULL, never zero)."
        )


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any cancellation request, cancelled task or retry link exists."""
    task = apps.get_model("portfolio_changes", "ProductChangeTask").objects.order_by()
    count = (
        apps.get_model("portfolio_changes", "TaskCancellationRequest").objects.count()
        + task.filter(status="CANCELLED").count()
        + task.filter(retry_of__isnull=False).count()
        + apps.get_model("portfolio_changes", "ProductChangeLine")
        .objects.order_by()
        .filter(retry_of_task__isnull=False)
        .count()
    )
    if count:
        raise RuntimeError(
            f"portfolio_changes 0010 cannot be reversed: {count} cancellation request(s), cancelled "
            "task(s) or retry link(s) exist. Nothing was changed. Fix forward with a new migration, or "
            "restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0009_rebaseline_safeguard"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(refuse_forward_with_zero_amounts, migrations.RunPython.noop),
        migrations.AddField(
            model_name="productchangeline",
            name="retry_of_task",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="portfolio_changes.productchangetask",
            ),
        ),
        migrations.AddField(
            model_name="productchangetask",
            name="retry_of",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="retries",
                to="portfolio_changes.productchangetask",
            ),
        ),
        migrations.AlterField(
            model_name="productchangetask",
            name="status",
            field=models.CharField(
                choices=[
                    ("PENDING", "Pending"),
                    ("EXECUTED", "Executed"),
                    ("CANCELLED", "Cancelled"),
                ],
                default="PENDING",
                max_length=9,
            ),
        ),
        migrations.CreateModel(
            name="TaskCancellationRequest",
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
                    "status",
                    models.CharField(
                        choices=[
                            ("PENDING", "Pending"),
                            ("APPROVED", "Approved"),
                            ("REJECTED", "Rejected"),
                        ],
                        default="PENDING",
                        max_length=8,
                    ),
                ),
                ("reason", models.TextField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("decision_note", models.TextField(blank=True, default="")),
                ("version", models.PositiveIntegerField(default=1)),
                (
                    "decided_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "requested_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "task",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="cancellation_requests",
                        to="portfolio_changes.productchangetask",
                    ),
                ),
            ],
            options={
                "db_table": "portfolio_changes_cancellation",
                "ordering": ["id"],
                "default_permissions": (),
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("status", "PENDING")),
                        fields=("task",),
                        name="pchanges_cancel_one_pending",
                    )
                ],
            },
        ),
        migrations.AddConstraint(
            model_name="productchangetask",
            constraint=models.UniqueConstraint(
                condition=models.Q(("retry_of__isnull", False)),
                fields=("retry_of",),
                name="pchanges_task_one_live_retry",
            ),
        ),
        migrations.RunSQL(STATEMENTS, REVERSE_STATEMENTS),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
