"""Leave Phase 1: the database-level guard for the leave-without-pay (LWP) carry-forward invariant.

For every leave type whose generates_balance is FALSE (LWP; found through the leave_type table, no
id is hard-coded) carry_forward_allowed must always be FALSE (Not Applicable). PostgreSQL now refuses
 - an INSERT of such a policy version with TRUE or NULL,
 - a DRAFT update of it to TRUE or NULL, and
 - the DRAFT -> ACTIVE transition while the stored value is not FALSE.

How: ONLY leave_policy_version_guard() is replaced (CREATE OR REPLACE; the triggers stay attached).
The new function is the 0003 function with exactly three identical guard blocks inserted before the
three places that accept a row (the INSERT, the DRAFT edit, the DRAFT activation). Everything else
- creator and editor history, maker-checker, draft immutability, the activation-columns-only rule,
activation digest columns, end-dating once, retirement, the RETIRED freeze - is the unchanged 0003
text. ACTIVE and RETIRED rows are not touched by the new blocks (they are already immutable apart
from end-dating and retirement).

No data is read or changed and no table, column, constraint or trigger is added or removed; a row
already stored with another value (none exists outside throw-away databases) is only refused on its
NEXT write until it is saved as FALSE, which the services do on every save.
Reverse: CREATE OR REPLACE with the exact 0003 function text.
"""

import importlib

from django.db import migrations

_0003 = importlib.import_module("apps.leave.migrations.0003_integrity_guards")

ERR = "USING ERRCODE = 'integrity_constraint_violation'"


def lwp_block(indent: str, where: str) -> str:
    """The one LWP invariant, as it is inserted at each accepting place of the function."""
    return (
        f"{indent}IF NEW.carry_forward_allowed IS DISTINCT FROM FALSE AND EXISTS (\n"
        f"{indent}       SELECT 1 FROM leave_type lt\n"
        f"{indent}       WHERE lt.id = NEW.leave_type_id AND NOT lt.generates_balance) THEN\n"
        f"{indent}    RAISE EXCEPTION 'leave without pay stores carry-forward as false "
        f"(Not Applicable); {where}' {ERR};\n"
        f"{indent}END IF;\n"
    )


# the three accepting places of the 0003 function, each located by text that occurs exactly once
INSERT_BLOCK = lwp_block(" " * 8, "a new draft")
DRAFT_EDIT_BLOCK = lwp_block(" " * 12, "a draft edit")
ACTIVATION_BLOCK = lwp_block(" " * 12, "activation")
ANCHORS = (
    ("        RETURN NEW;\n    END IF;\n    IF TG_OP = 'DELETE' THEN", INSERT_BLOCK),
    ("            RETURN NEW;\n        END IF;\n        IF NEW.status = 'ACTIVE'\n", DRAFT_EDIT_BLOCK),
    ("            RETURN NEW;\n        END IF;\n        RAISE EXCEPTION 'a DRAFT leave policy "
     "version is edited, or activated", ACTIVATION_BLOCK),
)


def previous_function() -> str:
    """The exact 0003 function, as CREATE OR REPLACE (what the reverse restores)."""
    text = _0003.POLICY_GUARD
    assert text.count("CREATE FUNCTION leave_policy_version_guard()") == 1
    return text.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def guarded_function() -> str:
    text = previous_function()
    for anchor, block in ANCHORS:
        assert text.count(anchor) == 1, f"0003 function changed: anchor not found once: {anchor!r}"
        text = text.replace(anchor, block + anchor)
    return text


FORWARD_STATEMENTS = [guarded_function()]
REVERSE_STATEMENTS = [previous_function()]


class Migration(migrations.Migration):

    dependencies = [("leave", "0003_integrity_guards")]

    operations = [migrations.RunSQL(FORWARD_STATEMENTS, REVERSE_STATEMENTS)]
