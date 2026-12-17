"""Portfolio update obligations (Phase 5, step 2): the lifecycle services and hooks.

A VERIFIED redemption execution of an eligible product obliges the responsible RM to refresh the
client's portfolio through the EXISTING portfolio review and Admin approval. Nothing here changes
a PortfolioValue, deducts anything from AUM, approves or backdates a review, or touches R13, the
KRA, incentives or the Flow Report. The client's "pending" marker stays derived (an OPEN / UNABLE
obligation exists).

Hooks (each runs inside the caller's transaction, so the business change and its obligation
commit or roll back together):
    on_execution_verified   executions.verify_execution -> obligation + item (REDEMPTION_UPDATE)
    on_execution_voided     executions.void_execution   -> void a PENDING item, or open a
                                                           CORRECTION for a COVERED one
    on_review_approved      clients.portfolio.decide_review (APPROVED only) -> cover the items the
                                                           approved revision declared
    on_client_reassigned    clients.services.reassign   -> the CURRENT responsible RM moves; the
                                                           frozen RM of every item never does
    validate_linked_submission  clients.portfolio.submit_review -> evidence rules, ONLY for a
                                                           revision that declares items

Services for the RM's draft: declare_items, withdraw_declaration.

Lock order, complete (rows are always taken in this order; obligations and items by id):
    execution paths   rule row (when applicable) -> request -> execution -> CLIENT -> obligation(s)
                      -> item(s)      [verify_execution / void_execution and their hooks]
    review paths      review -> CLIENT -> obligation(s) -> item(s)
                      [submit_review, decide_review, declare_items, withdraw_declaration]
    reassignment      CLIENT -> obligation(s)                          [clients.services.reassign]
The client row lock is the gate: every obligation / item lock below goes through a function that
calls `_hold_client` first (an idempotent re-lock when the caller already holds it, a refusal
outside a transaction), so no two transactions can hold obligation or item locks at the same time
for one client, and the order cannot be skipped by a future caller. No client-lock holder ever
waits for a request / execution row. A void locks the original obligation and the client's open
CORRECTION obligation together, in id order. The database trigger of an item insert also locks
its obligation FOR UPDATE and a closing obligation locks itself first, so a closure and a
concurrent insert serialise instead of racing. The review is saved as APPROVED (and its revision
is already SUBMITTED) BEFORE any item is covered: the covering trigger requires an APPROVED
review whose LATEST submitted revision declares the item with evidence and was submitted strictly
after the item's basis time (the execution's verified_at, or its voided_at for a correction).
"""

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.audit import services as audit
from apps.clients.models import Client, ReviewStatus
from apps.core.errors import FieldValidationError
from apps.org.models import Employee

from . import access, lifecycle, portfolio_reminders, validation
from .constants import REDEEMABLE_CATEGORIES
from .errors import (
    PortfolioUpdateStateError,
    RedemptionNotAllowed,
    RedemptionNotFound,
    RedemptionVersionConflict,
)
from .models import (
    ExecutionStatus,
    ItemStatus,
    ObligationKind,
    ObligationStatus,
    PortfolioUpdateEvent,
    PortfolioUpdateItem,
    PortfolioUpdateItemDeclaration,
    PortfolioUpdateObligation,
    RedemptionRequest,
)

ENTITY = "redemption_portfolio_update"
OPEN = (ObligationStatus.OPEN, ObligationStatus.UNABLE)
EVIDENCE_MAX = 500


# --- configuration and helpers ------------------------------------------------------------------


def eligible_categories() -> tuple:
    """Product category codes whose verified redemptions create an obligation (configurable;
    never hard-coded elsewhere). Other categories still record verified outflow, nothing more."""
    return tuple(getattr(settings, "REDEMPTION_PORTFOLIO_UPDATE_CATEGORIES", REDEEMABLE_CATEGORIES))


def _jsonable(value):
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _log(
    obligation,
    action,
    actor,
    *,
    item=None,
    from_status="",
    to_status="",
    reason="",
    reference="",
    details=None,
    stage_key="",
):
    """One append-only event row (action "pu.<name>": the column holds 40 characters) and
    one audit row."""
    details = {k: _jsonable(v) for k, v in (details or {}).items()} or None
    event = PortfolioUpdateEvent.objects.create(
        obligation=obligation,
        item=item,
        action=f"pu.{action}",
        from_status=from_status,
        to_status=to_status,
        actor=actor,
        reason=reason,
        reference=reference,
        stage_key=stage_key,
        details=details,
    )
    audit.record(
        action=f"redemption.portfolio_update_{action}",
        entity_type=ENTITY,
        entity_id=obligation.pk,
        actor=actor,
        extra={
            "client": obligation.client_id,
            "kind": obligation.kind,
            "item": item.pk if item else None,
            "reason": reason,
            "reference": reference,
            **(details or {}),
        },
    )
    lifecycle.portfolio_event(obligation, action, actor, event)
    return event


