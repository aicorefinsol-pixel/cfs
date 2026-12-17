"""Portfolio Package 3 follow-up (Nov 2026): redemption / exit and SIP stop as ACTIONS of the review.

They go through the same RM review -> Admin Accept All / Reject All -> Operations execution workflow;
they are actions inside the existing change areas, not new areas.

  portfolio_changes_line     new columns action ("" = change / switch, PARTIAL_REDEMPTION,
                             FULL_REDEMPTION, SIP_STOP), stop_source and stop_id (the one SIP commitment a
                             SIP Stop names). A redemption names the existing holding and NO new product;
                             a SIP Stop names a commitment and NO holding. CHECKs state both.
  functions (CREATE OR REPLACE, from their 0007 / 0006 text plus asserted changes; no table or trigger
  changes):
    portfolio_changes_line_guard      the actions are valid for the area; a redemption needs an existing
                                      holding of the area's asset class; a SIP Stop none; the active-product
                                      test applies to a change / switch only.
    portfolio_changes_task_guard      a redemption or stop names no new identifier; its closure follows
                                      the approved action (a partial redemption records the executed
                                      amount, a SIP Stop none).
    portfolio_changes_post_execution  a redemption posts ONLY the existing side (partial: the known
                                      amount minus the executed amount, never negative and never
                                      invented; full: the entry is closed, nothing is deleted) and the
                                      executed amount is kept in the entry's evidence. A SIP Stop posts
                                      nothing: it ends future monthly contributions and leaves every
                                      accumulated holding unchanged.
  pchanges_task_status_chk   no longer demands an identifier (a redemption / stop has none); the task
                             guard demands it for a change / switch.

Reverse restores the previous functions and constraint, but ONLY when no redemption or SIP Stop section
exists (data-based safeguard); otherwise it refuses before anything is changed. It never reads a setting
or a feature flag."""

import importlib
import re

from django.db import migrations, models


_M6 = importlib.import_module("apps.portfolio_changes.migrations.0006_product_change_guards")
_M7 = importlib.import_module("apps.portfolio_changes.migrations.0007_sip_and_sanction_posting")
RAISE = _M6.RAISE


def _function(sql, name):
    match = re.search(rf"CREATE (?:OR REPLACE )?FUNCTION {name}\(.*?END \$\$;", sql, flags=re.S)
    assert match, name
    return match.group(0).replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


LINE_GUARD_OLD = _function(_M6.FORWARD, "portfolio_changes_line_guard")
TASK_GUARD_OLD = _M7.TASK_GUARD_NEW
POST_EXECUTION_OLD = _M7.POST_EXECUTION_NEW

LINE_GUARD_NEW = _replace_once(
    _replace_once(
        LINE_GUARD_OLD,
        "    IF NEW.existing_position_id IS NOT NULL THEN\n        SELECT client_id, asset_class INTO v_pos_client, v_pos_class\n",
        "    IF NEW.action IN ('PARTIAL_REDEMPTION', 'FULL_REDEMPTION') THEN\n"
        "        IF NEW.area NOT IN ('LUMP_SUM', 'INSURANCE_PREMIUM_COVER', 'LOAN_OUTSTANDING')\n"
        "           OR NEW.existing_position_id IS NULL THEN\n"
        "            RAISE EXCEPTION 'a redemption names an existing holding of a value area' " + RAISE + ";\n"
        "        END IF;\n"
        "    ELSIF NEW.action = 'SIP_STOP' THEN\n"
        "        IF NEW.area <> 'SIP_MONTHLY' OR NEW.existing_position_id IS NOT NULL THEN\n"
        "            RAISE EXCEPTION 'a SIP stop names one SIP commitment, not a holding' " + RAISE + ";\n"
        "        END IF;\n"
        "    ELSIF NEW.action <> '' THEN\n"
        "        RAISE EXCEPTION 'unknown section action' " + RAISE + ";\n"
        "    END IF;\n"
        "    IF NEW.existing_position_id IS NOT NULL THEN\n        SELECT client_id, asset_class INTO v_pos_client, v_pos_class\n",
    ),
    "    IF NEW.product_id IS NOT NULL AND NOT EXISTS (\n",
    "    IF NEW.action = '' AND NEW.product_id IS NOT NULL AND NOT EXISTS (\n",
)

