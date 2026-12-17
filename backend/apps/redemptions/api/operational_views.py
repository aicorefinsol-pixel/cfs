"""Redemption request / execution API (Package 7). Reachable only while REDEMPTIONS_ENABLED is on
(404 for everyone otherwise).

Thin on purpose: a view admits the caller, hands the body to the existing service (which decides
permission, state and version, in one transaction) and answers with the server's own rows. No
business rule is repeated here. A request or execution the caller may not read is a 404 (the
services raise the same), a visible but forbidden action is a 403, and an invalid, stale or
conflicting transition is a 409 - all from the services' own errors."""

from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status as http
from rest_framework.exceptions import NotFound
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer

from .. import executions as execution_services
from .. import operational, privacy
from .. import services as request_services
from ..errors import RedemptionNotAllowed, RedemptionNotFound
from ..models import ExecutionStatus, RequestStatus
from . import operational_serializers as s
from .views import RedemptionsEnabled

TAG = "redemptions"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
BASE = [RedemptionsEnabled, IsAuthenticated]
TRUE = ("1", "true")


def request_detail(user, pk):
    """The serialized detail: the same serializer, formats and field list as the list rows."""
    req = operational.visible_requests(user).filter(pk=pk).first()
    if req is None:
        raise NotFound()
    row = operational.request_row(req, user)
    row["executions"] = [
        operational.execution_row(e, user)
        for e in operational.visible_executions(user).filter(request=req)
    ]
    row["events"] = privacy.request_events(req.events, user)
    return s.RedemptionRequestDetailSerializer(row).data


def execution_detail(user, pk):
    ex = operational.visible_executions(user).filter(pk=pk).first()
    if ex is None:
        raise NotFound()
    row = operational.execution_row(ex, user)
    row["events"] = privacy.request_events(ex.events, user)
    return s.RedemptionExecutionDetailSerializer(row).data


def _forbidden_if_visible(user, qs_for, pk):
    """A caller who may READ a record (for example a view-all role) but not act on it gets a 403,
    not the service's 404. Anyone who may not read it keeps the 404."""
    if qs_for(user).filter(pk=pk).exists():
        raise RedemptionNotAllowed()
    raise RedemptionNotFound()


def _number(params, name):
    value = params.get(name)
    if value in (None, ""):
        return None
    if not value.isdigit():
        raise FieldValidationError(fields={name: ["Give a number."]})
    return int(value)


class RedemptionAccessView(APIView):
    permission_classes = BASE

    @extend_schema(tags=[TAG], responses={200: s.RedemptionAccessSerializer, 404: ErrorSerializer})
    def get(self, request):
        return Response(s.RedemptionAccessSerializer(operational.capabilities(request.user)).data)


class RedemptionRequestListView(GenericAPIView):
    permission_classes = BASE
    serializer_class = s.RedemptionRequestSerializer

    def get_queryset(self):
        qs = operational.visible_requests(self.request.user)
        params = self.request.query_params
        status = params.get("status")
        if status:
            if status not in RequestStatus.values:
                raise FieldValidationError(fields={"status": ["Choose a valid status."]})
            qs = qs.filter(status=status)
        client = _number(params, "client")
        if client is not None:
            qs = qs.filter(client_id=client)
        if params.get("awaiting_verification") in TRUE:
            qs = qs.filter(executions__status=ExecutionStatus.RECORDED).distinct()
        return qs.order_by("-initiated_at", "-id")

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("status", str),
            OpenApiParameter("client", int),
            OpenApiParameter("awaiting_verification", bool),
        ],
        responses={200: s.RedemptionRequestSerializer(many=True), **_ERR},
    )
    def get(self, request):
        page = self.paginate_queryset(self.get_queryset())
        rows = [operational.request_row(r, request.user) for r in page]
        return self.get_paginated_response(self.get_serializer(rows, many=True).data)

    @extend_schema(
        tags=[TAG],
        request=s.RedemptionCreateSerializer,
        responses={201: s.RedemptionRequestDetailSerializer, **_ERR},
    )
    def post(self, request):
        ser = s.RedemptionCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        req = request_services.create_request(
            actor=request.user,
            client_id=d["client"],
            product_category=d["product_category"],
            requested_amount=d["requested_amount"],
            request_date=d.get("request_date"),
            note=d["note"],
            source=d.get("source") or None,
            prior_auth_ref=d["prior_auth_ref"],
            prior_auth_date=d.get("prior_auth_date"),
        )
        return Response(request_detail(request.user, req.pk), status=http.HTTP_201_CREATED)


class RedemptionRequestDetailView(APIView):
    permission_classes = BASE

    @extend_schema(tags=[TAG], responses={200: s.RedemptionRequestDetailSerializer, **_ERR})
    def get(self, request, pk):
        return Response(request_detail(request.user, pk))


class _RequestAction(GenericAPIView):
    """POST /redemptions/requests/<id>/<action>/ -> the request service named by `service`."""

    permission_classes = BASE
    service = ""
    fields: tuple = ()

    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            getattr(request_services, self.service)(
                actor=request.user,
                request_id=pk,
                version=d["version"],
                **{f: d[f] for f in self.fields if f in d},
            )
        except RedemptionNotFound:
            _forbidden_if_visible(request.user, operational.visible_requests, pk)
        return Response(request_detail(request.user, pk))


