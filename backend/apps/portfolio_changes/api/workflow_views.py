"""The product-change workflow API (Package 3). Every endpoint answers 404 unless BOTH Portfolio
flags are exactly on (checked first), requires a signed-in user, and then re-checks its own
authority
on the server. The frontend's idea of who may do what is never trusted.

RM / Admin review endpoints:   /portfolio-reviews/...
Operations endpoints:          /portfolio-tasks/..., /portfolio-mandate-tasks/...,
/portfolio-execution-reviews/...
Admin escalation endpoints:    /portfolio-escalations/...
Nothing here gives an Admin or a Boss any execution or independent-review authority."""

from datetime import date

from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.clients import confidentiality
from apps.clients import perms as client_perms
from apps.clients import selectors as client_selectors
from apps.clients.errors import ClientNotFound
from apps.clients.models import PortfolioReview
from apps.core.errors import FieldValidationError
from apps.crm.models import ProductCategory

from .. import flags, operations, product_changes
from ..errors import ChangesNotAllowed, ChangesNotFound
from ..models import (
    ACTION_LABELS,
    ExecutionReview,
    InvestmentProduct,
    MandateTask,
    PortfolioEscalation,
    ProductChangeTask,
    TaskCancellationRequest,
)
from . import presenters as p


class WorkflowEnabled(BasePermission):
    def has_permission(self, request, view):
        if not flags.switching_enabled():
            raise NotFound()
        return True


BASE = [WorkflowEnabled, IsAuthenticated]


def _int(value, field):
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        raise FieldValidationError(fields={field: ["Send the version as a whole number."]})
    return value


def _review(request, pk):
    review = PortfolioReview.objects.select_related("client").filter(pk=pk).first()
    if (
        review is None
        or not client_selectors.visible_clients(request.user).filter(pk=review.client_id).exists()
    ):
        raise ClientNotFound()
    return review


def _reader(user):
    """Reviews are read by the client's RM and by the all-client readers (Admin, Boss, MIS); never
    by department-only readers (the KYC verifiers)."""
    return user.has_perm(client_perms.WORK_OWN_CLIENTS) or user.has_perm(
        client_perms.VIEW_ALL_CLIENTS
    )


def _changes(request, pk):
    if not _reader(request.user):
        raise ChangesNotAllowed("Portfolio reviews are not available to your role.")
    return Response(p.changes_payload(request.user, _review(request, pk)))


def _require_ops(user):
    if not operations.can_execute(user):
        raise ChangesNotAllowed("Operations Portfolio work is for eligible Operations employees.")


# ---------------------------------------------------------------- access / lookups


class AccessView(APIView):
    permission_classes = BASE

    def get(self, request):
        user = request.user
        return Response(
            {
                "enabled": True,
                "areas": p.areas(),
                "action_labels": ACTION_LABELS,
                "can_execute": operations.can_execute(user),
                "can_independent_review": operations.can_execute(user),
                "can_handle_escalations": operations.can_handle_escalations(user),
                "can_decide_cancellations": operations.can_handle_escalations(user),
            }
        )


class ProductSearchView(APIView):
    permission_classes = BASE

    def get(self, request):
        if not _reader(request.user):
            raise ChangesNotAllowed()
        term = (request.query_params.get("q") or "").strip()
        qs = InvestmentProduct.objects.filter(is_active=True).select_related("category")
        if term:
            qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term))
        return Response(
            [
                {
                    "id": x.pk,
                    "code": x.code,
                    "name": x.name,
                    "provider": x.provider,
                    "category": {
                        "id": x.category.pk,
                        "code": x.category.code,
                        "name": x.category.name,
                    },
                }
                for x in qs.order_by("name")[:25]
            ]
        )


class CategoryListView(APIView):
    permission_classes = BASE

    def get(self, request):
        if not _reader(request.user):
            raise ChangesNotAllowed()
        return Response(
            [
                {"id": c.pk, "code": c.code, "name": c.name}
                for c in ProductCategory.objects.filter(is_active=True).order_by(
                    "sort_order", "name"
                )
            ]
        )


# ---------------------------------------------------------------- RM and Admin


class ChangesView(APIView):
    permission_classes = BASE

    def get(self, request, pk):
        return _changes(request, pk)


class DraftView(APIView):
    permission_classes = BASE

    def put(self, request, pk):
        d = request.data
        product_changes.save_draft(
            actor=request.user,
            review_id=pk,
            revision_version=_int(d.get("revision_version"), "revision_version"),
            sections=d.get("sections", []),
            notes=d.get("notes"),
            confirms_no_change=bool(d.get("confirms_no_change", False)),
        )
        return _changes(request, pk)


class SubmitView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        d = request.data
        product_changes.submit(
            actor=request.user,
            review_id=pk,
            review_version=_int(d.get("review_version"), "review_version"),
            notes=d.get("notes"),
            confirms_no_change=d.get("confirms_no_change"),
        )
        return _changes(request, pk)


