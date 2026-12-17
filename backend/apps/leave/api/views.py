"""Leave Management Phase 1 configuration API (policies, leave years, effective-date preview,
audit history). Reads need any leave-configuration permission, each write its own narrow one; the
services re-check. There are no employee request, balance or approval endpoints in this phase."""

from datetime import date

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status as http
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import SAFE_METHODS, BasePermission
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer

from .. import perms, policy, services
from ..errors import LeaveNotFound
from ..models import LeavePolicyVersion, LeaveType, LeaveYearConfig
from . import serializers as s

TAG = "leave"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}


class LeaveConfigPermission(BasePermission):
    """Safe methods: any leave-configuration permission; anything else: view.write_perm."""

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if request.method in SAFE_METHODS:
            return any(user.has_perm(p) for p in perms.READERS)
        return user.has_perm(view.write_perm)


class _LeaveView(GenericAPIView):
    permission_classes = [LeaveConfigPermission]
    pagination_class = None
    write_perm = perms.CONFIGURE_POLICY


def _policy(pk) -> LeavePolicyVersion:
    row = (
        LeavePolicyVersion.objects.select_related(
            "leave_type", "created_by", "activated_by", "ended_by", "retired_by"
        )
        .filter(pk=pk)
        .first()
    )
    if row is None:
        raise LeaveNotFound()
    return row


def _policy_data(request, pk):
    return s.LeavePolicyVersionSerializer(_policy(pk), context={"request": request}).data


def _year(pk) -> LeaveYearConfig:
    row = (
        LeaveYearConfig.objects.select_related(
            "created_by", "activated_by", "ended_by", "retired_by"
        )
        .filter(pk=pk)
        .first()
    )
    if row is None:
        raise LeaveNotFound()
    return row


def _values(validated: dict, allowed) -> dict:
    return {name: validated[name] for name in allowed if name in validated}


def _day_param(request, name="date") -> date:
    raw = request.query_params.get(name)
    try:
        return date.fromisoformat(raw) if raw else timezone.localdate()
    except ValueError:
        raise FieldValidationError(fields={name: ["Use a date as YYYY-MM-DD."]}) from None


def _resolution_body(result) -> dict:
    return {"state": result.state, "message": result.message, "version": result.version}


@extend_schema(tags=[TAG])
class LeaveTypeListView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveTypeSerializer

    @extend_schema(
        responses={200: s.LeaveTypeSerializer(many=True), **_ERR},
        summary="Leave types (CL, SL, EL, LWP)",
    )
    def get(self, request):
        return Response(s.LeaveTypeSerializer(LeaveType.objects.all(), many=True).data)


@extend_schema(tags=[TAG])
class LeavePolicyListView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeavePolicyVersionSerializer
    write_perm = perms.CONFIGURE_POLICY

    @extend_schema(
        parameters=[
            OpenApiParameter("leave_type", OpenApiTypes.STR),
            OpenApiParameter("status", OpenApiTypes.STR),
        ],
        responses={200: s.LeavePolicyVersionSerializer(many=True), **_ERR},
        summary="Leave policy versions, newest first (version history)",
    )
    def get(self, request):
        rows = LeavePolicyVersion.objects.select_related(
            "leave_type", "created_by", "activated_by", "ended_by", "retired_by"
        )
        code = request.query_params.get("leave_type")
        if code:
            rows = rows.filter(leave_type__code=code)
        wanted = request.query_params.get("status")
        if wanted:
            rows = rows.filter(status=wanted)
        rows = rows.order_by("leave_type__sort_order", "-version")
        body = s.LeavePolicyVersionSerializer(rows, many=True, context={"request": request})
        return Response(body.data)

    @extend_schema(
        request=s.LeavePolicyDraftInputSerializer,
        responses={201: s.LeavePolicyVersionSerializer, **_ERR},
        summary="Prepare a DRAFT policy version (nothing is defaulted)",
    )
    def post(self, request):
        ser = s.LeavePolicyDraftInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        code = data.get("leave_type")
        if not code:
            raise FieldValidationError(fields={"leave_type": ["Choose the leave type."]})
        row = services.create_draft_policy(
            actor=request.user,
            leave_type_code=code,
            values=_values(data, s.POLICY_VALUE_FIELDS),
            effective_from=data.get("effective_from"),
            effective_to=data.get("effective_to"),
            note=data.get("note", ""),
        )
        return Response(_policy_data(request, row.pk), status=http.HTTP_201_CREATED)


