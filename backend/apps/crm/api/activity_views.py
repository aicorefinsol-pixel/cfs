"""Employee Activity (CFS Monitor), Admin only and read-only. Same access as the organisation-wide
monitoring endpoints: tasks.manage_all_tasks, then AggregateAccess (a viewer with Digital Marketing
access gets the generic "not available" answer). No role grant changes."""

from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer
from apps.tasks.api.monitoring_views import (
    OperationsMonitoringPermission,
    _choice_param,
    _int_param,
)

from .. import employee_activity as activity
from .. import employee_activity_export as export
from . import activity_serializers as s

TIMEZONE = "Asia/Kolkata"
_ERRORS = {400: ErrorSerializer, 401: ErrorSerializer, 403: ErrorSerializer}
_ONE_ERRORS = {**_ERRORS, 404: ErrorSerializer}
RANGE = [
    OpenApiParameter("date_from", OpenApiTypes.DATE, description="Business date (IST), inclusive."),
    OpenApiParameter(
        "date_to",
        OpenApiTypes.DATE,
        description="Business date (IST), inclusive. Both omitted: today. At most 93 days.",
    ),
]
PARTY = OpenApiParameter("party", OpenApiTypes.STR, enum=list(activity.PARTIES))
STATUS = OpenApiParameter("status", OpenApiTypes.STR, enum=list(activity.FOLLOW_UP_STATES))
SCOPE = OpenApiParameter(
    "scope",
    OpenApiTypes.STR,
    enum=list(activity.FOLLOW_UP_SCOPES),
    description="DUE_IN_RANGE (default) or OPEN_NOW: every open follow-up, whatever its due date.",
)
TAG = "employee activity"


def _date_param(request, name):
    raw = request.query_params.get(name)
    if not raw:
        return None
    try:
        value = parse_date(raw)
    except ValueError:
        value = None
    if value is None:
        raise FieldValidationError(fields={name: ["Use a real date as YYYY-MM-DD."]})
    return value


def _range(request, now):
    return activity.check_range(
        _date_param(request, "date_from"), _date_param(request, "date_to"), now
    )


def _follow_up_filters(request) -> dict:
    return {
        "status": _choice_param(request, "status", activity.FOLLOW_UP_STATES),
        "scope": _choice_param(request, "scope", activity.FOLLOW_UP_SCOPES)
        or activity.DUE_IN_RANGE,
    }


def _by_party(request, rows):
    party = _choice_param(request, "party", activity.PARTIES)
    return [r for r in rows if party is None or r["party"] == party]


