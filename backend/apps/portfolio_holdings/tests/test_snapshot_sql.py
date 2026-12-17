"""The snapshot guard (migration 0002): per-operation actor and reason, the state machine, the
independence of maker, submitter and verifier, the events the DATABASE writes, atomicity.

What these tests prove is limited by what the triggers can see: the settings are not proof of who
the human is (see test_limit_a_sql_session_can_name_any_eligible_user), and the department list
and the Admin's DEPARTMENT / ASSIGNED rule are enforced by services (later phases), not here."""

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import DatabaseError, connection, transaction

from apps.portfolio_holdings.context import content_actor, set_context
from apps.portfolio_holdings.models import BaselineSnapshot, PilotClient, SnapshotEvent
from apps.portfolio_holdings.tests.conftest import (
    TODAY,
    add_evidence,
    add_line,
    add_lot,
    complete_units_draft,
    move,
    new_snapshot,
    run,
    scalar,
    settle,
    submitted,
)

pytestmark = pytest.mark.django_db


@contextmanager
def refuses(match=None):
    """The block must fail in the database, inside its own savepoint (so it changes nothing)."""
    with pytest.raises(DatabaseError, match=match):
        with transaction.atomic():
            yield
    run("SET CONSTRAINTS ALL DEFERRED")


def events(snapshot):
    return list(SnapshotEvent.objects.filter(snapshot=snapshot).order_by("version"))


def verified(maker, verifier, client, product):
    snapshot, line, lots = submitted(maker, client, product)
    snapshot = move(
        snapshot,
        verifier,
        "VERIFIED",
        "Checked against the statement",
        verified_digest=snapshot.content_digest,
    )
    settle()
    return snapshot


# --- creation: a fresh actor and reason, a pilot client, a real valuation date --------------------


def test_a_creation_with_its_own_context_is_a_draft_and_the_database_writes_the_event(maker, pilot):
    snapshot = new_snapshot(maker, pilot, reason="Opened from the custodian statement")
    assert (snapshot.status, snapshot.number, snapshot.version) == ("DRAFT", 1, 1)
    assert snapshot.created_by == maker and snapshot.updated_by == maker
    assert snapshot.last_reason == "Opened from the custodian statement"
    assert snapshot.content_digest == "" and snapshot.submitted_by is None
    (event,) = events(snapshot)
    assert (event.action, event.version, event.actor_id) == ("CREATED", 1, maker.pk)
    assert (event.from_status, event.to_status) == ("", "DRAFT")
    assert event.reason == "Opened from the custodian statement"


def test_a_creation_without_a_context_is_refused(maker, pilot):
    with refuses("own actor"):
        BaselineSnapshot.objects.create(
            client=pilot,
            kind="INITIAL",
            source_as_of_date=TODAY,
            created_by=maker,
            updated_by=maker,
            last_reason="x",
        )
    assert not BaselineSnapshot.objects.exists()


@pytest.mark.parametrize(
    "actor", ["", " ", "abc", " 5", "5 ", "-1", "1.5", "1e3", "5; SELECT 1", "9" * 19], ids=repr
)
def test_a_blank_or_malformed_actor_is_refused(maker, pilot, actor):
    with refuses("own actor"):
        run("SELECT set_config('portfolio_holdings.actor_id', %s, true)", [actor])
        run("SELECT set_config('portfolio_holdings.reason', 'Reason', true)")
        BaselineSnapshot.objects.create(
            client=pilot,
            kind="INITIAL",
            source_as_of_date=TODAY,
            created_by=maker,
            updated_by=maker,
            last_reason="x",
        )


@pytest.mark.parametrize("reason", ["", " ", "\t", "\n", " \t\r\n "], ids=repr)
def test_a_blank_reason_is_refused(maker, pilot, reason):
    with refuses("own reason"):
        run("SELECT set_config('portfolio_holdings.actor_id', %s, true)", [str(maker.pk)])
        run("SELECT set_config('portfolio_holdings.reason', %s, true)", [reason])
        BaselineSnapshot.objects.create(
            client=pilot,
            kind="INITIAL",
            source_as_of_date=TODAY,
            created_by=maker,
            updated_by=maker,
            last_reason="x",
        )


