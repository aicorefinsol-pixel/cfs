"""Plain-dict presenters of the product-change workflow (the response contract of the frontend).
Amounts are exact decimal strings; a missing amount is None (never zero)."""

from apps.clients import portfolio as cp
from apps.clients.models import ReviewStatus, RevisionStatus
from apps.portfolio_holdings import selectors as holdings

from .. import operations, product_changes
from ..models import (
    ACTION_LABELS,
    AREA_ACTIONS,
    AREA_ASSET_CLASS,
    CLOSURE_OPTIONAL_AREAS,
    CLOSURE_REQUIRED_AREAS,
    VALUE_BEARING_AREAS,
    ChangeArea,
    EscalationStatus,
    ProductChangeTask,
    ReviewOutcome,
)


def _amount(value):
    return None if value is None else str(value)


def _name(user):
    return None if user is None else (user.full_name or user.email)


def _stamp(value):
    return None if value is None else value.isoformat()


def areas():
    return [
        {
            "code": code,
            "label": label,
            "asset_class": AREA_ASSET_CLASS[code],
            "value_bearing": code in VALUE_BEARING_AREAS,
            "actions": list(AREA_ACTIONS[code]),
            "closure": (
                "required"
                if code in CLOSURE_REQUIRED_AREAS
                else "optional"
                if code in CLOSURE_OPTIONAL_AREAS
                else "none"
            ),
        }
        for code, label in ChangeArea.choices
    ]


def cancellation_item(request, user, *, with_task=False):
    data = {
        "id": request.pk,
        "status": request.status,
        "reason": request.reason,
        "requested_by_name": _name(request.requested_by),
        "requested_at": _stamp(request.created_at),
        "decided_by_name": _name(request.decided_by),
        "decided_at": _stamp(request.decided_at),
        "decision_note": request.decision_note,
        "version": request.version,
        "can_decide": operations.can_decide_cancellation(user, request),
    }
    if with_task:
        task = request.task
        data["task"] = {
            "id": task.pk,
            "review_id": task.portfolio_review_id,
            "client": {
                "id": task.client_id,
                "name": task.client.name,
                "client_code": task.client.client_code,
            },
            "area_label": ChangeArea(task.line.area).label,
            "action_label": ACTION_LABELS.get(task.line.action, ""),
            "product_display": _product_display(task.line),
            "status": task.status,
        }
    return data


def _product_display(line):
    if line.product_id:
        return line.product.name
    if line.manual_product_name:
        return line.manual_product_name
    if line.existing_position_id:  # a redemption has no new product: the holding itself
        return holdings.product_summary(line.existing_position)["name"]
    return ""


def _stop_target(line):
    if line.action != "SIP_STOP":
        return None
    amount = None
    client = line.revision.review.client
    for row in holdings.current_sip_monthly(client) or []:
        for c in row["commitments"]:
            if c["source"] == line.stop_source and c["id"] == line.stop_id:
                amount = _amount(c["amount"])
    return {
        "source": line.stop_source,
        "id": line.stop_id,
        "product_name": _product_display(line),
        "amount": amount,
    }


def section(line):
    existing = None
    if line.existing_position_id:
        position = line.existing_position
        product = holdings.product_summary(position)
        existing = {
            "position_id": position.pk,
            "product_name": product["name"],
            "identifier_label": f"{position.identifier_kind.title()} {position.identifier_value}",
            "amount": _amount(line.existing_amount),
        }
    return {
        "id": line.pk,
        "area": line.area,
        "area_label": ChangeArea(line.area).label,
        "action": line.action,
        "action_label": ACTION_LABELS.get(line.action, ""),
        "stop_target": _stop_target(line),
        "existing": existing,
        "product": (
            {"id": line.product.pk, "name": line.product.name, "provider": line.product.provider}
            if line.product_id
            else None
        ),
        "manual_product_name": line.manual_product_name,
        "product_display": _product_display(line),
        "category": {"id": line.category.pk, "name": line.category.name},
        "amount": _amount(line.amount),
        "reason": line.reason,
        "evidence_reference": line.evidence_reference,
        "retry_of_task_id": line.retry_of_task_id,
    }


