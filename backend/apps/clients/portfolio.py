"""Portfolio values and portfolio reviews (Stage B 1.4, D-21..D-24).

- Each metric holds KNOWN (with an amount, 0 allowed) / UNKNOWN / NOT_APPLICABLE; never coerced.
- Every change needs a non-blank reason and writes an append-only PortfolioChange row.
- Insurance premium: the entered amount and frequency are stored; the annual amount is derived
  (monthly x12, quarterly x4, half-yearly x2, annual x1) (D-23).
- Review (Release B, 30 Oct 2026 - replaces the D-21/D-22 attestation flow; Admin-only since
  clients 0007): a review is a change PROPOSAL. The RM (or a non-Boss Admin) drafts a revision
  with per-metric proposed values and reasons and SUBMITS it (frozen, with the official
  portfolio version seen); a non-Boss Admin (recommend_portfolio_review) RECOMMENDS a SUBMITTED
  proposal or RETURNS it, and a non-Boss Admin (approve_portfolio_review) APPROVES, RETURNS or
  REJECTS a RECOMMENDED one - the same Admin may do both. The Boss has NO authority in the
  workflow, even though a Boss always also holds Admin. Official values change ONLY at the
  approval, atomically, and only if the official portfolio did not move since the submission.
  Nobody decides their own proposal or their own client. The snapshot of the reviewed values is
  written at the approval. APPROVED = a completed review (R13). Every new decision is recorded
  at the ADMIN stage; older BOSS-stage decision rows are history and stay readable.
- Direct value edits (set_value / PUT .../portfolio/{metric}/) are refused (409).
- R13 due rule (D-24): a client is due once REVIEW_CYCLE_MONTHS have passed since the last
  approved review date, or since onboarding when never reviewed. The cycle is a setting.
- R13 safeguards (29 Oct 2026): a new review is dated today or at most
  PORTFOLIO_REVIEW_MAX_BACKDATE_DAYS (default 7) calendar days back, never before the client's
  onboarding date or its latest APPROVED review; it is refused when its month is already a
  FINALIZED KRA month for the RM R13 attributes the client to (performance.r13_guard), and that
  is checked again when the review is approved. Rejection is never blocked by it, and an
  approval after the month end still counts while the month is not finalized.
"""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.db.models import Q as models_Q
from django.utils import timezone

from apps.audit import services as audit
from apps.core.errors import FieldValidationError

from . import confidentiality, perms, selectors
from .errors import ClientInactive, ClientNotAllowed, ClientNotFound, ReviewStateError
from .models import (
    OPEN_REVIEW_STATUSES,
    Client,
    ClientAssignment,
    ClientEvent,
    DecisionAction,
    DecisionStage,
    MetricState,
    PortfolioChange,
    PortfolioMetric,
    PortfolioProposalLine,
    PortfolioReview,
    PortfolioReviewDecision,
    PortfolioReviewRevision,
    PortfolioReviewSummary,
    PortfolioSnapshotValue,
    PortfolioValue,
    PremiumFrequency,
    ReviewStatus,
    RevisionStatus,
    annualize,
)

MAX_AMOUNT = Decimal("9999999999999999.99")


def review_cycle_months() -> int:
    return int(getattr(settings, "PORTFOLIO_REVIEW_CYCLE_MONTHS", 3))


def review_max_backdate_days() -> int:
    """R13 safeguard: how many calendar days back a NEW review may be dated (inclusive)."""
    return int(getattr(settings, "PORTFOLIO_REVIEW_MAX_BACKDATE_DAYS", 7))


def _review_date_errors(client, review_date) -> list[str]:
    """R13 safeguards for a new review's date (service layer; the API only passes it on)."""
    if review_date is None:
        return ["Give the review date."]
    today = timezone.localdate()
    if review_date > today:
        return ["Give a review date that is not in the future."]
    days = review_max_backdate_days()
    if review_date < today - timedelta(days=days):
        return [f"A review can be dated at most {days} days back."]
    onboarded = timezone.localdate(client.onboarded_at)
    if review_date < onboarded:
        return [f"The review date cannot be before the client was onboarded ({onboarded})."]
    latest = (
        client.reviews.filter(status=ReviewStatus.APPROVED)
        .order_by("-review_date")
        .values_list("review_date", flat=True)
        .first()
    )
    if latest is not None and review_date < latest:
        return [f"The review date cannot be before the latest approved review ({latest})."]
    return []


def _refuse_finalized_r13_month(client, review_date) -> None:
    from apps.performance.r13_guard import finalized_r13_month

    from .errors import ReviewMonthFinalized

    if finalized_r13_month(client, review_date) is not None:
        raise ReviewMonthFinalized()


def add_months(day: date, months: int) -> date:
    import calendar

    month = day.month - 1 + months
    year = day.year + month // 12
    month = month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def review_due_date(client, last_approved_review_date=None) -> date:
    base = last_approved_review_date or timezone.localdate(client.onboarded_at)
    return add_months(base, review_cycle_months())


def _editable_client(actor, client_id) -> Client:
    client = selectors.visible_clients(actor).filter(pk=client_id).first()
    if client is None:
        raise ClientNotFound()
    client = Client.objects.select_for_update().get(pk=client.pk)
    if not selectors.can_edit(actor, client):
        if not client.is_active:
            raise ClientInactive()
        raise ClientNotAllowed()
    return client


def _amount(value, field="amount"):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise FieldValidationError(fields={field: ["Enter an amount in rupees."]}) from None
    if amount < 0 or amount > MAX_AMOUNT or amount != amount.quantize(Decimal("0.01")):
        raise FieldValidationError(
            fields={field: ["Enter a non-negative amount with at most 2 decimals."]}
        )
    return amount


