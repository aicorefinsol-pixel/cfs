from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.clients import confidentiality
from apps.core.serializers import ErrorSerializer
from apps.sla import services as sla

from .. import attachments, completion_reviews, monitoring, policy, selectors, services
from ..models import Task, TaskCategory, TaskPriority, TaskStatus, TaskTemplate
from . import monitoring_views
from .permissions import TaskCategoryPermission, TaskPermission
from .serializers import (
    AssigneeOptionSerializer,
    AttachmentUploadSerializer,
    CommentCreateSerializer,
    CompleteSerializer,
    CompletionReviewDecisionSerializer,
    CompletionReviewRequestSerializer,
    CompletionReviewSerializer,
    DailyActivityListSerializer,
    DeleteQuerySerializer,
    ReasonSerializer,
    ReassignSerializer,
    RejectVerificationSerializer,
    SlaPreviewRequestSerializer,
    TaskAttachmentSerializer,
    TaskCategoryCreateSerializer,
    TaskCategorySerializer,
    TaskCategoryUpdateSerializer,
    TaskCommentSerializer,
    TaskCreateSerializer,
    TaskDetailSerializer,
    TaskSerializer,
    TaskSlaSerializer,
    TaskTemplateSerializer,
    TaskUpdateSerializer,
    VerifySerializer,
    VersionSerializer,
)

_ERRORS = {
    400: ErrorSerializer,
    401: ErrorSerializer,
    403: ErrorSerializer,
    404: ErrorSerializer,
    409: ErrorSerializer,
}


def _action_schema(request_serializer, summary):
    return extend_schema(
        request=request_serializer,
        responses={200: TaskDetailSerializer, **_ERRORS},
        summary=summary,
    )