@extend_schema(tags=[TAG])
class LeavePolicyDetailView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeavePolicyVersionSerializer
    write_perm = perms.CONFIGURE_POLICY

    @extend_schema(
        responses={200: s.LeavePolicyVersionSerializer, **_ERR}, summary="One policy version"
    )
    def get(self, request, pk):
        return Response(_policy_data(request, pk))

    @extend_schema(
        request=s.LeavePolicyDraftInputSerializer,
        responses={200: s.LeavePolicyVersionSerializer, **_ERR},
        summary="Edit a DRAFT policy version (an active version never changes)",
    )
    def patch(self, request, pk):
        if "leave_type" in request.data:  # never silently ignored: the type of a version is fixed
            raise FieldValidationError(
                fields={
                    "leave_type": [
                        "The leave type of a policy version cannot be changed; prepare a new "
                        "draft for "
                        "the other leave type."
                    ]
                }
            )
        ser = s.LeavePolicyDraftInputSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        changes = {}
        for name in ("effective_from", "effective_to"):
            if name in data:
                changes[name] = data[name]
        row = services.update_draft_policy(
            actor=request.user,
            policy_id=pk,
            values=_values(data, s.POLICY_VALUE_FIELDS),
            note=data.get("note"),
            **changes,
        )
        return Response(_policy_data(request, row.pk))

    @extend_schema(
        request=s.LeaveReasonInputSerializer,
        responses={204: None, **_ERR},
        summary="Discard a DRAFT policy version (reason required)",
    )
    def delete(self, request, pk):
        ser = s.LeaveReasonInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.delete_draft_policy(
            actor=request.user, policy_id=pk, reason=ser.validated_data["reason"]
        )
        return Response(status=http.HTTP_204_NO_CONTENT)


@extend_schema(tags=[TAG])
class LeavePolicyActivateView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeavePolicyVersionSerializer
    write_perm = perms.ACTIVATE_POLICY

    @extend_schema(
        request=s.LeaveReasonInputSerializer,
        responses={200: s.LeavePolicyVersionSerializer, **_ERR},
        summary="Activate a DRAFT: refused while required values are missing",
    )
    def post(self, request, pk):
        ser = s.LeaveReasonInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.activate_policy(
            actor=request.user, policy_id=pk, reason=ser.validated_data["reason"]
        )
        return Response(_policy_data(request, pk))


@extend_schema(tags=[TAG])
class LeavePolicyEndDateView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeavePolicyVersionSerializer
    write_perm = perms.ACTIVATE_POLICY

    @extend_schema(
        request=s.LeaveEndDateInputSerializer,
        responses={200: s.LeavePolicyVersionSerializer, **_ERR},
        summary="End-date an ACTIVE policy version once",
    )
    def post(self, request, pk):
        ser = s.LeaveEndDateInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.end_date_policy(actor=request.user, policy_id=pk, **ser.validated_data)
        return Response(_policy_data(request, pk))


@extend_schema(tags=[TAG])
class LeavePolicyRetireView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeavePolicyVersionSerializer
    write_perm = perms.ACTIVATE_POLICY

    @extend_schema(
        request=s.LeaveReasonInputSerializer,
        responses={200: s.LeavePolicyVersionSerializer, **_ERR},
        summary="Retire an ACTIVE policy version (reason required)",
    )
    def post(self, request, pk):
        ser = s.LeaveReasonInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.retire_policy(
            actor=request.user, policy_id=pk, reason=ser.validated_data["reason"]
        )
        return Response(_policy_data(request, pk))


@extend_schema(tags=[TAG])
class LeavePolicyResolveView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeavePolicyResolutionSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("leave_type", OpenApiTypes.STR, required=True),
            OpenApiParameter("date", OpenApiTypes.DATE),
        ],
        responses={200: s.LeavePolicyResolutionSerializer, **_ERR},
        summary="Which ACTIVE policy version applies on a date (or why none does)",
    )
    def get(self, request):
        code = request.query_params.get("leave_type")
        if not code:
            raise FieldValidationError(fields={"leave_type": ["Choose the leave type."]})
        result = services.resolve_policy(code, _day_param(request))
        body = _resolution_body(result)
        if result.version is not None:
            body["version"] = _policy(result.version.pk)
        return Response(s.LeavePolicyResolutionSerializer(body, context={"request": request}).data)


@extend_schema(tags=[TAG])
class LeavePolicyHistoryView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveAuditEntrySerializer

    @extend_schema(
        responses={200: s.LeaveAuditEntrySerializer(many=True), **_ERR},
        summary="Audit history of a policy version, newest first",
    )
    def get(self, request, pk):
        return Response(
            s.LeaveAuditEntrySerializer(
                services.audit_history(services.POLICY_ENTITY, pk), many=True
            ).data
        )


@extend_schema(tags=[TAG])
class LeaveYearListView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveYearConfigSerializer
    write_perm = perms.CONFIGURE_YEAR

    @extend_schema(
        responses={200: s.LeaveYearConfigSerializer(many=True), **_ERR},
        summary="Leave-year configurations, newest first",
    )
    def get(self, request):
        rows = LeaveYearConfig.objects.select_related(
            "created_by", "activated_by", "ended_by", "retired_by"
        ).order_by("-version")
        return Response(s.LeaveYearConfigSerializer(rows, many=True).data)

    @extend_schema(
        request=s.LeaveYearDraftInputSerializer,
        responses={201: s.LeaveYearConfigSerializer, **_ERR},
        summary="Prepare a DRAFT leave-year configuration",
    )
    def post(self, request):
        ser = s.LeaveYearDraftInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        row = services.create_draft_year(
            actor=request.user,
            values=_values(data, policy.YEAR_CONFIG_FIELDS),
            effective_from=data.get("effective_from"),
            effective_to=data.get("effective_to"),
            note=data.get("note", ""),
        )
        return Response(
            s.LeaveYearConfigSerializer(_year(row.pk)).data, status=http.HTTP_201_CREATED
        )