def test_the_service_helper_refuses_a_blank_reason_before_the_database_is_reached(maker):
    from apps.core.errors import FieldValidationError

    with pytest.raises(FieldValidationError):
        set_context(maker, "   ")


def test_only_an_eligible_actor_may_create_a_draft(
    pilot, admin_user, boss_admin, make_user, make_ops
):
    inactive = make_ops("holdings-gone@example.com")
    inactive.is_active = False
    inactive.save(update_fields=["is_active"])
    no_employee = make_user(email="holdings-noemp@example.com")
    cases = {
        "unknown": (999999999, "active user"),
        "inactive": (inactive, "active user"),
        "admin": (admin_user, "Admin or a Boss"),
        "boss": (boss_admin, "Admin or a Boss"),
        "no employee": (no_employee, "linked active employee"),
    }
    for who, match in cases.values():
        with refuses(match):
            run(
                "SELECT set_config('portfolio_holdings.actor_id', %s, true)",
                [str(getattr(who, "pk", who))],
            )
            run("SELECT set_config('portfolio_holdings.reason', 'Reason', true)")
            BaselineSnapshot.objects.create(
                client=pilot,
                kind="INITIAL",
                source_as_of_date=TODAY,
                created_by_id=getattr(who, "pk", who),
                updated_by_id=getattr(who, "pk", who),
                last_reason="x",
            )
    assert not BaselineSnapshot.objects.exists()


def test_the_creator_must_be_the_actor(maker, other_ops, pilot):
    with refuses("maker of a snapshot"):
        set_context(maker, "Opened")
        BaselineSnapshot.objects.create(
            client=pilot,
            kind="INITIAL",
            source_as_of_date=TODAY,
            created_by=other_ops,
            updated_by=maker,
            last_reason="x",
        )


def test_a_draft_needs_no_pilot_client(maker, rm_client):
    """The pilot workflow was cancelled (migration 0003): a client that was never on any pilot list
    can have a baseline draft. The PilotClient table is untouched legacy and is not read."""
    assert not PilotClient.objects.exists()
    snapshot = new_snapshot(maker, rm_client)
    assert snapshot.status == "DRAFT" and snapshot.client_id == rm_client.pk


def test_an_ended_or_active_pilot_row_makes_no_difference_to_a_draft(maker, pilot, rm_client):
    run("SET LOCAL session_replication_role = replica")
    PilotClient.objects.filter(client=pilot).update(status="ENDED")  # guard bypassed on purpose
    run("SET LOCAL session_replication_role = origin")
    assert new_snapshot(maker, pilot).status == "DRAFT"  # ended: still allowed
    assert PilotClient.objects.filter(client=pilot, status="ENDED").exists()  # row left alone


def test_the_snapshot_guard_no_longer_mentions_the_pilot():
    snapshot_guard = scalar(
        "SELECT prosrc FROM pg_proc WHERE proname = 'portfolio_holdings_snapshot_guard'"
    )
    assert "pilot" not in snapshot_guard.lower()


def test_the_source_date_may_be_today_but_never_in_the_future(maker, pilot, second_pilot):
    assert new_snapshot(maker, pilot, as_of=TODAY).source_as_of_date == TODAY
    with refuses("future"):
        new_snapshot(maker, second_pilot, as_of=TODAY + timedelta(days=1))
    assert not BaselineSnapshot.objects.filter(client=second_pilot).exists()


def test_the_database_assigns_number_and_version_and_ignores_what_the_caller_sends(maker, pilot):
    set_context(maker, "Opened")
    snapshot = BaselineSnapshot.objects.create(
        client=pilot,
        kind="INITIAL",
        source_as_of_date=TODAY,
        created_by=maker,
        updated_by=maker,
        last_reason="x",
        number=7,
        version=9,
        content_digest="a" * 64,
    )
    snapshot.refresh_from_db()
    assert (snapshot.number, snapshot.version, snapshot.content_digest) == (1, 1, "")


