"""Daily Progress API (Nov 2026). Read model: apps/performance/daily_progress.py.

- GET  /performance/daily/access/                   what the caller may open (own day / others)
- GET  /performance/daily/me/?date=YYYY-MM-DD       my own day (default today, IST)
- PUT  /performance/daily/me/remarks/               {date, kpi, remark, version?}: my remark
- GET  /performance/daily/employees/?date=          summary of the employees I may read
- GET  /performance/daily/employees/{id}/?date=     one employee's day, in the same scope

Scope mirrors the monthly KRA: /me is always the caller's own linked employee record and nobody
else's; the other two are for the KRA readers (perms.REVIEW_READERS: HR, Admin, Boss) within
org.visible_employees - other roles get 403, a person outside the scope answers 404. Nothing
here writes a task, a target, a leave record or a monthly KRA result.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import roles
from apps.clients.confidentiality import AggregateAccess
from apps.core.errors import FieldValidationError
from apps.core.timeutils import now_ist

from .. import daily_progress as daily
from .. import perms

TAG = "performance-daily"
DATE = OpenApiParameter(
    "date", OpenApiTypes.DATE, required=False, description="Business date (default: today, IST)."
)
DEPARTMENT = OpenApiParameter(
    "department", OpenApiTypes.INT, required=False, description="Narrow to one department id."
)


class DailyReaderPermission(BasePermission):
    """The KRA readers only (HR, Admin, Boss): the same people the monthly KRA lists serve."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and any(user.has_perm(code) for code in perms.REVIEW_READERS)
        )


def _day(request):
    raw = request.query_params.get("date")
    if not raw:
        return now_ist().date()
    try:
        return serializers.DateField().to_internal_value(raw)
    except serializers.ValidationError as error:
        raise FieldValidationError(fields={"date": ["Use a date YYYY-MM-DD."]}) from error


class RemarkInputSerializer(serializers.Serializer):
    date = serializers.DateField()
    kpi = serializers.IntegerField(min_value=1)
    remark = serializers.CharField(max_length=2000, allow_blank=True, trim_whitespace=True)
    version = serializers.IntegerField(required=False, allow_null=True, min_value=0)


class RemarkSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    business_date = serializers.DateField()
    kpi = serializers.IntegerField(source="kpi_id")
    remark = serializers.CharField()
    version = serializers.IntegerField()
    updated_at = serializers.DateTimeField()


@extend_schema(tags=[TAG])
class DailyAccessView(APIView):
    permission_classes = [IsAuthenticated]  # reports only what the caller may open

    @extend_schema(
        responses={200: OpenApiTypes.OBJECT},
        summary="What I may open in Daily Progress (my own day, other employees)",
    )
    def get(self, request):
        return Response(daily.access(request.user))


@extend_schema(tags=[TAG])
class DigitalMarketingSelfPermission(BasePermission):
    """Only Digital Marketing users may use the restricted personal summary."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and user.groups.filter(name=roles.DIGITAL_MARKETING_EXECUTIVE).exists()
        )


class MyDailySummaryView(APIView):
    """Safe self-only aggregate for Digital Marketing users."""

    permission_classes = [DigitalMarketingSelfPermission]

    @extend_schema(
        parameters=[DATE],
        responses={200: OpenApiTypes.OBJECT},
        summary="My own task counts and daily responsibility-task credits only",
    )
    def get(self, request):
        return Response(daily.self_summary(request.user, _day(request)))


@extend_schema(tags=[TAG])
class MyDailyProgressView(APIView):
    permission_classes = [IsAuthenticated, AggregateAccess]  # own linked employee record only

    @extend_schema(
        parameters=[DATE],
        responses={200: OpenApiTypes.OBJECT},
        summary="My day and month-to-date progress against my monthly KRA targets",
    )
    def get(self, request):
        return Response(daily.own_view(request.user, _day(request)))


@extend_schema(tags=[TAG])
class MyDailyRemarkView(APIView):
    permission_classes = [IsAuthenticated, AggregateAccess]  # own linked employee record only

    @extend_schema(
        request=RemarkInputSerializer,
        responses={200: RemarkSerializer},
        summary="Save my remark on one KPI line of a date",
    )
    def put(self, request):
        data = RemarkInputSerializer(data=request.data)
        if not data.is_valid():
            raise FieldValidationError(fields=data.errors)
        employee = daily.own_employee_record(request.user)
        if employee is None:
            raise daily.NotInDailyProgress()
        values = data.validated_data
        saved = daily.save_remark(
            actor=request.user,
            employee=employee,
            day=values["date"],
            kpi_id=values["kpi"],
            remark=values["remark"],
            version=values.get("version"),
        )
        return Response(RemarkSerializer(saved).data)


@extend_schema(tags=[TAG])
class TeamDailyProgressView(APIView):
    # scope: daily_progress.read_scope
    permission_classes = [DailyReaderPermission, AggregateAccess]

    @extend_schema(
        parameters=[DATE, DEPARTMENT],
        responses={200: OpenApiTypes.OBJECT},
        operation_id="performance_daily_employees_summary",
        summary="Daily progress summary of the employees I may read",
    )
    def get(self, request):
        raw = request.query_params.get("department")
        department = int(raw) if raw and raw.isdigit() else None
        return Response(daily.team_view(request.user, _day(request), department_id=department))


@extend_schema(tags=[TAG])
class EmployeeDailyProgressView(APIView):
    # scope: daily_progress.read_scope
    permission_classes = [DailyReaderPermission, AggregateAccess]

    @extend_schema(
        parameters=[DATE],
        responses={200: OpenApiTypes.OBJECT},
        summary="One employee's daily progress, within my scope",
    )
    def get(self, request, pk):
        return Response(daily.employee_view(request.user, pk, _day(request)))
