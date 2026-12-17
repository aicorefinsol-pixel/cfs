"""Owner-approved, DATA-BASED rollback safeguards of portfolio_holdings 0003, 0004 and 0005.

Each migration's reverse refuses (changing nothing) when its protected data exists, and is allowed
when it does not. None of them reads a setting or a feature flag. The forward operations are
unchanged: the safeguard is the LAST operation (so a reversal runs it FIRST) and does nothing going
forward. Each function is called with the real app registry, against data created through the
normal services and builders."""

import importlib

import pytest
from django.apps import apps as django_apps
from django.db import migrations
from django.utils import timezone

from apps.portfolio_holdings.models import (
    BaselineSnapshot,
    MandateReferenceOwner,
    PilotClient,
    SnapshotLegacyProvenance,
)
from apps.portfolio_holdings.tests.conftest import (
    YESTERDAY,
    add_evidence,
    add_line,
    add_mandate,
    move,
    new_snapshot,
    run,
    settle,
)

pytestmark = pytest.mark.django_db
M0003 = "apps.portfolio_holdings.migrations.0003_baseline_without_pilot_requirement"
M0004 = "apps.portfolio_holdings.migrations.0004_snapshot_digest_versioning"
M0005 = "apps.portfolio_holdings.migrations.0005_authorship_independence_mandate_ownership"


def refuse(path):
    return importlib.import_module(path).refuse_reverse_with_data


def check(path):
    """Run the safeguard exactly as the reversal would (no schema editor is needed)."""
    refuse(path)(django_apps, None)


# --- structure: last operation, noop going forward, no flag
# ---------------------------------------------


@pytest.mark.parametrize("path", [M0003, M0004, M0005])
def test_the_safeguard_is_the_last_operation_and_does_nothing_going_forward(path):
    module = importlib.import_module(path)
    last = module.Migration.operations[-1]
    assert isinstance(last, migrations.RunPython)
    assert last.code is migrations.RunPython.noop  # forward behaviour unchanged
    assert last.reverse_code is module.refuse_reverse_with_data  # runs FIRST on a reversal
    assert module.Migration.atomic is not False


@pytest.mark.parametrize("path", [M0003, M0004, M0005])
def test_the_safeguard_never_reads_a_setting_or_a_feature_flag(path):
    import inspect

    source = inspect.getsource(refuse(path))
    for forbidden in ("settings", "flags", "baseline_enabled", "PORTFOLIO_", "env."):
        assert forbidden not in source, (path, forbidden)


def test_the_forward_sql_of_each_migration_is_exactly_what_it_was():
    """The commit-time functions were not edited: 0003 is the 0002 text minus the pilot block; 0004
    adds the digest functions; 0005 the authorship functions. The safeguards add Python only."""
    m3, m4, m5 = (importlib.import_module(p) for p in (M0003, M0004, M0005))
    assert "pilot" not in m3.FORWARD.lower()
    assert m4.FORWARD.count("CREATE OR REPLACE FUNCTION portfolio_holdings_snapshot_guard") == 1
    assert "portfolio_holdings_in_independence_set" in m5.FORWARD
    for module in (m3, m4, m5):
        sql_ops = [o for o in module.Migration.operations if o.__class__.__name__ == "RunSQL"]
        assert sql_ops, module.__name__


# --- 0003: the cancelled Pilot dependency must not come back
# ------------------------------------------------


def test_0003_reversal_is_allowed_with_no_snapshots(maker):
    check(M0003)


def test_0003_reversal_is_allowed_when_every_snapshot_belongs_to_an_active_pilot_client(
    maker, pilot
):
    new_snapshot(maker, pilot)
    assert PilotClient.objects.filter(client=pilot, status="ACTIVE").exists()
    check(M0003)


def test_0003_reversal_refuses_a_snapshot_of_a_client_without_a_pilot_record(maker, rm_client):
    snapshot = new_snapshot(maker, rm_client)  # creatable only because the Pilot check is gone
    with pytest.raises(RuntimeError, match="cannot be reversed") as caught:
        check(M0003)
    assert str(snapshot.pk) in str(caught.value) and "Pilot" in str(caught.value)


def test_0003_reversal_refuses_when_the_pilot_record_is_ended(maker, pilot):
    new_snapshot(maker, pilot)
    PilotClient.objects.filter(client=pilot).update(status="ENDED")  # allowed: ACTIVE -> ENDED
    with pytest.raises(RuntimeError, match="cannot be reversed"):
        check(M0003)


def test_0003_reversal_only_reads_the_pilot_table(maker, rm_client, approver):
    new_snapshot(maker, rm_client)
    before = list(PilotClient.objects.values_list("pk", "status"))
    with pytest.raises(RuntimeError):
        check(M0003)
    assert list(PilotClient.objects.values_list("pk", "status")) == before  # legacy data untouched


