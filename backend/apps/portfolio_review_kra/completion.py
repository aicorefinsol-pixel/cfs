"""Quarterly Portfolio Review Completion: the calculation, the automatic tracker and the stored
result
(Package 4, rules 2, 4 and 5). REPORT ONLY - nothing here is a KRA metric.

    completion % = distinct snapshot clients with >= 1 Admin-approved review decided in the quarter
                   / clients in the frozen quarter-start snapshot x 100

Counted: a PortfolioReview with status APPROVED, an ADMIN-stage APPROVE decision, and
`decided_at` (the server-recorded instant) inside [quarter start, next quarter start) in IST. A
client counts once however many reviews it has; every review and revision stays in the history.
Draft,
submitted, recommended, returned and rejected reviews never count. A review approved by anyone
counts
for the RM whose snapshot holds the client. The percentage is an exact Fraction, rounded only for
display. No client in the snapshot: N/A (NO_ELIGIBLE_CLIENTS), never 0% or 100%.
"""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from django.db import IntegrityError, transaction

from apps.clients.models import (
    ClientAssignment,
    DecisionAction,
    DecisionStage,
    PortfolioReview,
    PortfolioReviewDecision,
    ReviewStatus,
)

from .models import (
    EvidenceResolutionKind,
    QuarterAssignmentSnapshot,
    QuarterCompletionResult,
    QuarterEvidenceResolution,
    ResultBasis,
)
from .quarters import Quarter

NO_ELIGIBLE_CLIENTS = "NO_ELIGIBLE_CLIENTS"

COMPLETED = "COMPLETED"
CORRECTION_REQUIRED = "CORRECTION_REQUIRED"
AWAITING_ADMIN = "AWAITING_ADMIN"
IN_PROGRESS = "IN_PROGRESS"
NOT_STARTED = "NOT_STARTED"
STATUS_LABELS = {
    COMPLETED: "Approved / Completed",
    CORRECTION_REQUIRED: "Rejected / Correction Required",
    AWAITING_ADMIN: "Awaiting Admin",
    IN_PROGRESS: "In Progress",
    NOT_STARTED: "Not Started",
}
# Approved precedence (Package 4, rule 5): the first that applies wins.
PRECEDENCE = (COMPLETED, CORRECTION_REQUIRED, AWAITING_ADMIN, IN_PROGRESS, NOT_STARTED)


class ResultNotAllowed(Exception):
    pass


def display_percentage(fraction: Fraction | None) -> Decimal | None:
    """The only place a percentage is rounded: 4 decimals, half up, for display and storage."""
    if fraction is None:
        return None
    exact = Decimal(fraction.numerator) * 100 / Decimal(fraction.denominator)
    return exact.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _approvals(quarter: Quarter, client_ids):
    """client_id -> [(decided_at, review_id, decision_id)] of the qualifying approvals, oldest
    first."""
    found = defaultdict(list)
    rows = (
        PortfolioReviewDecision.objects.filter(
            stage=DecisionStage.ADMIN,
            action=DecisionAction.APPROVE,
            review__status=ReviewStatus.APPROVED,
            review__client_id__in=client_ids,
            review__decided_at__gte=quarter.start_at,
            review__decided_at__lt=quarter.end_at,
        )
        .order_by("review__decided_at", "id")
        .values_list("review__client_id", "review__decided_at", "review_id", "id")
    )
    for client_id, decided_at, review_id, decision_id in rows:
        found[client_id].append((decided_at, review_id, decision_id))
    return found


def compute(snapshot: QuarterAssignmentSnapshot) -> dict:
    """The completion figures of a snapshot, from the live review records (no write)."""
    quarter = Quarter(snapshot.quarter_start)
    ids = sorted(snapshot.clients.values_list("client_id", flat=True))
    approvals = _approvals(quarter, ids)
    counted = sorted(c for c in ids if approvals.get(c))
    numerator, denominator = len(counted), len(ids)
    fraction = Fraction(numerator, denominator) if denominator else None
    return {
        "numerator": numerator,
        "denominator": denominator,
        "fraction": fraction,
        "percentage": display_percentage(fraction),
        "na_reason": "" if denominator else NO_ELIGIBLE_CLIENTS,
        "counted_client_ids": counted,
        "evidence": {
            "rule": (
                "ADMIN-stage APPROVE decision on an APPROVED review, "
                "review.decided_at in the quarter"
            ),
            "window": [quarter.start_at.isoformat(), quarter.end_at.isoformat()],
            "clients": [
                {
                    "client_id": c,
                    "approvals_in_quarter": len(approvals[c]),
                    "first_review_id": approvals[c][0][1],
                    "first_decision_id": approvals[c][0][2],
                    "first_decided_at": approvals[c][0][0].isoformat(),
                }
                for c in counted
            ],
        },
    }