def _request_schema(serializer):
    return extend_schema_view(
        post=extend_schema(
            tags=[TAG],
            request=serializer,
            responses={200: s.RedemptionRequestDetailSerializer, **_ERR},
        )
    )


@_request_schema(s.RedemptionApproveSerializer)
class RedemptionApproveView(_RequestAction):
    permission_classes = BASE
    serializer_class = s.RedemptionApproveSerializer
    service = "approve"
    fields = ("approved_amount", "note", "decision_ref", "exception_reason", "exception_reference")


@_request_schema(s.RedemptionReasonSerializer)
class RedemptionReturnView(_RequestAction):
    permission_classes = BASE
    serializer_class = s.RedemptionReasonSerializer
    service = "return_for_correction"
    fields = ("reason",)


@_request_schema(s.RedemptionReasonSerializer)
class RedemptionRejectView(_RequestAction):
    permission_classes = BASE
    serializer_class = s.RedemptionReasonSerializer
    service = "reject"
    fields = ("reason",)


@_request_schema(s.RedemptionReasonSerializer)
class RedemptionCancelView(_RequestAction):
    permission_classes = BASE
    serializer_class = s.RedemptionReasonSerializer
    service = "cancel"
    fields = ("reason",)


@_request_schema(s.RedemptionReasonSerializer)
class RedemptionCloseView(_RequestAction):
    permission_classes = BASE
    serializer_class = s.RedemptionReasonSerializer
    service = "close"
    fields = ("reason",)


@_request_schema(s.RedemptionResubmitSerializer)
class RedemptionResubmitView(_RequestAction):
    permission_classes = BASE
    serializer_class = s.RedemptionResubmitSerializer
    service = "resubmit"
    fields = ("requested_amount", "product_category", "note", "prior_auth_ref", "prior_auth_date")


class RedemptionRecordExecutionView(GenericAPIView):
    permission_classes = BASE
    serializer_class = s.RedemptionRecordSerializer

    @extend_schema(
        tags=[TAG],
        request=s.RedemptionRecordSerializer,
        responses={201: s.RedemptionExecutionDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            ex = execution_services.record_execution(
                actor=request.user,
                request_id=pk,
                amount=d["amount"],
                execution_date=d["execution_date"],
                reference=d["reference"],
                evidence_note=d["evidence_note"],
            )
        except RedemptionNotFound:
            _forbidden_if_visible(request.user, operational.visible_requests, pk)
        return Response(execution_detail(request.user, ex.pk), status=http.HTTP_201_CREATED)


class RedemptionExecutionListView(GenericAPIView):
    permission_classes = BASE
    serializer_class = s.RedemptionExecutionSerializer

    def get_queryset(self):
        qs = operational.visible_executions(self.request.user)
        params = self.request.query_params
        status = params.get("status")
        if status:
            if status not in ExecutionStatus.values:
                raise FieldValidationError(fields={"status": ["Choose a valid status."]})
            qs = qs.filter(status=status)
        request_id = _number(params, "request")
        if request_id is not None:
            qs = qs.filter(request_id=request_id)
        return qs.order_by("-submitted_at", "-id")

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("status", str), OpenApiParameter("request", int)],
        responses={200: s.RedemptionExecutionSerializer(many=True), **_ERR},
    )
    def get(self, request):
        page = self.paginate_queryset(self.get_queryset())
        rows = [operational.execution_row(e, request.user) for e in page]
        return self.get_paginated_response(self.get_serializer(rows, many=True).data)


class RedemptionExecutionDetailView(APIView):
    permission_classes = BASE

    @extend_schema(tags=[TAG], responses={200: s.RedemptionExecutionDetailSerializer, **_ERR})
    def get(self, request, pk):
        return Response(execution_detail(request.user, pk))


class _ExecutionAction(GenericAPIView):
    permission_classes = BASE
    service = ""
    fields: tuple = ()

    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        try:
            getattr(execution_services, self.service)(
                actor=request.user,
                execution_id=pk,
                version=d["version"],
                **{f: d[f] for f in self.fields if f in d},
            )
        except RedemptionNotFound:
            _forbidden_if_visible(request.user, operational.visible_executions, pk)
        return Response(execution_detail(request.user, pk))


def _execution_schema(serializer):
    return extend_schema_view(
        post=extend_schema(
            tags=[TAG],
            request=serializer,
            responses={200: s.RedemptionExecutionDetailSerializer, **_ERR},
        )
    )


@_execution_schema(s.RedemptionVerifySerializer)
class RedemptionVerifyView(_ExecutionAction):
    permission_classes = BASE
    serializer_class = s.RedemptionVerifySerializer
    service = "verify_execution"
    fields = ("note", "decision_ref", "exception_reason", "exception_reference")


@_execution_schema(s.RedemptionExecutionReasonSerializer)
class RedemptionExecutionRejectView(_ExecutionAction):
    permission_classes = BASE
    serializer_class = s.RedemptionExecutionReasonSerializer
    service = "reject_execution"
    fields = ("reason", "exception_reason", "exception_reference")


@_execution_schema(s.RedemptionExecutionReasonSerializer)
class RedemptionVoidView(_ExecutionAction):
    permission_classes = BASE
    serializer_class = s.RedemptionExecutionReasonSerializer
    service = "void_execution"
    fields = ("reason", "exception_reason", "exception_reference")