def _validated_value(metric, state, as_of_date, amount=None, frequency="", *, prefix=""):
    """The PortfolioValue rules for one metric (Stage B 1.4, D-23), shared by the proposal draft
    and the final application: KNOWN needs an amount (0 allowed, >= 0, 2 decimals); UNKNOWN /
    NOT_APPLICABLE never carry one; the insurance premium keeps the entered amount and
    frequency and stores the annual figure. Returns (state, amount, as_of, entered, frequency)."""

    def bad(field, message):
        return FieldValidationError(fields={f"{prefix}{field}": [message]})

    if metric not in PortfolioMetric.values:
        raise bad("metric", "Choose a valid metric.")
    if state not in MetricState.values:
        raise bad("state", "Choose KNOWN, UNKNOWN or NOT_APPLICABLE.")
    if as_of_date is None:
        raise bad("as_of_date", "Give the as-of date.")
    if as_of_date > timezone.localdate():
        raise bad("as_of_date", "Cannot be in the future.")
    source_amount, source_frequency = None, ""
    if state == MetricState.KNOWN:
        if amount is None or amount == "":
            raise bad("amount", "Enter the amount (0 is allowed).")
        try:
            value = _amount(amount)
        except FieldValidationError:
            raise bad("amount", "Enter a non-negative amount with at most 2 decimals.") from None
        if metric == PortfolioMetric.INSURANCE_PREMIUM:
            if frequency not in PremiumFrequency.values:
                raise bad(
                    "frequency",
                    "Choose the premium frequency (monthly, quarterly, half-yearly, annual).",
                )
            source_amount, source_frequency = value, frequency
            value = annualize(value, frequency)
            if value > MAX_AMOUNT:
                raise bad("amount", "The amount is too large.")
    else:
        if amount not in (None, ""):
            raise bad("amount", "An amount is only given when the value is known.")
        value = None
    return state, value, as_of_date, source_amount, source_frequency


def set_value(
    *,
    actor,
    client_id: int,
    metric: str,
    state: str,
    as_of_date,
    reason: str,
    amount=None,
    frequency: str = "",
) -> PortfolioValue:
    """Release B (30 Oct 2026): official portfolio values are never changed directly any more
    (owner decision: every change is a proposal, recommended and approved by an Admin). The
    direct-edit API answers 409 portfolio_change_requires_review."""
    from .errors import PortfolioChangeRequiresReview

    with transaction.atomic():
        _editable_client(actor, client_id)  # out of scope: 404 / 403 exactly as before
    raise PortfolioChangeRequiresReview()


def _apply_value(
    *,
    actor,
    client,
    metric: str,
    state: str,
    as_of_date,
    reason: str,
    amount=None,
    frequency: str = "",
    context: dict | None = None,
) -> PortfolioValue:
    """Write one official value (the client row is already locked by the caller): the
    PortfolioValue row, an append-only PortfolioChange, a ClientEvent and an audit record - the
    pre-Release-B set_value behaviour, now reached only from the final approval."""
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["A reason is required."]})
    state, value, as_of_date, source_amount, source_frequency = _validated_value(
        metric, state, as_of_date, amount, frequency
    )
    current = (
        PortfolioValue.objects.select_for_update().filter(client=client, metric=metric).first()
    )
    old = (current.state, current.amount, current.as_of_date) if current else ("", None, None)
    if current is None:
        current = PortfolioValue(client=client, metric=metric)
    current.state, current.amount, current.as_of_date = state, value, as_of_date
    current.source_amount, current.source_frequency = source_amount, source_frequency
    current.updated_by = actor
    current.save()
    PortfolioChange.objects.create(
        client=client,
        metric=metric,
        old_state=old[0],
        old_amount=old[1],
        old_as_of_date=old[2],
        new_state=state,
        new_amount=value,
        new_as_of_date=as_of_date,
        new_source_amount=source_amount,
        new_source_frequency=source_frequency,
        reason=reason,
        actor=actor,
    )
    change = {
        "metric": metric,
        "state": {"old": old[0], "new": state},
        "amount": {
            "old": str(old[1]) if old[1] is not None else None,
            "new": str(value) if value is not None else None,
        },
        "as_of_date": as_of_date.isoformat(),
    }
    if source_frequency:
        change["entered"] = {"amount": str(source_amount), "frequency": source_frequency}
    if context:
        change.update(context)
    ClientEvent.objects.create(
        client=client, action="portfolio.updated", actor=actor, reason=reason, changes=change
    )
    audit.record(
        action="client.portfolio_updated",
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        new={**change, "reason": reason},
    )
    return current


def portfolio_version(client) -> int:
    """Release B: the official portfolio version of a client - the id of its latest append-only
    PortfolioChange (0 when none). Monotonic; every official write goes through _apply_value
    under the client row lock."""
    return PortfolioChange.objects.filter(client=client).aggregate(v=Max("id"))["v"] or 0


def portfolio_rows(client) -> list[dict]:
    values = {v.metric: v for v in client.portfolio.all()}
    rows = []
    for metric, label in PortfolioMetric.choices:
        v = values.get(metric)
        rows.append(
            {
                "metric": metric,
                "label": label,
                "state": v.state if v else MetricState.UNKNOWN,
                "amount": v.amount if v else None,
                "as_of_date": v.as_of_date if v else None,
                "entered_amount": v.source_amount if v else None,
                "entered_frequency": v.source_frequency if v else "",
                "recorded": v is not None,
            }
        )
    return rows


# --- Release B (30 Oct 2026): review = proposal; a non-Boss Admin recommends and decides ----------


