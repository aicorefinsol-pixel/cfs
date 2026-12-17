"""Deferred-check intake API. Submission itself stays on POST /crm/transactions/ (views.py),
which routes every Digital Marketing holder to the intake. The services re-check scope."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.pagination import StandardPagination
from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer

from .. import perms, transaction_intake
from ..models import IntakeStatus
from ..verifiers import IntakeReviewers
from . import intake_serializers as s

_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
TAG = "crm"
# Existing permission of whoever configures who verifies what. It shows counts only.
MANAGE_RULES = require_perm("verification.manage_verification_rules")


class MyIntakeListView(GenericAPIView):
    permission_classes = [require_perm(perms.WORK_OWN_ACTIVITIES)]
    serializer_class = s.MyIntakeSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=[TAG], responses={200: s.MyIntakeSerializer(many=True)})
    def get(self, request):
        page = self.paginate_queryset(transaction_intake.my_intakes(request.user))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class IntakeReviewListView(GenericAPIView):
    """?status=PENDING (the default), ACCEPTED, NOT_ACCEPTED or ALL."""

    permission_classes = [IntakeReviewers]
    serializer_class = s.ReviewIntakeSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("status", str, required=False)],
        responses={200: s.ReviewIntakeSerializer(many=True)},
    )
    def get(self, request):
        wanted = request.query_params.get("status") or IntakeStatus.PENDING
        qs = transaction_intake.review_queue(request.user, "" if wanted == "ALL" else wanted)
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class IntakeDecideView(GenericAPIView):
    permission_classes = [IntakeReviewers]
    serializer_class = s.IntakeDecisionSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewIntakeSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        intake = transaction_intake.decide_intake(
            actor=request.user, intake_id=pk, **ser.validated_data
        )
        return Response(s.ReviewIntakeSerializer(intake).data)


class IntakeStaffingView(GenericAPIView):
    """Shows where no unrestricted reviewer exists, so waiting submissions are not silent."""

    permission_classes = [MANAGE_RULES, AggregateAccess]
    serializer_class = s.IntakeStaffingSerializer

    @extend_schema(tags=[TAG], responses={200: s.IntakeStaffingSerializer(many=True)})
    def get(self, request):
        return Response(self.get_serializer(transaction_intake.staffing(), many=True).data)
