"""The quarter-start RM-to-client assignment snapshot (Package 4, rules 1 and 3).

A snapshot is rebuilt from the RECORDED HISTORY as of the exact quarter-start instant - never from
current ownership - so a late, missed or repeated run produces the same content. It is written once
and never changes (database triggers, migration 0001).

A client is in the snapshot of RM `r` for quarter `Q` when, at the instant `S` = Q's start:
  1. it had been onboarded before `S`                         (clients.Client.onboarded_at < S);
  2. `r` held it: a ClientAssignment with
         assigned_at <= S AND (ended_at IS NULL OR ended_at > S);
  3. it was ACTIVE, proven by the (de)activation events: the latest event before `S` decides; with
     none before `S`, the first event at or after `S` decides (a client deactivated later was active
     before); with no event at all it is active only if it is active today.
An event at exactly `S` counts as after `S`, the convention of metrics.rm._clients_held_at.

Evidence that does not prove this is NEVER guessed. Such a client is left out of every denominator
and
is attributed to NO RM - not by a hint, a later assignment or its current owner. It is listed as
{client_id, reason} in the quarter-wide `unresolved` that every snapshot of the quarter repeats (so
an
Admin can audit it; an RM never sees it), and that marks the quarter's snapshots UNRESOLVED:
  NO_ASSIGNMENT_HISTORY        onboarded before `S` but has no assignment record at all;
  ASSIGNMENT_GAP_AT_START      has assignment records, none covering `S`, and a later one;
  OVERLAPPING_ASSIGNMENTS      more than one RM covers `S`;
  ACTIVE_STATE_UNPROVEN        no (de)activation event ever, yet inactive today.
A client that provably was NOT held (assignment ended before `S`, nothing later), was inactive or
was
onboarded later is simply not eligible - that is not a data problem.
"""

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import IntegrityError, connection, transaction

from apps.clients.models import Client, ClientAssignment, ClientEvent
from apps.org.models import Employee

from .models import (
    ActiveBasis,
    AssignmentDataStatus,
    QuarterAssignmentSnapshot,
    QuarterAssignmentSnapshotClient,
    SnapshotSource,
)
from .quarters import Quarter

DEACTIVATED, REACTIVATED = "client.deactivated", "client.reactivated"
RM_DEPARTMENT_CODE = "RM"
BOUNDARY_RULE = "assigned_at <= quarter_start AND (ended_at IS NULL OR ended_at > quarter_start)"

NO_ASSIGNMENT_HISTORY = "NO_ASSIGNMENT_HISTORY"
ASSIGNMENT_GAP_AT_START = "ASSIGNMENT_GAP_AT_START"
OVERLAPPING_ASSIGNMENTS = "OVERLAPPING_ASSIGNMENTS"
ACTIVE_STATE_UNPROVEN = "ACTIVE_STATE_UNPROVEN"


class SnapshotNotAllowed(Exception):
    """The quarter has not started, or is older than the first reconstructable quarter (Q4 2026)."""


def digest_of(client_ids) -> str:
    """sha256 of the sorted ids, comma-joined: the same text the database recomputes."""
    return hashlib.sha256(",".join(str(i) for i in sorted(client_ids)).encode()).hexdigest()


@dataclass
class Member:
    client_id: int
    assignment_id: int
    active_basis: str
    active_event_id: int | None


@dataclass
class Reconstruction:
    members: dict = field(
        default_factory=lambda: defaultdict(list)
    )  # rm_id -> [Member] (proven only)
    unresolved: list = field(default_factory=list)  # [{client_id, reason}] - attributed to no RM
    clients_considered: int = 0
    assignments_considered: int = 0


def _activity(client, events, start):
    """(was_active, basis, event_id) or (None, reason, None) when it cannot be proven."""
    before = after = None
    for event in events:
        if event["created_at"] < start:
            before = event
        elif after is None:
            after = event
    if before is not None:
        return before["action"] == REACTIVATED, ActiveBasis.LAST_EVENT_BEFORE, before["id"]
    if after is not None:
        return after["action"] == DEACTIVATED, ActiveBasis.FIRST_EVENT_AFTER, after["id"]
    if client["is_active"]:
        return True, ActiveBasis.NEVER_DEACTIVATED, None
    return None, ACTIVE_STATE_UNPROVEN, None


def reconstruct(quarter: Quarter) -> Reconstruction:
    """Read-only: who was in whose denominator at the quarter-start instant, from the history."""
    start = quarter.start_at
    result = Reconstruction()
    clients = {
        c["id"]: c for c in Client.objects.filter(onboarded_at__lt=start).values("id", "is_active")
    }
    result.clients_considered = len(clients)
    by_client = defaultdict(list)
    for row in (
        ClientAssignment.objects.filter(client_id__in=list(clients))
        .order_by("id")
        .values("id", "client_id", "rm_id", "assigned_at", "ended_at")
    ):
        by_client[row["client_id"]].append(row)
        result.assignments_considered += 1
    events = defaultdict(list)
    for row in (
        ClientEvent.objects.filter(
            client_id__in=list(clients), action__in=(DEACTIVATED, REACTIVATED)
        )
        .order_by("created_at", "id")
        .values("id", "client_id", "action", "created_at")
    ):
        events[row["client_id"]].append(row)

    def unproven(client_id, reason):  # never names an RM: nothing here proves whose client it was
        result.unresolved.append({"client_id": client_id, "reason": reason})

    for client_id, client in sorted(clients.items()):
        rows = by_client.get(client_id, [])
        covering = [
            a
            for a in rows
            if a["assigned_at"] <= start and (a["ended_at"] is None or a["ended_at"] > start)
        ]
        if not covering:
            if not rows:
                unproven(client_id, NO_ASSIGNMENT_HISTORY)
            else:
                if any(a["assigned_at"] > start for a in rows):
                    unproven(client_id, ASSIGNMENT_GAP_AT_START)
                # else: provably not assigned at the start - not eligible, not a data problem
            continue
        if len(covering) > 1:
            unproven(client_id, OVERLAPPING_ASSIGNMENTS)
            continue
        active, basis, event_id = _activity(client, events.get(client_id, []), start)
        if active is None:
            unproven(client_id, basis)
            continue
        if active:
            result.members[covering[0]["rm_id"]].append(
                Member(client_id, covering[0]["id"], basis, event_id)
            )
    return result