@extend_schema(tags=[TAG])
class EmployeeActivityOverviewView(GenericAPIView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.ActivityOverviewSerializer
    pagination_class = None

    @extend_schema(
        operation_id="operations_employee_activity_overview",
        parameters=[
            *RANGE,
            OpenApiParameter("department", OpenApiTypes.INT),
            OpenApiParameter("employee", OpenApiTypes.INT),
        ],
        responses={200: s.ActivityOverviewSerializer, **_ERRORS},
        summary="Every RM's activity summary for a date range",
    )
    def get(self, request):
        now = timezone.now()
        first, last = _range(request, now)
        employees = activity.monitored_employees(
            _int_param(request, "department"), _int_param(request, "employee")
        )
        body = {
            "date_from": first,
            "date_to": last,
            "server_time": now,
            "timezone": TIMEZONE,
            "employees": [
                {
                    "employee": e,
                    "summary": activity.EmployeeActivity(e, first, last, now).summary(),
                }
                for e in employees
            ],
        }
        return Response(s.ActivityOverviewSerializer(body).data)


class _OneEmployeeView(GenericAPIView):
    """Shared by the per-employee views; each one still declares its own permission_classes."""

    permission_classes = [OperationsMonitoringPermission, AggregateAccess]

    def activity(self, request, pk) -> activity.EmployeeActivity:
        now = timezone.now()
        first, last = _range(request, now)
        found = activity.monitored_employees(employee_id=pk)
        if not found:
            raise Http404
        return activity.EmployeeActivity(found[0], first, last, now)

    def page(self, rows):
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


@extend_schema(tags=[TAG])
class EmployeeActivityDetailView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.EmployeeActivitySerializer
    pagination_class = None

    @extend_schema(
        parameters=RANGE,
        responses={200: s.EmployeeActivitySerializer, **_ONE_ERRORS},
        summary="One RM's activity summary and daily breakdown",
    )
    def get(self, request, pk):
        data = self.activity(request, pk)
        body = {
            "date_from": data.first,
            "date_to": data.last,
            "server_time": data.now,
            "timezone": TIMEZONE,
            "employee": data.employee,
            "summary": data.summary(),
            "insights": data.insights(request.user),
            "daily": data.daily(),
        }
        return Response(s.EmployeeActivitySerializer(body).data)


@extend_schema(tags=[TAG])
class EmployeeActivityCallsView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.ActivityCallSerializer

    @extend_schema(
        parameters=[*RANGE, PARTY],
        responses={200: s.ActivityCallSerializer(many=True), **_ONE_ERRORS},
        summary="One RM's lead and existing-client calls",
    )
    def get(self, request, pk):
        return self.page(_by_party(request, self.activity(request, pk).calls))


@extend_schema(tags=[TAG])
class EmployeeActivityMeetingsView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.ActivityMeetingSerializer

    @extend_schema(
        parameters=[*RANGE, PARTY],
        responses={200: s.ActivityMeetingSerializer(many=True), **_ONE_ERRORS},
        summary="One RM's meetings and meeting bookings",
    )
    def get(self, request, pk):
        return self.page(_by_party(request, self.activity(request, pk).meetings))


@extend_schema(tags=[TAG])
class EmployeeActivityFollowUpsView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.ActivityFollowUpSerializer

    @extend_schema(
        parameters=[*RANGE, STATUS, SCOPE],
        responses={200: s.ActivityFollowUpSerializer(many=True), **_ONE_ERRORS},
        summary="One RM's follow-ups by due date",
    )
    def get(self, request, pk):
        filters = _follow_up_filters(request)
        return self.page(self.activity(request, pk).follow_ups(**filters))


@extend_schema(tags=[TAG])
class EmployeeActivityPipelineView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.ActivityPipelineRowSerializer

    @extend_schema(
        parameters=RANGE,
        responses={200: s.ActivityPipelineRowSerializer(many=True), **_ONE_ERRORS},
        summary="One RM's open pipeline, and what was converted or closed in the range",
    )
    def get(self, request, pk):
        return self.page(self.activity(request, pk).pipeline)


@extend_schema(tags=[TAG])
class EmployeeActivityClientsView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.ActivityClientSerializer

    @extend_schema(
        parameters=RANGE,
        responses={200: s.ActivityClientSerializer(many=True), **_ONE_ERRORS},
        summary="The clients assigned to one RM now, with their review position",
    )
    def get(self, request, pk):
        return self.page(self.activity(request, pk).clients(request.user))


@extend_schema(tags=[TAG])
class EmployeeActivityReviewsView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = s.ActivityReviewSerializer

    @extend_schema(
        parameters=RANGE,
        responses={200: s.ActivityReviewSerializer(many=True), **_ONE_ERRORS},
        summary="One RM's portfolio reviews dated in the range",
    )
    def get(self, request, pk):
        return self.page(self.activity(request, pk).reviews)


@extend_schema(tags=[TAG])
class EmployeeActivityExportView(_OneEmployeeView):
    permission_classes = [OperationsMonitoringPermission, AggregateAccess]
    serializer_class = None
    pagination_class = None

    @extend_schema(
        parameters=[*RANGE, PARTY, STATUS, SCOPE],
        responses={
            200: OpenApiResponse(OpenApiTypes.BINARY, description="xlsx workbook"),
            **_ONE_ERRORS,
        },
        summary="One RM's activity as Excel (same filters as the screen, every row)",
    )
    def get(self, request, pk):
        filters = _follow_up_filters(request)
        data = self.activity(request, pk)
        body = export.write_xlsx(
            data,
            request.user,
            calls=_by_party(request, data.calls),
            meetings=_by_party(request, data.meetings),
            follow_ups=data.follow_ups(**filters),
        )
        response = HttpResponse(body, content_type=export.XLSX_CONTENT_TYPE)
        name = f"employee-activity-{data.employee.pk}-{data.first}-to-{data.last}.xlsx"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        return response
