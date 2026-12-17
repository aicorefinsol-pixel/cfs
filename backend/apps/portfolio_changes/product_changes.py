"""Package 3, part 1: the RM Portfolio Review (area sections), the mandatory whole-review Admin
decision (Accept All / Reject All) and the Operations tasks that Accept All creates.

It EXTENDS the existing review chain (apps.clients.portfolio): the same review, revisions (editable
draft, frozen once submitted), decision history and return path. A rejection keeps the chain: Reject
All records the decision, preserves the rejected revision and the RM starts the next revision.

Never written here: clients_portfolio_value, clients_portfolio_change, official snapshot values.
Current holdings change only when an Operations task is executed (operations.py).
Every function is ONE transaction (state change, history, audit)."""

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.audit import services as audit
from apps.clients import portfolio as cp
from apps.clients import selectors as client_selectors
from apps.clients.errors import ClientInactive, ClientNotAllowed, ReviewStateError
from apps.clients.models import (
    OPEN_REVIEW_STATUSES,
    Client,
    ClientEvent,
    DecisionAction,
    DecisionStage,
    PortfolioReview,
    ReviewStatus,
    RevisionStatus,
)
from apps.core.errors import FieldValidationError
from apps.core.timeutils import now_ist
from apps.crm.models import ProductCategory
from apps.portfolio_holdings import selectors as holdings
from apps.portfolio_holdings import validation
from apps.portfolio_holdings.models import HoldingPosition

from . import flags
from .errors import ChangesNotFound, ChangesStale
from .models import (
    AREA_ACTIONS,
    AREA_ASSET_CLASS,
    AREA_VALUE_KIND,
    REDEMPTION_ACTIONS,
    SIP_SOURCES,
    ChangeArea,
    InvestmentProduct,
    ProductChangeLine,
    ProductChangeTask,
    TaskEvent,
)


def lock_client(client_id) -> None:
    """The client-level advisory lock shared by Accept All, every Operations execution and every
    rebaseline verification (the key the holdings guards take too). Always taken FIRST, before any
    review, task or snapshot row lock."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
            [f"pholdings_client:{client_id}"],
        )


def current_baseline_id(client):
    """The id of the client's current verified (and posted) baseline, or None."""
    from apps.portfolio_holdings.models import HoldingsPosting

    return (
        HoldingsPosting.objects.filter(client=client, snapshot__status="VERIFIED")
        .order_by("-id")
        .values_list("snapshot_id", flat=True)
        .first()
    )


def require_enabled() -> None:
    """Both Portfolio flags must be exactly on; otherwise the workflow does not exist (404)."""
    if not flags.switching_enabled():
        raise ChangesNotFound()


def has_product_lines(review) -> bool:
    return ProductChangeLine.objects.filter(revision__review=review).exists()


def uses_metric_lines(review) -> bool:
    """True when ANY revision of the review holds official-metric lines: such a review stays in the
    existing metric-line workflow (screens, decision and history) untouched."""
    from apps.clients.models import PortfolioProposalLine

    return PortfolioProposalLine.objects.filter(revision__review=review).exists()


def pending_elsewhere(position_id, review_id) -> bool:
    """The holding already has a pending Operations task of ANOTHER review."""
    return (
        ProductChangeTask.objects.filter(line__existing_position_id=position_id, status="PENDING")
        .exclude(portfolio_review_id=review_id)
        .exists()
    )


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# --- section validation
# -----------------------------------------------------------------------------


def _current_entry(client, position_id, kind=None):
    """The position's current ledger entry (of one value kind when given)."""
    entries = holdings.current_entries(client).filter(position_id=position_id)
    if kind is not None:
        entries = entries.filter(value_kind=kind)
    return entries.order_by("-id").first()


def _expected_entry(client, line):
    """(applies, entry): the existing holding entry a line refers to. A SIP (Monthly) posts nothing
    and so freezes nothing; Loan Sanctioned may have no sanctioned entry yet."""
    if line.existing_position_id is None or line.area == "SIP_MONTHLY":
        return False, None
    return True, _current_entry(client, line.existing_position_id, AREA_VALUE_KIND[line.area])


