"""Leave Phase 2 entitlement API. HR (enter permission) prepares entitlements, a different Admin
(verify permission) verifies or rejects them, and any employee reads their OWN verified summary.
Reads need any entitlement permission, each write its own; the services re-check. There are no
balance, ledger or leave-request endpoints."""

from django.contrib.auth import get_user_model
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status as http
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer

from .. import entitlement_services as svc
from .. import entitlements as ent
from .. import perms, services
from ..errors import LeaveNotFound
from ..models import LeaveEntitlement
from . import entitlement_serializers as es
from .serializers import LeaveAuditEntrySerializer, LeaveReasonInputSerializer

TAG = "leave-entitlements"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
LIST_LIMIT = 500


class EntitlementPermission(BasePermission):
    """Safe methods: any entitlement permission; anything else: view.write_perm."""

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if request.method in SAFE_METHODS:
            return any(user.has_perm(p) for p in perms.ENTITLEMENT_READERS)
        return user.has_perm(view.write_perm)


class _EntitlementView(GenericAPIView):
    permission_classes = [EntitlementPermission]
    pagination_class = None
    write_perm = perms.ENTER_ENTITLEMENT


def _queryset():
    return LeaveEntitlement.objects.select_related(
        "employee", "leave_type", "policy_version", "created_by", "decided_by"
    )


def _row(pk) -> LeaveEntitlement:
    row = _queryset().filter(pk=pk).first()
    if row is None:
        raise LeaveNotFound()
    return row


def _context(request, rows, *, with_warnings=False) -> dict:
    ids = [r.id for r in rows]
    superseded = set(
        LeaveEntitlement.objects.filter(supersedes_id__in=ids, status="VERIFIED").values_list(
            "supersedes_id", flat=True
        )
    )
    user_ids = {int(i) for r in rows for i in r.editor_ids}
    names = {
        u.pk: (u.get_full_name() or u.email)
        for u in get_user_model().objects.filter(pk__in=user_ids)
    }
    warnings = {}
    if with_warnings:
        for r in rows:
            warnings[r.id] = svc.change_warnings(
                r.leave_type_id, r.policy_version, r.effective_from, r.year_end
            )
    return {
        "request": request,
        "superseded_ids": superseded,
        "user_names": names,
        "warnings": warnings,
    }


def _one(request, pk) -> dict:
    row = _row(pk)
    return es.EntitlementSerializer(row, context=_context(request, [row], with_warnings=True)).data


def _day(value, name):
    return services._date(value, name)


@extend_schema(tags=[TAG])
class EntitlementListView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("employee", OpenApiTypes.INT),
            OpenApiParameter("leave_type", OpenApiTypes.STR),
            OpenApiParameter("year_start", OpenApiTypes.DATE),
            OpenApiParameter("status", OpenApiTypes.STR),
            OpenApiParameter("awaiting", OpenApiTypes.BOOL),
        ],
        responses={200: es.EntitlementSerializer(many=True), **_ERR},
        summary="Employee entitlements, newest first (HR and Admin)",
    )
    def get(self, request):
        rows = _queryset()
        params = request.query_params
        if params.get("employee"):
            if not params["employee"].isdigit():
                raise FieldValidationError(fields={"employee": ["Use the employee id."]})
            rows = rows.filter(employee_id=int(params["employee"]))
        if params.get("leave_type"):
            rows = rows.filter(leave_type__code=params["leave_type"])
        if params.get("year_start"):
            rows = rows.filter(year_start=_day(params["year_start"], "year_start"))
        if params.get("status"):
            rows = rows.filter(status=params["status"])
        if params.get("awaiting") in ("1", "true", "True"):
            rows = rows.filter(status="DRAFT")
        rows = list(rows.order_by("-id")[:LIST_LIMIT])
        return Response(
            es.EntitlementSerializer(many=True, instance=rows, context=_context(request, rows)).data
        )

    @extend_schema(
        request=es.EntitlementCreateSerializer,
        responses={201: es.EntitlementSerializer, **_ERR},
        summary="Enter an entitlement (a DRAFT awaiting independent verification)",
    )
    def post(self, request):
        ser = es.EntitlementCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        row = svc.create_entitlement(
            actor=request.user,
            employee_id=data["employee"],
            leave_type_code=data["leave_type"],
            year_start=data["year_start"],
            days=data.get("days"),
            reason=data.get("reason", ""),
            evidence=data.get("evidence", ""),
        )
        return Response(_one(request, row.pk), status=http.HTTP_201_CREATED)