# --- the tracker ---------------------------------------------------------------------------------


def _client_rows(snapshot, quarter, now):
    ids = list(snapshot.clients.values_list("client_id", flat=True))
    return build_rows(quarter, ids)


def build_rows(quarter: Quarter, client_ids) -> list[dict]:
    """One row per client with the status derived ONLY from the workflow records."""
    from apps.clients.models import Client

    ids = list(client_ids)
    info = {
        c["id"]: c
        for c in Client.objects.filter(pk__in=ids).values("id", "client_code", "name", "is_active")
    }
    approvals = _approvals(quarter, ids)
    reviews = defaultdict(list)
    for review in (
        PortfolioReview.objects.filter(client_id__in=ids)
        .order_by("-id")
        .values("id", "client_id", "status", "decided_at", "review_date")
    ):
        reviews[review["client_id"]].append(review)
    returned_in_quarter = set(
        PortfolioReviewDecision.objects.filter(
            stage=DecisionStage.ADMIN,
            action__in=(DecisionAction.RETURN, DecisionAction.REJECT),
            review__client_id__in=ids,
            created_at__gte=quarter.start_at,
            created_at__lt=quarter.end_at,
        ).values_list("review__client_id", flat=True)
    )
    open_statuses = {
        ReviewStatus.DRAFT,
        ReviewStatus.SUBMITTED,
        ReviewStatus.RECOMMENDED,
        ReviewStatus.RETURNED,
    }
    rows = []
    for client_id in sorted(ids):
        theirs = reviews.get(client_id, [])
        open_review = next((r for r in theirs if r["status"] in open_statuses), None)
        rejected_in_quarter = any(
            r["status"] == ReviewStatus.REJECTED
            and r["decided_at"] is not None
            and quarter.start_at <= r["decided_at"] < quarter.end_at
            for r in theirs
        )
        approved = approvals.get(client_id)
        note = ""
        if approved:
            status = COMPLETED
            if open_review is not None:
                note = (
                    f"A newer review is open ({open_review['status'].lower()}); "
                    "this client already counts as completed for the quarter."
                )
        elif (
            (open_review is not None and open_review["status"] == ReviewStatus.RETURNED)
            or client_id in returned_in_quarter
            or rejected_in_quarter
        ):
            status = CORRECTION_REQUIRED
            if open_review is not None and open_review["status"] in (
                ReviewStatus.SUBMITTED,
                ReviewStatus.RECOMMENDED,
            ):
                note = "A corrected review was resubmitted and is awaiting the Admin decision."
        elif open_review is not None and open_review["status"] in (
            ReviewStatus.SUBMITTED,
            ReviewStatus.RECOMMENDED,
        ):
            status = AWAITING_ADMIN
        elif open_review is not None:
            status = IN_PROGRESS
        else:
            status = NOT_STARTED
        meta = info.get(client_id, {})
        rows.append(
            {
                "client_id": client_id,
                "client_code": meta.get("client_code", ""),
                "client_name": meta.get("name", ""),
                "status": status,
                "status_label": STATUS_LABELS[status],
                "note": note,
                "open_review_id": open_review["id"] if open_review else None,
                "open_review_status": open_review["status"] if open_review else "",
                "approved_review_id": approved[0][1] if approved else None,
                "approved_at": approved[0][0].isoformat() if approved else None,
                "approvals_in_quarter": len(approved) if approved else 0,
            }
        )
    return rows