def _stop_target(client, raw, problems, seen, review_id):
    """Resolve the SIP commitment a SIP Stop names: it must be ACTIVE now, named once, and not
    already
    the target of another review's pending stop. Returns (product_id, manual, product, source,
    id)."""
    source, sid = raw.get("stop_source"), raw.get("stop_id")
    none = (None, "", None, "", None)
    if source not in SIP_SOURCES or isinstance(sid, bool) or not isinstance(sid, int):
        problems["stop_id"] = ["Choose one of the client's active SIPs."]
        return none
    found = next(
        (
            row
            for row in (holdings.current_sip_monthly(client) or [])
            for c in row["commitments"]
            if c["source"] == source and c["id"] == sid
        ),
        None,
    )
    if found is None:
        problems["stop_id"] = ["This SIP is not active."]
        return none
    if (source, sid) in seen:
        problems["stop_id"] = ["Each SIP is stopped once."]
        return none
    if (
        ProductChangeTask.objects.filter(
            line__action="SIP_STOP", line__stop_source=source, line__stop_id=sid, status="PENDING"
        )
        .exclude(portfolio_review_id=review_id)
        .exists()
    ):
        problems["stop_id"] = ["This SIP already has a pending stop."]
        return none
    seen.add((source, sid))
    info = found["product"]
    product = InvestmentProduct.objects.filter(pk=info["id"]).first() if info["id"] else None
    return (
        (product.pk if product else None),
        ("" if product else info["name"]),
        product,
        source,
        sid,
    )


def _clean_sections(client, sections, *, review_id) -> list[dict]:
    if not isinstance(sections, (list, tuple)):
        raise FieldValidationError(fields={"sections": ["Send the sections as a list."]})
    cleaned, seen_positions, errors = [], set(), {}
    seen_stops, seen_retries = set(), set()
    for index, raw in enumerate(sections):
        key = f"sections.{index}"
        if not isinstance(raw, dict):
            errors[key] = ["Each section is an object."]
            continue
        problems = {}
        area = raw.get("area")
        if area not in ChangeArea.values:
            problems["area"] = ["Choose one of the supported change areas."]
        action = raw.get("action") or ""
        if action and (area not in AREA_ACTIONS or action not in AREA_ACTIONS[area]):
            problems["action"] = ["This action is not available for the chosen change area."]
            action = ""
        existing_id = raw.get("existing_position_id")
        position = None
        if existing_id not in (None, ""):
            position = HoldingPosition.objects.filter(pk=existing_id, client=client).first()
            if position is None or _current_entry(client, position.pk) is None:
                problems["existing_position_id"] = ["Choose one of the client's current holdings."]
            elif area in AREA_ASSET_CLASS and position.asset_class != AREA_ASSET_CLASS[area]:
                problems["existing_position_id"] = [
                    "This holding does not belong to the chosen change area."
                ]
            elif position.pk in seen_positions:
                problems["existing_position_id"] = ["Each current holding appears only once."]
            elif (
                ProductChangeTask.objects.filter(line__existing_position=position, status="PENDING")
                .exclude(portfolio_review_id=review_id)
                .exists()
            ):
                problems["existing_position_id"] = [
                    "This holding already has a pending Operations task."
                ]
            else:
                seen_positions.add(position.pk)
        if (
            action in REDEMPTION_ACTIONS
            and position is None
            and "existing_position_id" not in problems
        ):
            problems["existing_position_id"] = ["Choose the holding to redeem."]
        product_id = raw.get("product_id")
        manual = (raw.get("manual_product_name") or "").strip()
        product = None
        stop_source, stop_id = "", None
        if action in REDEMPTION_ACTIONS:
            product_id, manual = None, ""  # the target is the existing holding itself
        elif action == "SIP_STOP":
            product_id, manual, product, stop_source, stop_id = _stop_target(
                client, raw, problems, seen_stops, review_id
            )
        elif product_id in (None, "") and not manual:
            problems["product_id"] = ["Choose a Product Master product or enter a product name."]
        elif product_id not in (None, "") and manual:
            problems["manual_product_name"] = ["Either choose a product or enter a name, not both."]
        elif product_id not in (None, ""):
            product = InvestmentProduct.objects.filter(pk=product_id, is_active=True).first()
            if product is None:
                problems["product_id"] = ["Choose an active product."]
        elif len(manual) > 200:
            problems["manual_product_name"] = ["Keep the product name within 200 characters."]
        category_id = raw.get("category_id")
        if category_id in (None, "") and action:  # default: the category of the product concerned
            source_product = product or (position.product if position is not None else None)
            category_id = source_product.category_id if source_product is not None else None
        category = ProductCategory.objects.filter(pk=category_id, is_active=True).first()
        if category is None:
            problems["category_id"] = ["Choose a product category."]
        elif product is not None and product.category_id != category.pk:
            problems["category_id"] = ["The category of a Product Master product is its own."]
        amount = None
        if not _is_blank(raw.get("amount")):
            try:
                amount = validation.money(raw.get("amount"), "amount")
            except FieldValidationError as error:
                problems["amount"] = list((error.fields or {}).get("amount", ["Invalid amount."]))
        if action == "SIP_STOP":
            amount = None  # a stop carries no amount
        retry_task = None
        retry_id = raw.get("retry_of_task_id")
        if retry_id not in (None, ""):
            retry_task = ProductChangeTask.objects.filter(
                pk=retry_id, client=client, status="CANCELLED"
            ).first()
            if retry_task is None:
                problems["retry_of_task_id"] = [
                    "Only a cancelled task of this client can be retried."
                ]
            elif retry_task.pk in seen_retries:
                problems["retry_of_task_id"] = ["A cancelled task is retried only once per review."]
            elif ProductChangeTask.objects.filter(retry_of=retry_task).exists():
                problems["retry_of_task_id"] = ["This task was already retried."]
            else:
                seen_retries.add(retry_task.pk)
        reason = (raw.get("reason") or "").strip()
        if not reason:
            problems["reason"] = ["Give the reason for the change."]
        elif len(reason) > 4000:
            problems["reason"] = ["Keep the reason within 4000 characters."]
        evidence = (raw.get("evidence_reference") or "").strip()
        if not evidence:
            problems["evidence_reference"] = ["Give a reference or evidence for the change."]
        elif len(evidence) > 500:
            problems["evidence_reference"] = ["Keep the reference within 500 characters."]
        if problems:
            errors.update({f"{key}.{name}": text for name, text in problems.items()})
            continue
        cleaned.append(
            {
                "area": area,
                "retry_of_task": retry_task,
                "action": action,
                "stop_source": stop_source,
                "stop_id": stop_id,
                "existing_position": position,
                "product": product,
                "manual_product_name": "" if product is not None else manual,
                "category": category,
                "amount": amount,
                "reason": reason,
                "evidence_reference": evidence,
            }
        )
    if errors:
        raise FieldValidationError(fields=errors)
    return cleaned