def test_the_context_of_one_operation_cannot_serve_the_next(maker, other_ops, pilot):
    snapshot = new_snapshot(maker, pilot)
    with refuses("own actor"):  # no new context: the creation's values were cleared
        BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
            source_as_of_date=TODAY - timedelta(days=3), version=2
        )
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).version == 1


def test_a_statement_that_changes_two_snapshots_is_refused_whole(
    maker, pilot, second_pilot, other_ops
):
    first = new_snapshot(maker, pilot)
    second = new_snapshot(maker, second_pilot)
    with refuses("own actor"):  # the first row consumes the context; the second has none
        set_context(maker, "Bulk revision")
        BaselineSnapshot.objects.filter(pk__in=[first.pk, second.pk]).update(
            source_as_of_date=TODAY - timedelta(days=2), version=2
        )
    for snapshot in (first, second):
        snapshot.refresh_from_db()
        assert snapshot.version == 1 and len(events(snapshot)) == 1


def test_one_open_snapshot_per_client_and_numbers_continue(maker, pilot):
    first = new_snapshot(maker, pilot)
    with refuses("pholdings_snapshot_one_open"):
        new_snapshot(maker, pilot)
    move(first, maker, "WITHDRAWN", "Opened by mistake")
    assert new_snapshot(maker, pilot).number == 2


def test_initial_and_rebaseline_kinds_follow_the_clients_verified_baseline(
    maker, verifier, other_ops, pilot, second_pilot, product
):
    with refuses("supersedes the current verified"):  # nothing verified to supersede
        new_snapshot(maker, pilot, kind="REBASELINE")
    base = verified(maker, verifier, pilot, product)
    with refuses("rebaselined, not started again"):
        new_snapshot(maker, pilot)
    with refuses("supersedes the current verified"):  # another client's baseline is no basis
        new_snapshot(maker, second_pilot, kind="REBASELINE", supersedes=base)
    rebaseline = new_snapshot(maker, pilot, kind="REBASELINE", supersedes=base)
    assert (rebaseline.kind, rebaseline.number, rebaseline.supersedes_id) == (
        "REBASELINE",
        2,
        base.pk,
    )


# --- the state machine ---------------------------------------------------------------------------


def test_submit_verify_with_independent_people_writes_every_event(maker, verifier, pilot, product):
    snapshot, line, lots = complete_units_draft(maker, pilot, product)
    snapshot = move(snapshot, maker, "PENDING", "Ready for verification")
    settle()
    assert snapshot.status == "PENDING" and snapshot.version == 2
    assert snapshot.submitted_by == maker and len(snapshot.content_digest) == 64
    assert snapshot.content_digest == scalar(
        "SELECT portfolio_holdings_snapshot_digest(%s)", [snapshot.pk]
    )
    snapshot = move(
        snapshot,
        verifier,
        "VERIFIED",
        "Matches the statement",
        verified_digest=snapshot.content_digest,
    )
    settle()
    assert (snapshot.status, snapshot.version, snapshot.verified_by) == ("VERIFIED", 3, verifier)
    assert snapshot.verified_at is not None and snapshot.verified_digest == snapshot.content_digest
    assert [(e.action, e.version, e.actor_id, e.to_status) for e in events(snapshot)] == [
        ("CREATED", 1, maker.pk, "DRAFT"),
        ("SUBMITTED", 2, maker.pk, "PENDING"),
        ("VERIFIED", 3, verifier.pk, "VERIFIED"),
    ]
    assert events(snapshot)[2].reason == "Matches the statement"


def test_only_the_maker_submits_a_draft(maker, other_ops, pilot, product):
    snapshot, line, lots = complete_units_draft(maker, pilot, product)
    with refuses("only the maker submits"):
        move(snapshot, other_ops, "PENDING", "Submitted by a colleague")
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).status == "DRAFT"


def test_the_maker_cannot_verify_reject_or_return(maker, verifier, pilot, product):
    snapshot, line, lots = submitted(maker, pilot, product)
    assert snapshot.created_by == maker and snapshot.submitted_by == maker
    with refuses("cannot verify"):
        move(snapshot, maker, "VERIFIED", "Mine", verified_digest=snapshot.content_digest)
    with refuses("cannot reject"):
        move(snapshot, maker, "REJECTED", "Mine")
    with refuses("cannot return"):
        move(snapshot, maker, "DRAFT", "Mine")
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).status == "PENDING"


