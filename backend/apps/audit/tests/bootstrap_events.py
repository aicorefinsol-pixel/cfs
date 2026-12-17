"""Test helper: a migrated database is NOT audit-empty.

accounts 0031_retire_boss_legacy_grants removes the retired Boss group's legacy grants on a fresh
database and, by design, records exactly what it removed as one append-only audit row so its reverse
can restore exactly those codes. Tests that assert "this operation wrote no audit row" therefore
look at every row EXCEPT that one exact bootstrap event (nothing else is ignored), or compare with a
baseline taken before the operation."""

from apps.audit.models import AuditLog

BOOTSTRAP_ACTION = "system.boss_legacy_grants_removed"


def application_rows():
    """Every audit row except the one migration bootstrap event."""
    return AuditLog.objects.exclude(action=BOOTSTRAP_ACTION)
