"""Insurance Manager role-grant requests: /api/v1/users/role-grant-requests/ (maker-checker)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.serializers import ErrorSerializer

from .. import role_grants
from ..models import RoleGrantRequest
from .role_grant_serializers import (
    RoleGrantApproveSerializer,
    RoleGrantExecuteSerializer,
    RoleGrantRejectSerializer,
    RoleGrantRequestCreateSerializer,
    RoleGrantRequestSerializer,
)

_ERRORS = {400: ErrorSerializer, 401: ErrorSerializer, 403: ErrorSerializer}
_ACTION_ERRORS = {**_ERRORS, 404: ErrorSerializer, 409: ErrorSerializer}


@extend_schema(tags=["users"])
class RoleGrantRequestViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Request, decide and execute the grant of the Insurance Manager role (two-person rule).

    Authority is decided by the services (an Admin holding accounts.manage_users, re-read at each
    step), so a refusal is audited; the target of a request neither sees nor acts on it (404)."""

    permission_classes = [IsAuthenticated]
    lookup_value_regex = "[0-9]+"
    serializer_class = RoleGrantRequestSerializer
    queryset = RoleGrantRequest.objects.none()
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return RoleGrantRequest.objects.none()
        return role_grants.list_requests(
            actor=self.request.user, status=self.request.query_params.get("status") or None
        )

    def _detail(self, request, row_id, code=status.HTTP_200_OK):
        row = role_grants.get_request(actor=request.user, request_id=row_id)
        data = RoleGrantRequestSerializer(row, context={"request": request}).data
        return Response(data, status=code)

    @extend_schema(
        parameters=[
            OpenApiParameter("status", OpenApiTypes.STR, enum=list(RoleGrantRequest.Status.values))
        ],
        responses={200: RoleGrantRequestSerializer(many=True), **_ERRORS},
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(responses={200: RoleGrantRequestSerializer, 404: ErrorSerializer, **_ERRORS})
    def retrieve(self, request, *args, **kwargs):
        return self._detail(request, kwargs["pk"])

    @extend_schema(
        request=RoleGrantRequestCreateSerializer,
        responses={201: RoleGrantRequestSerializer, 409: ErrorSerializer, **_ERRORS},
    )
    def create(self, request):
        data = RoleGrantRequestCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        row = role_grants.create_request(
            actor=request.user,
            target_user_id=data.validated_data["user"],
            reason=data.validated_data["reason"],
        )
        return self._detail(request, row.pk, status.HTTP_201_CREATED)

    @extend_schema(
        request=RoleGrantApproveSerializer,
        responses={200: RoleGrantRequestSerializer, **_ACTION_ERRORS},
    )
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        data = RoleGrantApproveSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        role_grants.approve(actor=request.user, request_id=pk, note=data.validated_data["note"])
        return self._detail(request, pk)

    @extend_schema(
        request=RoleGrantRejectSerializer,
        responses={200: RoleGrantRequestSerializer, **_ACTION_ERRORS},
    )
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        data = RoleGrantRejectSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        role_grants.reject(actor=request.user, request_id=pk, reason=data.validated_data["reason"])
        return self._detail(request, pk)

    @extend_schema(
        request=RoleGrantExecuteSerializer,
        responses={200: RoleGrantRequestSerializer, **_ACTION_ERRORS},
    )
    @action(detail=True, methods=["post"])
    def execute(self, request, pk=None):
        RoleGrantExecuteSerializer(data=request.data).is_valid(raise_exception=True)
        role_grants.execute(actor=request.user, request_id=pk)
        return self._detail(request, pk)