def _is_boss(user) -> bool:
    from apps.accounts.services import is_boss

    return is_boss(user)


def _event(review, action, actor, *, reason="", changes=None, audit_new=None):
    ClientEvent.objects.create(
        client_id=review.client_id,
        action=action,
        actor=actor,
        reason=reason,
        changes={"review": review.pk, **(changes or {})},
    )
    audit.record(
        action=f"client.{action.replace('.', '_')}",
        entity_type="client",
        entity_id=review.client_id,
        actor=actor,
        new={"review": review.pk, **(audit_new or changes or {})},
    )


@transaction.atomic
def create_review(*, actor, client_id: int, review_date, notes: str = "") -> PortfolioReview:
    """Open a review (a portfolio change proposal) with its first DRAFT revision. The proposer
    is the client's RM or a non-Boss Admin; the Boss has no part in the workflow."""
    client = _editable_client(actor, client_id)
    if _is_boss(actor):
        raise ClientNotAllowed(
            "The Boss has no part in portfolio reviews; the client's RM "
            "(or an Admin) proposes them."
        )
    errors = _review_date_errors(client, review_date)
    if errors:
        raise FieldValidationError(fields={"review_date": errors})
    _refuse_finalized_r13_month(client, review_date)
    if client.reviews.filter(status__in=OPEN_REVIEW_STATUSES).exists():
        raise ReviewStateError("This client already has an open review.")
    review = PortfolioReview.objects.create(
        client=client, review_date=review_date, notes=(notes or "").strip()[:4000], created_by=actor
    )
    PortfolioReviewRevision.objects.create(review=review, number=1, created_by=actor)
    ClientEvent.objects.create(
        client=client,
        action="review.created",
        actor=actor,
        changes={"review": review.pk, "review_date": review_date.isoformat()},
    )
    audit.record(
        action="client.review_created",
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        new={"review": review.pk, "review_date": review_date.isoformat()},
    )
    return review


def _locked_review(actor, review_id):
    review = PortfolioReview.objects.select_for_update().filter(pk=review_id).first()
    if review is None or not selectors.visible_clients(actor).filter(pk=review.client_id).exists():
        raise ClientNotFound()
    return review


def _check_version(obj, version):
    if version is not None and obj.version != version:  # N3: a stale screen is refused (409)
        from .errors import ClientVersionConflict

        raise ClientVersionConflict()


def _require_version(version) -> int:
    """Release B (D3): a final decision (accept / reject / return) states the review version it
    was taken on. A missing, null or non-integer version is refused (400 field error), never
    silently accepted; a stale one is then refused by _check_version (409) under the row lock."""
    if version is None or isinstance(version, bool) or not isinstance(version, int):
        raise FieldValidationError(
            fields={"version": ["Give the review version you are deciding on."]}
        )
    return version


def latest_revision(review, *, submitted=False):
    qs = review.revisions.all()
    if submitted:
        qs = qs.filter(status=RevisionStatus.SUBMITTED)
    return qs.order_by("-number").first()


def _draft_revision(review):
    """The review's DRAFT revision. A review opened before Release B (DRAFT, no revision) gets
    its first revision here, owned by the person who opened it."""
    draft = review.revisions.filter(status=RevisionStatus.DRAFT).first()
    if draft is None and review.status == ReviewStatus.DRAFT and not review.revisions.exists():
        draft = PortfolioReviewRevision.objects.create(
            review=review, number=1, created_by=review.created_by
        )
    return draft


EV_DRAFT_TAKEN_OVER = "review.draft_taken_over"
EV_HANDOVER_PENDING = "review.handover_pending"


def _creator_lost_client(creator, client) -> bool:
    """True when the draft's creator was the client's RM but is no longer: they are not the
    current assigned RM and an ended ClientAssignment of theirs exists. An Admin (or anyone who
    never held the client) never "loses" a draft this way."""
    if creator is None or selectors.is_assigned_rm(creator, client):
        return False
    employee = getattr(creator, "employee", None)
    return (
        employee is not None
        and ClientAssignment.objects.filter(
            client_id=client.pk, rm=employee, ended_at__isnull=False
        ).exists()
    )


def effective_owner_id(creator, client):
    """Who may change a draft proposal (Tier 1 takeover, 31 Oct 2026; no schema change): its
    creator while the creator still holds the client, otherwise the client's current assigned
    RM. `created_by` itself is never rewritten; the takeover is recorded as an event."""
    if creator is not None and _creator_lost_client(creator, client):
        rm = client.assigned_rm
        return rm.user_id if rm is not None else None
    return creator.pk if creator is not None else None


def draft_owner_id(draft, client):
    return effective_owner_id(draft.created_by, client)


def _owned_draft(actor, review):
    draft = _draft_revision(review)
    if draft is None:
        raise ReviewStateError("There is no draft to change: after a return, start a correction.")
    if draft_owner_id(draft, review.client) != actor.pk:
        raise ClientNotAllowed("Only the person who drafted this proposal can change it.")
    return draft


def _takeovers(review, **lookup):
    return ClientEvent.objects.filter(
        client_id=review.client_id, action=EV_DRAFT_TAKEN_OVER, changes__review=review.pk, **lookup
    )


def _record_takeover(actor, review, draft) -> None:
    """The first successful change of a draft by someone other than its creator: one
    review.draft_taken_over event and audit row (old and new user ids). Not repeated while the
    same person keeps editing; a later different editor is recorded again."""
    if actor.pk == draft.created_by_id:
        return
    last = _takeovers(review, changes__revision=draft.number).order_by("-id").first()
    if last is not None and last.changes.get("new_user") == actor.pk:
        return
    old = last.changes.get("new_user") if last is not None else draft.created_by_id
    _event(
        review,
        EV_DRAFT_TAKEN_OVER,
        actor,
        reason="The client was reassigned; the draft moved to the current assigned RM.",
        changes={
            "revision": draft.number,
            "old_user": old,
            "new_user": actor.pk,
            "created_by": draft.created_by_id,
        },
    )