# --- RM: draft, submit, correction ---------------------------------------------------------------


@transaction.atomic
def save_draft(
    *, actor, review_id, revision_version, sections, notes=None, confirms_no_change=False
):
    """Replace the sections of the actor's own DRAFT revision. Nothing official changes and no
    holding changes. `revision_version` is the revision's version (a stale screen is refused)."""
    require_enabled()
    review = cp._locked_review(actor, review_id)
    client = cp._editable_client(actor, review.client_id)
    if review.status not in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
        raise ReviewStateError()
    draft = cp._owned_draft(actor, review)
    cp._check_version(draft, revision_version)
    if draft.lines.exists():
        raise ReviewStateError("This draft holds official-metric lines; use the existing editor.")
    cleaned = _clean_sections(client, sections, review_id=review.pk)
    if any(item["retry_of_task"] is not None for item in cleaned) and (
        cp._is_boss(actor) or not client_selectors.is_assigned_rm(actor, client)
    ):
        raise ClientNotAllowed("Only the client's RM can retry a cancelled task.")
    if confirms_no_change and cleaned:
        raise FieldValidationError(
            fields={
                "confirms_no_change": [
                    "Either propose changes or confirm that nothing changes, not both."
                ]
            }
        )
    draft.product_lines.all().delete()  # a draft's sections may be replaced (database: DRAFT only)
    if notes is not None:
        draft.notes = notes.strip()[:4000]
    draft.confirms_no_change = bool(confirms_no_change)
    draft.version += 1
    draft.save()
    for item in cleaned:
        ProductChangeLine.objects.create(revision=draft, **item)
    cp._record_takeover(actor, review, draft)
    cp._event(
        review,
        "review.draft_saved",
        actor,
        changes={
            "revision": draft.number,
            "areas": [item["area"] for item in cleaned],
            "confirms_no_change": draft.confirms_no_change,
        },
    )
    return draft