def _hold_client(client_id) -> Client:
    """Take the client row lock (an idempotent re-lock when this transaction holds it already).
    EVERY obligation / item lock of this module is preceded by this call, and a lock outside a
    transaction would be released at once, so that is refused."""
    if not connection.in_atomic_block:
        raise RuntimeError("Portfolio update locks need an enclosing transaction.")
    return Client.objects.select_for_update().get(pk=client_id)


def _open_obligation(client_id, kind):
    _hold_client(client_id)
    return (
        PortfolioUpdateObligation.objects.select_for_update()
        .filter(client_id=client_id, kind=kind, status__in=OPEN)
        .first()
    )


def _obligation_for(client, kind, actor):
    """The client's open obligation of `kind`, created when there is none. The client row is
    locked by the caller, so two writers cannot both create one (the partial unique index would
    refuse the second anyway). Returns (obligation, created)."""
    obligation = _open_obligation(client.pk, kind)
    if obligation is not None:
        return obligation, False
    try:
        with transaction.atomic():  # a savepoint: a lost race must not poison the transaction
            obligation = PortfolioUpdateObligation.objects.create(
                client=client, kind=kind, responsible_rm=client.assigned_rm
            )
    except IntegrityError:
        return _open_obligation(client.pk, kind), False
    _log(
        obligation,
        "opened",
        actor,
        to_status=ObligationStatus.OPEN,
        details={"responsible_rm": client.assigned_rm_id},
    )
    return obligation, True


def _item_fields(execution, request, *, kind, basis_at):
    return dict(
        kind=kind,
        execution=execution,
        request=request,
        product_category_id=request.product_category_id,
        amount=execution.amount,
        execution_date=execution.execution_date,
        reference=execution.reference,
        verified_at=execution.verified_at,
        basis_at=basis_at,
        frozen_rm_id=request.rm_id,
    )


def _details(item):
    return {
        "execution": item.execution_id,
        "request": item.request_id,
        "amount": item.amount,
        "reference": item.reference,
        "execution_date": item.execution_date,
        "product_category": item.product_category_id,
        "frozen_rm": item.frozen_rm_id,
    }


def _settle(obligation, actor, *, why):
    """Close an obligation whose items are all settled: RESOLVED when at least one is COVERED,
    CANCELLED (with the reason) when every item was voided. Never while an item is PENDING; never
    silently: an event and an audit row say what happened."""
    if obligation.status not in OPEN:
        return obligation
    items = obligation.items.all()
    if items.filter(status=ItemStatus.PENDING).exists():
        return obligation
    old = obligation.status
    obligation.closed_at = timezone.now()
    obligation.version += 1
    if items.filter(status=ItemStatus.COVERED).exists():
        obligation.status = ObligationStatus.RESOLVED
        fields = ["status", "closed_at", "version"]
        obligation.save(update_fields=fields)
        _log(
            obligation, "resolved", actor, from_status=old, to_status=obligation.status, reason=why
        )
    else:
        obligation.status = ObligationStatus.CANCELLED
        obligation.cancel_reason = why
        obligation.save(update_fields=["status", "cancel_reason", "closed_at", "version"])
        _log(
            obligation, "cancelled", actor, from_status=old, to_status=obligation.status, reason=why
        )
    return obligation


# --- execution hooks ----------------------------------------------------------------------------


def on_execution_verified(*, actor, execution):
    """Create or attach the portfolio-update obligation and the item of a VERIFIED execution.
    Idempotent (one item per execution), and a no-op for a product that is not eligible. The
    caller (verify_execution) already holds the request and execution rows."""
    request = RedemptionRequest.objects.select_related("product_category").get(
        pk=execution.request_id
    )
    if request.product_category.code not in eligible_categories():
        return None
    existing = PortfolioUpdateItem.objects.filter(
        execution=execution, kind=ObligationKind.REDEMPTION_UPDATE
    ).first()
    if existing is not None:
        return existing
    client = _hold_client(request.client_id)
    obligation, created = _obligation_for(client, ObligationKind.REDEMPTION_UPDATE, actor)
    fields = _item_fields(
        execution, request, kind=ObligationKind.REDEMPTION_UPDATE, basis_at=execution.verified_at
    )
    try:
        with transaction.atomic():
            item = PortfolioUpdateItem.objects.create(obligation=obligation, **fields)
    except IntegrityError:  # a concurrent writer added it first: the same single item
        return PortfolioUpdateItem.objects.get(
            execution=execution, kind=ObligationKind.REDEMPTION_UPDATE
        )
    _log(
        obligation,
        "item_added",
        actor,
        item=item,
        reference=item.reference,
        details={**_details(item), "obligation_created": created},
    )
    portfolio_reminders.notify_created(obligation, item, created=created)
    return item