def record_handover_pending(*, actor, client, old_rm_id, new_rm_id) -> list[int]:
    """Called by clients.services.reassign in the same transaction: one review.handover_pending
    event per open review of the client (DRAFT / RETURNED need the new RM to take over;
    SUBMITTED / RECOMMENDED continue with the Admin). Nothing about the reviews changes."""
    ids = []
    for review in client.reviews.filter(status__in=OPEN_REVIEW_STATUSES).order_by("id"):
        _event(
            review,
            EV_HANDOVER_PENDING,
            actor,
            changes={
                "status": review.status,
                "from_rm": old_rm_id,
                "to_rm": new_rm_id,
                "needs_takeover": review.status in (ReviewStatus.DRAFT, ReviewStatus.RETURNED),
            },
        )
        ids.append(review.pk)
    return ids


def _clean_lines(lines) -> list[dict]:
    if lines is None:
        return []
    if not isinstance(lines, list):
        raise FieldValidationError(fields={"lines": ["Give a list of proposed changes."]})
    cleaned, seen = [], set()
    for raw in lines:
        metric = (raw or {}).get("metric")
        prefix = f"lines.{metric}." if metric in PortfolioMetric.values else "lines."
        if metric in seen:
            raise FieldValidationError(fields={f"{prefix}metric": ["Each metric only once."]})
        seen.add(metric)
        state, value, as_of, entered, frequency = _validated_value(
            metric,
            raw.get("state"),
            raw.get("as_of_date"),
            raw.get("amount"),
            raw.get("frequency") or "",
            prefix=prefix,
        )
        reason = (raw.get("reason") or "").strip()
        if not reason:
            raise FieldValidationError(
                fields={f"{prefix}reason": ["Give the reason for this change."]}
            )
        evidence = (raw.get("evidence_reference") or "").strip()
        if len(evidence) > 500:
            raise FieldValidationError(
                fields={f"{prefix}evidence_reference": ["At most 500 characters."]}
            )
        cleaned.append(
            {
                "metric": metric,
                "new_state": state,
                "new_amount": value,
                "new_as_of_date": as_of,
                "new_source_amount": entered,
                "new_source_frequency": frequency,
                "reason": reason[:4000],
                "evidence_reference": evidence,
            }
        )
    return cleaned


def _refuse_product_proposal(target) -> None:
    """Package 3: a proposal made of product sections is edited, decided and returned only through
    the product-change workflow (portfolio_changes); the official-metric paths never touch it."""
    from apps.portfolio_changes.models import ProductChangeLine

    lookup = {"revision": target} if hasattr(target, "review_id") else {"revision__review": target}
    if ProductChangeLine.objects.filter(**lookup).exists():
        raise ReviewStateError("This proposal is handled in the product-change workflow.")


@transaction.atomic
def save_draft(
    *,
    actor,
    review_id: int,
    version: int,
    lines=None,
    notes: str | None = None,
    confirms_no_change: bool = False,
) -> PortfolioReviewRevision:
    """Replace the proposed changes of the actor's own DRAFT revision. Nothing official
    changes. `version` is the revision's version (a stale screen is refused, 409)."""
    review = _locked_review(actor, review_id)
    _editable_client(actor, review.client_id)
    if review.status not in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
        raise ReviewStateError()
    draft = _owned_draft(actor, review)
    _refuse_product_proposal(draft)
    _check_version(draft, version)
    cleaned = _clean_lines(lines)
    if confirms_no_change and cleaned:
        raise FieldValidationError(
            fields={
                "confirms_no_change": [
                    "Either propose changes or confirm that nothing changes, not both."
                ]
            }
        )
    draft.lines.all().delete()  # a draft's lines may be replaced (database: DRAFT only)
    for line in cleaned:
        PortfolioProposalLine.objects.create(revision=draft, **line)
    if notes is not None:
        draft.notes = notes.strip()[:4000]
    draft.confirms_no_change = bool(confirms_no_change)
    draft.version += 1
    draft.save()
    _record_takeover(actor, review, draft)
    _event(
        review,
        "review.draft_saved",
        actor,
        changes={
            "revision": draft.number,
            "metrics": [x["metric"] for x in cleaned],
            "confirms_no_change": draft.confirms_no_change,
        },
    )
    return draft


def _official(client) -> dict:
    return {row["metric"]: row for row in portfolio_rows(client)}


def _same_as_official(line, row) -> bool:
    if not row["recorded"]:
        return False
    return (
        line.new_state,
        line.new_amount,
        line.new_as_of_date,
        line.new_source_amount,
        line.new_source_frequency,
    ) == (
        row["state"],
        row["amount"],
        row["as_of_date"],
        row["entered_amount"],
        row["entered_frequency"],
    )