TASK_GUARD_NEW = _replace_once(
    _replace_once(
        TASK_GUARD_OLD,
        "    IF NEW.identifier_kind NOT IN (CASE v_class WHEN",
        "    IF l.action = '' AND (btrim(NEW.identifier_value) = '' OR NEW.identifier_kind = '') THEN\n"
        "        RAISE EXCEPTION 'a change names the folio, account, policy or loan it opens' " + RAISE + ";\n"
        "    END IF;\n"
        "    IF l.action = '' AND NEW.identifier_kind NOT IN (CASE v_class WHEN",
    ),
    "    v_existing_value := l.existing_position_id IS NOT NULL\n",
    "    IF l.action IN ('PARTIAL_REDEMPTION', 'FULL_REDEMPTION') THEN\n"
    "        IF NEW.closure <> (CASE l.action WHEN 'PARTIAL_REDEMPTION' THEN 'PARTIAL' ELSE 'FULL' END) THEN\n"
    "            RAISE EXCEPTION 'a redemption is recorded as the approved partial or full action' " + RAISE + ";\n"
    "        END IF;\n"
    "        IF l.action = 'PARTIAL_REDEMPTION' AND NEW.executed_amount IS NULL THEN\n"
    "            RAISE EXCEPTION 'a partial redemption records the executed amount' " + RAISE + ";\n"
    "        END IF;\n"
    "        RETURN NEW;\n"
    "    END IF;\n"
    "    IF l.action = 'SIP_STOP' THEN\n"
    "        IF NEW.closure <> '' OR NEW.executed_amount IS NOT NULL THEN\n"
    "            RAISE EXCEPTION 'a SIP stop has no closure and no amount' " + RAISE + ";\n"
    "        END IF;\n"
    "        RETURN NEW;\n"
    "    END IF;\n"
    "    v_existing_value := l.existing_position_id IS NOT NULL\n",
)

POST_EXECUTION_NEW = _replace_once(
    _replace_once(
        POST_EXECUTION_OLD,
        "        'target', 'TASK', 'kind', 'EXECUTION', 'version', 1, 'reference', NEW.execution_evidence));\n",
        "        'target', 'TASK', 'kind', 'EXECUTION', 'version', 1, 'reference', NEW.execution_evidence,\n"
        "        'executed_amount', NEW.executed_amount));\n",
    ),
    "    -- the RECOMMENDED side: the position of the recommended product under the identifier given\n",
    "    IF l.action IN ('PARTIAL_REDEMPTION', 'FULL_REDEMPTION') THEN\n"
    "        RETURN NULL;  -- a redemption has no recommended side\n"
    "    END IF;\n"
    "    -- the RECOMMENDED side: the position of the recommended product under the identifier given\n",
)

STATUS_CHK_NEW_ADD = """
ALTER TABLE portfolio_changes_task
    ADD CONSTRAINT pchanges_task_status_chk CHECK (
        (status = 'PENDING' AND executed_by_id IS NULL AND executed_at IS NULL
            AND execution_date IS NULL AND closure = '' AND executed_amount IS NULL
            AND identifier_kind = '' AND identifier_value = '' AND identifier_key = ''
            AND execution_evidence = '' AND execution_remarks = '')
        OR (status = 'EXECUTED' AND executed_by_id IS NOT NULL AND executed_at IS NOT NULL
            AND execution_date IS NOT NULL AND btrim(execution_evidence) <> ''))
"""
STATUS_CHK_OLD_ADD = """
ALTER TABLE portfolio_changes_task
    ADD CONSTRAINT pchanges_task_status_chk CHECK (
        (status = 'PENDING' AND executed_by_id IS NULL AND executed_at IS NULL
            AND execution_date IS NULL AND closure = '' AND executed_amount IS NULL
            AND identifier_kind = '' AND identifier_value = '' AND identifier_key = ''
            AND execution_evidence = '' AND execution_remarks = '')
        OR (status = 'EXECUTED' AND executed_by_id IS NOT NULL AND executed_at IS NOT NULL
            AND execution_date IS NOT NULL AND btrim(identifier_value) <> ''
            AND btrim(execution_evidence) <> ''))
"""