@extend_schema(tags=[TAG])
class EntitlementDetailView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementSerializer

    @extend_schema(responses={200: es.EntitlementSerializer, **_ERR}, summary="One entitlement")
    def get(self, request, pk):
        return Response(_one(request, pk))

    @extend_schema(
        request=es.EntitlementUpdateSerializer,
        responses={200: es.EntitlementSerializer, **_ERR},
        summary="Edit a DRAFT entitlement (annual and monthly values cannot be changed)",
    )
    def patch(self, request, pk):
        ser = es.EntitlementUpdateSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        changes = {k: v for k, v in ser.validated_data.items()}
        row = svc.update_draft_entitlement(actor=request.user, entitlement_id=pk, **changes)
        return Response(_one(request, row.pk))

    @extend_schema(
        request=LeaveReasonInputSerializer,
        responses={204: None, **_ERR},
        summary="Discard a DRAFT entitlement (reason required)",
    )
    def delete(self, request, pk):
        ser = LeaveReasonInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.discard_draft_entitlement(
            actor=request.user, entitlement_id=pk, reason=ser.validated_data["reason"]
        )
        return Response(status=http.HTTP_204_NO_CONTENT)


@extend_schema(tags=[TAG])
class EntitlementVerifyView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementSerializer
    write_perm = perms.VERIFY_ENTITLEMENT

    @extend_schema(
        request=es.EntitlementVerifySerializer,
        responses={200: es.EntitlementSerializer, **_ERR},
        summary="Verify a DRAFT entitlement (a different user than who prepared or edited it)",
    )
    def post(self, request, pk):
        ser = es.EntitlementVerifySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.verify_entitlement(
            actor=request.user,
            entitlement_id=pk,
            digest=ser.validated_data["digest"],
            note=ser.validated_data.get("note", ""),
        )
        return Response(_one(request, pk))


@extend_schema(tags=[TAG])
class EntitlementRejectView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementSerializer
    write_perm = perms.VERIFY_ENTITLEMENT

    @extend_schema(
        request=es.EntitlementRejectSerializer,
        responses={200: es.EntitlementSerializer, **_ERR},
        summary="Reject a DRAFT entitlement; an earlier verified one stays current",
    )
    def post(self, request, pk):
        ser = es.EntitlementRejectSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        svc.reject_entitlement(
            actor=request.user,
            entitlement_id=pk,
            reason=ser.validated_data["reason"],
            digest=ser.validated_data.get("digest") or None,
        )
        return Response(_one(request, pk))


@extend_schema(tags=[TAG])
class EntitlementCorrectView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementSerializer

    @extend_schema(
        request=es.EntitlementCorrectSerializer,
        responses={201: es.EntitlementSerializer, **_ERR},
        summary="Start a correction of the CURRENT verified entitlement (a new draft)",
    )
    def post(self, request, pk):
        ser = es.EntitlementCorrectSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        row = svc.start_correction(
            actor=request.user,
            entitlement_id=pk,
            days=data.get("days"),
            reason=data["reason"],
            evidence=data["evidence"],
            effective_from=data.get("effective_from"),
        )
        return Response(_one(request, row.pk), status=http.HTTP_201_CREATED)


@extend_schema(tags=[TAG])
class EntitlementRevokeView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementSerializer

    @extend_schema(
        request=es.EntitlementRevokeSerializer,
        responses={201: es.EntitlementSerializer, **_ERR},
        summary="Start a revocation of the CURRENT verified entitlement (a new draft)",
    )
    def post(self, request, pk):
        ser = es.EntitlementRevokeSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        row = svc.start_revocation(
            actor=request.user,
            entitlement_id=pk,
            reason=ser.validated_data["reason"],
            evidence=ser.validated_data["evidence"],
        )
        return Response(_one(request, row.pk), status=http.HTTP_201_CREATED)


@extend_schema(tags=[TAG])
class EntitlementHistoryView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = LeaveAuditEntrySerializer

    @extend_schema(
        responses={200: LeaveAuditEntrySerializer(many=True), **_ERR},
        summary="Audit history of an entitlement, newest first",
    )
    def get(self, request, pk):
        _row(pk)
        return Response(LeaveAuditEntrySerializer(svc.history(pk), many=True).data)