def on_execution_voided(*, actor, execution):
    """A voided execution never silently clears or corrupts an obligation: a PENDING item is
    VOIDED (and the obligation settled), a COVERED one leaves the approved review and the
    portfolio exactly as they are and opens / extends a separate CORRECTION obligation."""
    item = PortfolioUpdateItem.objects.filter(
        execution=execution, kind=ObligationKind.REDEMPTION_UPDATE
    ).first()
    if item is None:
        return None
    request = RedemptionRequest.objects.get(pk=execution.request_id)
    client = _hold_client(request.client_id)
    # the original obligation and the client's open obligations (the CORRECTION one may be needed
    # below) are locked together, in id order
    locked = {
        o.pk: o
        for o in PortfolioUpdateObligation.objects.select_for_update()
        .filter(Q(pk=item.obligation_id) | Q(client=client, status__in=OPEN))
        .order_by("pk")
    }
    obligation = locked[item.obligation_id]
    item = PortfolioUpdateItem.objects.select_for_update().get(pk=item.pk)
    if item.status == ItemStatus.PENDING:
        item.status = ItemStatus.VOIDED
        item.voided_at = execution.voided_at
        item.void_reason = execution.void_reason
        item.version += 1
        item.save(update_fields=["status", "voided_at", "void_reason", "version"])
        _log(
            obligation,
            "item_voided",
            actor,
            item=item,
            from_status=ItemStatus.PENDING,
            to_status=ItemStatus.VOIDED,
            reason=item.void_reason,
            reference=item.reference,
            details=_details(item),
        )
        _settle(obligation, actor, why="Every redemption of this obligation was voided.")
        return item
    if item.status != ItemStatus.COVERED:
        return item  # already VOIDED: nothing more to do (idempotent)
    existing = PortfolioUpdateItem.objects.filter(
        execution=execution, kind=ObligationKind.CORRECTION
    ).first()
    if existing is not None:
        return existing
    correction_ob, created = _obligation_for(client, ObligationKind.CORRECTION, actor)
    fields = _item_fields(
        execution, request, kind=ObligationKind.CORRECTION, basis_at=execution.voided_at
    )
    correction = PortfolioUpdateItem.objects.create(
        obligation=correction_ob, original_item=item, void_reason=execution.void_reason, **fields
    )
    _log(
        correction_ob,
        "correction_added",
        actor,
        item=correction,
        reason=correction.void_reason,
        reference=correction.reference,
        details={**_details(correction), "original_item": item.pk, "obligation_created": created},
    )
    portfolio_reminders.notify_created(correction_ob, correction, created=created)
    return correction


# --- the RM's draft: declarations ---------------------------------------------------------------


def _draft_context(actor, review_id):
    """Review -> client (the existing review locks and permission rules, unchanged), then the
    actor's own DRAFT revision. Returns (review, client, draft)."""
    from apps.clients import portfolio
    from apps.clients.errors import ReviewStateError

    review = portfolio._locked_review(actor, review_id)
    client = portfolio._editable_client(actor, review.client_id)
    if review.status not in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
        raise ReviewStateError()
    return review, client, portfolio._owned_draft(actor, review)


def _lock_items(client, item_ids):
    """Obligations of the client (by id), then the requested items (by id); only items of the
    client's OPEN / UNABLE obligations are found."""
    _hold_client(client.pk)
    list(
        PortfolioUpdateObligation.objects.select_for_update()
        .filter(client=client, status__in=OPEN)
        .order_by("pk")
    )
    return {
        i.pk: i
        for i in PortfolioUpdateItem.objects.select_for_update()
        .select_related("obligation")
        .filter(pk__in=item_ids, obligation__client=client, obligation__status__in=OPEN)
        .order_by("pk")
    }


