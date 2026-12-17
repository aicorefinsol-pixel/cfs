"""Migration 0004: digest versioning. Legacy rows keep version 1 (and still verify); every new
submission is version 2, whose length-prefixed encoding cannot be fooled by a delimiter inside a
field. Written, not executed (see the report)."""

from datetime import timedelta

import pytest

from apps.portfolio_holdings.models import BaselineSnapshot
from apps.portfolio_holdings.tests.conftest import (
    add_evidence,
    add_mandate,
    move,
    new_snapshot,
    run,
    scalar,
    settle,
    submitted,
)

pytestmark = pytest.mark.django_db


def digest(function, snapshot):
    return scalar(f"SELECT {function}(%s)", [snapshot.pk])


def test_a_new_submission_is_digest_version_two_and_verifies_with_it(
    maker, verifier, pilot, product
):
    snapshot, line, lots = submitted(maker, pilot, product)
    snapshot.refresh_from_db()
    assert snapshot.digest_version == 2
    assert snapshot.content_digest == digest("portfolio_holdings_snapshot_digest_v2", snapshot)
    assert snapshot.content_digest == digest("portfolio_holdings_snapshot_digest", snapshot)
    assert snapshot.content_digest != digest("portfolio_holdings_snapshot_digest_v1", snapshot)
    move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)
    settle()


def test_a_legacy_version_one_row_keeps_its_digest_and_still_verifies(
    maker, verifier, pilot, product
):
    """Simulate a row submitted before migration 0004: version 1 and the v1 digest."""
    from apps.portfolio_holdings.tests.conftest import complete_units_draft

    snapshot, line, lots = complete_units_draft(maker, pilot, product)
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    run("SET LOCAL session_replication_role = replica")  # rewrite the row as a legacy one
    legacy = digest("portfolio_holdings_snapshot_digest_v1", snapshot)
    run(
        "UPDATE portfolio_holdings_snapshot SET digest_version = 1, content_digest = %s "
        "WHERE id = %s",
        [legacy, snapshot.pk],
    )
    run("SET LOCAL session_replication_role = origin")
    snapshot.refresh_from_db()
    assert snapshot.digest_version == 1 and snapshot.content_digest == legacy
    assert digest("portfolio_holdings_snapshot_digest", snapshot) == legacy  # the dispatcher
    settle()  # the completeness check re-hashes with version 1 and passes
    snapshot = move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=legacy)
    settle()
    assert snapshot.status == "VERIFIED" and snapshot.digest_version == 1


def test_a_version_cannot_be_changed_except_by_a_submission(maker, pilot, product):
    snapshot = new_snapshot(maker, pilot)
    assert snapshot.digest_version == 2  # a new draft starts at the current version
    move(
        snapshot,
        maker,
        "DRAFT",
        "Revise",
        digest_version=1,
        source_as_of_date=snapshot.source_as_of_date - timedelta(days=3),
    )
    snapshot.refresh_from_db()
    assert snapshot.digest_version == 2  # the trigger put it back


def test_the_version_one_encoding_is_ambiguous_and_version_two_is_not(maker, pilot, product):
    """Two different mandate contents collide under v1 (a '|' moves between two adjacent fields);
    v2 tells them apart. Same client, kind and date: the snapshot header is identical."""
    first = new_snapshot(maker, pilot)
    one = add_mandate(first, product, reference="UMRN-1", frequency_code="A|B", frequency_label="C")
    add_evidence(maker, mandate_line=one)
    v1_first = digest("portfolio_holdings_snapshot_digest_v1", first)
    v2_first = digest("portfolio_holdings_snapshot_digest_v2", first)
    move(first, maker, "WITHDRAWN", "Compare")
    second = new_snapshot(maker, pilot, as_of=first.source_as_of_date)
    two = add_mandate(
        second, product, reference="UMRN-1", frequency_code="A", frequency_label="B|C"
    )
    add_evidence(maker, mandate_line=two)
    assert digest("portfolio_holdings_snapshot_digest_v1", second) == v1_first  # the old collision
    assert digest("portfolio_holdings_snapshot_digest_v2", second) != v2_first  # fixed in v2


def test_the_version_two_digest_states_the_row_counts_of_its_sections(maker, pilot, product):
    """An empty snapshot and one with an empty-looking line differ because the counts are hashed."""
    snapshot = new_snapshot(maker, pilot)
    empty = digest("portfolio_holdings_snapshot_digest_v2", snapshot)
    mandate = add_mandate(snapshot, product, reference="UMRN-3")
    assert digest("portfolio_holdings_snapshot_digest_v2", snapshot) != empty
    assert mandate.pk


def test_the_database_has_a_check_that_only_known_versions_exist(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    run("SET LOCAL session_replication_role = replica")
    with pytest.raises(Exception, match="pholdings_snapshot_digest_version_chk"):
        BaselineSnapshot.objects.filter(pk=snapshot.pk).update(digest_version=3)