def added_after_start(
    snapshot: QuarterAssignmentSnapshot, quarter: Quarter, now, *, see_unresolved: bool = False
) -> list[dict]:
    """Clients assigned to this RM during the quarter that are NOT in the snapshot: informational,
    never part of the denominator. A client whose quarter-start assignment is unproven is left out
    unless the viewer is an Admin (its identity must not reach an RM)."""
    in_snapshot = set(snapshot.clients.values_list("client_id", flat=True))
    if not see_unresolved:
        in_snapshot |= {u["client_id"] for u in snapshot.unresolved}
    rows = (
        ClientAssignment.objects.filter(
            rm_id=snapshot.rm_id, assigned_at__gt=quarter.start_at, assigned_at__lt=quarter.end_at
        )
        .exclude(client_id__in=in_snapshot)
        .order_by("assigned_at", "id")
        .select_related("client")
    )
    seen, out = set(), []
    for assignment in rows:
        if assignment.client_id in seen:
            continue
        seen.add(assignment.client_id)
        out.append(assignment)
    if not out:
        return []
    statuses = {r["client_id"]: r for r in build_rows(quarter, [a.client_id for a in out])}
    return [
        {
            "client_id": a.client_id,
            "client_code": a.client.client_code,
            "client_name": a.client.name,
            "assigned_at": a.assigned_at.isoformat(),
            "still_assigned": a.ended_at is None,
            "status": statuses[a.client_id]["status"],
            "status_label": statuses[a.client_id]["status_label"],
            "open_review_id": statuses[a.client_id]["open_review_id"],
        }
        for a in out
    ]


def tracker(snapshot: QuarterAssignmentSnapshot, now, *, see_unresolved: bool = False) -> dict:
    """The whole tracker for one RM and quarter: the summary, the client rows, the clients added
    after the start and every warning. Read-only. `see_unresolved` is True only for an Admin: the
    identities of clients whose quarter-start assignment is unproven never reach an RM."""
    quarter = Quarter(snapshot.quarter_start)
    figures = compute(snapshot)
    rows = _client_rows(snapshot, quarter, now)
    stored = latest_result(snapshot)
    return {
        **quarter_block(quarter, now),
        "rm": {"id": snapshot.rm_id, "name": snapshot.rm.full_name},
        "snapshot": snapshot_block(snapshot),
        "summary": summary_block(snapshot, quarter, figures, stored, now),
        "clients": rows,
        "added_after_quarter_start": added_after_start(
            snapshot, quarter, now, see_unresolved=see_unresolved
        ),
        "warnings": warnings(snapshot, quarter, see_unresolved=see_unresolved),
    }


def quarter_block(quarter: Quarter, now) -> dict:
    state = (
        "FUTURE" if not quarter.has_started(now) else "CLOSED" if quarter.is_closed(now) else "OPEN"
    )
    return {
        "quarter": quarter.label,
        "quarter_start": quarter.start.isoformat(),
        "window_start": quarter.start_at.isoformat(),
        "window_end": quarter.end_at.isoformat(),
        "state": state,
        "timezone": "Asia/Kolkata",
    }


# --- evidence: the frozen unresolved list minus the Admin's append-only resolutions
# -------------------


def quarter_unresolved(quarter_start) -> list[dict]:
    """Every unresolved client of the quarter: the UNION of the lists of all its snapshots (they are
    equal when built together; a snapshot built later from edited history may add clients, and the
    quarter then stays incomplete until those too are resolved)."""
    seen = {}
    for listed in (
        QuarterAssignmentSnapshot.objects.filter(quarter_start=quarter_start)
        .order_by("rm_id")
        .values_list("unresolved", flat=True)
    ):
        for entry in listed:
            seen.setdefault(entry["client_id"], entry)
    return [seen[k] for k in sorted(seen)]


def remaining_unresolved(snapshot) -> list[dict]:
    """The unresolved clients of the snapshot's quarter that no Admin has yet confirmed (with the
    records outside this system) as NOT eligible at the quarter start. Quarter-wide, never per
    RM."""
    listed = quarter_unresolved(snapshot.quarter_start)
    if not listed:
        return []
    resolved = set(
        QuarterEvidenceResolution.objects.filter(quarter_start=snapshot.quarter_start).values_list(
            "client_id", flat=True
        )
    )
    return [u for u in listed if u["client_id"] not in resolved]


def evidence_complete(snapshot) -> bool:
    return not remaining_unresolved(snapshot)