def test_a_content_author_other_than_the_maker_cannot_review_it(
    maker, other_ops, verifier, pilot, product
):
    """Independence set: anyone who added or changed content is excluded, not only the maker."""
    snapshot, line, lots = complete_units_draft(maker, pilot, product)
    with content_actor(other_ops):
        add_line(snapshot, product, value="F-2002", basis="DISPLAY_VALUE")
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    with refuses("cannot verify"):
        move(
            snapshot,
            other_ops,
            "VERIFIED",
            "I added a line",
            verified_digest=snapshot.content_digest,
        )
    with refuses("cannot reject"):
        move(snapshot, other_ops, "REJECTED", "I added a line")
    # RETURN is not widened to the whole independence set: a content author who is neither the
    # creator nor the submitter is not refused a return (the approved rule is exactly "the maker and
    # the submitter cannot return their own snapshot").
    returned = move(snapshot, other_ops, "DRAFT", "Returned by someone who added a line")
    assert returned.status == "DRAFT"
    resubmitted = move(returned, maker, "PENDING", "Resubmitted")
    settle()
    move(
        resubmitted, verifier, "VERIFIED", "Independent", verified_digest=resubmitted.content_digest
    )
    settle()


def test_a_past_submitter_stays_in_the_independence_set_after_a_return(
    maker, verifier, other_ops, pilot, product
):
    snapshot, line, lots = submitted(maker, pilot, product)
    snapshot = move(snapshot, verifier, "DRAFT", "Needs a date")  # a pure returner
    snapshot = move(snapshot, maker, "PENDING", "Resubmitted")
    settle()
    assert snapshot.submitted_by == maker
    # the maker was a submitter twice and is still excluded; the returner is NOT excluded
    with refuses("cannot verify"):
        move(snapshot, maker, "VERIFIED", "Mine", verified_digest=snapshot.content_digest)
    snapshot = move(
        snapshot,
        verifier,
        "VERIFIED",
        "A returner may later verify",
        verified_digest=snapshot.content_digest,
    )
    settle()
    assert snapshot.status == "VERIFIED"


def test_admin_boss_inactive_and_unlinked_users_cannot_verify(
    maker, verifier, pilot, product, admin_user, boss_admin, make_user
):
    snapshot, line, lots = submitted(maker, pilot, product)
    unlinked = make_user(email="holdings-unlinked@example.com")
    for who, match in (
        (admin_user, "Admin or a Boss"),
        (boss_admin, "Admin or a Boss"),
        (unlinked, "linked active employee"),
        (999999999, "active user"),
    ):
        with refuses(match):
            set_context_for = getattr(who, "pk", who)
            run(
                "SELECT set_config('portfolio_holdings.actor_id', %s, true)", [str(set_context_for)]
            )
            run("SELECT set_config('portfolio_holdings.reason', 'Verify', true)")
            BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
                status="VERIFIED",
                version=snapshot.version + 1,
                verified_digest=snapshot.content_digest,
            )
    verifier.is_active = False
    verifier.save(update_fields=["is_active"])
    with refuses("active user"):
        move(snapshot, verifier, "VERIFIED", "Verify", verified_digest=snapshot.content_digest)


def test_the_verifier_must_have_seen_the_submitted_content(maker, verifier, pilot, product):
    snapshot, line, lots = submitted(maker, pilot, product)
    for digest in ("", "f" * 64, snapshot.content_digest[::-1]):
        with refuses("seen the submitted content"):
            move(snapshot, verifier, "VERIFIED", "Verify", verified_digest=digest)


