from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.pagination import StandardPagination
from apps.core.permissions import require_any_perm, require_perm
from apps.core.serializers import ErrorSerializer

from .. import perms, services
from ..models import IncentivePlan, IncentiveStatement
from . import serializers as s

_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
TAG = "incentives"
PLAN_READERS = require_any_perm(perms.CONFIGURE_INCENTIVES, perms.VIEW_INCENTIVES)


class PlanListView(GenericAPIView):
    permission_classes = [PLAN_READERS]
    serializer_class = s.PlanSerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.PlanSerializer(many=True)})
    def get(self, request):
        return Response(
            self.get_serializer(
                IncentivePlan.objects.prefetch_related("slabs", "minimums"), many=True
            ).data
        )

    @extend_schema(
        tags=[TAG], request=s.PlanInputSerializer, responses={201: s.PlanSerializer, **_ERR}
    )
    def post(self, request):
        ser = s.PlanInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        plan = services.create_plan(actor=request.user, **ser.validated_data)
        return Response(self.get_serializer(plan).data, status=status.HTTP_201_CREATED)


class PlanSlabView(GenericAPIView):
    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.SlabInputSerializer

    @extend_schema(tags=[TAG], responses={201: s.PlanSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.add_slab(actor=request.user, plan_id=pk, **ser.validated_data)
        return Response(
            s.PlanSerializer(IncentivePlan.objects.get(pk=pk)).data, status=status.HTTP_201_CREATED
        )


class PlanMinimumView(GenericAPIView):
    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.MinimumInputSerializer

    @extend_schema(tags=[TAG], responses={201: s.PlanSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.add_minimum(actor=request.user, plan_id=pk, **ser.validated_data)
        return Response(
            s.PlanSerializer(IncentivePlan.objects.get(pk=pk)).data, status=status.HTTP_201_CREATED
        )


class PlanActivateView(GenericAPIView):
    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.PlanSerializer

    @extend_schema(tags=[TAG], request=None, responses={200: s.PlanSerializer, **_ERR})
    def post(self, request, pk):
        return Response(
            self.get_serializer(services.activate_plan(actor=request.user, plan_id=pk)).data
        )


class SlabDetailView(GenericAPIView):
    """I-05 (round 2): change or remove one slab of a DRAFT plan (Admin)."""

    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.SlabUpdateSerializer

    @extend_schema(tags=[TAG], responses={200: s.PlanSerializer, **_ERR})
    def patch(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        slab = services.update_slab(actor=request.user, slab_id=pk, **ser.validated_data)
        return Response(s.PlanSerializer(IncentivePlan.objects.get(pk=slab.plan_id)).data)

    @extend_schema(
        tags=[TAG], request=s.RemoveValueSerializer, responses={200: s.PlanSerializer, **_ERR}
    )
    def delete(self, request, pk):
        ser = s.RemoveValueSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        plan_id = IncentivePlan.objects.filter(slabs__pk=pk).values_list("pk", flat=True).first()
        services.delete_slab(actor=request.user, slab_id=pk, **ser.validated_data)
        return Response(s.PlanSerializer(IncentivePlan.objects.get(pk=plan_id)).data)


class MinimumDetailView(GenericAPIView):
    """I-05 (round 2): change or remove one eligibility minimum of a DRAFT plan (Admin)."""

    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.MinimumUpdateSerializer

    @extend_schema(tags=[TAG], responses={200: s.PlanSerializer, **_ERR})
    def patch(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        minimum = services.update_minimum(actor=request.user, minimum_id=pk, **ser.validated_data)
        return Response(s.PlanSerializer(IncentivePlan.objects.get(pk=minimum.plan_id)).data)

    @extend_schema(
        tags=[TAG], request=s.RemoveValueSerializer, responses={200: s.PlanSerializer, **_ERR}
    )
    def delete(self, request, pk):
        ser = s.RemoveValueSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        plan_id = IncentivePlan.objects.filter(minimums__pk=pk).values_list("pk", flat=True).first()
        services.delete_minimum(actor=request.user, minimum_id=pk, **ser.validated_data)
        return Response(s.PlanSerializer(IncentivePlan.objects.get(pk=plan_id)).data)


class PlanNewVersionView(GenericAPIView):
    """I-05 (round 2): a DRAFT copy of a plan version, to change an active plan's figures."""

    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.NewVersionSerializer

    @extend_schema(tags=[TAG], responses={201: s.PlanSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        plan = services.new_plan_version(actor=request.user, plan_id=pk, **ser.validated_data)
        return Response(s.PlanSerializer(plan).data, status=status.HTTP_201_CREATED)


class PlanConfirmValuesView(GenericAPIView):
    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.PlanConfirmValuesSerializer

    @extend_schema(tags=[TAG], responses={200: s.PlanSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        plan = services.confirm_plan_values(
            actor=request.user, plan_id=pk, note=ser.validated_data["note"]
        )
        return Response(s.PlanSerializer(plan).data)


class PlanRetireView(GenericAPIView):
    permission_classes = [require_perm(perms.CONFIGURE_INCENTIVES)]
    serializer_class = s.PlanSerializer

    @extend_schema(tags=[TAG], request=None, responses={200: s.PlanSerializer, **_ERR})
    def post(self, request, pk):
        return Response(
            self.get_serializer(services.retire_plan(actor=request.user, plan_id=pk)).data
        )


class StatementListView(GenericAPIView):
    permission_classes = [
        require_any_perm(perms.VIEW_INCENTIVES, perms.VIEW_OWN_INCENTIVES),
        AggregateAccess,
    ]
    serializer_class = s.StatementSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=[TAG], responses={200: s.StatementSerializer(many=True)})
    def get(self, request):
        qs = IncentiveStatement.objects.select_related("employee", "plan", "payment")
        if not request.user.has_perm(perms.VIEW_INCENTIVES):
            employee = getattr(request.user, "employee", None)
            qs = qs.filter(employee=employee) if employee else qs.none()
        for key in ("year", "month", "employee", "status"):
            if request.query_params.get(key):
                qs = qs.filter(**{key: request.query_params[key]})
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class CalculateView(GenericAPIView):
    permission_classes = [require_perm(perms.APPROVE_INCENTIVE), AggregateAccess]
    serializer_class = s.IncentiveCalculateSerializer

    @extend_schema(tags=[TAG], responses={200: s.StatementSerializer, **_ERR})
    def post(self, request):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        statement = services.calculate(
            actor=request.user, employee_id=d["employee"], year=d["year"], month=d["month"]
        )
        return Response(s.StatementSerializer(statement).data)


class ApproveView(GenericAPIView):
    permission_classes = [require_perm(perms.APPROVE_INCENTIVE), AggregateAccess]
    serializer_class = s.IncentiveVersionSerializer

    @extend_schema(tags=[TAG], responses={200: s.StatementSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            s.StatementSerializer(
                services.approve(actor=request.user, statement_id=pk, **ser.validated_data)
            ).data
        )


class HoldView(GenericAPIView):
    permission_classes = [require_perm(perms.HOLD_INCENTIVE), AggregateAccess]
    serializer_class = s.IncentiveHoldSerializer

    @extend_schema(tags=[TAG], responses={200: s.StatementSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(
            s.StatementSerializer(
                services.hold(actor=request.user, statement_id=pk, **ser.validated_data)
            ).data
        )


class PayView(GenericAPIView):
    permission_classes = [require_perm(perms.MARK_INCENTIVE_PAID), AggregateAccess]
    serializer_class = s.IncentivePaySerializer

    @extend_schema(tags=[TAG], responses={201: s.PaymentSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payment = services.mark_paid(actor=request.user, statement_id=pk, **ser.validated_data)
        return Response(s.PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)