def _final_result(snapshot) -> QuarterCompletionResult | None:
    """The stored result that makes an official quarter final: the latest one, and (for an official
    quarter) only when it was stored with complete evidence."""
    stored = latest_result(snapshot)
    if stored is None or (snapshot.is_official and not stored.is_official):
        return None
    return stored


def snapshot_block(snapshot) -> dict:
    return {
        "id": snapshot.pk,
        "source": snapshot.source,
        "taken_at": snapshot.taken_at.isoformat(),
        "client_count": snapshot.client_count,
        "digest": snapshot.digest,
        "assignment_data_status": snapshot.assignment_data_status,
        "evidence_complete": evidence_complete(snapshot),
        "is_official": snapshot.is_official and evidence_complete(snapshot),
    }


OFFICIAL_IN_PROGRESS = "OFFICIAL_IN_PROGRESS"
OFFICIAL_PENDING_FINALIZATION = "OFFICIAL_PENDING_FINALIZATION"
OFFICIAL_FINALIZED = "OFFICIAL_FINALIZED"
RECONSTRUCTED_INFORMATIONAL = "RECONSTRUCTED_INFORMATIONAL"
OFFICIAL_EVIDENCE_INCOMPLETE = "OFFICIAL_EVIDENCE_INCOMPLETE"
OFFICIAL_PARTIALLY_FINALIZED = "OFFICIAL_PARTIALLY_FINALIZED"


def quarter_status(
    quarter: Quarter, now, has_stored_result: bool, evidence_complete: bool = True
) -> str:
    """What the figure of a quarter is, so an in-progress quarter never looks finalized:
    Q4 2026 -> RECONSTRUCTED_INFORMATIONAL; an official quarter before its close ->
    OFFICIAL_IN_PROGRESS; closed with its stored result -> OFFICIAL_FINALIZED; closed but the
    close job has not stored the result yet -> OFFICIAL_PENDING_FINALIZATION. An official quarter
    whose assignment evidence is unresolved is OFFICIAL_EVIDENCE_INCOMPLETE in every state: it is
    neither in progress-and-sound nor finalized until an Admin resolves it."""
    if not quarter.is_official:
        return RECONSTRUCTED_INFORMATIONAL
    if not evidence_complete:
        return OFFICIAL_EVIDENCE_INCOMPLETE
    if has_stored_result and quarter.is_closed(now):
        return OFFICIAL_FINALIZED
    return OFFICIAL_PENDING_FINALIZATION if quarter.is_closed(now) else OFFICIAL_IN_PROGRESS


def quarter_status_of(quarter: Quarter, now) -> str:
    """The aggregate rule for a whole quarter (the quarter list); it never says more than its
    weakest RM:
    * Q4 2026 -> RECONSTRUCTED_INFORMATIONAL;
    * any unresolved client still unconfirmed (quarter-wide) -> OFFICIAL_EVIDENCE_INCOMPLETE;
    * not closed yet -> OFFICIAL_IN_PROGRESS;
    * closed: OFFICIAL_FINALIZED only when EVERY RM snapshot of the quarter has its final (complete-
      evidence) stored result; some of them -> OFFICIAL_PARTIALLY_FINALIZED; none (or no snapshot)
      ->
      OFFICIAL_PENDING_FINALIZATION."""
    if not quarter.is_official:
        return RECONSTRUCTED_INFORMATIONAL
    snapshots = list(QuarterAssignmentSnapshot.objects.filter(quarter_start=quarter.start))
    if snapshots and remaining_unresolved(
        snapshots[0]
    ):  # quarter-wide (the union of every snapshot's list)
        return OFFICIAL_EVIDENCE_INCOMPLETE
    if not quarter.is_closed(now):
        return OFFICIAL_IN_PROGRESS
    final = sum(1 for s in snapshots if _final_result(s) is not None)
    if snapshots and final == len(snapshots):
        return OFFICIAL_FINALIZED
    return OFFICIAL_PARTIALLY_FINALIZED if final else OFFICIAL_PENDING_FINALIZATION