@extend_schema(tags=["tasks"])
class TaskViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Tasks. Status changes only happen through the explicit action endpoints.
    DELETE is a physical delete for HR / Admin (Phase 4) and needs ?version=N."""

    permission_classes = [TaskPermission]
    serializer_class = TaskSerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    lookup_value_regex = r"\d+"

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # OpenAPI generation, no real user
            return Task.objects.none()
        if self.action == "list":
            return selectors.list_tasks(self.request.user, self.request.query_params)
        return selectors.visible_tasks(self.request.user)

    def get_serializer_class(self):
        return TaskSerializer if self.action == "list" else TaskDetailSerializer

    def _detail(self, task, status_code=status.HTTP_200_OK):
        """Serialize the task after a successful, service-authorized write."""
        fresh = selectors.visible_tasks(self.request.user).filter(pk=task.pk).first()
        if fresh is None:
            # The authorized write itself moved the task out of this user's scope (e.g. an
            # Operations Manager changed its department). Report the result of that write;
            # allowed_actions is computed for the new state, and later requests get 404.
            fresh = selectors.task_after_authorized_write(task.pk)
        data = TaskDetailSerializer(fresh, context=self.get_serializer_context()).data
        return Response(data, status=status_code)

    def _validated(self, serializer_class):
        data = serializer_class(data=self.request.data)
        data.is_valid(raise_exception=True)
        return dict(data.validated_data)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "view",
                OpenApiTypes.STR,
                enum=list(selectors.VIEWS),
                description="received = assigned to me; sent = created by me",
            ),
            OpenApiParameter(
                "source",
                OpenApiTypes.STR,
                enum=list(selectors.SOURCES),
                description="scheduled = generated from a responsibility; manual = assigned",
            ),
            OpenApiParameter("status", OpenApiTypes.STR, enum=TaskStatus.values),
            OpenApiParameter("priority", OpenApiTypes.STR, enum=TaskPriority.values),
            OpenApiParameter("assignee", OpenApiTypes.INT, description="Employee id"),
            OpenApiParameter("department", OpenApiTypes.INT),
            OpenApiParameter("search", OpenApiTypes.STR),
            OpenApiParameter("from", OpenApiTypes.DATE, description="Created on/after (IST date)"),
            OpenApiParameter("to", OpenApiTypes.DATE, description="Created on/before (IST date)"),
        ],
        responses={200: TaskSerializer(many=True), **_ERRORS},
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(responses={200: TaskDetailSerializer, **_ERRORS})
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(request=TaskCreateSerializer, responses={201: TaskDetailSerializer, **_ERRORS})
    def create(self, request):
        task = services.create_task(actor=request.user, **self._validated(TaskCreateSerializer))
        return self._detail(task, status.HTTP_201_CREATED)

    @extend_schema(request=TaskUpdateSerializer, responses={200: TaskDetailSerializer, **_ERRORS})
    def partial_update(self, request, pk=None):
        task = self.get_object()
        changes = self._validated(TaskUpdateSerializer)
        version = changes.pop("version")
        reason = changes.pop("received_at_reason", None)
        task = services.update_task(
            actor=request.user, task=task, version=version, received_at_reason=reason, **changes
        )
        return self._detail(task)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "version",
                OpenApiTypes.INT,
                required=True,
                description="The task's current version; a stale version returns 409.",
            )
        ],
        responses={204: None, **_ERRORS},
        summary="Physically delete the task (HR / Admin)",
    )
    def destroy(self, request, pk=None):
        params = DeleteQuerySerializer(data=request.query_params)
        params.is_valid(raise_exception=True)
        services.delete_task(
            actor=request.user, task=self.get_object(), version=params.validated_data["version"]
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        parameters=[monitoring_views.DATE],
        responses={200: DailyActivityListSerializer, **_ERRORS},
        summary="My daily activities (generated by the scheduler; reading never creates any)",
    )
    @action(detail=False, methods=["get"], url_path="daily-activities")
    def daily_activities(self, request):
        now = timezone.now()
        day = monitoring_views.business_date(request, now)
        rows = monitoring.my_daily_activities(request.user, day, now)
        body = {"date": day, "server_time": now, "activities": rows}
        return Response(
            DailyActivityListSerializer(body, context=self.get_serializer_context()).data
        )

    @extend_schema(
        request=SlaPreviewRequestSerializer,
        responses={200: TaskSlaSerializer, **_ERRORS},
        summary="Backend-calculated SLA for a task that is about to be created",
    )
    @action(detail=False, methods=["post"], url_path="sla-preview")
    def sla_preview(self, request):
        data = self._validated(SlaPreviewRequestSerializer)
        template = data.get("template")
        ack = data.get("acknowledgment_required")
        if ack is None:
            ack = bool(template and template.acknowledgment_required)
        result = sla.preview(
            template=template,
            assignee=data.get("assigned_to"),
            acknowledgment_required=ack,
            trigger_at=data.get("trigger_at"),
            now=timezone.now(),
            priority=data.get("priority"),
        )
        return Response(TaskSlaSerializer(result).data)

    @extend_schema(responses={200: AssigneeOptionSerializer(many=True), **_ERRORS})
    @action(detail=False, methods=["get"], url_path="assignees", pagination_class=None)
    def assignees(self, request):
        employees = selectors.assignable_employees(request.user)
        return Response(AssigneeOptionSerializer(employees, many=True).data)

    @_action_schema(ReassignSerializer, "Reassign the task")
    @action(detail=True, methods=["post"])
    def reassign(self, request, pk=None):
        data = self._validated(ReassignSerializer)
        task = services.reassign_task(actor=request.user, task=self.get_object(), **data)
        return self._detail(task)

    @_action_schema(VersionSerializer, "Acknowledge (assignee only)")
    @action(detail=True, methods=["post"])
    def acknowledge(self, request, pk=None):
        data = self._validated(VersionSerializer)
        task = services.acknowledge_task(actor=request.user, task=self.get_object(), **data)
        return self._detail(task)

    @_action_schema(VersionSerializer, "Start (assignee only)")
    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        data = self._validated(VersionSerializer)
        return self._detail(services.start_task(actor=request.user, task=self.get_object(), **data))

    @_action_schema(CompleteSerializer, "Submit the work response and complete (assignee only)")
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        data = self._validated(CompleteSerializer)
        task = services.complete_task(actor=request.user, task=self.get_object(), **data)
        return self._detail(task)

    @_action_schema(ReasonSerializer, "Block / put on hold (reason required)")
    @action(detail=True, methods=["post"])
    def block(self, request, pk=None):
        data = self._validated(ReasonSerializer)
        return self._detail(services.block_task(actor=request.user, task=self.get_object(), **data))

    @_action_schema(VersionSerializer, "Unblock")
    @action(detail=True, methods=["post"])
    def unblock(self, request, pk=None):
        data = self._validated(VersionSerializer)
        task = services.unblock_task(actor=request.user, task=self.get_object(), **data)
        return self._detail(task)

    @_action_schema(ReasonSerializer, "Cancel (reason required)")
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        data = self._validated(ReasonSerializer)
        task = services.cancel_task(actor=request.user, task=self.get_object(), **data)
        return self._detail(task)

    @_action_schema(VerifySerializer, "Approve verification")
    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        data = self._validated(VerifySerializer)
        task = services.verify_task(actor=request.user, task=self.get_object(), **data)
        return self._detail(task)

    @_action_schema(
        CompletionReviewRequestSerializer, "Request a completion review (assignee; D-32)"
    )
    @action(detail=True, methods=["post"], url_path="completion-review")
    def completion_review(self, request, pk=None):
        data = self._validated(CompletionReviewRequestSerializer)
        completion_reviews.request_review(actor=request.user, task=self.get_object(), **data)
        return self._detail(self.get_object(), status.HTTP_201_CREATED)

    @_action_schema(RejectVerificationSerializer, "Reject verification (reason + remarks)")
    @action(detail=True, methods=["post"], url_path="reject-verification")
    def reject_verification(self, request, pk=None):
        data = self._validated(RejectVerificationSerializer)
        task = services.reject_verification(actor=request.user, task=self.get_object(), **data)
        return self._detail(task)

    @extend_schema(methods=["GET"], responses={200: TaskCommentSerializer(many=True), **_ERRORS})
    @extend_schema(
        methods=["POST"],
        request=CommentCreateSerializer,
        responses={201: TaskCommentSerializer, **_ERRORS},
    )
    @action(detail=True, methods=["get", "post"], pagination_class=None)
    def comments(self, request, pk=None):
        task = self.get_object()
        if request.method == "GET":
            rows = task.comments.select_related("author")
            return Response(
                TaskCommentSerializer(rows, many=True, context=self.get_serializer_context()).data
            )
        data = self._validated(CommentCreateSerializer)
        comment = services.add_comment(actor=request.user, task=task, **data)
        return Response(
            TaskCommentSerializer(comment, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(methods=["GET"], responses={200: TaskAttachmentSerializer(many=True), **_ERRORS})
    @extend_schema(
        methods=["POST"],
        request={"multipart/form-data": AttachmentUploadSerializer},
        responses={201: TaskAttachmentSerializer, **_ERRORS},
    )
    @action(
        detail=True,
        methods=["get", "post"],
        pagination_class=None,
        parser_classes=[MultiPartParser],
    )
    def attachments(self, request, pk=None):
        task = self.get_object()
        if request.method == "GET":
            rows = attachments.with_evidence_flag(task.attachments.select_related("uploaded_by"))
            context = self.get_serializer_context()
            return Response(TaskAttachmentSerializer(rows, many=True, context=context).data)
        upload = AttachmentUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        attachment = services.add_attachment(
            actor=request.user, task=task, upload=upload.validated_data["file"]
        )
        return Response(
            TaskAttachmentSerializer(attachment, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        parameters=[
            OpenApiParameter("attachment_id", OpenApiTypes.INT, OpenApiParameter.PATH),
        ],
        responses={204: None, **_ERRORS},
    )
    @action(
        detail=True,
        methods=["delete"],
        url_path=r"attachments/(?P<attachment_id>\d+)",
    )
    def delete_attachment(self, request, pk=None, attachment_id=None):
        """Delete one file of a task. Only the user who uploaded it may; nothing else changes."""
        task = self.get_object()  # 404 unless the caller may see the task
        services.delete_attachment(actor=request.user, task=task, attachment_id=int(attachment_id))
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        parameters=[
            OpenApiParameter("attachment_id", OpenApiTypes.INT, OpenApiParameter.PATH),
        ],
        responses={
            (200, "image/png"): OpenApiResponse(OpenApiTypes.BINARY),
            **_ERRORS,
        },
    )
    @action(
        detail=True,
        methods=["get"],
        url_path=r"attachments/(?P<attachment_id>\d+)/preview",
    )
    def preview_attachment(self, request, pk=None, attachment_id=None):
        """Show a PNG/JPG/JPEG attachment inline. A narrow door beside the download: images only
        (name and file signature checked), only on a task the caller may see, and for a restricted
        reader only on their own task. It never serves any other file type."""
        task = self.get_object()
        if confidentiality.is_restricted_viewer(request.user) and not policy.reads_own_task_text(
            request.user, task
        ):
            raise confidentiality.OperationUnavailable()
        attachment = get_object_or_404(task.attachments, pk=attachment_id)
        content_type = attachments.image_content_type(attachment)
        if content_type is None:
            raise Http404
        return FileResponse(
            attachment.file.open("rb"),
            as_attachment=False,
            filename=attachment.original_filename,
            content_type=content_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Cache-Control": "private, no-store",
            },
        )

    @extend_schema(
        parameters=[
            OpenApiParameter("attachment_id", OpenApiTypes.INT, OpenApiParameter.PATH),
        ],
        responses={
            (200, "application/octet-stream"): OpenApiResponse(OpenApiTypes.BINARY),
            **_ERRORS,
        },
    )
    @action(
        detail=True,
        methods=["get"],
        url_path=r"attachments/(?P<attachment_id>\d+)/download",
    )
    def download_attachment(self, request, pk=None, attachment_id=None):
        task = self.get_object()  # 404 unless the caller may see the task
        # A file is typed content with no client link: not served to a Digital Marketing holder.
        confidentiality.require_unrestricted(request.user)
        attachment = get_object_or_404(task.attachments, pk=attachment_id)
        response = FileResponse(
            attachment.file.open("rb"),
            as_attachment=True,
            filename=attachment.original_filename,
            content_type="application/octet-stream",
        )
        return response


@extend_schema(
    tags=["tasks"], responses={200: TaskTemplateSerializer(many=True), 401: ErrorSerializer}
)
class TaskTemplateListView(generics.ListAPIView):
    """Active task types (templates) for the New Task form."""

    permission_classes = [IsAuthenticated]
    serializer_class = TaskTemplateSerializer
    pagination_class = None
    queryset = TaskTemplate.objects.filter(is_active=True).select_related("department")


@extend_schema(tags=["tasks"])
class TaskCategoryViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet
):
    """Task categories. Everyone signed in reads the active ones; Admin manages the list.
    Categories are deactivated, never deleted (tasks keep referring to them)."""

    permission_classes = [TaskCategoryPermission]
    serializer_class = TaskCategorySerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "head", "options"]
    lookup_value_regex = r"\d+"

    def get_queryset(self):
        qs = TaskCategory.objects.all()
        if self.request.query_params.get("include_inactive") not in ("1", "true"):
            qs = qs.filter(is_active=True)
        return qs

    @extend_schema(
        parameters=[OpenApiParameter("include_inactive", OpenApiTypes.BOOL)],
        responses={200: TaskCategorySerializer(many=True), 401: ErrorSerializer},
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        request=TaskCategoryCreateSerializer, responses={201: TaskCategorySerializer, **_ERRORS}
    )
    def create(self, request, *args, **kwargs):
        data = TaskCategoryCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        category = services.create_category(actor=request.user, **data.validated_data)
        return Response(TaskCategorySerializer(category).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=TaskCategoryUpdateSerializer, responses={200: TaskCategorySerializer, **_ERRORS}
    )
    def partial_update(self, request, *args, **kwargs):
        category = get_object_or_404(TaskCategory, pk=kwargs["pk"])
        data = TaskCategoryUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        category = services.update_category(
            actor=request.user, category=category, **data.validated_data
        )
        return Response(TaskCategorySerializer(category).data)


@extend_schema(tags=["tasks"], responses={200: CompletionReviewSerializer(many=True), **_ERRORS})
class CompletionReviewQueueView(generics.GenericAPIView):
    """Pending completion reviews this user may decide (D-32). Scope is decided on the server:
    tasks this user can see, whose decision falls to them (never their own work)."""

    permission_classes = [IsAuthenticated]
    serializer_class = CompletionReviewSerializer
    pagination_class = None

    def get(self, request):
        from ..models import CompletionReviewRequest, CompletionReviewStatus

        visible = selectors.visible_tasks(request.user).values("pk")
        rows = (
            CompletionReviewRequest.objects.filter(
                status=CompletionReviewStatus.PENDING, task__in=visible
            )
            .select_related("task", "requested_by", "decided_by")
            .order_by("requested_at")
        )
        rows = [r for r in rows if completion_reviews.can_decide(request.user, r.task, r)]
        return Response(CompletionReviewSerializer(rows, many=True).data)


@extend_schema(
    tags=["tasks"],
    request=CompletionReviewDecisionSerializer,
    responses={200: CompletionReviewSerializer, **_ERRORS},
)
class CompletionReviewDecideView(generics.GenericAPIView):
    """Approve or reject a completion review (manager scope; HR only where the department has
    no Operations Manager; never the requester or the assignee). Not visible -> 404."""

    permission_classes = [IsAuthenticated]
    serializer_class = CompletionReviewDecisionSerializer

    def post(self, request, pk):
        from ..models import CompletionReviewRequest

        visible = selectors.visible_tasks(request.user).values("pk")
        review = get_object_or_404(CompletionReviewRequest, pk=pk, task__in=visible)
        data = CompletionReviewDecisionSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        review = completion_reviews.decide_review(
            actor=request.user, review_id=review.pk, **data.validated_data
        )
        review = CompletionReviewRequest.objects.select_related(
            "task", "requested_by", "decided_by"
        ).get(pk=review.pk)
        return Response(CompletionReviewSerializer(review).data)
