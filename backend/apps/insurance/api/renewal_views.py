"""Insurance renewal management endpoints (3 Nov 2026). Every endpoint requires the exact
Insurance access rule; the services re-check it and apply the case rules (assignee or Insurance
Manager for changes, manager only for reassignment and Not applicable)."""

from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.pagination import StandardPagination

from .. import renewal_reports as reports
from .. import renewal_services as rs
from ..errors import RenewalCaseNotFound
from . import renewal_serializers as s
from .views import _ERR, HasInsuranceAccess, _reject_unknown_keys

_TAG = ["insurance-renewals"]
_FILTERS = [
    OpenApiParameter("scope", str, description="all (default) or mine"),
    OpenApiParameter("employee", str, description='Employee id, or "none" (unassigned)'),
    OpenApiParameter("insurer", int),
    OpenApiParameter("insurance_type", int),
]


def _context(request):
    return {
        "actor": request.user,
        "manager": rs.is_renewal_manager(request.user),
        "today": timezone.localdate(),
    }


def _case(user, pk, *, scoped=True):
    """A case in the caller's scope (404 otherwise). scoped=False only AFTER a service call that
    already checked the scope, so a hand-over never turns the answer into a 404."""
    qs = (
        reports.case_queryset(user)
        if scoped
        else reports.case_queryset(user).model.objects.select_related(*reports.CASE_RELATED)
    )
    case = qs.filter(pk=pk).first()
    if case is None:
        raise RenewalCaseNotFound()
    return case


def _input(request, serializer_class):
    serializer = serializer_class(data=request.data)
    _reject_unknown_keys(request, serializer)
    serializer.is_valid(raise_exception=True)
    return dict(serializer.validated_data)


def _detail(request, pk, code=status.HTTP_200_OK, *, scoped=False):
    return Response(
        s.RenewalCaseDetailSerializer(
            _case(request.user, pk, scoped=scoped), context=_context(request)
        ).data,
        status=code,
    )


class RenewalCaseListView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[
            *_FILTERS,
            OpenApiParameter("status", str, description=", ".join(reports.STATUS_FILTERS)),
            OpenApiParameter("due_from", str, description="YYYY-MM-DD (expiry date from)"),
            OpenApiParameter("due_to", str, description="YYYY-MM-DD (expiry date to)"),
            OpenApiParameter("cohort", str, description="YYYY-MM (month of the due date)"),
            OpenApiParameter("follow_up", str, description="today or missed"),
            OpenApiParameter("q", str, description="Client name or policy number"),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: s.RenewalCaseSerializer(many=True), **_ERR},
    )
    def get(self, request):
        today = timezone.localdate()
        qs = reports.filter_cases(
            reports.case_queryset(request.user), request.query_params, request.user, today
        )
        page = self.paginate_queryset(qs.order_by("due_date", "id"))
        data = s.RenewalCaseSerializer(page, many=True, context=_context(request)).data
        return self.get_paginated_response(data)


class RenewalCaseDetailView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(tags=_TAG, responses={200: s.RenewalCaseDetailSerializer, **_ERR})
    def get(self, request, pk):
        return _detail(request, pk, scoped=True)

    @extend_schema(
        tags=_TAG,
        request=s.RenewalCaseUpdateInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def patch(self, request, pk):
        data = _input(request, s.RenewalCaseUpdateInputSerializer)
        version = data.pop("version")
        rs.update_case(actor=request.user, case_id=pk, version=version, data=data)
        return _detail(request, pk)


class RenewalCaseContactView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalContactInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalContactInputSerializer)
        version = data.pop("version")
        rs.record_contact(actor=request.user, case_id=pk, version=version, data=data)
        return _detail(request, pk)


class RenewalCaseCloseView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalCloseInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalCloseInputSerializer)
        rs.close_case(
            actor=request.user,
            case_id=pk,
            version=data["version"],
            outcome=data["outcome"],
            reason=data["reason"],
        )
        return _detail(request, pk)


class RenewalCaseReopenView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalReasonInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalReasonInputSerializer)
        rs.reopen_case(
            actor=request.user, case_id=pk, version=data["version"], reason=data["reason"]
        )
        return _detail(request, pk)