@transaction.atomic
def submit(*, actor, review_id, review_version, notes=None, confirms_no_change=None):
    """Submit the actor's DRAFT revision to the Admin: it is frozen (database trigger) with the
    holdings it refers to as they are now. No holding and no official value changes."""
    require_enabled()
    review = cp._locked_review(actor, review_id)
    client = cp._editable_client(actor, review.client_id)
    if review.status not in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
        raise ReviewStateError()
    from apps.clients import kyc_gate

    kyc_gate.require_kyc(client, kyc_gate.PORTFOLIO_REVIEW_SUBMIT)
    cp._check_version(review, review_version)
    draft = cp._owned_draft(actor, review)
    if draft.lines.exists():
        raise ReviewStateError("This draft holds official-metric lines; use the existing editor.")
    if notes is not None:
        draft.notes = notes.strip()[:4000]
    if confirms_no_change is not None:
        draft.confirms_no_change = bool(confirms_no_change)
    lines = list(draft.product_lines.select_related("existing_position"))
    baseline_id = current_baseline_id(client)
    if draft.confirms_no_change and lines:
        raise FieldValidationError(
            fields={
                "confirms_no_change": [
                    "Either propose changes or confirm that nothing changes, not both."
                ]
            }
        )
    if not lines and not draft.confirms_no_change:
        raise FieldValidationError(
            fields={"sections": ["Add at least one product, or confirm that nothing changes."]}
        )
    if draft.confirms_no_change and not draft.notes.strip():
        raise FieldValidationError(fields={"notes": ["Give the reason that nothing changes."]})
    if lines and holdings.holdings_for_client(client)["state"] == holdings.BASELINE_PENDING:
        raise FieldValidationError(
            fields={"sections": ["The client's holdings baseline is not verified yet."]}
        )
    for line in lines:  # re-check against today's holdings, then freeze what the proposer saw
        line.baseline_snapshot_id = baseline_id
        line.save()
        if line.existing_position_id is not None:
            if pending_elsewhere(line.existing_position_id, review.pk):
                raise FieldValidationError(
                    fields={
                        "sections": [
                            "A holding in this review already has a pending Operations task."
                        ]
                    }
                )
            applies, entry = _expected_entry(client, line)
            if applies and entry is None and line.area != "LOAN_SANCTIONED":
                raise FieldValidationError(
                    fields={"sections": ["An existing holding is no longer current; reload."]}
                )
            if applies:
                line.existing_entry_id = None if entry is None else entry.pk
                line.existing_amount = None if entry is None else entry.value
                line.save()
    now = timezone.now()
    if notes is not None:
        review.notes = notes.strip()[:4000]
    cp._record_takeover(actor, review, draft)
    draft.status, draft.submitted_by, draft.submitted_at = RevisionStatus.SUBMITTED, actor, now
    draft.base_portfolio_version = cp.portfolio_version(client)
    draft.save()
    review.status, review.submitted_by, review.submitted_at = ReviewStatus.SUBMITTED, actor, now
    review.version += 1
    review.save()
    cp._event(
        review,
        "review.submitted",
        actor,
        changes={
            "revision": draft.number,
            "areas": [line.area for line in lines],
            "confirms_no_change": draft.confirms_no_change,
        },
        audit_new={"status": ReviewStatus.SUBMITTED, "revision": draft.number},
    )
    return review


@transaction.atomic
def revise(*, actor, review_id, review_version):
    """After Reject All: open the next DRAFT revision, prefilled with the rejected sections (the
    rejected revision and every comment stay exactly as they were)."""
    require_enabled()
    previous_lines = []
    review = cp._locked_review(actor, review_id)
    previous = cp.latest_revision(review, submitted=True)
    if previous is not None:
        previous_lines = list(previous.product_lines.all())
    draft = cp.revise_review(actor=actor, review_id=review_id, version=review_version)
    try:
        with transaction.atomic():
            for line in previous_lines:
                ProductChangeLine.objects.create(
                    revision=draft,
                    area=line.area,
                    existing_position=line.existing_position,
                    product=line.product,
                    manual_product_name=line.manual_product_name,
                    category=line.category,
                    amount=line.amount,
                    reason=line.reason,
                    evidence_reference=line.evidence_reference,
                    action=line.action,
                    stop_source=line.stop_source,
                    stop_id=line.stop_id,
                    retry_of_task=line.retry_of_task,
                )
    except DatabaseError:
        # a product or category of a rejected section was deactivated meanwhile: the correction
        # starts empty (the rejected revision is still shown) instead of failing
        draft.product_lines.all().delete()
    return draft


# --- Admin: Accept All / Reject All
# ----------------------------------------------------------------


