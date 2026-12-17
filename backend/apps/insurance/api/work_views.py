"""Insurance work API. Reviewer endpoints need Insurance access and, in the service, an
eligible Insurance verifier without Digital Marketing access. Oversight endpoints need the
existing permission to manage verification rules and carry no client information."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.pagination import StandardPagination
from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer

from .. import work
from . import work_serializers as s
from .views import HasInsuranceAccess

_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
_TAG = ["insurance"]
MANAGE_RULES = require_perm(work.MANAGE_RULES)


class WorkListView(GenericAPIView):
    """?view=mine (the default) or completed (what I decided)."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.WorkRowSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        parameters=[OpenApiParameter("view", str, required=False)],
        responses={200: s.WorkRowSerializer(many=True), **_ERR},
    )
    def get(self, request):
        rows = work.queue(request.user, request.query_params.get("view") or "mine")
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class WorkSummaryView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.WorkSummarySerializer

    @extend_schema(tags=_TAG, responses={200: s.WorkSummarySerializer, **_ERR})
    def get(self, request):
        return Response(self.get_serializer(work.team_summary(request.user)).data)


def _detail(user, item_id):
    item, mine = work.get_for_reviewer(user, item_id)
    return s.WorkDetailSerializer(item, context={"mine": mine, "user": user}).data


class WorkDetailView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.WorkDetailSerializer

    @extend_schema(tags=_TAG, responses={200: s.WorkDetailSerializer, **_ERR})
    def get(self, request, pk):
        return Response(_detail(request.user, pk))


class _Action(GenericAPIView):
    """One reviewer decision. The service re-checks everything under a lock. The answer is the
    short row: after a hand-over the reviewer may no longer open the detail."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.WorkVersionSerializer
    service = None

    def post(self, request, pk):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = type(self).service(actor=request.user, item_id=pk, **serializer.validated_data)
        return Response(s.WorkRowSerializer(item).data)


def _schema(request_serializer):
    return extend_schema(
        tags=_TAG, request=request_serializer, responses={200: s.WorkRowSerializer, **_ERR}
    )


class WorkStartView(_Action):
    permission_classes = [HasInsuranceAccess]
    service = staticmethod(work.start)

    @_schema(s.WorkVersionSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


class WorkCreateRecordView(_Action):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.CreateRecordSerializer
    service = staticmethod(work.create_record)

    @_schema(s.CreateRecordSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


class WorkVerifyRecordView(_Action):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.VerifyRecordSerializer
    service = staticmethod(work.verify_record)

    @_schema(s.VerifyRecordSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


class WorkConfirmLegacyView(_Action):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.ConfirmLegacySerializer
    service = staticmethod(work.confirm_legacy)

    @_schema(s.ConfirmLegacySerializer)
    def post(self, request, pk):
        return super().post(request, pk)


class WorkRejectLegacyView(_Action):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.WorkReasonSerializer
    service = staticmethod(work.reject_legacy)

    @_schema(s.WorkReasonSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


class WorkReturnView(_Action):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.WorkReasonSerializer
    service = staticmethod(work.return_item)

    @_schema(s.WorkReasonSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


class LinkRevokeView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.RevokeSerializer

    @_schema(s.RevokeSerializer)
    def post(self, request, pk):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = work.revoke_link(actor=request.user, link_id=pk, **serializer.validated_data)
        return Response(s.WorkRowSerializer(item).data)


class RecordLinksView(GenericAPIView):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.CrmLinkSerializer

    @extend_schema(tags=_TAG, responses={200: s.CrmLinkSerializer(many=True), **_ERR})
    def get(self, request, pk):
        rows = s.link_rows(work.links_of_record(request.user, pk), request.user)
        return Response(self.get_serializer(rows, many=True).data)


class WorkApplyVerifiedView(_Action):
    permission_classes = [HasInsuranceAccess]
    serializer_class = s.ApplyVerifiedSerializer
    service = staticmethod(work.apply_verified)

    @_schema(s.ApplyVerifiedSerializer)
    def post(self, request, pk):
        return super().post(request, pk)


class AccessRequestListView(GenericAPIView):
    """For an Insurance Manager: every blocked item involving a record they may already
    assign. Paged, never cut off."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.AccessRequestSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=_TAG, responses={200: s.AccessRequestSerializer(many=True), **_ERR})
    def get(self, request):
        page = self.paginate_queryset(work.access_requests(request.user))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class AccessGrantView(GenericAPIView):
    """An Insurance Manager gives one other eligible verifier access to a blocking record for
    this one work item (responsibility is unchanged), and the system routes the item."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.AccessGrantSerializer

    @extend_schema(
        tags=_TAG,
        request=s.AccessGrantSerializer,
        responses={200: s.WorkRowStateSerializer, **_ERR},
    )
    def post(self, request, pk):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = work.grant_access(actor=request.user, item_id=pk, **serializer.validated_data)
        # identifiers and state only: the manager is not necessarily a reviewer
        return Response(s.WorkRowStateSerializer(item).data)


class RecordHandoverView(GenericAPIView):
    """The current responsible employee of a record this workflow created hands it over."""

    permission_classes = [HasInsuranceAccess]
    serializer_class = s.HandoverSerializer

    @extend_schema(tags=_TAG, responses={200: s.HandoverChoiceSerializer(many=True), **_ERR})
    def get(self, request, pk):
        choices = work.handover_choices(request.user, pk)
        return Response(s.HandoverChoiceSerializer(choices, many=True).data)

    @extend_schema(
        tags=_TAG,
        request=s.HandoverSerializer,
        responses={200: s.HandoverResultSerializer, **_ERR},
    )
    def post(self, request, pk):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        client = work.hand_over(
            actor=request.user,
            client_id=pk,
            version=data["version"],
            employee_id=data["responsible_employee"],
            reason=data["reason"],
        )
        return Response(s.HandoverResultSerializer(client).data)


class OversightListView(GenericAPIView):
    permission_classes = [MANAGE_RULES, AggregateAccess]
    serializer_class = s.OversightRowSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=_TAG, responses={200: s.OversightRowSerializer(many=True), **_ERR})
    def get(self, request):
        page = self.paginate_queryset(work.oversight(request.user))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class OversightRunView(GenericAPIView):
    """Assign, replace and escalate waiting work now (the scheduled job does the same)."""

    permission_classes = [MANAGE_RULES, AggregateAccess]
    serializer_class = s.SweepResultSerializer

    @extend_schema(tags=_TAG, request=None, responses={200: s.SweepResultSerializer, **_ERR})
    def post(self, request):
        return Response(self.get_serializer(work.sweep()).data)


class OversightReassignView(GenericAPIView):
    permission_classes = [MANAGE_RULES, AggregateAccess]
    serializer_class = s.OversightRowSerializer

    @extend_schema(tags=_TAG, request=None, responses={200: s.OversightRowSerializer, **_ERR})
    def post(self, request, pk):
        item = work.reassign(actor=request.user, item_id=pk)
        return Response(self.get_serializer(item).data)