@transaction.atomic
def submit_review(
    *,
    actor,
    review_id: int,
    version: int,
    notes: str | None = None,
    confirms_no_change: bool | None = None,
) -> PortfolioReview:
    """Submit the actor's DRAFT revision to the Admin: it is frozen (database trigger) with the
    official values it changes (old -> new, per-metric reasons) and the official portfolio
    version the proposer saw. Official values do not change."""
    review = _locked_review(actor, review_id)
    client = _editable_client(actor, review.client_id)
    if review.status not in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
        raise ReviewStateError()
    from . import kyc_gate

    kyc_gate.require_kyc(client, kyc_gate.PORTFOLIO_REVIEW_SUBMIT)  # N5: off unless configured
    _check_version(review, version)
    draft = _owned_draft(actor, review)
    _refuse_product_proposal(draft)
    if confirms_no_change is not None:
        if confirms_no_change and draft.lines.exists():
            raise FieldValidationError(
                fields={
                    "confirms_no_change": [
                        "Either propose changes or confirm that nothing changes, not both."
                    ]
                }
            )
        draft.confirms_no_change = bool(confirms_no_change)
    lines = list(draft.lines.all())
    if not lines and not draft.confirms_no_change:
        raise FieldValidationError(
            fields={
                "lines": [
                    "Propose at least one change, or confirm that the values stay as they are."
                ]
            }
        )
    from apps.redemptions import portfolio_updates  # Phase 5: evidence rules, ONLY if it declares

    portfolio_updates.validate_linked_submission(draft, lines)
    official = _official(client)
    for line in lines:
        row = official[line.metric]
        if _same_as_official(line, row):
            raise FieldValidationError(
                fields={
                    f"lines.{line.metric}.state": [
                        "This is the current official value; remove it or change it."
                    ]
                }
            )
        line.old_state = row["state"] if row["recorded"] else ""
        line.old_amount, line.old_as_of_date = row["amount"], row["as_of_date"]
        line.old_source_amount = row["entered_amount"]
        line.old_source_frequency = row["entered_frequency"]
        line.save()
    now = timezone.now()
    if notes is not None:
        draft.notes = notes.strip()[:4000]
        review.notes = notes.strip()[:4000]
    _record_takeover(actor, review, draft)  # before the revision is frozen
    draft.status, draft.submitted_by, draft.submitted_at = RevisionStatus.SUBMITTED, actor, now
    draft.base_portfolio_version = portfolio_version(client)
    draft.save()
    review.status, review.submitted_by, review.submitted_at = ReviewStatus.SUBMITTED, actor, now
    review.version += 1
    review.save()
    _event(
        review,
        "review.submitted",
        actor,
        changes={
            "revision": draft.number,
            "metrics": [x.metric for x in lines],
            "confirms_no_change": draft.confirms_no_change,
            "base_portfolio_version": draft.base_portfolio_version,
        },
        audit_new={
            "status": ReviewStatus.SUBMITTED,
            "revision": draft.number,
            "metrics": [x.metric for x in lines],
        },
    )
    return review


@transaction.atomic
def revise_review(*, actor, review_id: int, version: int) -> PortfolioReviewRevision:
    """After a return: open the next DRAFT revision, prefilled with the last submitted proposal
    (the previous revisions and every comment stay as they are)."""
    review = _locked_review(actor, review_id)
    _editable_client(actor, review.client_id)
    if review.status != ReviewStatus.RETURNED:
        raise ReviewStateError("Only a returned review can be corrected.")
    if _is_boss(actor):
        raise ClientNotAllowed(
            "The Boss has no part in portfolio reviews; the proposer corrects them."
        )
    _check_version(review, version)
    if review.revisions.filter(status=RevisionStatus.DRAFT).exists():
        raise ReviewStateError("A correction is already being drafted.")
    previous = latest_revision(review, submitted=True)
    draft = PortfolioReviewRevision.objects.create(
        review=review,
        number=(previous.number if previous else 0) + 1,
        created_by=actor,
        notes=previous.notes if previous else "",
        confirms_no_change=previous.confirms_no_change if previous else False,
    )
    for line in previous.lines.all() if previous else []:
        PortfolioProposalLine.objects.create(
            revision=draft,
            metric=line.metric,
            new_state=line.new_state,
            new_amount=line.new_amount,
            new_as_of_date=line.new_as_of_date,
            new_source_amount=line.new_source_amount,
            new_source_frequency=line.new_source_frequency,
            reason=line.reason,
            evidence_reference=line.evidence_reference,
        )
    review.version += 1
    review.save()
    _event(review, "review.correction_started", actor, changes={"revision": draft.number})
    return draft


def _involved(actor, review) -> bool:
    """The proposer side: whoever opened the review or drafted / submitted any revision."""
    if actor.pk in (review.created_by_id, review.submitted_by_id):
        return True
    if review.revisions.filter(
        models_Q(created_by_id=actor.pk) | models_Q(submitted_by_id=actor.pk)
    ).exists():
        return True
    # Tier 1 takeover: someone who edited the draft after the reassignment is on the proposer
    # side too (service-level; the database trigger knows only creators and submitters).
    return _takeovers(review, changes__new_user=actor.pk).exists()


def holds_final_authority(user, perm) -> bool:
    """THE non-Boss Admin authority check for the portfolio review's final decision paths
    (services, views and capabilities all use it): the permission AND not a holder of the Boss
    role. A Boss always also holds Admin (approved D-01), so inheriting the permission through the
    Admin group - or any group union - is never enough. The database guard
    (clients_portfolio_decision_guard) refuses a Boss holder as well."""
    return (
        user is not None
        and getattr(user, "is_authenticated", False)
        and not _is_boss(user)
        and user.has_perm(perm)
    )


def _admin_may_act(actor, review, perm) -> bool:
    """The Admin-only rule: holds_final_authority, and never on one's own proposal or client."""
    if not holds_final_authority(actor, perm):
        return False
    return not _involved(actor, review) and not selectors.is_assigned_rm(actor, review.client)


def can_recommend(actor, review) -> bool:
    """Retired step: nobody may recommend (kept so old callers get False, not an error)."""
    return False