def _rm_ids(quarter: Quarter, recon: Reconstruction) -> list[int]:
    """Every RM that held (or may have held) clients at the start, plus the active RM-department
    employees employed by then - so an RM with nothing to review gets an explicit N/A snapshot."""
    ids = set(recon.members)
    department = Employee.objects.filter(
        is_active=True, department__code=RM_DEPARTMENT_CODE, date_of_joining__lt=quarter.next_start
    ) | Employee.objects.filter(
        is_active=True, department__code=RM_DEPARTMENT_CODE, date_of_joining__isnull=True
    )
    ids |= set(department.values_list("pk", flat=True))
    return sorted(ids)


def _source(quarter: Quarter, now) -> str:
    """SCHEDULED only when taken within the quarter's first IST day; anything later is rebuilt
    from history and says so."""
    if now < quarter.start_at + timedelta(days=1):
        return SnapshotSource.SCHEDULED
    return SnapshotSource.RECONSTRUCTED


def _create(quarter, rm_id, recon, now, source) -> bool:
    members = sorted(recon.members.get(rm_id, []), key=lambda m: m.client_id)
    unresolved = sorted(
        recon.unresolved, key=lambda u: (u["client_id"], u["reason"])
    )  # quarter-wide
    try:
        with transaction.atomic():
            snapshot = QuarterAssignmentSnapshot.objects.create(
                quarter_start=quarter.start,
                rm_id=rm_id,
                source=source,
                assignment_data_status=(
                    AssignmentDataStatus.UNRESOLVED if unresolved else AssignmentDataStatus.COMPLETE
                ),
                is_official=quarter.is_official,
                taken_at=now,
                client_count=len(members),
                digest=digest_of(m.client_id for m in members),
                unresolved=unresolved,
                evidence={
                    "boundary_rule": BOUNDARY_RULE,
                    "quarter_start_instant": quarter.start_at.isoformat(),
                    "clients_considered": recon.clients_considered,
                    "assignments_considered": recon.assignments_considered,
                    "history": "ClientAssignment + client.deactivated / client.reactivated events",
                },
            )
            QuarterAssignmentSnapshotClient.objects.bulk_create(
                [
                    QuarterAssignmentSnapshotClient(
                        snapshot=snapshot,
                        quarter_start=quarter.start,
                        client_id=m.client_id,
                        assignment_id=m.assignment_id,
                        active_basis=m.active_basis,
                        active_event_id=m.active_event_id,
                    )
                    for m in members
                ]
            )
            with connection.cursor() as cursor:  # verify count + digest now, inside this savepoint
                cursor.execute("SET CONSTRAINTS prkra_snapshot_complete IMMEDIATE")
                cursor.execute("SET CONSTRAINTS prkra_snapshot_complete DEFERRED")
        return True
    except IntegrityError:
        if QuarterAssignmentSnapshot.objects.filter(
            quarter_start=quarter.start, rm_id=rm_id
        ).exists():
            return False  # another run wrote it first: the first one stands, unchanged
        raise


def ensure_snapshots(quarter: Quarter, now) -> dict:
    """Create every missing snapshot of the quarter. Idempotent and safe to repeat or run late: an
    existing snapshot is never touched, and a snapshot is always built from history as of the
    quarter-start instant. Raises SnapshotNotAllowed for a quarter that has not started or that is
    older than Q4 2026 (never invented)."""
    if not quarter.reconstructable:
        raise SnapshotNotAllowed("History before Q4 2026 is never reconstructed.")
    if not quarter.has_started(now):
        raise SnapshotNotAllowed("The quarter has not started yet.")
    with transaction.atomic():
        with connection.cursor() as cursor:  # one writer per quarter at a time
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [f"prkra:{quarter.label}"]
            )
        existing = set(
            QuarterAssignmentSnapshot.objects.filter(quarter_start=quarter.start).values_list(
                "rm_id", flat=True
            )
        )
        recon = reconstruct(quarter)
        source = _source(quarter, now)
        created = skipped = 0
        for rm_id in _rm_ids(quarter, recon):
            if rm_id in existing:
                skipped += 1
            elif _create(quarter, rm_id, recon, now, source):
                created += 1
            else:
                skipped += 1
    return {
        "quarter": quarter.label,
        "created": created,
        "existing": skipped,
        "source": str(source),
        # unproven clients, attributed to no RM and in no denominator
        "unresolved_clients": len(recon.unresolved),
    }