class ReviseView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        product_changes.revise(
            actor=request.user,
            review_id=pk,
            review_version=_int(request.data.get("review_version"), "review_version"),
        )
        return _changes(request, pk)


class AcceptAllView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        d = request.data
        product_changes.accept_all(
            actor=request.user,
            review_id=pk,
            review_version=_int(d.get("review_version"), "review_version"),
            remarks=d.get("remarks"),
        )
        return _changes(request, pk)


class RejectAllView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        d = request.data
        product_changes.reject_all(
            actor=request.user,
            review_id=pk,
            review_version=_int(d.get("review_version"), "review_version"),
            reason=d.get("reason"),
        )
        return _changes(request, pk)


# ---------------------------------------------------------------- Operations


def _tasks():
    return ProductChangeTask.objects.select_related(
        "line__product",
        "line__category",
        "line__existing_position__product",
        "client",
        "review",
        "executed_by",
    )


class TaskListView(APIView):
    permission_classes = BASE

    def get(self, request):
        _require_ops(request.user)
        operations.open_missing_escalations()
        qs = confidentiality.hide(_tasks(), request.user)
        status = request.query_params.get("status")
        if status in ("PENDING", "EXECUTED", "CANCELLED"):
            qs = qs.filter(status=status)
        return Response(
            {"results": [p.task_detail(t, request.user) for t in qs.order_by("-id")[:200]]}
        )


class TaskDetailView(APIView):
    permission_classes = BASE

    def get(self, request, pk):
        _require_ops(request.user)
        task = confidentiality.hide(_tasks(), request.user).filter(pk=pk).first()
        if task is None:
            raise ChangesNotFound()
        return Response(p.task_detail(task, request.user, with_events=True))


def _task_response(request, pk):
    task = _tasks().get(pk=pk)
    return Response(p.task_detail(task, request.user, with_events=True))


class TaskExecuteView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        d = request.data
        try:
            execution_date = date.fromisoformat(str(d.get("execution_date")))
        except ValueError:
            execution_date = None
        operations.execute_task(
            actor=request.user,
            task_id=pk,
            version=_int(d.get("version"), "version"),
            execution_date=execution_date,
            closure=d.get("closure") or "",
            executed_amount=d.get("executed_amount"),
            identifier_kind=d.get("identifier_kind") or "",
            identifier_value=d.get("identifier_value"),
            evidence_reference=d.get("evidence_reference"),
            remarks=d.get("remarks") or "",
        )
        return _task_response(request, pk)


def _flag(value):
    if not isinstance(value, bool):
        raise FieldValidationError(fields={"approve": ["Send true to approve or false to reject."]})
    return value


class CancellationRequestCreateView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        operations.request_cancellation(
            actor=request.user, task_id=pk, reason=request.data.get("reason")
        )
        return _task_response(request, pk)


class CancellationListView(APIView):
    permission_classes = BASE

    def get(self, request):
        if not operations.can_handle_escalations(request.user):
            raise ChangesNotAllowed("Cancellation requests are decided by an authorized Admin.")
        qs = TaskCancellationRequest.objects.select_related(
            "requested_by",
            "decided_by",
            "task__client",
            "task__line__product",
            "task__line__existing_position__product",
            "task__portfolio_review",
        ).order_by("-id")
        qs = confidentiality.hide(qs, request.user, "task__client_id")
        status = request.query_params.get("status")
        if status in ("PENDING", "APPROVED", "REJECTED"):
            qs = qs.filter(status=status)
        return Response(
            {"results": [p.cancellation_item(c, request.user, with_task=True) for c in qs[:200]]}
        )


class CancellationDecideView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        decided = operations.decide_cancellation(
            actor=request.user,
            request_id=pk,
            version=_int(request.data.get("version"), "version"),
            approve=_flag(request.data.get("approve")),
            note=request.data.get("note"),
        )
        decided = TaskCancellationRequest.objects.select_related(
            "requested_by",
            "decided_by",
            "task__client",
            "task__line__product",
            "task__line__existing_position__product",
            "task__portfolio_review",
        ).get(pk=decided.pk)
        return Response(p.cancellation_item(decided, request.user, with_task=True))


class RetryView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        task_id = request.data.get("task_id")
        if isinstance(task_id, bool) or not isinstance(task_id, int):
            raise FieldValidationError(fields={"task_id": ["Send the cancelled task id."]})
        product_changes.add_retry_section(actor=request.user, review_id=pk, task_id=task_id)
        return _changes(request, pk)


class TaskRetryView(APIView):
    """The RM's Retry action (never the Operations task page): {review_id, changes}."""

    permission_classes = BASE

    def post(self, request, pk):
        if not _reader(request.user):
            raise ChangesNotAllowed("Portfolio reviews are not available to your role.")
        review = product_changes.start_retry(actor=request.user, task_id=pk)
        review = _review(request, review.pk)
        return Response(
            {"review_id": review.pk, "changes": p.changes_payload(request.user, review)}
        )