def test_a_rejection_keeps_the_submission_and_is_terminal(maker, verifier, pilot, product):
    snapshot, line, lots = submitted(maker, pilot, product)
    snapshot = move(snapshot, verifier, "REJECTED", "The lock-in dates do not match")
    settle()
    assert snapshot.status == "REJECTED" and snapshot.content_digest != ""
    assert snapshot.verified_by is None
    assert events(snapshot)[-1].action == "REJECTED"
    for to in ("DRAFT", "PENDING", "VERIFIED", "WITHDRAWN"):
        with refuses("not allowed|only the maker|cannot"):
            move(snapshot, verifier, to, "Again", verified_digest=snapshot.content_digest)


def test_a_returned_snapshot_is_a_draft_again_with_no_digest_or_submitter(
    maker, verifier, pilot, product
):
    snapshot, line, lots = submitted(maker, pilot, product)
    old_digest = snapshot.content_digest
    snapshot = move(snapshot, verifier, "DRAFT", "Lot 2 needs a date from the custodian")
    assert snapshot.status == "DRAFT" and snapshot.content_digest == ""
    assert snapshot.submitted_by is None and snapshot.submitted_at is None
    assert events(snapshot)[-1].action == "RETURNED"
    # controlled edits are possible again, and the next submission has a NEW digest
    add_line(snapshot, product, value="F-2002")
    with refuses("add up exactly|lots"):  # the new UNITS line has no lots yet
        move(snapshot, maker, "PENDING", "Too early")
        settle()
    assert old_digest != scalar("SELECT portfolio_holdings_snapshot_digest(%s)", [snapshot.pk])


def test_only_the_maker_withdraws_a_draft_and_it_is_terminal(maker, other_ops, pilot):
    snapshot = new_snapshot(maker, pilot)
    with refuses("only the maker withdraws"):
        move(snapshot, other_ops, "WITHDRAWN", "Not mine")
    snapshot = move(snapshot, maker, "WITHDRAWN", "Opened by mistake")
    assert snapshot.status == "WITHDRAWN" and events(snapshot)[-1].action == "WITHDRAWN"
    with refuses("not allowed"):
        move(snapshot, maker, "DRAFT", "Again")


@pytest.mark.parametrize(
    ("start", "to"),
    [
        ("DRAFT", "VERIFIED"),
        ("DRAFT", "REJECTED"),
        ("DRAFT", "SUPERSEDED"),
        ("PENDING", "WITHDRAWN"),
        ("PENDING", "SUPERSEDED"),
        ("VERIFIED", "DRAFT"),
        ("VERIFIED", "PENDING"),
        ("VERIFIED", "REJECTED"),
        ("VERIFIED", "WITHDRAWN"),
    ],
)
def test_every_other_status_change_is_refused(maker, verifier, pilot, product, start, to):
    if start == "DRAFT":
        snapshot = new_snapshot(maker, pilot)
    elif start == "PENDING":
        snapshot = submitted(maker, pilot, product)[0]
    else:
        snapshot = verified(maker, verifier, pilot, product)
    with refuses("not allowed|only the maker|pending rebaseline|must have seen"):
        move(snapshot, verifier, to, "Illegal", verified_digest=snapshot.content_digest)


def test_a_verified_snapshot_is_frozen(maker, verifier, other_ops, pilot, product):
    snapshot = verified(maker, verifier, pilot, product)
    with refuses("exactly 1"):
        set_context(verifier, "Same version")
        BaselineSnapshot.objects.filter(pk=snapshot.pk).update(last_reason="Edited")
    with refuses("source date changes only while|not allowed"):
        set_context(maker, "Revise")
        BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
            version=snapshot.version + 1, source_as_of_date=TODAY - timedelta(days=9)
        )


def test_the_version_must_rise_by_exactly_one(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    for version in (1, 3, 0):
        with refuses("exactly 1"):
            set_context(maker, "Revise")
            BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
                version=version, source_as_of_date=TODAY - timedelta(days=4)
            )