@transaction.atomic
def declare_items(*, actor, review_id, declarations):
    """Name the PENDING items the actor's DRAFT revision answers, each with its evidence
    reference. A returned / revised / resubmitted review declares again on its NEW revision (a
    declaration belongs to one revision). Declaring an item again on the same draft updates its
    evidence. `declarations`: [{"item": id, "evidence_reference": text}, ...]."""
    review, client, draft = _draft_context(actor, review_id)
    wanted = {}
    for number, row in enumerate(declarations or []):
        item_id = (row or {}).get("item")
        evidence = validation.text(
            (row or {}).get("evidence_reference"),
            f"declarations.{number}.evidence_reference",
            EVIDENCE_MAX,
            required=True,
            label="The evidence reference",
        )
        if not isinstance(item_id, int) or item_id in wanted:
            raise FieldValidationError(
                fields={f"declarations.{number}.item": ["Name each item once."]}
            )
        wanted[item_id] = evidence
    if not wanted:
        raise FieldValidationError(fields={"declarations": ["Name at least one item."]})
    items = _lock_items(client, sorted(wanted))
    result = []
    for item_id, evidence in wanted.items():
        item = items.get(item_id)
        if item is None:
            raise FieldValidationError(
                fields={
                    "declarations": [
                        f"Item {item_id} is not an open portfolio update of this client."
                    ]
                }
            )
        if item.status != ItemStatus.PENDING:
            raise PortfolioUpdateStateError(f"Item {item_id} is no longer pending.")
        declaration = PortfolioUpdateItemDeclaration.objects.filter(
            item=item, revision=draft
        ).first()
        if declaration is None:
            declaration = PortfolioUpdateItemDeclaration.objects.create(
                item=item, revision=draft, evidence_reference=evidence, declared_by=actor
            )
        elif declaration.evidence_reference != evidence:
            declaration.evidence_reference = evidence
            declaration.save(update_fields=["evidence_reference"])
        result.append(declaration)
        _log(
            item.obligation,
            "item_declared",
            actor,
            item=item,
            reference=evidence,
            details={"review": review.pk, "revision": draft.number},
        )
    return result


@transaction.atomic
def withdraw_declaration(*, actor, review_id, item_id):
    """Take an item off the actor's DRAFT revision (a submitted revision is never changed)."""
    review, client, draft = _draft_context(actor, review_id)
    items = _lock_items(client, [item_id])
    declaration = PortfolioUpdateItemDeclaration.objects.filter(
        item_id=item_id, revision=draft
    ).first()
    if declaration is None:
        raise FieldValidationError(fields={"item": ["This item is not declared on the draft."]})
    item = items.get(item_id) or declaration.item
    declaration.delete()
    _log(
        item.obligation,
        "declaration_withdrawn",
        actor,
        item=item,
        details={"review": review.pk, "revision": draft.number},
    )


def validate_linked_submission(revision, lines):
    """Called by submit_review, with the review and the client already locked. Only a revision
    that DECLARES items is a redemption-linked review; for any other revision this returns at
    once and the review behaves exactly as before. A linked revision needs: every declared item
    still PENDING, evidence on every declaration, and an evidence reference on EVERY proposal
    line (a no-change revision has no lines: its declarations carry the evidence)."""
    declarations = list(
        PortfolioUpdateItemDeclaration.objects.filter(revision=revision).select_related("item")
    )
    if not declarations:
        return
    _hold_client(revision.review.client_id)
    obligation_ids = sorted({d.item.obligation_id for d in declarations})
    list(
        PortfolioUpdateObligation.objects.select_for_update()
        .filter(pk__in=obligation_ids)
        .order_by("pk")
    )
    locked = {
        i.pk: i
        for i in PortfolioUpdateItem.objects.select_for_update()
        .filter(pk__in=[d.item_id for d in declarations])
        .order_by("pk")
    }
    errors = {}
    for declaration in declarations:
        item = locked[declaration.item_id]
        if item.status != ItemStatus.PENDING:
            errors.setdefault("declarations", []).append(
                f"Item {item.pk} ({item.reference}) is no longer pending: withdraw its declaration."
            )
        elif not (declaration.evidence_reference or "").strip():
            errors.setdefault("declarations", []).append(
                f"Item {item.pk} ({item.reference}) needs an evidence reference."
            )
    for line in lines:
        if not (line.evidence_reference or "").strip():
            errors[f"lines.{line.metric}.evidence_reference"] = [
                "A review that answers a redemption needs an evidence reference on every change."
            ]
    if errors:
        raise FieldValidationError(fields=errors)