def summary_block(snapshot, quarter, figures, stored, now, *, with_client_ids: bool = True) -> dict:
    """A finalized quarter reports its STORED result; any other state reports the live figure,
    labelled so. `with_client_ids` False leaves the counted client ids out (summaries)."""
    complete = evidence_complete(snapshot)
    official = snapshot.is_official and complete
    final = _final_result(snapshot) if stored is not None else None
    status = quarter_status(quarter, now, final is not None, complete)
    if status == OFFICIAL_FINALIZED:
        figs = {
            "numerator": stored.numerator,
            "denominator": stored.denominator,
            "percentage": stored.percentage,
            "na_reason": stored.na_reason,
            "counted_client_ids": list(stored.counted_client_ids),
        }
    else:
        figs = figures
    out = {
        "numerator": figs["numerator"],
        "denominator": figs["denominator"],
        "completed": figs["numerator"],
        "pending": figs["denominator"] - figs["numerator"],
        "percentage": None if figs["percentage"] is None else str(figs["percentage"]),
        "na_reason": figs["na_reason"],
        "counted_client_ids": figs["counted_client_ids"],
        "is_official": official,
        "evidence_complete": complete,
        "quarter_status": status,
        "is_final": status == OFFICIAL_FINALIZED,
        "stored_result": None
        if stored is None
        else {
            "id": stored.pk,
            "sequence": stored.sequence,
            "numerator": stored.numerator,
            "denominator": stored.denominator,
            "percentage": None if stored.percentage is None else str(stored.percentage),
            "na_reason": stored.na_reason,
            "computed_at": stored.computed_at.isoformat(),
            "basis": stored.basis,
        },
    }
    if not with_client_ids:
        out.pop("counted_client_ids")
    return out


def warnings(snapshot, quarter, *, see_unresolved: bool = False) -> list[dict]:
    """`see_unresolved` (Admin only) adds the client identities of the unproven clients; everyone
    else gets only their number and the reasons."""
    out = []
    if not snapshot.is_official:
        out.append(
            {
                "code": "INFORMATIONAL_RECONSTRUCTED",
                "message": (
                    "Q4 2026 is informational: it was reconstructed from recorded history and "
                    "is not an official KRA result. "
                    "The official quarterly figures start with Q1 2027."
                ),
            }
        )
    elif snapshot.source == "RECONSTRUCTED":
        out.append(
            {
                "code": "SNAPSHOT_RECONSTRUCTED",
                "message": "This quarter-start snapshot was rebuilt later from the recorded "
                "history; it holds the same clients the quarter-start snapshot would have held.",
            }
        )
    remaining = remaining_unresolved(snapshot)
    quarter_wide = quarter_unresolved(snapshot.quarter_start)
    if quarter_wide and not remaining:
        out.append(
            {
                "code": "ASSIGNMENT_EVIDENCE_RESOLVED",
                "message": (
                    "Every client whose assignment could not be proven was confirmed by an Admin "
                    "as not eligible at the quarter start. "
                    "The official figure needs a correction result."
                ),
                "resolved_count": len(quarter_wide),
            }
        )
    if remaining:
        reasons = {}
        for entry in remaining:
            reasons[entry["reason"]] = reasons.get(entry["reason"], 0) + 1
        warning = {
            "code": "ASSIGNMENT_EVIDENCE_INCOMPLETE",
            "message": "The assignment history of some clients could not be proven at the start of "
            "the quarter. They are in nobody's denominator and this quarter is not official until "
            "an Admin resolves them.",
            "unresolved_count": len(remaining),
            "resolved_count": len(quarter_wide) - len(remaining),
            "reasons": reasons,
        }
        if see_unresolved:
            warning["clients"] = remaining
        out.append(warning)
    return out


# --- stored results -------------------------------------------------------------------------------


def latest_result(snapshot) -> QuarterCompletionResult | None:
    return snapshot.results.order_by("-sequence").first()


def _create_result(snapshot, now, *, sequence, basis, supersedes=None, reason="", actor=None):
    figures = compute(snapshot)
    return QuarterCompletionResult.objects.create(
        snapshot=snapshot,
        quarter_start=snapshot.quarter_start,
        rm_id=snapshot.rm_id,
        sequence=sequence,
        basis=basis,
        supersedes=supersedes,
        reason=reason,
        numerator=figures["numerator"],
        denominator=figures["denominator"],
        percentage=figures["percentage"],
        na_reason=figures["na_reason"],
        counted_client_ids=figures["counted_client_ids"],
        evidence=figures["evidence"],
        is_official=snapshot.is_official and evidence_complete(snapshot),
        assignment_data_status=snapshot.assignment_data_status,
        computed_at=now,
        created_by=actor,
    )


