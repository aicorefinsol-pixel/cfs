"""Employee Activity for every department: Admin only, read-only. Access is the CFS Monitor's own
(`tasks.manage_all_tasks`, then AggregateAccess), declared on every view. No grant changes."""

from django.http import Http404, HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.serializers import ErrorSerializer
from apps.crm.api.activity_views import (
    PARTY,
    RANGE,
    SCOPE,
    STATUS,
    TAG,
    TIMEZONE,
    _by_party,
    _follow_up_filters,
    _range,
)
from apps.tasks.api.monitoring_views import (
    OperationsMonitoringPermission,
    _choice_param,
    _int_param,
)

from .. import core, export, kra, people
from . import serializers as s

_ERRORS = {400: ErrorSerializer, 401: ErrorSerializer, 403: ErrorSerializer}
_ONE_ERRORS = {**_ERRORS, 404: ErrorSerializer}
ATTENTION = 6


@extend_schema(tags=[TAG])
class StaffOverviewView(GenericAPIView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.StaffOverviewSerializer
    pagination_class = None

    @extend_schema(
        operation_id="operations_employee_activity_all",
        parameters=[
            *RANGE,
            OpenApiParameter("department", OpenApiTypes.INT),
            OpenApiParameter("employee", OpenApiTypes.INT),
        ],
        responses={200: s.StaffOverviewSerializer, **_ERRORS},
        summary="Every active employee's activity, one line each",
    )
    def get(self, request):
        now = timezone.now()
        first, last = _range(request, now)
        rows = people.overview(
            first,
            last,
            now,
            department_id=_int_param(request, "department"),
            employee_id=_int_param(request, "employee"),
        )
        body = {
            "date_from": first,
            "date_to": last,
            "server_time": now,
            "timezone": TIMEZONE,
            "employees": rows,
        }
        return Response(s.StaffOverviewSerializer(body).data)


class _OneStaffView(GenericAPIView):
    """Shared by the per-employee views; each one still declares its own permission_classes."""

    permission_classes = [OperationsMonitoringPermission, AggregateAccess]

    def activity(self, request, pk) -> core.StaffActivity:
        now = timezone.now()
        first, last = _range(request, now)
        found = core.active_employees(employee_id=pk)
        if not found:
            raise Http404
        return people.activity_of(found[0], first, last, now)


@extend_schema(tags=[TAG])
class StaffDetailView(_OneStaffView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.StaffDetailSerializer
    pagination_class = None

    @extend_schema(
        operation_id="operations_employee_activity_all_detail",
        parameters=RANGE,
        responses={200: s.StaffDetailSerializer, **_ONE_ERRORS},
        summary="One employee: role, tabs, figures, daily breakdown and what needs attention",
    )
    def get(self, request, pk):
        data = self.activity(request, pk)
        body = {
            "date_from": data.first,
            "date_to": data.last,
            "server_time": data.now,
            "timezone": TIMEZONE,
            "employee": data.employee,
            "role": data.role,
            "role_label": data.role_label,
            "designation": data.employee.designation or "",
            "duties": data.duties,
            "pending": data.pending_counts,
            "kpis": data.kpis,
            "tabs": data.tabs,
            "daily": data.daily,
            "attention": data.pending[:ATTENTION],
            "data_notes": data.data_notes,
        }
        return Response(s.StaffDetailSerializer(body).data)


@extend_schema(tags=[TAG])
class StaffRecordsView(_OneStaffView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.StaffRecordSerializer

    @extend_schema(
        operation_id="operations_employee_activity_all_records",
        parameters=[
            *RANGE,
            OpenApiParameter("state", OpenApiTypes.STR, enum=list(core.STATES)),
            OpenApiParameter("page", OpenApiTypes.INT),
            OpenApiParameter("page_size", OpenApiTypes.INT),
        ],
        responses={200: s.StaffRecordsSerializer, **_ONE_ERRORS},
        summary="The rows of one table of the page, with its columns",
    )
    def get(self, request, pk, tab, view):
        state = _choice_param(request, "state", core.STATES)
        tabs = {t.key: t for t in self.activity(request, pk).tabs}
        views = {v.key: v for v in tabs[tab].views} if tab in tabs else {}
        if view not in views:
            raise Http404
        rows = views[view].rows()
        counts = {name: sum(r["state"] == name for r in rows) for name in core.STATES}
        page = self.paginate_queryset([r for r in rows if state is None or r["state"] == state])
        response = self.get_paginated_response(self.get_serializer(page, many=True).data)
        response.data["columns"] = [c.as_dict() for c in views[view].columns]
        response.data["states"] = {name: n for name, n in counts.items() if n}
        return response


@extend_schema(tags=[TAG])
class StaffKraView(_OneStaffView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.StaffKraSerializer
    pagination_class = None

    @extend_schema(
        operation_id="operations_employee_activity_all_kra",
        parameters=RANGE,
        responses={200: s.StaffKraSerializer, **_ONE_ERRORS},
        summary="One employee's KRA for the month of the To date",
    )
    def get(self, request, pk):
        return Response(
            s.StaffKraSerializer(kra.month_of(self.activity(request, pk), request.user)).data
        )


@extend_schema(tags=[TAG])
class StaffExportView(_OneStaffView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = None
    pagination_class = None

    @extend_schema(
        operation_id="operations_employee_activity_all_export",
        parameters=[*RANGE, PARTY, STATUS, SCOPE],
        responses={
            200: OpenApiResponse(OpenApiTypes.BINARY, description="xlsx workbook"),
            **_ONE_ERRORS,
        },
        summary="One employee's activity as Excel (party, status, scope: RM filters)",
    )
    def get(self, request, pk):
        filters = _follow_up_filters(request)
        data = self.activity(request, pk)
        response = HttpResponse(
            export.write_xlsx(
                data,
                request.user,
                by_party=lambda rows: _by_party(request, rows),
                filters=filters,
                party=request.query_params.get("party"),
            ),
            content_type=export.XLSX_CONTENT_TYPE,
        )
        response["Content-Disposition"] = f'attachment; filename="{export.filename(data)}"'
        return response