class MandateTaskCreateView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        mandate = operations.create_mandate_task(
            actor=request.user, task_id=pk, requirement_note=request.data.get("requirement_note")
        )
        return Response(p.mandate_task(mandate, request.user), status=201)


class MandateStageView(APIView):
    permission_classes = BASE
    stage = ""

    def post(self, request, pk):
        mandate = operations.record_mandate_stage(
            actor=request.user,
            mandate_task_id=pk,
            version=_int(request.data.get("version"), "version"),
            stage=self.stage,
            reference=request.data.get("reference"),
        )
        mandate = MandateTask.objects.select_related(
            "sent_by", "registered_by", "activated_by"
        ).get(pk=mandate.pk)
        return Response(p.mandate_task(mandate, request.user))


class ExecutionReviewListView(APIView):
    permission_classes = BASE

    def get(self, request):
        _require_ops(request.user)
        operations.open_missing_escalations()
        qs = ExecutionReview.objects.select_related("task", "reviewer").order_by("-id")
        qs = confidentiality.hide(qs, request.user, "task__client_id")  # before the 200 limit
        status = request.query_params.get("status")
        if status:
            qs = qs.filter(status=status)
        items = []
        for review in qs[:200]:
            task = _tasks().get(pk=review.task_id)
            items.append(
                {
                    "id": review.pk,
                    "status": review.status,
                    "version": review.version,
                    "can_review": review.status == "PENDING"
                    and operations.can_review_task(request.user, task),
                    "task": p.task_detail(task, request.user),
                }
            )
        return Response({"results": items})


class ExecutionReviewDecideView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        d = request.data
        review = operations.decide_review(
            actor=request.user,
            review_id=pk,
            version=_int(d.get("version"), "version"),
            outcome=d.get("outcome"),
            remarks=d.get("remarks"),
            evidence_reference=d.get("evidence_reference") or "",
        )
        task = _tasks().get(pk=review.task_id)
        return Response(
            {
                "id": review.pk,
                "status": review.status,
                "version": review.version,
                "can_review": False,
                "task": p.task_detail(task, request.user),
            }
        )


# ---------------------------------------------------------------- Admin escalations


class EscalationListView(APIView):
    permission_classes = BASE

    def get(self, request):
        if not operations.can_handle_escalations(request.user):
            raise ChangesNotAllowed("Escalations are handled by an authorized Admin.")
        operations.open_missing_escalations()
        qs = PortfolioEscalation.objects.select_related(
            "exec_review__task__client", "task__client", "resolved_by"
        ).order_by("-id")
        # An escalation points at its task directly or through an execution review.
        qs = confidentiality.hide(qs, request.user, "task__client_id")
        qs = confidentiality.hide(qs, request.user, "exec_review__task__client_id")
        status = request.query_params.get("status")
        if status in ("OPEN", "RESOLVED"):
            qs = qs.filter(status=status)
        return Response({"results": [p.escalation_item(e, request.user) for e in qs[:200]]})


class EscalationResolveView(APIView):
    permission_classes = BASE

    def post(self, request, pk):
        escalation = operations.resolve_escalation(
            actor=request.user,
            escalation_id=pk,
            version=_int(request.data.get("version"), "version"),
            note=request.data.get("note"),
        )
        escalation = PortfolioEscalation.objects.select_related(
            "exec_review__task__client", "task__client", "resolved_by"
        ).get(pk=escalation.pk)
        return Response(p.escalation_item(escalation, request.user))


# --- OpenAPI: these views return plain dicts (api/presenters.py), documented as generic objects
# -------------

TAG = "portfolio changes"
_VIEWS = (
    AccessView,
    ProductSearchView,
    CategoryListView,
    ChangesView,
    DraftView,
    SubmitView,
    ReviseView,
    AcceptAllView,
    RejectAllView,
    CancellationRequestCreateView,
    CancellationListView,
    CancellationDecideView,
    RetryView,
    TaskRetryView,
    TaskListView,
    TaskDetailView,
    TaskExecuteView,
    MandateTaskCreateView,
    MandateStageView,
    ExecutionReviewListView,
    ExecutionReviewDecideView,
    EscalationListView,
    EscalationResolveView,
)
for _view in _VIEWS:
    for _method in ("get", "put", "post"):
        if _method in _view.__dict__:
            _kwargs = {"tags": [TAG], "responses": OpenApiTypes.OBJECT}
            if _method != "get":
                _kwargs["request"] = OpenApiTypes.OBJECT
            if _view is TaskListView:
                _kwargs["operation_id"] = "portfolio_tasks_list"
            setattr(_view, _method, extend_schema(**_kwargs)(_view.__dict__[_method]))
