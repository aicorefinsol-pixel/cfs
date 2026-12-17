"""Consolidated implementation API: plan families, the system-metric catalogue, MIS actuals,
the Review Log and the employee acknowledgement. Every view declares its permission classes
and the services re-check scope (Boss-only HR plans, no self-entry, no self-review)."""

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.clients import confidentiality
from apps.clients.confidentiality import AggregateAccess
from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer
from apps.org.models import Department, Employee

from .. import actuals, blind_acknowledgement, config_services, metrics, perms
from ..models import KpiActualEntry, KPIPlanFamily, MonthlyPerformance, ReviewNote
from .config_views import KpiConfigPermission
from .review_views import KraReviewPermission

_ERRORS = {
    400: ErrorSerializer,
    401: ErrorSerializer,
    403: ErrorSerializer,
    404: ErrorSerializer,
    409: ErrorSerializer,
}
TAG = "performance-policy"


# --- serializers ---------------------------------------------------------------------------


class MetricSerializer(serializers.Serializer):
    code = serializers.CharField()
    unit = serializers.CharField()
    label = serializers.CharField()
    # 24 Oct 2026 (additive): how the metric is calculated and over which period.
    description = serializers.CharField(allow_blank=True)
    period = serializers.CharField(help_text="MONTH: every system metric is a monthly measure")
    day_measurable = serializers.BooleanField(
        help_text="True when a single-day value is truthful (RM daily tracker)"
    )
    day_note = serializers.CharField(
        allow_blank=True, help_text="Why a single-day value is not shown"
    )


class PlanFamilySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    department = serializers.CharField(source="department.code", allow_null=True)
    is_hr_restricted = serializers.SerializerMethodField()

    def get_is_hr_restricted(self, row) -> bool:
        return config_services.family_is_hr_restricted(row.code)


class PlanFamilyInputSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=40)
    name = serializers.CharField(max_length=120)
    department = serializers.PrimaryKeyRelatedField(
        queryset=Department.objects.all(), allow_null=True, required=False
    )


class ActualEntrySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    employee = serializers.IntegerField(source="employee_id")
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    component = serializers.IntegerField(source="component_id")
    component_label = serializers.CharField(source="component.label")
    actual_value = serializers.DecimalField(max_digits=18, decimal_places=4)
    evidence_ref = serializers.CharField()
    note = serializers.CharField()
    entered_by = serializers.CharField(source="entered_by.email")
    entered_at = serializers.DateTimeField()
    supersedes = serializers.IntegerField(source="supersedes_id", allow_null=True)


class ActualInputSerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    year = serializers.IntegerField(min_value=2000, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)
    component = serializers.IntegerField()
    actual_value = serializers.CharField()
    evidence_ref = serializers.CharField(allow_blank=True)
    note = serializers.CharField(required=False, allow_blank=True, default="")


class ActualQuerySerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    year = serializers.IntegerField(min_value=2000, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)


class MonthQuerySerializer(serializers.Serializer):
    year = serializers.IntegerField(min_value=2000, max_value=2100)
    month = serializers.IntegerField(min_value=1, max_value=12)


class EligibleEmployeeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    department = serializers.CharField()
    department_name = serializers.CharField()
    plan = serializers.CharField()


class EligibleComponentSerializer(serializers.Serializer):
    component = serializers.IntegerField()
    label = serializers.CharField()
    kpi_code = serializers.CharField()
    kpi_name = serializers.CharField()
    line = serializers.CharField()
    unit = serializers.CharField()
    target_value = serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    target_basis = serializers.CharField()
    current_value = serializers.DecimalField(max_digits=18, decimal_places=4, allow_null=True)
    current_evidence_ref = serializers.CharField()
    current_entered_at = serializers.DateTimeField(allow_null=True)


class EligibleComponentsSerializer(serializers.Serializer):
    employee = serializers.IntegerField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()
    plan = serializers.CharField()
    month_finalized = serializers.BooleanField()
    components = EligibleComponentSerializer(many=True)


class ReviewNoteSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    discussion = serializers.CharField()
    corrective_action = serializers.CharField()
    action_owner = serializers.IntegerField(source="action_owner_id", allow_null=True)
    due_date = serializers.DateField(allow_null=True)
    created_by = serializers.CharField(source="created_by.email")
    created_at = serializers.DateTimeField()