@extend_schema(tags=[TAG])
class EntitlementPreviewView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementPreviewSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("employee", OpenApiTypes.INT, required=True),
            OpenApiParameter("leave_type", OpenApiTypes.STR, required=True),
            OpenApiParameter("year_start", OpenApiTypes.DATE, required=True),
            OpenApiParameter("effective_from", OpenApiTypes.DATE),
        ],
        responses={200: es.EntitlementPreviewSerializer, **_ERR},
        summary="Preview an entitlement (method, policy amount, warnings); writes nothing",
    )
    def get(self, request):
        params = request.query_params
        if not params.get("employee") or not params["employee"].isdigit():
            raise FieldValidationError(fields={"employee": ["Choose an employee."]})
        with svc._rules():
            plan = svc.plan_entitlement(
                int(params["employee"]),
                params.get("leave_type", ""),
                params.get("year_start"),
                effective_from=_day(params.get("effective_from"), "effective_from"),
            )
        current = svc.current_entitlement(plan.employee.pk, plan.leave_type.pk, plan.year_start)
        draft = (
            LeaveEntitlement.objects.filter(
                employee=plan.employee,
                leave_type=plan.leave_type,
                year_start=plan.year_start,
                status="DRAFT",
            )
            .values_list("pk", flat=True)
            .first()
        )
        body = {
            "employee": plan.employee.pk,
            "employee_name": plan.employee.full_name,
            "leave_type": plan.leave_type.code,
            "year_start": plan.year_start,
            "year_end": plan.year_end,
            "joining_date": plan.employee.date_of_joining,
            "earliest_effective_from": plan.earliest,
            "effective_from": plan.effective_from,
            "method": plan.method,
            "derived_days": str(plan.derived_days) if plan.derived_days is not None else None,
            "days_entered_by_hr": plan.method == ent.MANUAL_VERIFIED,
            "reason_and_evidence_required": plan.method == ent.MANUAL_VERIFIED,
            "policy_version": plan.policy_row.version,
            "policy_digest": plan.policy_row.params_digest,
            "warnings": plan.warnings,
            "current_entitlement": current.pk if current else None,
            "draft_entitlement": draft,
        }
        return Response(es.EntitlementPreviewSerializer(body).data)


@extend_schema(tags=[TAG])
class EntitlementEmployeesView(_EntitlementView):
    permission_classes = [EntitlementPermission]  # reads / writes: see write_perm
    serializer_class = es.EntitlementEmployeeSerializer

    @extend_schema(
        parameters=[OpenApiParameter("q", OpenApiTypes.STR)],
        responses={200: es.EntitlementEmployeeSerializer(many=True), **_ERR},
        summary="Active employees an entitlement may be entered for (and what blocks them)",
    )
    def get(self, request):
        rows = svc.employee_choices(request.query_params.get("q", ""))
        body = [
            {
                "id": e.pk,
                "full_name": e.full_name,
                "employee_code": e.employee_code,
                "department": e.department.name,
                "date_of_joining": e.date_of_joining,
                "blocked_reason": (
                    "The official date of joining is not recorded."
                    if e.date_of_joining is None
                    else ""
                ),
                "is_you": e.user_id is not None and e.user_id == request.user.pk,
            }
            for e in rows
        ]
        return Response(es.EntitlementEmployeeSerializer(body, many=True).data)


@extend_schema(tags=[TAG])
class MyEntitlementView(GenericAPIView):
    """The signed-in employee's OWN verified entitlement. No permission is needed: nothing but the
    caller's own employee record is ever read, and nothing unverified is shown."""

    permission_classes = [IsAuthenticated]
    pagination_class = None
    serializer_class = es.MyEntitlementSerializer

    @extend_schema(
        responses={200: es.MyEntitlementSerializer, **_ERR},
        summary="My verified leave entitlement for the current leave year",
    )
    def get(self, request):
        summary = svc.my_summary(request.user)
        summary["entitlements"] = [
            {
                **item,
                "days": str(item["days"]),
                "credited": str(item["credited"]),
                "reserved": str(item["reserved"]),
                "consumed": str(item["consumed"]),
                "available": str(item["available"]),
                "accrued_to_date": None
                if item["accrued_to_date"] is None
                else str(item["accrued_to_date"]),
            }
            for item in summary["entitlements"]
        ]
        return Response(es.MyEntitlementSerializer(summary).data)