def can_decide(actor, review) -> bool:
    return (
        review.status == ReviewStatus.SUBMITTED
        and cp.can_final_decide(actor, review)
        and not cp.latest_revision(review, submitted=True).lines.exists()
    )


@transaction.atomic
def accept_all(*, actor, review_id, review_version, remarks):
    """Accept the WHOLE submitted review: the decision, its history and one Operations task per
    product-change line, in one transaction. No holding changes and no official value is written."""
    require_enabled()
    peek = PortfolioReview.objects.filter(pk=review_id).values_list("client_id", flat=True).first()
    if peek is not None:
        lock_client(
            peek
        )  # FIRST: the same lock a rebaseline takes; nothing below can race with one
    review = cp._locked_review(actor, review_id)
    if not cp.can_final_decide(actor, review):
        raise ClientNotAllowed("You may not decide this review.")
    cp._require_version(review_version)
    if review.status != ReviewStatus.SUBMITTED:
        raise ReviewStateError()
    cp._check_version(review, review_version)
    remarks = (remarks or "").strip()
    if not remarks:
        raise FieldValidationError(fields={"remarks": ["Give the reason for accepting."]})
    revision = cp.latest_revision(review, submitted=True)
    if revision is None or revision.lines.exists():
        raise ReviewStateError(
            "This proposal holds official-metric lines; use the legacy decision."
        )
    cp._refuse_finalized_r13_month(review.client, review.review_date)
    client = Client.objects.select_for_update().get(pk=review.client_id)
    if not client.is_active:
        raise ClientInactive()
    lines = list(revision.product_lines.select_related("existing_position"))
    current = current_baseline_id(client)
    if any(line.baseline_snapshot_id is None for line in lines):
        raise ChangesStale(
            "This review was submitted before the baseline reference was recorded, so it cannot be "
            "accepted. Nothing was approved and no task was created: Reject All with a reason "
            "asking "
            "the RM to refresh it against the client's current holdings and resubmit."
        )
    if any(line.baseline_snapshot_id != current for line in lines):
        raise ChangesStale(
            "The client's holdings baseline was replaced after this review was submitted. Nothing "
            "was approved and no task was created: Reject All so the RM can resubmit it against "
            "the current holdings."
        )
    retried = [line.retry_of_task_id for line in lines if line.retry_of_task_id is not None]
    if retried and (
        len(retried) != len(set(retried))
        or ProductChangeTask.objects.filter(retry_of_id__in=retried).exists()
    ):
        raise ChangesStale(
            "A cancelled task in this review was already retried. Nothing was approved and no task "
            "was created: Reject All so the RM can correct it."
        )
    active_sips = {
        (c["source"], c["id"])
        for row in (holdings.current_sip_monthly(client) or [])
        for c in row["commitments"]
    }
    for line in lines:  # the holdings must still be the ones the RM saw
        if line.action == "SIP_STOP" and (line.stop_source, line.stop_id) not in active_sips:
            raise ChangesStale("A SIP to be stopped is no longer active.")
        if line.action == "SIP_STOP" and (
            ProductChangeTask.objects.filter(
                line__action="SIP_STOP",
                line__stop_source=line.stop_source,
                line__stop_id=line.stop_id,
                status="PENDING",
            )
            .exclude(portfolio_review_id=review.pk)
            .exists()
        ):
            raise ChangesStale("Another review already has a pending stop for one of these SIPs.")
        if line.existing_position_id is not None:
            applies, entry = _expected_entry(client, line)
            if applies and (None if entry is None else entry.pk) != line.existing_entry_id:
                raise ChangesStale()
            if pending_elsewhere(line.existing_position_id, review.pk):
                raise ChangesStale(
                    "Another review already has a pending Operations task for one of these "
                    "holdings."
                )
    cp._decision(
        review,
        stage=DecisionStage.ADMIN,
        action=DecisionAction.APPROVE,
        actor=actor,
        comment=remarks,
    )
    review.status, review.decided_by, review.decided_at = (
        ReviewStatus.APPROVED,
        actor,
        timezone.now(),
    )
    review.decision_remarks = remarks[:4000]
    review.version += 1
    review.save()
    task_ids = []
    for line in lines:
        task = ProductChangeTask.objects.create(
            line=line, portfolio_review=review, client=client, retry_of=line.retry_of_task
        )
        TaskEvent.objects.create(
            task=task,
            action="CREATED",
            actor=actor,
            details={"review": review.pk, "area": line.area},
        )
        task_ids.append(task.pk)
    from . import operations  # lazy: operations imports this module

    operations.open_missing_task_escalations(
        client_id=client.pk
    )  # nobody eligible: an Admin escalation
    ClientEvent.objects.create(
        client=client,
        action="review.accepted_all",
        actor=actor,
        reason=remarks,
        changes={"review": review.pk, "tasks": task_ids},
    )
    audit.record(
        action="client.review_accepted_all",
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        new={"review": review.pk, "status": ReviewStatus.APPROVED, "tasks": task_ids},
    )
    return review