class ReviewNoteInputSerializer(serializers.Serializer):
    discussion = serializers.CharField(allow_blank=True)
    corrective_action = serializers.CharField(required=False, allow_blank=True, default="")
    action_owner = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(), required=False, allow_null=True, default=None
    )
    due_date = serializers.DateField(required=False, allow_null=True, default=None)


class AcknowledgementSerializer(serializers.Serializer):
    """Item M: `employee_acknowledged_at` is the acknowledgement of the month's CURRENT
    finalization (round = reopen count)."""

    id = serializers.IntegerField()
    employee_acknowledged_at = serializers.DateTimeField(allow_null=True)
    finalization_round = serializers.IntegerField()


def _valid(serializer_class, data) -> dict:
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


# --- views ---------------------------------------------------------------------------------


@extend_schema(tags=[TAG])
class MetricCatalogueView(GenericAPIView):
    permission_classes = [KpiConfigPermission]
    read_perms = perms.CONFIG_READERS
    write_perm = perms.CONFIGURE_KPIS
    serializer_class = MetricSerializer
    pagination_class = None

    @extend_schema(
        responses={200: MetricSerializer(many=True), **_ERRORS},
        summary="System metrics a KPI or METRIC component can be measured by",
    )
    def get(self, request):
        return Response(MetricSerializer(metrics.catalogue(), many=True).data)


@extend_schema(tags=[TAG])
class PlanFamilyListView(GenericAPIView):
    permission_classes = [KpiConfigPermission]
    read_perms = perms.CONFIG_READERS
    write_perm = perms.CONFIGURE_KPIS
    serializer_class = PlanFamilySerializer
    pagination_class = None

    @extend_schema(responses={200: PlanFamilySerializer(many=True), **_ERRORS})
    def get(self, request):
        rows = KPIPlanFamily.objects.select_related("department").order_by("code")
        return Response(PlanFamilySerializer(rows, many=True).data)

    @extend_schema(
        request=PlanFamilyInputSerializer,
        responses={201: PlanFamilySerializer, **_ERRORS},
        summary="Register a plan family for a department (HR department: HR only)",
    )
    def post(self, request):
        data = _valid(PlanFamilyInputSerializer, request.data)
        row = config_services.create_plan_family(actor=request.user, **data)
        return Response(PlanFamilySerializer(row).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=[TAG])
class ActualListView(GenericAPIView):
    """MIS: list and enter evidence-backed actuals of one employee-month."""

    permission_classes = [require_perm(perms.ENTER_KPI_ACTUALS), AggregateAccess]
    serializer_class = ActualEntrySerializer
    pagination_class = None

    @extend_schema(
        parameters=[ActualQuerySerializer],
        responses={200: ActualEntrySerializer(many=True), **_ERRORS},
    )
    def get(self, request):
        query = _valid(ActualQuerySerializer, request.query_params)
        rows = (
            KpiActualEntry.objects.filter(
                employee=query["employee"], year=query["year"], month=query["month"]
            )
            .select_related("component", "entered_by")
            .order_by("entered_at", "id")
        )
        return Response(ActualEntrySerializer(rows, many=True).data)

    @extend_schema(
        request=ActualInputSerializer,
        responses={201: ActualEntrySerializer, **_ERRORS},
        summary="Enter (or correct, with a note) an evidence-backed actual",
    )
    def post(self, request):
        data = _valid(ActualInputSerializer, request.data)
        entry = actuals.enter_actual(
            actor=request.user,
            employee=data["employee"],
            year=data["year"],
            month=data["month"],
            component_id=data["component"],
            actual_value=data["actual_value"],
            evidence_ref=data["evidence_ref"],
            note=data["note"],
        )
        entry = KpiActualEntry.objects.select_related("component", "entered_by").get(pk=entry.pk)
        return Response(ActualEntrySerializer(entry).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=[TAG])
class EligibleEmployeeListView(GenericAPIView):
    """MIS picker (P-03): employees whose plan for the month has MIS-entered components."""

    permission_classes = [require_perm(perms.ENTER_KPI_ACTUALS), AggregateAccess]
    serializer_class = EligibleEmployeeSerializer
    pagination_class = None

    @extend_schema(
        parameters=[MonthQuerySerializer],
        responses={200: EligibleEmployeeSerializer(many=True), **_ERRORS},
    )
    def get(self, request):
        query = _valid(MonthQuerySerializer, request.query_params)
        rows = actuals.eligible_employees(actor=request.user, **query)
        return Response(EligibleEmployeeSerializer(rows, many=True).data)