def can_final_decide(actor, review) -> bool:
    """Admin: clients.approve_portfolio_review on a SUBMITTED (or legacy RECOMMENDED) proposal."""
    return _admin_may_act(actor, review, perms.APPROVE_PORTFOLIO_REVIEW)


def can_decide(actor, review) -> bool:  # kept name (ReviewSerializer.can_decide, D-21)
    return can_final_decide(actor, review)


def _decision(review, *, stage, action, actor, comment, recommendation="", field_comments=None):
    revision = latest_revision(review, submitted=True)
    return PortfolioReviewDecision.objects.create(
        review=review,
        revision=revision,
        stage=stage,
        action=action,
        actor=actor,
        comment=comment[:4000],
        recommendation=(recommendation or "")[:4000],
        field_comments=field_comments or {},
        observed_portfolio_version=portfolio_version(review.client),
    )


def _text(value, field, message):
    value = (value or "").strip()
    if not value:
        raise FieldValidationError(fields={field: [message]})
    return value


def recommend_review(
    *, actor, review_id: int, version: int, comment: str, note: str = ""
) -> PortfolioReview:
    """Retired (single-Admin workflow): a submitted review is accepted or returned directly.
    Reviews already RECOMMENDED stay decidable through decide_review / return_review."""
    raise ReviewStateError(
        "The recommend step has been retired. Accept the review or return it for changes."
    )


@transaction.atomic
def return_review(
    *,
    actor,
    review_id: int,
    version: int,
    reason: str,
    recommendation: str = "",
    field_comments=None,
) -> PortfolioReview:
    """An authorized non-Boss Admin (a SUBMITTED, resubmitted or legacy RECOMMENDED review): send
    it back to the proposer with the reason and a correction suggestion for every metric that
    needs changing (none needed for the others). Recorded at the ADMIN stage; nothing official
    changes; earlier revisions, decisions and suggestions are kept."""
    version = _require_version(version)
    review = _locked_review(actor, review_id)
    stage = DecisionStage.ADMIN
    if review.status not in (ReviewStatus.SUBMITTED, ReviewStatus.RECOMMENDED):
        raise ReviewStateError("Only a submitted review can be returned.")
    if not can_final_decide(actor, review):
        raise ClientNotAllowed("You may not return this review.")
    _refuse_product_proposal(review)
    _check_version(review, version)
    reason = _text(reason, "reason", "Give the reason for returning it.")
    summary_review = is_summary_review(review)
    comments = {}
    for metric, text in (field_comments or {}).items():
        if metric not in PortfolioMetric.values or not isinstance(text, str):
            raise FieldValidationError(
                fields={"field_comments": ["Comment on the portfolio metrics by their code."]}
            )
        if text.strip():
            comments[metric] = text.strip()[:1000]
    if not comments and not summary_review:
        raise FieldValidationError(
            fields={"field_comments": ["Suggest a correction for each metric that needs changing."]}
        )
    # A summary submission has no metric lines: the reason IS the correction request, and the
    # RM sees it and resubmits (the rejected round, its reason and its attachment are kept).
    recommendation = (recommendation or "").strip() or (
        reason if summary_review else "Corrections suggested for: " + ", ".join(sorted(comments))
    )
    _decision(
        review,
        stage=stage,
        action=DecisionAction.RETURN,
        actor=actor,
        comment=reason,
        recommendation=recommendation,
        field_comments=comments,
    )
    review.status = ReviewStatus.RETURNED
    review.version += 1
    review.save()
    _event(
        review,
        "review.returned",
        actor,
        reason=reason,
        audit_new={
            "status": ReviewStatus.RETURNED,
            "stage": stage,
            "reason": reason,
            "recommendation": recommendation,
            "field_comments": comments,
        },
    )
    return review