@transaction.atomic
def reject_all(*, actor, review_id, review_version, reason):
    """Reject the WHOLE submitted review: a reason is mandatory, the rejected revision is kept
    unchanged and the review returns to the RM, who corrects it in the next revision (the same
    review chain, so no history is lost). A rejected review never counts as completed."""
    require_enabled()
    review = cp._locked_review(actor, review_id)
    if not cp.can_final_decide(actor, review):
        raise ClientNotAllowed("You may not decide this review.")
    cp._require_version(review_version)
    if review.status != ReviewStatus.SUBMITTED:
        raise ReviewStateError()
    cp._check_version(review, review_version)
    reason = (reason or "").strip()
    if not reason:
        raise FieldValidationError(fields={"reason": ["Give the reason for rejecting."]})
    revision = cp.latest_revision(review, submitted=True)
    if revision is None or revision.lines.exists():
        raise ReviewStateError(
            "This proposal holds official-metric lines; use the legacy decision."
        )
    cp._decision(
        review,
        stage=DecisionStage.ADMIN,
        action=DecisionAction.RETURN,
        actor=actor,
        comment=reason,
        recommendation=reason,
    )
    review.status = ReviewStatus.RETURNED
    review.version += 1
    review.save()
    cp._event(
        review,
        "review.rejected_all",
        actor,
        reason=reason,
        audit_new={"status": ReviewStatus.RETURNED, "reason": reason},
    )
    return review


def baseline_status(review):
    """For a SUBMITTED review with product sections: CURRENT, STALE (a rebaseline replaced the
    baseline
    it was submitted against) or MISSING (submitted before the baseline reference existed). Other
    reviews: NOT_APPLICABLE; not submitted: None."""
    if review.status != ReviewStatus.SUBMITTED:
        return None
    revision = cp.latest_revision(review, submitted=True)
    lines = list(revision.product_lines.all()) if revision is not None else []
    if not lines:
        return "NOT_APPLICABLE"
    if any(line.baseline_snapshot_id is None for line in lines):
        return "MISSING"
    current = current_baseline_id(review.client)
    return "CURRENT" if all(line.baseline_snapshot_id == current for line in lines) else "STALE"


def _line_to_raw(line) -> dict:
    return {
        "area": line.area,
        "action": line.action,
        "stop_source": line.stop_source,
        "stop_id": line.stop_id,
        "existing_position_id": line.existing_position_id,
        "product_id": line.product_id,
        "manual_product_name": line.manual_product_name,
        "category_id": line.category_id,
        "amount": None if line.amount is None else str(line.amount),
        "reason": line.reason,
        "evidence_reference": line.evidence_reference,
        "retry_of_task_id": line.retry_of_task_id,
    }


@transaction.atomic
def add_retry_section(*, actor, review_id, task_id):
    """Append a fresh section that RETRIES a cancelled task to the actor's own DRAFT revision. It
    is only a recommendation: it still needs the whole-review Accept All before a fresh task
    exists."""
    require_enabled()
    review = cp._locked_review(actor, review_id)
    cp._editable_client(actor, review.client_id)
    if review.status not in (ReviewStatus.DRAFT, ReviewStatus.RETURNED):
        raise ReviewStateError()
    draft = cp._owned_draft(actor, review)
    task = (
        ProductChangeTask.objects.select_related("line")
        .filter(pk=task_id, client=review.client)
        .first()
    )
    if task is None or task.status != "CANCELLED":
        raise FieldValidationError(fields={"task_id": ["Only a cancelled task can be retried."]})
    sections = [_line_to_raw(line) for line in draft.product_lines.order_by("id")]
    if any(raw["retry_of_task_id"] == task.pk for raw in sections):
        raise FieldValidationError(fields={"task_id": ["This task is already in the draft."]})
    raw = _line_to_raw(task.line)
    raw["retry_of_task_id"] = task.pk
    raw["reason"] = f"Retry of cancelled task {task.pk}: {task.line.reason}"[:4000]
    return save_draft(
        actor=actor,
        review_id=review_id,
        revision_version=draft.version,
        sections=[*sections, raw],
        notes=None,
        confirms_no_change=False,
    )


