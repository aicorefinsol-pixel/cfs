"""Portfolio Package 3 follow-up (Nov 2026): the execution posting of SIP and Loan Sanctioned changes.

Replaces two functions of 0006 (CREATE OR REPLACE; no table, column, trigger or row changes):

  portfolio_changes_post_execution
    * SIP (Monthly): a monthly SIP contribution is NOT a holding value, so executing it posts NO ledger
      entry and creates no position. The commitment is the executed task itself (counted in the
      cumulative monthly SIP of its product by the holdings read model, once, by task id).
    * Loan Sanctioned: posts a LOAN_SANCTIONED entry (portfolio_holdings 0010). It never creates a
      LOAN_OUTSTANDING entry and never derives an outstanding amount from the sanction.
    * Each side replaces the current entry of ITS OWN value kind, so a loan holds a sanctioned and an
      outstanding amount side by side.
  portfolio_changes_task_guard
    * for Loan Sanctioned the full/partial closure is OPTIONAL when an existing loan is named (empty =
      the existing loan is untouched); it is still refused without an existing product.

Reverse restores the 0006 text of both functions, but ONLY when no SIP-area or Loan-Sanctioned task has
been executed (data-based safeguard); otherwise it refuses before anything is changed. It never reads a
setting or a feature flag."""

import importlib
import re

from django.db import migrations

_M6 = importlib.import_module("apps.portfolio_changes.migrations.0006_product_change_guards")
RAISE = _M6.RAISE


def _function(sql, name):
    match = re.search(rf"CREATE (?:OR REPLACE )?FUNCTION {name}\(.*?END \$\$;", sql, flags=re.S)
    assert match, name
    return match.group(0).replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _replace_once(text, old, new):
    assert text.count(old) == 1, f"expected exactly one occurrence of: {old[:70]!r}"
    return text.replace(old, new)


POST_EXECUTION_OLD = _function(_M6.FORWARD, "portfolio_changes_post_execution")
TASK_GUARD_OLD = _function(_M6.FORWARD, "portfolio_changes_task_guard")

TASK_GUARD_NEW = _replace_once(
    _replace_once(
        TASK_GUARD_OLD,
        "    IF NOT v_existing_value AND NEW.closure <> '' THEN\n",
        "    IF l.area = 'LOAN_SANCTIONED' AND l.existing_position_id IS NOT NULL\n"
        "       AND NEW.closure IN ('', 'FULL', 'PARTIAL') THEN\n"
        "        NULL;  -- an optional closure of the existing loan's sanctioned amount\n"
        "    ELSIF NOT v_existing_value AND NEW.closure <> '' THEN\n",
    ),
    "    IF v_existing_value AND NEW.closure NOT IN ('FULL', 'PARTIAL') THEN\n",
    "    IF v_existing_value AND NEW.closure NOT IN ('FULL', 'PARTIAL') THEN\n",
)

POST_EXECUTION_NEW = POST_EXECUTION_OLD
for old, new in (
    # the kind of value each area carries; a SIP posts nothing
    (
        "    v_key text;\n    v_has boolean;\nBEGIN\n",
        "    v_key text;\n    v_has boolean;\n    v_kind text;\nBEGIN\n",
    ),
    (
        "    v_value_area := l.area IN ('LUMP_SUM', 'INSURANCE_PREMIUM_COVER', 'LOAN_OUTSTANDING');\n",
        "    IF l.area = 'SIP_MONTHLY' THEN\n"
        "        RETURN NULL;  -- a monthly SIP contribution is not a holding value: no ledger entry\n"
        "    END IF;\n"
        "    v_value_area := true;\n"
        "    v_kind := CASE l.area WHEN 'LOAN_SANCTIONED' THEN 'LOAN_SANCTIONED'\n"
        "                  WHEN 'LOAN_OUTSTANDING' THEN 'LOAN_OUTSTANDING'\n"
        "                  WHEN 'INSURANCE_PREMIUM_COVER' THEN 'INSURANCE_COVER'\n"
        "                  ELSE 'CURRENT_VALUE' END;\n",
    ),
    (
        "    IF l.existing_position_id IS NOT NULL AND v_value_area THEN\n",
        "    IF l.existing_position_id IS NOT NULL AND NEW.closure <> '' THEN\n",
    ),
    (
        "         WHERE e.position_id = l.existing_position_id AND e.entry_type IN ('OPENING', 'EXECUTION')\n"
        "           AND NOT e.closed\n",
        "         WHERE e.position_id = l.existing_position_id AND e.entry_type IN ('OPENING', 'EXECUTION')\n"
        "           AND NOT e.closed AND e.value_kind = v_kind\n",
    ),
    (
        # a sanction may be recorded on the very loan that is named as existing (its outstanding
        # entry stays untouched); a replacement (closure) still needs a different recommended product
        "    IF v_pos = l.existing_position_id THEN\n",
        "    IF v_pos = l.existing_position_id AND NEW.closure <> '' THEN\n",
    ),
    (
        "     WHERE e.position_id = v_pos AND e.entry_type IN ('OPENING', 'EXECUTION')\n"
        "       AND NOT EXISTS",
        "     WHERE e.position_id = v_pos AND e.entry_type IN ('OPENING', 'EXECUTION')\n"
        "       AND e.value_kind = v_kind\n"
        "       AND NOT EXISTS",
    ),
    (
        "        VALUES (NEW.client_id, v_pos, v_snap, 'EXECUTION', NULL, '', v_new_class,\n"
        "                CASE v_new_class WHEN 'LIABILITY' THEN 'LOAN_OUTSTANDING'\n"
        "                     WHEN 'INSURANCE' THEN 'INSURANCE_COVER' ELSE 'CURRENT_VALUE' END,\n",
        "        VALUES (NEW.client_id, v_pos, v_snap, 'EXECUTION', NULL, '', v_new_class, v_kind,\n",
    ),
):
    POST_EXECUTION_NEW = _replace_once(POST_EXECUTION_NEW, old, new)

FORWARD = f"""
{TASK_GUARD_NEW}

{POST_EXECUTION_NEW}
"""

REVERSE = f"""
{POST_EXECUTION_OLD}

{TASK_GUARD_OLD}
"""


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while an executed SIP or Loan Sanctioned task exists."""
    count = (
        apps.get_model("portfolio_changes", "ProductChangeTask")
        .objects.order_by()
        .filter(status="EXECUTED", line__area__in=("SIP_MONTHLY", "LOAN_SANCTIONED"))
        .count()
    )
    if count:
        raise RuntimeError(
            f"portfolio_changes 0007 cannot be reversed: {count} executed SIP / Loan Sanctioned "
            "task(s) exist, and the previous posting rules would mis-state them. Nothing was "
            "changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_changes", "0006_product_change_guards"),
        ("portfolio_holdings", "0010_loan_sanctioned_value_kind"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