def _sections(revision):
    return [
        section(x)
        for x in revision.product_lines.select_related(
            "existing_position__product", "product", "category"
        ).order_by("id")
    ]


def task_summary(task, user=None):
    review = getattr(task, "review", None)
    escalation_open = (
        bool(review) and review.escalations.filter(status="OPEN").exists()
    ) or task.escalations.filter(status="OPEN").exists()
    cancellation = None
    if task.status == "CANCELLED":
        decided = (
            task.cancellation_requests.filter(status="APPROVED")
            .select_related("decided_by")
            .first()
        )
        if decided is not None:  # the RM sees why and when, never the Operations controls
            cancellation = {
                "reason": decided.reason,
                "decision_note": decided.decision_note,
                "decided_by_name": _name(decided.decided_by),
                "decided_at": _stamp(decided.decided_at),
            }
    return {
        "retry_of": None if task.retry_of_id is None else {"id": task.retry_of_id},
        "retried_by": [{"id": r.pk, "status": r.status} for r in task.retries.order_by("id")],
        "cancellation": cancellation,
        "can_retry": user is not None and product_changes.can_retry(user, task),
        "id": task.pk,
        "area_label": ChangeArea(task.line.area).label,
        "product_display": _product_display(task.line),
        "status": task.status,
        "review_status": review.status if review else None,
        "escalation_open": escalation_open,
    }


def changes_payload(user, review):
    revisions = list(review.revisions.order_by("-number"))
    current = revisions[0] if revisions else None
    history = []
    for revision in revisions[1:]:
        decision = (
            review.decisions.filter(revision=revision)
            .order_by("-id")
            .select_related("actor")
            .first()
        )
        history.append(
            {
                "number": revision.number,
                "status": revision.status,
                "submitted_at": _stamp(revision.submitted_at),
                "confirms_no_change": revision.confirms_no_change,
                "notes": revision.notes,
                "sections": _sections(revision),
                "decision": None
                if decision is None
                else {
                    "action": decision.action,
                    "comment": decision.comment,
                    "actor_name": _name(decision.actor),
                    "created_at": _stamp(decision.created_at),
                },
            }
        )
    tasks = (
        ProductChangeTask.objects.filter(portfolio_review=review)
        .select_related("line__product", "review")
        .order_by("id")
    )
    return {
        "review_id": review.pk,
        "client_id": review.client_id,
        "status": review.status,
        "review_version": review.version,
        "uses_metric_lines": product_changes.uses_metric_lines(review),
        "baseline_status": product_changes.baseline_status(review),
        "current_revision": None
        if current is None
        else {
            "number": current.number,
            "status": current.status,
            "version": current.version,
            "confirms_no_change": current.confirms_no_change,
            "notes": current.notes,
            "sections": _sections(current),
        },
        "history": history,
        "capabilities": product_changes.review_capabilities(user, review),
        "tasks": [task_summary(t, user) for t in tasks],
    }


def _execution(task):
    if task.status != "EXECUTED":
        return None
    return {
        "executed_by_name": _name(task.executed_by),
        "executed_at": _stamp(task.executed_at),
        "execution_date": task.execution_date.isoformat(),
        "closure": task.closure,
        "executed_amount": _amount(task.executed_amount),
        "identifier_kind": task.identifier_kind,
        "identifier_value": task.identifier_value,
        "evidence_reference": task.execution_evidence,
        "remarks": task.execution_remarks,
    }


def mandate_task(m, user):
    stage = lambda by, at, ref: {  # noqa: E731
        "by": _name(by),
        "at": _stamp(at),
        "reference": ref,
    }
    return {
        "id": m.pk,
        "task_id": m.task_id,
        "requirement_note": m.requirement_note,
        "version": m.version,
        "submission": {
            "status": "SENT" if m.sent_at else "NOT_SENT",
            **stage(m.sent_by, m.sent_at, m.sent_reference),
        },
        "registration": {
            "status": "REGISTERED" if m.registered_at else "PENDING",
            **stage(m.registered_by, m.registered_at, m.registered_reference),
        },
        "activation": {
            "status": "ACTIVATED" if m.activated_at else "NOT_ACTIVATED",
            **stage(m.activated_by, m.activated_at, m.activated_reference),
        },
        "can_act": operations.can_execute(user),
    }