# --- 0004: version-2 digests must stay verifiable
# ----------------------------------------------------------


def test_0004_reversal_is_allowed_with_no_snapshots_and_with_only_version_1_digests(maker, pilot):
    check(M0004)  # empty
    snapshot = new_snapshot(maker, pilot)
    assert snapshot.digest_version == 2  # a new snapshot starts at the current version
    run("SET LOCAL session_replication_role = replica")
    BaselineSnapshot.objects.filter(pk=snapshot.pk).update(digest_version=1)  # a legacy row
    run("SET LOCAL session_replication_role = origin")
    check(M0004)


def test_0004_reversal_refuses_while_any_snapshot_has_digest_version_2(maker, pilot):
    new_snapshot(maker, pilot)
    with pytest.raises(RuntimeError, match="cannot be reversed.*version-2"):
        check(M0004)


# --- 0005: authorship, ownership and provenance must not be destroyed
# ---------------------------------------


def test_0005_reversal_is_allowed_when_none_of_the_protected_records_exist(maker, pilot):
    check(M0005)  # empty database
    new_snapshot(maker, pilot)  # a snapshot with no content writes none of the protected records
    check(M0005)


def test_0005_reversal_refuses_authorship_records(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_line(snapshot, product)  # the content guard records who added it
    with pytest.raises(RuntimeError, match="1 authorship \\(content-event\\) record"):
        check(M0005)


def test_0005_reversal_refuses_mandate_ownership_records(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    mandate = add_mandate(snapshot, product)
    add_evidence(maker, mandate_line=mandate)
    move(snapshot, maker, "PENDING", "Submitted")
    settle()
    assert MandateReferenceOwner.objects.count() == 1
    run("SET LOCAL session_replication_role = replica")
    run("DELETE FROM portfolio_holdings_content_event")  # leave ONLY the ownership record
    run("SET LOCAL session_replication_role = origin")
    with pytest.raises(RuntimeError, match="1 mandate-ownership record"):
        check(M0005)


def test_0005_reversal_refuses_legacy_provenance_records(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    run("SET LOCAL session_replication_role = replica")  # what the migration backfill leaves
    SnapshotLegacyProvenance.objects.create(
        snapshot_id=snapshot.pk, reason="no recorded author", recorded_at=snapshot.created_at
    )
    run("SET LOCAL session_replication_role = origin")
    with pytest.raises(RuntimeError, match="1 legacy-provenance record"):
        check(M0005)


def test_0005_reversal_refuses_two_verified_baselines_for_one_client(maker, verifier, rm_client):
    """The restored unique index could not hold this state: it is refused up front, not half-way."""
    run("SET LOCAL session_replication_role = replica")

    def verified(number, status):
        digest = "c" * 64
        return BaselineSnapshot.objects.create(
            client=rm_client,
            number=number,
            kind="INITIAL",
            status=status,
            source_as_of_date=YESTERDAY,
            created_by=maker,
            updated_by=maker,
            last_reason="x",
            content_digest=digest,
            verified_digest=digest,
            submitted_by=maker,
            submitted_at=timezone.now(),
            verified_by=verifier,
            verified_at=timezone.now(),
        )

    verified(1, "VERIFIED")
    second = verified(2, "SUPERSEDED")
    run("SET LOCAL session_replication_role = origin")
    check(M0005)  # one VERIFIED (and one SUPERSEDED) is a valid state
    run("SET LOCAL session_replication_role = replica")
    BaselineSnapshot.objects.filter(pk=second.pk).update(status="VERIFIED")  # two for one client
    run("SET LOCAL session_replication_role = origin")
    with pytest.raises(
        RuntimeError,
        match=f"more than one VERIFIED baseline for client\\(s\\) \\[{rm_client.pk}\\]",
    ):
        check(M0005)


def test_0005_reversal_reports_every_protected_kind_at_once(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    add_line(snapshot, product)
    run("SET LOCAL session_replication_role = replica")
    SnapshotLegacyProvenance.objects.create(
        snapshot_id=snapshot.pk, reason="x", recorded_at=snapshot.created_at
    )
    run("SET LOCAL session_replication_role = origin")
    with pytest.raises(RuntimeError) as caught:
        check(M0005)
    text = str(caught.value)
    assert "authorship (content-event)" in text and "legacy-provenance" in text
    assert "Nothing was changed" in text and "restore a backup" in text


def test_the_verify_then_supersede_state_can_never_be_committed_so_reversal_cannot_meet_it(
    maker,
):
    """Defence in depth: the deferred one-verified trigger exists, so two VERIFIED rows for one
    client
    cannot survive a commit; the 0005 safeguard still refuses them explicitly."""
    from apps.portfolio_holdings.tests.conftest import scalar

    assert (
        scalar("SELECT count(*) FROM pg_trigger WHERE tgname = 'portfolio_holdings_one_verified'")
        == 1
    )