# one statement per item: Django's own SQL splitter would cut a function body that contains CASE ... END
FORWARD_STATEMENTS = [
    "ALTER TABLE portfolio_changes_task DROP CONSTRAINT pchanges_task_status_chk",
    STATUS_CHK_NEW_ADD,
    LINE_GUARD_NEW,
    TASK_GUARD_NEW,
    POST_EXECUTION_NEW,
]
REVERSE_STATEMENTS = [
    LINE_GUARD_OLD,
    TASK_GUARD_OLD,
    POST_EXECUTION_OLD,
    "ALTER TABLE portfolio_changes_task DROP CONSTRAINT pchanges_task_status_chk",
    STATUS_CHK_OLD_ADD,
]
FORWARD = "\n\n".join(FORWARD_STATEMENTS)  # the text the precheck compares the functions with
REVERSE = "\n\n".join(REVERSE_STATEMENTS)


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any redemption or SIP Stop section exists."""
    count = (
        apps.get_model("portfolio_changes", "ProductChangeLine")
        .objects.order_by()
        .exclude(action="")
        .count()
    )
    if count:
        raise RuntimeError(
            f"portfolio_changes 0008 cannot be reversed: {count} redemption / SIP stop section(s) exist, "
            "and the previous rules cannot represent them. Nothing was changed. Fix forward with a new "
            "migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("clients", "0008_one_terminal_decision_per_review"),
        ("crm", "0005_rm_schedule"),
        ("portfolio_changes", "0007_sip_and_sanction_posting"),
        ("portfolio_holdings", "0010_loan_sanctioned_value_kind"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="productchangeline",
            name="pchanges_line_product_chk",
        ),
        migrations.AddField(
            model_name="productchangeline",
            name="action",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="productchangeline",
            name="stop_id",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="productchangeline",
            name="stop_source",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddConstraint(
            model_name="productchangeline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("action", ""), _negated=True),
                    models.Q(("manual_product_name", ""), ("product__isnull", False)),
                    models.Q(
                        ("product__isnull", True),
                        models.Q(("manual_product_name", ""), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="pchanges_line_product_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="productchangeline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "action__in",
                        ["", "PARTIAL_REDEMPTION", "FULL_REDEMPTION", "SIP_STOP"],
                    )
                ),
                name="pchanges_line_action_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="productchangeline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("action", "SIP_STOP"),
                        ("existing_position__isnull", True),
                        ("stop_id__isnull", False),
                        ("stop_source__in", ["BASELINE_MANDATE", "EXECUTED_TASK"]),
                    ),
                    models.Q(
                        models.Q(("action", "SIP_STOP"), _negated=True),
                        ("stop_id__isnull", True),
                        ("stop_source", ""),
                    ),
                    _connector="OR",
                ),
                name="pchanges_line_stop_chk",
            ),
        ),
        migrations.AddConstraint(
            model_name="productchangeline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("action__in", ["PARTIAL_REDEMPTION", "FULL_REDEMPTION"]),
                        _negated=True,
                    ),
                    ("existing_position__isnull", False),
                    _connector="OR",
                ),
                name="pchanges_line_redemption_chk",
            ),
        ),
        migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