def task_detail(task, user, *, with_events=False):
    line = task.line
    review = getattr(task, "review", None)
    escalation = (
        task.escalations.filter(status="OPEN").order_by("-id").first()
        or (review.escalations.order_by("-id").first() if review else None)
        or task.escalations.order_by("-id").first()
    )
    data = {
        "id": task.pk,
        "review_id": task.portfolio_review_id,
        "client": {
            "id": task.client_id,
            "name": task.client.name,
            "client_code": task.client.client_code,
        },
        "area": line.area,
        "area_label": ChangeArea(line.area).label,
        "action": line.action,
        "action_label": ACTION_LABELS.get(line.action, ""),
        "stop_target": _stop_target(line),
        "existing": section(line)["existing"],
        "product_display": _product_display(line),
        "category": {"id": line.category.pk, "name": line.category.name},
        "amount": _amount(line.amount),
        "reason": line.reason,
        "evidence_reference": line.evidence_reference,
        "status": task.status,
        "version": task.version,
        "created_at": _stamp(task.created_at),
        "can_execute": operations.can_execute_task(user, task),
        "retry_of": None if task.retry_of_id is None else {"id": task.retry_of_id},
        "retried_by": [{"id": r.pk, "status": r.status} for r in task.retries.order_by("id")],
        "cancellation": (
            None
            if not task.cancellation_requests.exists()
            else cancellation_item(
                task.cancellation_requests.order_by("-id")
                .select_related("requested_by", "decided_by", "task__portfolio_review")
                .first(),
                user,
            )
        ),
        "can_request_cancellation": operations.can_request_cancellation(user, task),
        "can_retry": product_changes.can_retry(user, task),
        "execution": _execution(task),
        "review": None
        if review is None
        else {
            "id": review.pk,
            "status": review.status,
            "reviewer_name": _name(review.reviewer),
            "reviewed_at": _stamp(review.reviewed_at),
            "remarks": review.remarks,
            "version": review.version,
            "can_review": review.status == ReviewOutcome.PENDING
            and operations.can_review_task(user, task),
        },
        "escalation": None
        if escalation is None
        else {
            "id": escalation.pk,
            "status": escalation.status,
            "reason_code": escalation.reason_code,
        },
        "mandate_tasks": [mandate_task(m, user) for m in task.mandate_tasks.order_by("id")],
    }
    if with_events:
        data["events"] = [
            {
                "action": e.action,
                "actor_name": _name(e.actor),
                "created_at": _stamp(e.created_at),
                "details": e.details,
            }
            for e in task.events.select_related("actor").order_by("id")
        ]
    return data


def escalation_item(escalation, user):
    task = escalation.target_task
    executor_kind = escalation.task_id is not None
    # only an escalation about an execution that is still waiting depends on Operations cover
    cover = (
        operations.eligible_executor_exists(task)
        if executor_kind and task.status == "PENDING"
        else True
    )
    return {
        "kind": "EXECUTION" if executor_kind else "REVIEW",
        "task_status": task.status,
        "eligible_executor_exists": cover,
        "id": escalation.pk,
        "status": escalation.status,
        "reason_code": escalation.reason_code,
        "review_id": task.portfolio_review_id,
        "task_id": task.pk,
        "client": {
            "id": task.client_id,
            "name": task.client.name,
            "client_code": task.client.client_code,
        },
        "opened_at": _stamp(escalation.opened_at),
        "resolved_by_name": _name(escalation.resolved_by),
        "resolved_at": _stamp(escalation.resolved_at),
        "resolution_note": escalation.resolution_note,
        "version": escalation.version,
        "eligible_admin_exists": operations.eligible_admin_exists(escalation),
        "can_resolve": operations.can_resolve_escalation(user, escalation) and cover,
    }


__all__ = ["ReviewStatus", "RevisionStatus", "EscalationStatus", "cp"]
