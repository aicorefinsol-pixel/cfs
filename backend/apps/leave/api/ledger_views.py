"""Leave Phase 3 ledger API: READ-ONLY. HR and Admin (the separately registered view_leave_balance
permission) see balances and the complete ledger with its audit detail; an employee sees only their
own entries, in a reduced form. There is no write endpoint: credits come only from a verified
entitlement, and the consumed-leave correction has no endpoint or screen until the Phase 4
consumption workflow exists. Nothing here grants any permission."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer
from apps.org.models import Employee

from .. import ledger_services as svc
from .. import perms, services
from ..errors import LeaveNotFound
from ..models import LeaveLedgerEntry
from . import ledger_serializers as ls
from .serializers import LeaveAuditEntrySerializer

TAG = "leave-ledger"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer}


class BalancePermission(BasePermission):
    """Read-only: the view_leave_balance permission (and nothing else) opens it."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and request.method in SAFE_METHODS
            and user.has_perm(perms.VIEW_BALANCE)
        )


def _int(params, name):
    value = params.get(name)
    if not value:
        return None
    if not value.isdigit():
        raise FieldValidationError(fields={name: ["Use the id."]})
    return int(value)


def _filters(params) -> dict:
    return {
        "employee_id": _int(params, "employee"),
        "leave_type_code": params.get("leave_type") or None,
        "year_start": services._date(params.get("year_start"), "year_start"),
    }


_PARAMS = [
    OpenApiParameter("employee", OpenApiTypes.INT),
    OpenApiParameter("leave_type", OpenApiTypes.STR),
    OpenApiParameter("year_start", OpenApiTypes.DATE),
]


@extend_schema(tags=[TAG])
class BalanceListView(GenericAPIView):
    permission_classes = [BalancePermission]
    pagination_class = None
    serializer_class = ls.BalanceSerializer

    @extend_schema(
        parameters=_PARAMS,
        responses={200: ls.BalanceSerializer(many=True), **_ERR},
        summary="Leave balances: credited, reserved, consumed and available per bucket",
    )
    def get(self, request):
        rows = svc.balance_rows(**_filters(request.query_params))
        body = [
            {
                **r,
                **{
                    k: str(r[k])
                    for k in ("credited", "reserved", "consumed", "expired", "available")
                },
            }
            for r in rows
        ]
        return Response(ls.BalanceSerializer(body, many=True).data)


@extend_schema(tags=[TAG])
class LedgerListView(GenericAPIView):
    permission_classes = [BalancePermission]
    pagination_class = None
    serializer_class = ls.LedgerEntrySerializer

    @extend_schema(
        parameters=[*_PARAMS, OpenApiParameter("entry_type", OpenApiTypes.STR)],
        responses={200: ls.LedgerEntrySerializer(many=True), **_ERR},
        summary="Ledger entries, newest first, with audit detail",
    )
    def get(self, request):
        rows = svc.history(
            **_filters(request.query_params),
            entry_type=request.query_params.get("entry_type") or None,
        )
        return Response(ls.LedgerEntrySerializer(rows, many=True).data)


@extend_schema(tags=[TAG])
class LedgerDetailView(GenericAPIView):
    permission_classes = [BalancePermission]
    pagination_class = None
    serializer_class = ls.LedgerEntrySerializer

    @extend_schema(
        responses={200: ls.LedgerEntrySerializer, **_ERR}, summary="One ledger entry with its audit"
    )
    def get(self, request, pk):
        row = (
            LeaveLedgerEntry.objects.select_related(
                "employee", "leave_type", "created_by", "verified_by", "policy_version"
            )
            .filter(pk=pk)
            .first()
        )
        if row is None:
            raise LeaveNotFound()
        data = dict(ls.LedgerEntrySerializer(row).data)
        data["audit"] = LeaveAuditEntrySerializer(
            services.audit_history(svc.LEDGER_ENTITY, pk), many=True
        ).data
        return Response(data)


@extend_schema(tags=[TAG])
class MyLedgerView(GenericAPIView):
    """The signed-in employee's OWN ledger history in reduced form (no reasons, evidence,
    administrators, digests). No permission is needed: nothing of anyone else is ever read."""

    permission_classes = [IsAuthenticated]
    pagination_class = None
    serializer_class = ls.MyLedgerEntrySerializer

    @extend_schema(
        responses={200: ls.MyLedgerEntrySerializer(many=True), **_ERR},
        summary="My own leave ledger history",
    )
    def get(self, request):
        employee = Employee.objects.filter(user=request.user).first()
        if employee is None:
            return Response([])
        return Response(ls.MyLedgerEntrySerializer(svc.my_history(employee.pk), many=True).data)