def test_the_identity_columns_are_immutable(maker, other_ops, pilot, second_pilot):
    snapshot = new_snapshot(maker, pilot)
    changes = [
        {"client": second_pilot},
        {"number": 9},
        {"kind": "REBASELINE"},
        {"created_by": other_ops},
        # Always a different instant: created_at is stamped by the app clock, and on a coarse clock
        # (Windows, ~15 ms ticks) timezone.now() can equal it, which is no change at all.
        {"created_at": snapshot.created_at + timedelta(seconds=1)},
        {"created_at": snapshot.created_at - timedelta(microseconds=1)},
    ]
    for change in changes:
        with refuses("the identity columns of a snapshot are immutable"):
            set_context(maker, "Change identity")
            BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
                version=snapshot.version + 1, **change
            )


def test_a_draft_revision_changes_the_source_date_for_the_maker_only(maker, other_ops, pilot):
    snapshot = new_snapshot(maker, pilot, as_of=TODAY)
    new_date = TODAY - timedelta(days=6)
    for who, match in ((other_ops, "only the maker revises"),):
        with refuses(match):
            set_context(who, "Revision")
            BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
                version=2, source_as_of_date=new_date
            )
    with refuses("must change the source date"):
        set_context(maker, "No change")
        BaselineSnapshot.objects.filter(pk=snapshot.pk).update(version=2)
    with refuses("future"):
        set_context(maker, "Tomorrow")
        BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
            version=2, source_as_of_date=TODAY + timedelta(days=1)
        )
    set_context(maker, "Statement date corrected")
    BaselineSnapshot.objects.filter(pk=snapshot.pk).update(version=2, source_as_of_date=new_date)
    snapshot.refresh_from_db()
    assert snapshot.source_as_of_date == new_date and snapshot.status == "DRAFT"
    assert events(snapshot)[-1].action == "REVISED"