@transaction.atomic
def decide_review(
    *, actor, review_id: int, decision: str, version: int, remarks: str = ""
) -> PortfolioReview:
    """Admin decision on a SUBMITTED (or resubmitted, or legacy RECOMMENDED) review: ACCEPT
    (APPROVED) directly (a non-Boss Admin; never one's own proposal or client; reason mandatory).
    REJECTED survives only for legacy RECOMMENDED reviews. APPROVED applies
    every proposed change atomically - refused
    (409 portfolio_stale) when the official portfolio moved since the submission - and is the
    only completed review for R13. REJECTED applies nothing."""
    if decision not in (ReviewStatus.APPROVED, ReviewStatus.REJECTED):
        raise FieldValidationError(fields={"decision": ["Choose APPROVED or REJECTED."]})
    version = _require_version(version)  # D3: never silently accepted when missing
    review = (
        PortfolioReview.objects.select_for_update()
        .select_related("client")
        .filter(pk=review_id)
        .first()
    )
    if review is None or confidentiality.hidden_from(actor, review.client_id):
        raise ClientNotFound()
    if not can_final_decide(actor, review):
        raise ClientNotAllowed("You may not decide this review.")
    _refuse_product_proposal(review)
    if review.status == ReviewStatus.SUBMITTED and decision == ReviewStatus.REJECTED:
        raise ReviewStateError("A submitted review is accepted or returned for changes.")
    if review.status not in (ReviewStatus.SUBMITTED, ReviewStatus.RECOMMENDED):
        raise ReviewStateError()
    _check_version(review, version)
    remarks = (remarks or "").strip()
    if not remarks:
        raise FieldValidationError(
            fields={
                "remarks": [
                    "Give the reason for rejecting."
                    if decision == ReviewStatus.REJECTED
                    else "Give the reason for accepting."
                ]
            }
        )
    applied = []
    if decision == ReviewStatus.APPROVED:
        # R13 safeguard: the month may have been finalized since the review was created.
        _refuse_finalized_r13_month(review.client, review.review_date)
        client = Client.objects.select_for_update().get(pk=review.client_id)
        if not client.is_active:
            raise ClientInactive()
        revision = latest_revision(review, submitted=True)
        if revision is not None and portfolio_version(client) != revision.base_portfolio_version:
            from .errors import PortfolioStale

            raise PortfolioStale()
        for line in revision.lines.order_by("metric") if revision else []:
            _apply_value(
                actor=actor,
                client=client,
                metric=line.metric,
                state=line.new_state,
                as_of_date=line.new_as_of_date,
                reason=line.reason,
                amount=(line.new_source_amount if line.new_source_frequency else line.new_amount),
                frequency=line.new_source_frequency,
                context={"review": review.pk, "revision": revision.number},
            )
            applied.append(line.metric)
        if not review.snapshot.exists():  # the reviewed values (legacy reviews keep theirs)
            for row in portfolio_rows(client):
                PortfolioSnapshotValue.objects.create(
                    review=review,
                    metric=row["metric"],
                    state=row["state"],
                    amount=row["amount"],
                    as_of_date=row["as_of_date"],
                    source_amount=row["entered_amount"],
                    source_frequency=row["entered_frequency"],
                )
    _decision(
        review,
        stage=DecisionStage.ADMIN,
        action=(
            DecisionAction.APPROVE if decision == ReviewStatus.APPROVED else DecisionAction.REJECT
        ),
        actor=actor,
        comment=remarks,
    )
    review.status, review.decided_by, review.decided_at = decision, actor, timezone.now()
    review.decision_remarks = remarks[:4000]
    review.version += 1
    review.save()
    if decision == ReviewStatus.APPROVED:  # Phase 5: the review is APPROVED and saved; cover items
        from apps.redemptions import portfolio_updates

        portfolio_updates.on_review_approved(actor=actor, review=review)
        ensure_ops_task(actor=actor, review=review)  # summary + genuine change only; idempotent
    ClientEvent.objects.create(
        client=review.client,
        action=f"review.{decision.lower()}",
        actor=actor,
        reason=remarks,
        changes={"review": review.pk, "applied": applied},
    )
    audit.record(
        action=f"client.review_{decision.lower()}",
        entity_type="client",
        entity_id=review.client_id,
        actor=actor,
        new={"review": review.pk, "status": decision, "remarks": remarks, "applied": applied},
    )
    return review


# --- read-only helpers for the API (capabilities shown to the user; the services re-check) ------


def capabilities(user, review) -> dict:
    status = review.status
    draft = review.revisions.filter(status=RevisionStatus.DRAFT).first()
    legacy_draft = status == ReviewStatus.DRAFT and draft is None and not review.revisions.exists()
    owner = (
        draft_owner_id(draft, review.client)
        if draft
        else effective_owner_id(review.created_by, review.client)
        if legacy_draft
        else None
    )
    editable = selectors.can_edit(user, review.client)
    can_edit_draft = (
        status in (ReviewStatus.DRAFT, ReviewStatus.RETURNED) and editable and owner == user.pk
    )
    return {
        "can_edit_draft": can_edit_draft,
        "can_submit": can_edit_draft,
        "can_revise": (
            status == ReviewStatus.RETURNED and draft is None and editable and not _is_boss(user)
        ),
        "can_recommend": False,  # retired step
        "can_return": (
            status in (ReviewStatus.SUBMITTED, ReviewStatus.RECOMMENDED)
            and can_final_decide(user, review)
        ),
        "can_accept": (
            status in (ReviewStatus.SUBMITTED, ReviewStatus.RECOMMENDED)
            and can_final_decide(user, review)
        ),
        "can_final_decide": (
            status in (ReviewStatus.SUBMITTED, ReviewStatus.RECOMMENDED)
            and can_final_decide(user, review)
        ),
        "is_legacy_recommended": status == ReviewStatus.RECOMMENDED,
    }


def is_stale(review) -> bool:
    """True when the proposal awaiting a decision no longer matches the official portfolio."""
    if review.status not in (ReviewStatus.SUBMITTED, ReviewStatus.RECOMMENDED):
        return False
    revision = latest_revision(review, submitted=True)
    return (
        revision is not None and portfolio_version(review.client) != revision.base_portfolio_version
    )


# --- 19 Dec 2026: the simplified summary submission (Date - As of, Reason, Attachment) ---------