# --- review hook --------------------------------------------------------------------------------


def on_review_approved(*, actor, review):
    """Called by decide_review AFTER the review was saved as APPROVED (client locked). Covers the
    PENDING items that the review's LATEST submitted revision declared, in the order client ->
    obligations -> items. Nothing is covered by an earlier submission, by a revision that did not
    declare the item, or by one submitted at or before the item's basis time; those items stay
    PENDING and an event says why. Never touches a portfolio value."""
    from apps.clients import portfolio

    revision = portfolio.latest_revision(review, submitted=True)
    if revision is None:
        return []
    declarations = list(
        PortfolioUpdateItemDeclaration.objects.filter(revision=revision).select_related("item")
    )
    if not declarations:
        return []
    _hold_client(review.client_id)
    obligation_ids = sorted({d.item.obligation_id for d in declarations})
    obligations = {
        o.pk: o
        for o in PortfolioUpdateObligation.objects.select_for_update()
        .filter(pk__in=obligation_ids)
        .order_by("pk")
    }
    items = {
        i.pk: i
        for i in PortfolioUpdateItem.objects.select_for_update()
        .filter(pk__in=[d.item_id for d in declarations])
        .order_by("pk")
    }
    executions = dict(
        PortfolioUpdateItem.objects.filter(pk__in=items).values_list("pk", "execution__status")
    )
    covered = []
    for declaration in sorted(declarations, key=lambda d: d.item_id):
        item = items[declaration.item_id]
        obligation = obligations[item.obligation_id]
        expected = (
            ExecutionStatus.VERIFIED
            if item.kind == ObligationKind.REDEMPTION_UPDATE
            else ExecutionStatus.VOIDED
        )
        skip = None
        if item.status != ItemStatus.PENDING:
            skip = f"the item is {item.status}"
        elif not (declaration.evidence_reference or "").strip():
            skip = "the declaration has no evidence reference"
        elif executions[item.pk] != expected:
            skip = "its execution is no longer " + expected
        elif revision.submitted_at is None or revision.submitted_at <= item.basis_at:
            skip = "the revision was not submitted strictly after the redemption (or its void)"
        if skip:
            _log(
                obligation,
                "item_not_covered",
                actor,
                item=item,
                reason=skip,
                details={"review": review.pk, "revision": revision.number},
            )
            continue
        item.status, item.covered_by_review = ItemStatus.COVERED, review
        item.covered_at = timezone.now()
        item.version += 1
        item.save(update_fields=["status", "covered_by_review", "covered_at", "version"])
        _log(
            obligation,
            "item_covered",
            actor,
            item=item,
            from_status=ItemStatus.PENDING,
            to_status=ItemStatus.COVERED,
            reference=declaration.evidence_reference,
            details={
                "review": review.pk,
                "revision": revision.number,
                "revision_submitted_at": revision.submitted_at,
                "basis_at": item.basis_at,
            },
        )
        covered.append(item)
    for obligation in obligations.values():
        _settle(obligation, actor, why=f"Every item was covered by review {review.pk}.")
    return covered


# --- reassignment hook --------------------------------------------------------------------------


def on_client_reassigned(*, actor, client, old_rm_id, new_rm_id):
    """The client was reassigned (the caller holds its row): the CURRENT responsible RM of every
    open obligation moves to the new RM. Items keep their frozen RM (a trigger enforces it) and
    so do the requests. History: one event per obligation."""
    _hold_client(client.pk)
    moved = []
    for obligation in (
        PortfolioUpdateObligation.objects.select_for_update()
        .filter(client=client, status__in=OPEN)
        .order_by("pk")
    ):
        if obligation.responsible_rm_id == new_rm_id:
            continue
        previous = obligation.responsible_rm_id
        obligation.responsible_rm_id = new_rm_id
        obligation.version += 1
        obligation.save(update_fields=["responsible_rm", "version"])
        event = _log(
            obligation,
            "responsibility_transferred",
            actor,
            details={"from_rm": previous, "to_rm": new_rm_id, "client_old_rm": old_rm_id},
        )
        portfolio_reminders.notify_transferred(
            obligation, event, Employee.objects.select_related("user").get(pk=new_rm_id).user
        )
        moved.append(obligation.pk)
    return moved


# --- Unable to Assess (the responsible RM only; never a review, never R13) ----------------------


def max_followup_days() -> int:
    """How far ahead (calendar days from today, IST) the RM may set a follow-up date."""
    return int(getattr(settings, "REDEMPTION_PORTFOLIO_UNABLE_MAX_DAYS", 30))