@extend_schema(tags=[TAG])
class EligibleComponentListView(GenericAPIView):
    """MIS picker (P-03): the MIS-entered components of one employee-month and their entries."""

    permission_classes = [require_perm(perms.ENTER_KPI_ACTUALS), AggregateAccess]
    serializer_class = EligibleComponentsSerializer
    pagination_class = None

    @extend_schema(
        parameters=[ActualQuerySerializer], responses={200: EligibleComponentsSerializer, **_ERRORS}
    )
    def get(self, request):
        query = _valid(ActualQuerySerializer, request.query_params)
        data = actuals.eligible_components(actor=request.user, **query)
        return Response(EligibleComponentsSerializer(data).data)


@extend_schema(tags=[TAG])
class ReviewNoteListView(GenericAPIView):
    """Policy s11 Review Log of one month (HR / Boss reviewers)."""

    permission_classes = [KraReviewPermission, AggregateAccess]
    read_perms = perms.REVIEW_READERS
    write_perm = perms.MANAGE_PERFORMANCE
    serializer_class = ReviewNoteSerializer
    pagination_class = None

    @extend_schema(responses={200: ReviewNoteSerializer(many=True), **_ERRORS})
    def get(self, request, pk):
        month = get_object_or_404(MonthlyPerformance, pk=pk)
        rows = ReviewNote.objects.filter(monthly_performance=month).select_related("created_by")
        return Response(ReviewNoteSerializer(rows, many=True).data)

    @extend_schema(
        request=ReviewNoteInputSerializer, responses={201: ReviewNoteSerializer, **_ERRORS}
    )
    def post(self, request, pk):
        month = get_object_or_404(MonthlyPerformance, pk=pk)
        data = _valid(ReviewNoteInputSerializer, request.data)
        note = actuals.add_review_note(actor=request.user, performance=month, **data)
        note = ReviewNote.objects.select_related("created_by").get(pk=note.pk)
        return Response(ReviewNoteSerializer(note).data, status=status.HTTP_201_CREATED)


class _DataBlindOnly(BasePermission):
    """These two endpoints exist for users who may not see KRA information. Everyone else uses
    the ordinary acknowledgement on the month itself and gets 404 here."""

    def has_permission(self, request, view):
        if not confidentiality.is_restricted_viewer(request.user):
            raise Http404
        return True


class PendingAcknowledgementSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    year = serializers.IntegerField()
    month = serializers.IntegerField()


@extend_schema(tags=[TAG])  # schema tags belong on views, never on a permission class
class DataBlindPendingView(GenericAPIView):
    permission_classes = [IsAuthenticated, _DataBlindOnly]  # own linked employee record only
    serializer_class = PendingAcknowledgementSerializer
    pagination_class = None

    @extend_schema(
        responses={200: PendingAcknowledgementSerializer(many=True), **_ERRORS},
        summary="My finalized KRA months awaiting acknowledgement (month identity only)",
    )
    def get(self, request):
        rows = blind_acknowledgement.pending(request.user)
        return Response(PendingAcknowledgementSerializer(rows, many=True).data)


@extend_schema(tags=[TAG])
class DataBlindAcknowledgeView(GenericAPIView):
    permission_classes = [IsAuthenticated, _DataBlindOnly]  # own finalized month only
    serializer_class = PendingAcknowledgementSerializer
    pagination_class = None

    @extend_schema(
        request=None,
        responses={204: None, **_ERRORS},
        summary="Acknowledge my finalized KRA month without receiving any of it",
    )
    def post(self, request, pk):
        blind_acknowledgement.acknowledge(request.user, pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MyMonthAcknowledgeView(GenericAPIView):
    # own month only (checked in the service; 404 else)
    permission_classes = [IsAuthenticated, AggregateAccess]
    serializer_class = AcknowledgementSerializer
    pagination_class = None

    @extend_schema(
        request=None,
        responses={200: AcknowledgementSerializer, **_ERRORS},
        summary="Acknowledge my finalized KRA month (policy s11)",
    )
    def post(self, request, pk):
        month = get_object_or_404(MonthlyPerformance, pk=pk, employee__user=request.user)
        month = actuals.acknowledge(actor=request.user, performance=month)
        return Response(
            AcknowledgementSerializer(
                {
                    "id": month.pk,
                    "employee_acknowledged_at": actuals.current_acknowledgement(month),
                    "finalization_round": month.reopen_count,
                }
            ).data
        )