def can_retry(user, task) -> bool:
    """The client's assigned RM may retry a CANCELLED task that nothing retries yet (a task is
    retried
    once; if that retry is cancelled too, the retry is what is retried next, so one recommendation
    never has two live tasks). Operations, Admin and the Boss cannot: a retry is a new
    recommendation."""
    return (
        task.status == "CANCELLED"
        and not task.retries.exists()
        and not cp._is_boss(user)
        and client_selectors.visible_clients(user).filter(pk=task.client_id).exists()
        and client_selectors.is_assigned_rm(user, task.client)
        and client_selectors.can_edit(user, task.client)
    )


@transaction.atomic
def start_retry(*, actor, task_id):
    """The RM's Retry action: put a fresh section that retries a cancelled task into the client's
    open
    DRAFT review (the actor's own), or open one through the normal review-creation workflow when the
    client has none. It never creates a task: the RM may correct the section, must submit the review
    and an Admin must Accept All again."""
    require_enabled()
    task = ProductChangeTask.objects.select_related("client").filter(pk=task_id).first()
    if (
        task is None
        or not client_selectors.visible_clients(actor).filter(pk=task.client_id).exists()
    ):
        raise ChangesNotFound()
    lock_client(task.client_id)  # first, like Accept All and the Operations actions
    task = ProductChangeTask.objects.select_related("client").select_for_update().get(pk=task_id)
    if (
        cp._is_boss(actor)
        or not client_selectors.is_assigned_rm(actor, task.client)
        or not client_selectors.can_edit(actor, task.client)
    ):
        raise ClientNotAllowed("Only the client's RM can retry a cancelled task.")
    if task.status != "CANCELLED":
        raise FieldValidationError(fields={"task_id": ["Only a cancelled task can be retried."]})
    if task.retries.exists():
        raise FieldValidationError(fields={"task_id": ["This task was already retried."]})
    review = task.client.reviews.filter(status__in=OPEN_REVIEW_STATUSES).order_by("id").first()
    if review is None:
        review = cp.create_review(
            actor=actor, client_id=task.client_id, review_date=now_ist().date()
        )
    elif review.status != ReviewStatus.DRAFT:
        raise ReviewStateError(
            "This client already has a review in progress. Finish or correct that review first; "
            "then retry the cancelled task."
        )
    try:
        add_retry_section(actor=actor, review_id=review.pk, task_id=task.pk)
    except FieldValidationError as error:
        if "task_id" in (error.fields or {}):
            raise
        # the original recommendation no longer fits the client's current holdings or the Product
        # Master (nothing was saved: this whole call is rolled back): propose a new section instead
        raise FieldValidationError(
            fields={
                "task_id": [
                    "This task can no longer be retried as it was, because its holding, SIP or "
                    "product "
                    "has changed. Add a new recommendation to a review instead."
                ]
            }
        ) from error
    review.refresh_from_db()
    return review


def review_capabilities(user, review) -> dict:
    if uses_metric_lines(review):  # decided and edited in the existing metric-line workflow
        return dict.fromkeys(
            ("can_edit", "can_submit", "can_revise", "can_accept_all", "can_reject_all"), False
        )
    status = review.status
    draft = review.revisions.filter(status=RevisionStatus.DRAFT).first()
    editable = client_selectors.can_edit(user, review.client)
    owner = cp.draft_owner_id(draft, review.client) if draft else None
    can_edit = (
        status in (ReviewStatus.DRAFT, ReviewStatus.RETURNED)
        and editable
        and owner == user.pk
        and draft is not None
    )
    decide = status == ReviewStatus.SUBMITTED and cp.can_final_decide(user, review)
    accept = decide and baseline_status(review) in ("CURRENT", "NOT_APPLICABLE")
    return {
        "can_edit": can_edit,
        "can_submit": can_edit,
        "can_revise": status == ReviewStatus.RETURNED
        and draft is None
        and editable
        and not cp._is_boss(user),
        "can_accept_all": accept,  # only after the baseline check passes
        "can_reject_all": decide,
    }