def _followup_date(value):
    """(requested, effective): a date (or ISO string) strictly after today in IST and at most
    max_followup_days() calendar days ahead. A weekend or company-holiday date is moved to the
    next working day of the company calendar (the requested date is what the horizon is judged
    on, and both are recorded in the history)."""
    from datetime import date, timedelta

    from apps.calendars import services as calendar
    from apps.core.timeutils import to_ist

    try:
        when = value if isinstance(value, date) else date.fromisoformat(str(value or ""))
    except ValueError:
        when = None
    if when is None:
        raise FieldValidationError(fields={"next_followup_on": ["Give the next follow-up date."]})
    today = to_ist(timezone.now()).date()
    if when <= today:
        raise FieldValidationError(
            fields={"next_followup_on": ["The next follow-up date must be after today."]}
        )
    limit = max_followup_days()
    if when > today + timedelta(days=limit):
        raise FieldValidationError(
            fields={
                "next_followup_on": [
                    f"The next follow-up date can be at most {limit} days from today "
                    f"({(today + timedelta(days=limit)):%d %b %Y})."
                ]
            }
        )
    effective = when if calendar.is_working_day(when) else calendar.next_working_day(when)
    return when, effective


def _own_open_obligation(actor, obligation_id, version):
    """client -> obligation, for an action only the CURRENT responsible RM may take. Someone who
    cannot see the obligation gets 404, someone who can see it but is not its RM gets 403."""
    from . import selectors

    peek = (
        PortfolioUpdateObligation.objects.filter(pk=obligation_id)
        .values_list("client_id", flat=True)
        .first()
    )
    if (
        peek is None
        or not selectors.visible_portfolio_updates(actor).filter(pk=obligation_id).exists()
    ):
        raise RedemptionNotFound()
    _hold_client(peek)
    obligation = PortfolioUpdateObligation.objects.select_for_update().get(pk=obligation_id)
    if not access.is_responsible_rm(actor, obligation):
        raise RedemptionNotAllowed()
    if version is not None and obligation.version != version:
        raise RedemptionVersionConflict()
    if obligation.status not in OPEN:
        raise PortfolioUpdateStateError("This portfolio update is already closed.")
    return obligation


@transaction.atomic
def record_unable(*, actor, obligation_id, reason, next_followup_on, version=None):
    """The RM could not obtain the client's information: a non-empty reason and a future follow-up
    date. The obligation (and the client's pending marker) stays active; nothing is covered; no
    review is created or counted; the reminder clock restarts from the follow-up date (a weekend
    or holiday is moved to the next working day; at most REDEMPTION_PORTFOLIO_UNABLE_MAX_DAYS
    ahead). Recording it again (a reassessment) replaces the reason and the date; every one is an
    event and an audit row."""
    obligation = _own_open_obligation(actor, obligation_id, version)
    reason = validation.text(reason, "reason", 2000, required=True, label="The reason")
    requested, when = _followup_date(next_followup_on)
    previous = obligation.status
    obligation.status, obligation.unable_reason = ObligationStatus.UNABLE, reason
    obligation.next_followup_on = when
    obligation.version += 1
    obligation.save(update_fields=["status", "unable_reason", "next_followup_on", "version"])
    _log(
        obligation,
        "unable",
        actor,
        from_status=previous,
        to_status=ObligationStatus.UNABLE,
        reason=reason,
        details={
            "next_followup_on": when,
            "requested_followup_on": requested,
            "moved_to_working_day": requested != when,
        },
    )
    return obligation


@transaction.atomic
def resume_assessment(*, actor, obligation_id, version=None):
    """The RM takes the portfolio update up again (UNABLE -> OPEN). The reason and date stay in
    the event history; the reminder clock returns to the oldest outstanding item."""
    obligation = _own_open_obligation(actor, obligation_id, version)
    if obligation.status != ObligationStatus.UNABLE:
        raise PortfolioUpdateStateError("This portfolio update is not marked unable to assess.")
    obligation.status, obligation.unable_reason, obligation.next_followup_on = (
        ObligationStatus.OPEN,
        "",
        None,
    )
    obligation.version += 1
    obligation.save(update_fields=["status", "unable_reason", "next_followup_on", "version"])
    _log(
        obligation,
        "resumed",
        actor,
        from_status=ObligationStatus.UNABLE,
        to_status=ObligationStatus.OPEN,
    )
    return obligation