def close_quarter(quarter: Quarter, now) -> dict:
    """Store the result of every snapshot of a CLOSED quarter that has none. Idempotent: a snapshot
    that already has a result is left alone (the unique sequence makes a concurrent run
    harmless)."""
    if not quarter.is_closed(now):
        raise ResultNotAllowed("The quarter has not closed yet.")
    created = existing = 0
    for snapshot in QuarterAssignmentSnapshot.objects.filter(quarter_start=quarter.start).order_by(
        "pk"
    ):
        if snapshot.results.exists():
            existing += 1
            continue
        try:
            with transaction.atomic():
                _create_result(snapshot, now, sequence=1, basis=ResultBasis.CLOSE)
            created += 1
        except IntegrityError:
            if snapshot.results.exists():
                existing += 1
            else:
                raise
    return {"quarter": quarter.label, "created": created, "existing": existing}


@transaction.atomic
def supersede_result(snapshot, now, *, reason, actor=None) -> QuarterCompletionResult:
    """Record a correction: a NEW result that supersedes the latest one, with a mandatory reason.
    The earlier result is never changed or deleted."""
    reason = (reason or "").strip()
    if not reason:
        raise ResultNotAllowed("Give the reason for the correction.")
    quarter = Quarter(snapshot.quarter_start)
    if not quarter.is_closed(now):
        raise ResultNotAllowed("Only the result of a closed quarter is corrected.")
    QuarterAssignmentSnapshot.objects.select_for_update().get(pk=snapshot.pk)
    previous = latest_result(snapshot)
    if previous is None:
        raise ResultNotAllowed("The quarter's first result is stored by the quarter close.")
    return _create_result(
        snapshot,
        now,
        sequence=previous.sequence + 1,
        basis=ResultBasis.CORRECTION,
        supersedes=previous,
        reason=reason,
        actor=actor,
    )


@transaction.atomic
def resolve_unresolved(
    quarter: Quarter, client_id: int, *, actor, reason: str, now
) -> QuarterEvidenceResolution:
    """Record an Admin's append-only finding that an unresolved client was NOT eligible at the
    quarter
    start (verified against records outside this system). Admin-only (manage_all_clients, never a
    Boss);
    there is no API. Idempotent per (quarter, client). The frozen snapshots are untouched: when
    every
    unresolved client of the quarter is resolved the evidence is complete and `supersede_result`
    stores
    the official figure. A client that WAS eligible cannot be added to a frozen denominator."""
    from apps.clients import perms as client_perms
    from apps.clients import portfolio

    reason = (reason or "").strip()
    if not reason:
        raise ResultNotAllowed("Give the reason for the resolution.")
    if (
        actor is None
        or not actor.has_perm(client_perms.MANAGE_ALL_CLIENTS)
        or portfolio._is_boss(actor)
    ):
        raise ResultNotAllowed("Only an Admin may resolve unresolved assignment evidence.")
    if not quarter.has_started(now):
        raise ResultNotAllowed("The quarter has not started yet.")
    listed = any(
        u["client_id"] == client_id
        for snapshot_unresolved in QuarterAssignmentSnapshot.objects.filter(
            quarter_start=quarter.start
        ).values_list("unresolved", flat=True)
        for u in snapshot_unresolved
    )
    if not listed:
        raise ResultNotAllowed("That client is not unresolved for this quarter.")
    existing = QuarterEvidenceResolution.objects.filter(
        quarter_start=quarter.start, client_id=client_id
    ).first()
    if existing is not None:
        return existing
    try:
        with transaction.atomic():
            return QuarterEvidenceResolution.objects.create(
                quarter_start=quarter.start,
                client_id=client_id,
                resolution=EvidenceResolutionKind.NOT_ELIGIBLE,
                reason=reason,
                resolved_by=actor,
                resolved_at=now,
            )
    except IntegrityError:  # a concurrent resolve of the same client won: the first one stands
        winner = QuarterEvidenceResolution.objects.filter(
            quarter_start=quarter.start, client_id=client_id
        ).first()
        if winner is None:
            raise
        return winner