def test_a_snapshot_cannot_be_deleted(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    with refuses("cannot be deleted"):
        run("DELETE FROM portfolio_holdings_snapshot WHERE id = %s", [snapshot.pk])


# --- rebaseline and supersession -----------------------------------------------------------------


def _pending_rebaseline(maker, client, base, product):
    successor = new_snapshot(maker, client, kind="REBASELINE", supersedes=base, as_of=TODAY)
    line = add_line(successor, product, value="F-1001")
    free = add_lot(line, 1, Decimal("10.5000"), Decimal("600.00"))
    locked = add_lot(
        line,
        2,
        Decimal("19.5000"),
        Decimal("900.00"),
        state="LOCKED_UNTIL",
        until=TODAY + timedelta(days=365),
    )
    add_evidence(maker, lot=free)
    add_evidence(maker, lot=locked)
    successor = move(successor, maker, "PENDING", "Rebaseline submitted")
    settle()
    return successor


def test_a_rebaseline_is_verified_first_and_then_the_predecessor_is_superseded(
    maker, verifier, other_ops, pilot, product
):
    """The approved order: verify the NEW snapshot, then supersede the previous one, in one
    transaction (the deferred commit checks make the pair atomic)."""
    base = verified(maker, verifier, pilot, product)
    with refuses("its verified rebaseline"):  # nothing verified to supersede it yet
        move(base, other_ops, "SUPERSEDED", "Replaced")
    successor = _pending_rebaseline(maker, pilot, base, product)
    with refuses("its verified rebaseline"):  # still PENDING: the predecessor cannot yield first
        move(base, other_ops, "SUPERSEDED", "Early")
    successor = move(
        successor,
        verifier,
        "VERIFIED",
        "Rebaseline checked",
        verified_digest=successor.content_digest,
    )
    assert successor.status == "VERIFIED" and successor.supersedes_id == base.pk
    with refuses("of the rebaseline cannot supersede"):
        move(base, maker, "SUPERSEDED", "Mine")
    base = move(base, other_ops, "SUPERSEDED", "Replaced by the rebaseline")
    # COMMIT-time checks: one verified baseline, predecessor superseded, successor verified
    settle()
    assert base.status == "SUPERSEDED" and base.verified_by == verifier
    assert events(base)[-1].action == "SUPERSEDED" and events(successor)[-1].action == "VERIFIED"


def test_verifying_a_rebaseline_without_superseding_its_predecessor_fails_at_commit(
    maker, verifier, pilot, product
):
    base = verified(maker, verifier, pilot, product)
    successor = _pending_rebaseline(maker, pilot, base, product)
    with refuses("predecessor superseded|at most one verified"):
        move(
            successor,
            verifier,
            "VERIFIED",
            "Verified alone",
            verified_digest=successor.content_digest,
        )
        settle()  # two rows are VERIFIED and the predecessor was not superseded


def test_a_baseline_cannot_be_superseded_by_a_rebaseline_that_is_not_verified(
    maker, verifier, other_ops, pilot, product
):
    base = verified(maker, verifier, pilot, product)
    _pending_rebaseline(maker, pilot, base, product)
    with refuses("its verified rebaseline"):
        move(base, other_ops, "SUPERSEDED", "Replaced")
    assert BaselineSnapshot.objects.get(pk=base.pk).status == "VERIFIED"


def test_the_one_verified_check_is_a_deferred_constraint_trigger_not_an_index():
    assert (
        scalar(
            "SELECT count(*) FROM pg_indexes WHERE indexname = 'pholdings_snapshot_one_verified'"
        )
        == 0
    )
    deferrable, initially = run(
        "SELECT tgdeferrable, tginitdeferred FROM pg_trigger "
        "WHERE tgname = 'portfolio_holdings_one_verified'"
    )[0]
    assert deferrable and initially


# --- events: written by the database, append-only ------------------------------------------------


def test_an_event_cannot_be_inserted_updated_or_deleted_directly(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    (event,) = events(snapshot)
    forged = (
        "INSERT INTO portfolio_holdings_snapshot_event (snapshot_id, version, action, "
        "from_status, to_status, actor_id, reason, content_digest, created_at) VALUES "
        f"({snapshot.pk}, 2, 'REVISED', 'DRAFT', 'DRAFT', {maker.pk}, 'Forged', '', now())"
    )
    with refuses("written only by the snapshot trigger"):
        run(forged)
    with refuses("written only by the snapshot trigger"):
        run(f"DO $$ BEGIN {forged}; END $$")
    with refuses("append-only"):
        run(
            "UPDATE portfolio_holdings_snapshot_event SET reason = 'edited' WHERE id = %s",
            [event.pk],
        )
    with refuses("append-only"):
        run("DELETE FROM portfolio_holdings_snapshot_event WHERE id = %s", [event.pk])
    assert len(events(snapshot)) == 1


def test_a_rolled_back_change_leaves_neither_the_change_nor_an_event(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    savepoint = transaction.savepoint()
    move(snapshot, maker, "WITHDRAWN", "Rolled back")
    assert len(events(snapshot)) == 2  # visible inside the transaction
    transaction.savepoint_rollback(savepoint)
    snapshot.refresh_from_db()
    assert snapshot.status == "DRAFT" and snapshot.version == 1 and len(events(snapshot)) == 1


def test_a_statement_that_fails_leaves_no_orphan_event(maker, pilot):
    snapshot = new_snapshot(maker, pilot)
    with refuses():
        set_context(maker, "Bad status")
        BaselineSnapshot.objects.filter(pk=snapshot.pk).update(status="DONE", version=2)
    snapshot.refresh_from_db()
    assert len(events(snapshot)) == 1 and snapshot.version == 1 and snapshot.status == "DRAFT"


# --- the stated limit ----------------------------------------------------------------------------


def test_limit_a_sql_session_can_name_any_eligible_user_as_the_actor(maker, other_ops, pilot):
    """The settings prove that every operation names a valid actor and a reason of its own; they
    do not prove WHO is connected. A session that can run SQL can name any eligible employee."""
    run("SELECT set_config('portfolio_holdings.actor_id', %s, true)", [str(other_ops.pk)])
    run("SELECT set_config('portfolio_holdings.reason', 'Not who it claims', true)")
    snapshot = BaselineSnapshot.objects.create(
        client=pilot,
        kind="INITIAL",
        source_as_of_date=TODAY,
        created_by=other_ops,
        updated_by=maker,
        last_reason="x",
    )
    assert events(snapshot)[0].actor_id == other_ops.pk  # accepted: the database cannot know


def test_the_database_connection_is_postgresql():
    assert connection.vendor == "postgresql"