@extend_schema(tags=[TAG])
class LeaveYearDetailView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveYearConfigSerializer
    write_perm = perms.CONFIGURE_YEAR

    @extend_schema(
        responses={200: s.LeaveYearConfigSerializer, **_ERR}, summary="One leave-year configuration"
    )
    def get(self, request, pk):
        return Response(s.LeaveYearConfigSerializer(_year(pk)).data)

    @extend_schema(
        request=s.LeaveYearDraftInputSerializer,
        responses={200: s.LeaveYearConfigSerializer, **_ERR},
        summary="Edit a DRAFT leave-year configuration",
    )
    def patch(self, request, pk):
        ser = s.LeaveYearDraftInputSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        changes = {name: data[name] for name in ("effective_from", "effective_to") if name in data}
        row = services.update_draft_year(
            actor=request.user,
            year_id=pk,
            values=_values(data, policy.YEAR_CONFIG_FIELDS),
            note=data.get("note"),
            **changes,
        )
        return Response(s.LeaveYearConfigSerializer(_year(row.pk)).data)

    @extend_schema(
        request=s.LeaveReasonInputSerializer,
        responses={204: None, **_ERR},
        summary="Discard a DRAFT leave-year configuration (reason required)",
    )
    def delete(self, request, pk):
        ser = s.LeaveReasonInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.delete_draft_year(
            actor=request.user, year_id=pk, reason=ser.validated_data["reason"]
        )
        return Response(status=http.HTTP_204_NO_CONTENT)


@extend_schema(tags=[TAG])
class LeaveYearActivateView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveYearConfigSerializer
    write_perm = perms.ACTIVATE_YEAR

    @extend_schema(
        request=s.LeaveReasonInputSerializer,
        responses={200: s.LeaveYearConfigSerializer, **_ERR},
        summary="Activate a DRAFT leave year; no balance is touched",
    )
    def post(self, request, pk):
        ser = s.LeaveReasonInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.activate_year(actor=request.user, year_id=pk, reason=ser.validated_data["reason"])
        return Response(s.LeaveYearConfigSerializer(_year(pk)).data)


@extend_schema(tags=[TAG])
class LeaveYearEndDateView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveYearConfigSerializer
    write_perm = perms.ACTIVATE_YEAR

    @extend_schema(
        request=s.LeaveEndDateInputSerializer,
        responses={200: s.LeaveYearConfigSerializer, **_ERR},
        summary="End-date an ACTIVE leave-year configuration once",
    )
    def post(self, request, pk):
        ser = s.LeaveEndDateInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.end_date_year(actor=request.user, year_id=pk, **ser.validated_data)
        return Response(s.LeaveYearConfigSerializer(_year(pk)).data)


@extend_schema(tags=[TAG])
class LeaveYearRetireView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveYearConfigSerializer
    write_perm = perms.ACTIVATE_YEAR

    @extend_schema(
        request=s.LeaveReasonInputSerializer,
        responses={200: s.LeaveYearConfigSerializer, **_ERR},
        summary="Retire an ACTIVE leave-year configuration (reason required)",
    )
    def post(self, request, pk):
        ser = s.LeaveReasonInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.retire_year(actor=request.user, year_id=pk, reason=ser.validated_data["reason"])
        return Response(s.LeaveYearConfigSerializer(_year(pk)).data)


@extend_schema(tags=[TAG])
class LeaveYearResolveView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveYearResolutionSerializer

    @extend_schema(
        parameters=[OpenApiParameter("date", OpenApiTypes.DATE)],
        responses={200: s.LeaveYearResolutionSerializer, **_ERR},
        summary="Which ACTIVE leave-year configuration applies on a date",
    )
    def get(self, request):
        result = services.resolve_year(_day_param(request))
        body = _resolution_body(result)
        if result.version is not None:
            body["version"] = _year(result.version.pk)
        return Response(s.LeaveYearResolutionSerializer(body).data)


@extend_schema(tags=[TAG])
class LeaveYearHistoryView(_LeaveView):
    permission_classes = [LeaveConfigPermission]  # reads / writes: see write_perm
    serializer_class = s.LeaveAuditEntrySerializer

    @extend_schema(
        responses={200: s.LeaveAuditEntrySerializer(many=True), **_ERR},
        summary="Audit history of a leave-year configuration, newest first",
    )
    def get(self, request, pk):
        return Response(
            s.LeaveAuditEntrySerializer(
                services.audit_history(services.YEAR_ENTITY, pk), many=True
            ).data
        )