SUMMARY_MAX_BYTES = 10 * 1024 * 1024
SUMMARY_EXTENSIONS = (".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".xls", ".csv", ".docx", ".doc")
OPS_DEPARTMENT_CODE = "OPS"


def revision_summary(revision):
    return getattr(revision, "summary", None) if revision is not None else None


def is_summary_review(review) -> bool:
    revision = latest_revision(review, submitted=True)
    return revision is not None and revision_summary(revision) is not None


def _clean_attachment(upload):
    if upload is None:
        raise FieldValidationError(fields={"attachment": ["Attach the supporting document."]})
    name = (getattr(upload, "name", "") or "").strip()
    if not name.lower().endswith(SUMMARY_EXTENSIONS):
        raise FieldValidationError(
            fields={"attachment": ["Attach a PDF, image, Excel, CSV or Word file."]}
        )
    if upload.size > SUMMARY_MAX_BYTES:
        raise FieldValidationError(fields={"attachment": ["The file is larger than 10 MB."]})
    if upload.size == 0:
        raise FieldValidationError(fields={"attachment": ["The file is empty."]})
    return name[-200:]


@transaction.atomic
def submit_summary(
    *,
    actor,
    review_id: int,
    version: int,
    as_of_date,
    reason: str,
    attachment,
    nothing_changes: bool = False,
) -> PortfolioReview:
    """Submit the actor's DRAFT revision as a summary: Date - As of, Reason and Attachment are all
    mandatory, for a proposed change AND for Nothing Changes. Official values do not change; the
    Admin accepts or returns it (return needs a reason). A returned review is corrected through
    revise_review (a new revision) and resubmitted here: earlier submissions stay."""
    review = _locked_review(actor, review_id)
    client = _editable_client(actor, review.client_id)
    if review.status not in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
        raise ReviewStateError()
    from . import kyc_gate

    kyc_gate.require_kyc(client, kyc_gate.PORTFOLIO_REVIEW_SUBMIT)
    _check_version(review, version)
    draft = _owned_draft(actor, review)
    _refuse_product_proposal(draft)
    errors = {}
    if as_of_date is None:
        errors["as_of_date"] = ["Enter the date this information is as of."]
    elif as_of_date > timezone.localdate():
        errors["as_of_date"] = ["The as-of date cannot be in the future."]
    reason = (reason or "").strip()
    if not reason:
        errors["reason"] = ["Give the reason."]
    if errors:
        raise FieldValidationError(fields=errors)
    filename = _clean_attachment(attachment)
    if draft.lines.exists():
        raise FieldValidationError(
            fields={"lines": ["A summary submission carries no value lines."]}
        )
    now = timezone.now()
    PortfolioReviewSummary.objects.create(
        revision=draft,
        as_of_date=as_of_date,
        reason=reason[:4000],
        nothing_changes=bool(nothing_changes),
        attachment=attachment,
        attachment_name=filename,
        created_by=actor,
    )
    draft.confirms_no_change = bool(nothing_changes)
    draft.notes = reason[:4000]
    review.notes = reason[:4000]
    _record_takeover(actor, review, draft)
    draft.status, draft.submitted_by, draft.submitted_at = RevisionStatus.SUBMITTED, actor, now
    draft.base_portfolio_version = portfolio_version(client)
    draft.save()
    review.status, review.submitted_by, review.submitted_at = ReviewStatus.SUBMITTED, actor, now
    review.version += 1
    review.save()
    _event(
        review,
        "review.summary_submitted",
        actor,
        changes={
            "revision": draft.number,
            "nothing_changes": bool(nothing_changes),
            "as_of_date": as_of_date.isoformat(),
            "attachment": filename,
        },
        audit_new={"status": ReviewStatus.SUBMITTED, "revision": draft.number},
    )
    return review


def _ops_assignee():
    """The active Operations employee (with an active login) holding the fewest open tasks; ties
    go to the lowest id, so the choice is stable. None when Operations has nobody eligible."""
    from django.db.models import Count

    from apps.org.models import Employee

    qs = (
        Employee.objects.filter(
            is_active=True, user__is_active=True, department__code=OPS_DEPARTMENT_CODE
        )
        .annotate(
            open_tasks=Count(
                "assigned_tasks",
                filter=~models_Q(assigned_tasks__status__in=["COMPLETED", "CANCELLED", "CLOSED"]),
            )
        )
        .order_by("open_tasks", "id")
    )
    return qs.first()


def ensure_ops_task(*, actor, review) -> object | None:
    """Create the ONE Operations task of an approved summary that proposes a genuine change.
    Idempotent (the summary row is locked and carries the task), never created for Nothing
    Changes, and never before the Admin approved. When Operations has nobody eligible the approval
    still stands and the summary records why; calling this again later creates the task."""
    if review.status != ReviewStatus.APPROVED:
        return None
    revision = latest_revision(review, submitted=True)
    summary = (
        PortfolioReviewSummary.objects.select_for_update().filter(revision=revision).first()
        if revision is not None
        else None
    )
    if summary is None or summary.nothing_changes:
        return None
    if summary.ops_task_id is not None:
        return summary.ops_task
    assignee = _ops_assignee()
    if assignee is None:
        summary.ops_task_note = "Operations has no eligible employee; create the task again."
        summary.save(update_fields=["ops_task_note"])
        return None
    from apps.tasks.models import TaskPriority, TaskType
    from apps.tasks.services import _create_task_record

    client = review.client
    task = _create_task_record(
        actor=actor,
        fields={
            "title": f"Portfolio change approved - {client.name} ({client.client_code}) - "
            f"review #{review.pk}",
            "description": (
                f"Client: {client.name} ({client.client_code}).\n"
                f"Approved portfolio review: #{review.pk} (round {revision.number}), approved on "
                f"{review.decided_at:%d %b %Y}.\n"
                f"As of: {summary.as_of_date:%d %b %Y}.\n"
                f"Reason: {summary.reason}\n"
                f"Attachment: {summary.attachment_name} (open the review to download it).\n"
                f"Approval reference: portfolio-review-{review.pk}-r{revision.number}."
            ),
            "task_type": TaskType.ADHOC,
            "priority": TaskPriority.MEDIUM,
            "department": assignee.department,
            "category": None,
            "assigned_to": assignee,
            "received_at": None,
            "received_at_source": None,
            "acknowledgment_required": False,
            "verification_required": False,
            "template": None,
            "trigger_at": None,
        },
        audit_extra={
            "source": "portfolio_review_summary",
            "review_id": review.pk,
            "summary_id": summary.pk,
        },
    )
    summary.ops_task = task
    summary.ops_task_note = ""
    summary.save(update_fields=["ops_task", "ops_task_note"])
    _event(review, "review.ops_task_created", actor, changes={"task": task.pk})
    return task
