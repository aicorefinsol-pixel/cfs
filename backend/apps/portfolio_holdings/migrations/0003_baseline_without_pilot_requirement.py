"""Portfolio Phase 2A (Nov 2026): the baseline no longer requires a pilot client.

The owner cancelled the whole pilot workflow. The ONLY pilot dependency in the baseline path was one
check inside portfolio_holdings_snapshot_guard(): "a baseline draft exists only for a pilot client"
(0002). This migration replaces that ONE function with CREATE OR REPLACE FUNCTION, and the new text
is the 0002 text with exactly that block removed - nothing else in the function changes. The text is
built from the 0002 module at import time and the removal is asserted, so a reader can diff the two.

Deliberately NOT done (no destructive cleanup): the PilotClient table, its rows, its trigger and
guard function, its model, its permissions and its migrations stay exactly as they are. They are
dormant legacy; nothing in the baseline path reads them any more.

Which baseline operations are allowed is decided by the SERVICES, gated on the
PORTFOLIO_BASELINE_ENABLED flag being exactly True (see services.py). The database does not read
settings.

Reverse: restores the 0002 text of the function (which requires an ACTIVE pilot client for a new
draft), but ONLY when every existing baseline snapshot belongs to a client that has an ACTIVE
PilotClient record (owner-approved, data-based safeguard). Otherwise the reversal refuses BEFORE
anything is restored, because it would bring back the cancelled Pilot dependency for snapshots that
were created without one. It never reads a setting or a feature flag; recovery is fix-forward or a
restore from backup. The forward behaviour is unchanged.
"""

import importlib

from django.db import migrations

_OLD = importlib.import_module("apps.portfolio_holdings.migrations.0002_integrity_triggers")

HEADER_OLD = "CREATE FUNCTION portfolio_holdings_snapshot_guard()"
HEADER_NEW = "CREATE OR REPLACE FUNCTION portfolio_holdings_snapshot_guard()"

PILOT_BLOCK = """        IF NOT EXISTS (SELECT 1 FROM portfolio_holdings_pilot_client p
                        WHERE p.client_id = NEW.client_id AND p.status = 'ACTIVE') THEN
            RAISE EXCEPTION 'a baseline draft exists only for a pilot client' {RAISE};
        END IF;
""".replace("{RAISE}", _OLD.RAISE)


def _snapshot_guard_function(sql):
    start = sql.index(HEADER_OLD)
    end = sql.index("END $$;", start) + len("END $$;")
    return sql[start:end]


_OLD_FUNCTION = _snapshot_guard_function(_OLD.FORWARD)
assert _OLD_FUNCTION.count(PILOT_BLOCK) == 1, "the pilot check must appear exactly once in 0002"
_NEW_FUNCTION = _OLD_FUNCTION.replace(PILOT_BLOCK, "").replace(HEADER_OLD, HEADER_NEW)
assert "pilot" not in _NEW_FUNCTION.lower()

FORWARD = _NEW_FUNCTION + "\n"
REVERSE = _OLD_FUNCTION.replace(HEADER_OLD, HEADER_NEW) + "\n"


def refuse_reverse_with_data(apps, schema_editor):
    """Data-based: refuses while any baseline snapshot belongs to a client WITHOUT an ACTIVE
    PilotClient record. The legacy Pilot table is only read here, never changed."""
    Snapshot = apps.get_model("portfolio_holdings", "BaselineSnapshot")
    Pilot = apps.get_model("portfolio_holdings", "PilotClient")
    active = Pilot.objects.filter(status="ACTIVE").order_by().values("client_id")
    offending = (
        Snapshot.objects.order_by().exclude(client_id__in=active).values_list("id", flat=True)
    )
    ids = list(offending[:10])
    if ids:
        raise RuntimeError(
            "portfolio_holdings 0003 cannot be reversed: baseline snapshot(s) "
            f"{ids}{' ...' if len(ids) == 10 else ''} belong to a client without an ACTIVE "
            "PilotClient record, and reversing would restore the cancelled Pilot dependency. "
            "Nothing was changed. Fix forward with a new migration, or restore a backup."
        )


class Migration(migrations.Migration):

    dependencies = [
        ("portfolio_holdings", "0002_integrity_triggers"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        # Last on purpose: a reversal runs the operations backwards, so this refusal comes first.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_data),
    ]