class RenewalCaseReassignView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalReassignInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalReassignInputSerializer)
        rs.reassign_case(
            actor=request.user,
            case_id=pk,
            version=data["version"],
            employee_id=data["employee"],
            reason=data["reason"],
        )
        return _detail(request, pk)


class RenewalCaseFollowUpCreateView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalFollowUpCreateInputSerializer,
        responses={201: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalFollowUpCreateInputSerializer)
        version = data.pop("version")
        rs.schedule_follow_up(actor=request.user, case_id=pk, version=version, data=data)
        return _detail(request, pk, status.HTTP_201_CREATED)


class RenewalFollowUpCompleteView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalFollowUpCompleteInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalFollowUpCompleteInputSerializer)
        follow_up = rs.complete_follow_up(actor=request.user, follow_up_id=pk, data=data)
        return _detail(request, follow_up.case_id)


class RenewalFollowUpCancelView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCaseDetailSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalFollowUpCancelInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalFollowUpCancelInputSerializer)
        follow_up = rs.cancel_follow_up(actor=request.user, follow_up_id=pk, reason=data["reason"])
        return _detail(request, follow_up.case_id)


class RenewalDashboardView(GenericAPIView):
    permission_classes = [HasInsuranceAccess, AggregateAccess]
    serializer_class = s.RenewalDashboardSerializer

    @extend_schema(
        tags=_TAG, parameters=_FILTERS, responses={200: s.RenewalDashboardSerializer, **_ERR}
    )
    def get(self, request):
        return Response(
            self.get_serializer(
                reports.dashboard(actor=request.user, params=request.query_params)
            ).data
        )


class RenewalKpiView(GenericAPIView):
    permission_classes = [HasInsuranceAccess, AggregateAccess]
    serializer_class = s.RenewalKpisSerializer

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter("cohort", str, description="YYYY-MM (default: current month)"),
            OpenApiParameter("employee", int, description="Managers only: one employee"),
            OpenApiParameter("insurer", int),
            OpenApiParameter("insurance_type", int),
        ],
        responses={200: s.RenewalKpisSerializer, **_ERR},
    )
    def get(self, request):
        return Response(
            self.get_serializer(reports.kpis(actor=request.user, params=request.query_params)).data
        )


class RenewalAssigneeListView(GenericAPIView):
    """Employees a renewal case can be assigned to (active, Insurance department, with Insurance
    access). Insurance Managers only."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalAssigneeSerializer
    pagination_class = None

    @extend_schema(tags=_TAG, responses={200: s.RenewalAssigneeSerializer(many=True), **_ERR})
    def get(self, request):
        from apps.org.models import Employee

        rs._require_manager(request.user)
        rows = [
            {
                "id": e.pk,
                "full_name": e.full_name,
                "department": e.department.name if e.department_id else None,
            }
            for e in Employee.objects.filter(
                is_active=True, user__isnull=False, department__code=rs.INSURANCE_DEPARTMENT_CODE
            )
            .select_related("user", "department")
            .order_by("full_name", "id")
            if rs.assignee_problem(e) is None
        ]
        return Response(self.get_serializer(rows, many=True).data)


class RenewalCalendarView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalCalendarSerializer

    @extend_schema(
        tags=_TAG,
        parameters=[
            *_FILTERS,
            OpenApiParameter("month", str, description="YYYY-MM (default: current month)"),
            OpenApiParameter("status", str, description=", ".join(reports.STATUS_FILTERS)),
            OpenApiParameter("q", str, description="Client name or policy number"),
        ],
        responses={200: s.RenewalCalendarSerializer, **_ERR},
    )
    def get(self, request):
        data = reports.calendar(actor=request.user, params=request.query_params)
        ctx = _context(request)
        for day in data["days"]:
            day["cases"] = s.RenewalCaseSerializer(day["cases"], many=True, context=ctx).data
        return Response(data)


class RenewalMissedReasonView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RenewalMissedReasonInputSerializer

    @extend_schema(
        tags=_TAG,
        request=s.RenewalMissedReasonInputSerializer,
        responses={200: s.RenewalCaseDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = _input(request, s.RenewalMissedReasonInputSerializer)
        _case(request.user, pk)  # 404 outside the caller's scope
        rs.record_missed_reason(actor=request.user, case_id=pk, reason=data["reason"])
        return _detail(request, pk)
