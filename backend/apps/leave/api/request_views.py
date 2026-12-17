"""Leave Phase 4 request API. Every endpoint answers 404 for everybody while LEAVE_REQUESTS_ENABLED
is off (the default). Authority is re-checked in the services on every write: an endpoint never
trusts a role label, and the review endpoints are not interchangeable (the applicant's category
decides which permission and which reviewer is accepted)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status as http
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer

from .. import perms
from .. import request_services as svc
from ..errors import LeaveNotFound, LeavePermissionDenied, LeaveRequestsDisabled
from ..models import LeaveEscalation, LeaveRequest
from . import request_serializers as rs

TAG = "leave-requests"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
LIST_LIMIT = 500


class ModuleEnabled(BasePermission):
    """Checked first: with the switch off the endpoints do not exist (404 for everyone)."""

    def has_permission(self, request, view):
        if not svc.enabled():
            raise LeaveRequestsDisabled()
        return True


class _View(GenericAPIView):
    permission_classes = [ModuleEnabled, IsAuthenticated]
    pagination_class = None


def _detail_queryset():
    return LeaveRequest.objects.select_related(
        "employee", "employee__user", "employee__department", "leave_type", "decided_by"
    ).prefetch_related("days", "days__policy_version", "events", "events__actor", "escalations")


def _reviewer_row(user, pk) -> LeaveRequest:
    row = _detail_queryset().filter(pk=pk).first()
    if row is None or not _may_see(user, row):
        raise LeaveNotFound()
    return row


def _may_see(user, row) -> bool:
    return (
        svc.holds(user, perms.VIEW_REQUESTS)
        or svc.holds(user, perms.REVOKE_REQUEST)
        or svc.reviewer_problem_for(row, user) is None
    )


def _review_context(user, rows) -> dict:
    return {
        "decidable": {
            r.pk
            for r in rows
            if r.status == "SUBMITTED" and svc.reviewer_problem_for(r, user) is None
        }
    }


def _one_reviewer(request, pk):
    row = _reviewer_row(request.user, pk)
    return rs.LeaveReviewSerializer(row, context=_review_context(request.user, [row])).data


@extend_schema(tags=[TAG])
class RequestAccessView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.RequestAccessSerializer

    @extend_schema(
        responses={200: rs.RequestAccessSerializer, **_ERR},
        summary="What the signed-in user may do with leave requests (404 while the module is off)",
    )
    def get(self, request):
        user = request.user
        configure = svc.holds(user, perms.CONFIGURE_REMINDERS)
        return Response(
            {
                "enabled": True,
                "can_submit": svc.holds(user, perms.SUBMIT_REQUEST),
                "can_review": any(svc.holds(user, p) for p in perms.REVIEWERS),
                "can_view_all": svc.holds(user, perms.VIEW_REQUESTS),
                "can_revoke": svc.holds(user, perms.REVOKE_REQUEST),
                "can_view_escalations": svc.holds(user, perms.VIEW_ESCALATIONS),
                "can_resolve_escalations": svc.holds(user, perms.RESOLVE_ESCALATIONS),
                "can_configure_reminders": configure,
                "reminder_mode": svc.reminder_mode() if configure else None,
            }
        )


@extend_schema(tags=[TAG])
class RequestListCreateView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.MyRequestListSerializer

    @extend_schema(
        responses={200: rs.MyRequestListSerializer(many=True), **_ERR},
        summary="My own leave requests, newest first",
    )
    def get(self, request):
        rows = list(svc.my_requests(request.user).order_by("-id")[:LIST_LIMIT])
        return Response(rs.MyRequestListSerializer(rows, many=True).data)

    @extend_schema(
        request=rs.RequestSubmitSerializer,
        responses={201: rs.MyRequestSerializer, **_ERR},
        summary="Submit a leave request (nothing is reserved until it is approved)",
    )
    def post(self, request):
        ser = rs.RequestSubmitSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        row = svc.submit_request(
            actor=request.user,
            leave_type_code=data["leave_type"],
            days=[{"date": d["date"], "slot": d["slot"]} for d in data["days"]],
            client_key=data["client_key"],
            reason=data.get("reason", ""),
            evidence=data.get("evidence", ""),
        )
        row = _detail_queryset().get(pk=row.pk)
        return Response(rs.MyRequestSerializer(row).data, status=http.HTTP_201_CREATED)


@extend_schema(tags=[TAG])
class MyRequestDetailView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.MyRequestSerializer

    @extend_schema(responses={200: rs.MyRequestSerializer, **_ERR}, summary="One of my requests")
    def get(self, request, pk):
        row = svc.my_requests(request.user).filter(pk=pk).first()
        if row is None:
            raise LeaveNotFound()
        row = _detail_queryset().get(pk=row.pk)
        return Response(rs.MyRequestSerializer(row).data)


@extend_schema(tags=[TAG])
class RequestWithdrawView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.MyRequestSerializer

    @extend_schema(
        request=rs.RequestVersionSerializer,
        responses={200: rs.MyRequestSerializer, **_ERR},
        summary="Withdraw my own submitted request",
    )
    def post(self, request, pk):
        ser = rs.RequestVersionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.withdraw_request(
            actor=request.user, request_id=pk, version=ser.validated_data.get("version")
        )
        return Response(rs.MyRequestSerializer(_detail_queryset().get(pk=pk)).data)


@extend_schema(tags=[TAG])
class ReviewQueueView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.LeaveReviewListSerializer

    @extend_schema(
        responses={200: rs.LeaveReviewListSerializer(many=True), **_ERR},
        summary="Submitted requests I am an eligible reviewer for",
    )
    def get(self, request):
        if not any(svc.holds(request.user, p) for p in perms.REVIEWERS):
            raise LeavePermissionDenied()
        rows = svc.reviewable_requests(request.user, limit=LIST_LIMIT)
        context = {"decidable": {r.pk for r in rows}}
        return Response(rs.LeaveReviewListSerializer(rows, many=True, context=context).data)


@extend_schema(tags=[TAG])
class AllRequestsView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.LeaveReviewListSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("status", OpenApiTypes.STR),
            OpenApiParameter("employee", OpenApiTypes.INT),
        ],
        responses={200: rs.LeaveReviewListSerializer(many=True), **_ERR},
        summary="Every leave request (read-only, view_leave_requests)",
    )
    def get(self, request):
        if not svc.holds(request.user, perms.VIEW_REQUESTS):
            raise LeavePermissionDenied()
        rows = svc.all_requests_for_viewer(request.user)
        params = request.query_params
        if params.get("status"):
            rows = rows.filter(status=params["status"])
        if params.get("employee"):
            if not params["employee"].isdigit():
                raise FieldValidationError(fields={"employee": ["Use the employee id."]})
            rows = rows.filter(employee_id=int(params["employee"]))
        rows = list(rows.order_by("-id")[:LIST_LIMIT])
        return Response(
            rs.LeaveReviewListSerializer(
                rows, many=True, context=_review_context(request.user, rows)
            ).data
        )


@extend_schema(tags=[TAG])
class ReviewRequestDetailView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.LeaveReviewSerializer

    @extend_schema(
        responses={200: rs.LeaveReviewSerializer, **_ERR},
        summary="One request with its full record (reviewers and viewers only)",
    )
    def get(self, request, pk):
        return Response(_one_reviewer(request, pk))


@extend_schema(tags=[TAG])
class RequestApproveView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.LeaveReviewSerializer

    @extend_schema(
        request=rs.RequestApproveSerializer,
        responses={200: rs.LeaveReviewSerializer, **_ERR},
        summary="Approve: reserves the balance through the ledger, all days or none",
    )
    def post(self, request, pk):
        ser = rs.RequestApproveSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.approve_request(
            actor=request.user,
            request_id=pk,
            version=ser.validated_data.get("version"),
            note=ser.validated_data.get("note", ""),
        )
        return Response(_one_reviewer(request, pk))


@extend_schema(tags=[TAG])
class RequestRejectView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.LeaveReviewSerializer

    @extend_schema(
        request=rs.RequestRejectSerializer,
        responses={200: rs.LeaveReviewSerializer, **_ERR},
        summary="Reject a submitted request (a reason is required)",
    )
    def post(self, request, pk):
        ser = rs.RequestRejectSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.reject_request(
            actor=request.user,
            request_id=pk,
            reason=ser.validated_data["reason"],
            version=ser.validated_data.get("version"),
            note=ser.validated_data.get("note", ""),
        )
        return Response(_one_reviewer(request, pk))


@extend_schema(tags=[TAG])
class RequestRevokeView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.LeaveReviewSerializer

    @extend_schema(
        request=rs.RequestRevokeSerializer,
        responses={200: rs.LeaveReviewSerializer, **_ERR},
        summary="Revoke approved, untaken days (reason and evidence required)",
    )
    def post(self, request, pk):
        ser = rs.RequestRevokeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        svc.revoke_days(
            actor=request.user,
            request_id=pk,
            reason=data["reason"],
            evidence=data["evidence"],
            day_ids=data.get("days"),
            version=data.get("version"),
        )
        row = _detail_queryset().get(pk=pk)
        return Response(
            rs.LeaveReviewSerializer(row, context=_review_context(request.user, [row])).data
        )


@extend_schema(tags=[TAG])
class EscalationListView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.EscalationSerializer

    @extend_schema(
        parameters=[OpenApiParameter("status", OpenApiTypes.STR)],
        responses={200: rs.EscalationSerializer(many=True), **_ERR},
        summary="Requests escalated for want of an eligible reviewer",
    )
    def get(self, request):
        if not svc.holds(request.user, perms.VIEW_ESCALATIONS):
            raise LeavePermissionDenied()
        rows = LeaveEscalation.objects.select_related(
            "request", "request__employee", "request__leave_type", "resolved_by"
        )
        # the applicant never sees an escalation of their own request
        rows = rows.exclude(request__employee__user=request.user)
        if request.query_params.get("status"):
            rows = rows.filter(status=request.query_params["status"])
        return Response(rs.EscalationSerializer(rows.order_by("-id")[:LIST_LIMIT], many=True).data)


@extend_schema(tags=[TAG])
class EscalationResolveView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.EscalationSerializer

    @extend_schema(
        request=rs.EscalationResolveSerializer,
        responses={200: rs.EscalationSerializer, **_ERR},
        summary="Record an escalation as resolved (this never approves the request)",
    )
    def post(self, request, pk):
        ser = rs.EscalationResolveSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        row = svc.resolve_escalation(
            actor=request.user, escalation_id=pk, note=ser.validated_data["note"]
        )
        row = LeaveEscalation.objects.select_related(
            "request", "request__employee", "request__leave_type", "resolved_by"
        ).get(pk=row.pk)
        return Response(rs.EscalationSerializer(row).data)


@extend_schema(tags=[TAG])
class ReminderSettingsView(_View):
    permission_classes = [ModuleEnabled, IsAuthenticated]  # off: 404; then per-action checks
    serializer_class = rs.ReminderModeSerializer

    @extend_schema(
        responses={200: rs.ReminderModeSerializer, **_ERR}, summary="The reminder calendar"
    )
    def get(self, request):
        if not svc.holds(request.user, perms.CONFIGURE_REMINDERS):
            raise LeavePermissionDenied()
        return Response({"reminder_mode": svc.reminder_mode()})

    @extend_schema(
        request=rs.ReminderModeSerializer,
        responses={200: rs.ReminderModeSerializer, **_ERR},
        summary="Change the reminder calendar (all days / working days only)",
    )
    def put(self, request):
        ser = rs.ReminderModeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        row = svc.set_reminder_mode(actor=request.user, mode=ser.validated_data["reminder_mode"])
        return Response({"reminder_mode": row.reminder_mode})
