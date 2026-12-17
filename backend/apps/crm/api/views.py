"""CRM API. Explicit permission classes on every view; the services re-check scope."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.clients import confidentiality
from apps.clients.confidentiality import AggregateAccess
from apps.core.pagination import StandardPagination
from apps.core.permissions import require_any_perm, require_perm
from apps.core.serializers import ErrorSerializer

from .. import dashboards, flows, options, perms, selectors, services, transaction_intake
from ..models import ActivityKind, IapStep, IapType, MeetingMode, ProductCategory
from ..verifiers import TransactionReaders, TransactionVerifiers
from . import serializers as s
from .intake_serializers import IntakeReceiptSerializer

_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
READERS = require_any_perm(
    perms.WORK_OWN_ACTIVITIES, perms.VIEW_ALL_ACTIVITIES, perms.VERIFY_TRANSACTION
)
WRITERS = require_perm(perms.WORK_OWN_ACTIVITIES)
TAG = "crm"


def _choices(enum):
    return [{"value": v, "label": label} for v, label in enum.choices]


class OptionsView(GenericAPIView):
    permission_classes = [READERS]
    serializer_class = s.OptionsSerializer

    @extend_schema(tags=[TAG])
    def get(self, request):
        return Response(
            s.OptionsSerializer(
                {
                    "product_categories": ProductCategory.objects.filter(is_active=True),
                    "activity_kinds": ActivityKind.objects.filter(is_active=True),
                    "meeting_modes": _choices(MeetingMode),
                    "iap_types": _choices(IapType),
                    "iap_steps": _choices(IapStep),
                    "iap_min_attendees": services.iap_min_attendees(),
                }
            ).data
        )


class _ListCreate(GenericAPIView):
    pagination_class = StandardPagination
    input_serializer = None
    selector = None

    def _list(self, request):
        qs = type(self).selector(request.user, request.query_params)
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class ActivityListView(_ListCreate):
    permission_classes = [READERS]
    serializer_class = s.ActivitySerializer
    selector = staticmethod(selectors.activities)

    def get_serializer_class(self):
        request = getattr(self, "request", None)
        if request is not None and request.method == "GET" and request.query_params.get("context"):
            return s.ActivityContextSerializer  # Phase 4: same scope, fewer fields
        return super().get_serializer_class()

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("client", int),
            OpenApiParameter("rm", int),
            OpenApiParameter(
                "context", bool, description="Context-sized rows without free-text notes"
            ),
        ],
        responses={200: s.ActivitySerializer(many=True)},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        tags=[TAG], request=s.ActivityInputSerializer, responses={201: s.ActivitySerializer, **_ERR}
    )
    def post(self, request):
        if not request.user.has_perm(perms.WORK_OWN_ACTIVITIES):
            raise services.CrmNotAllowed()
        ser = s.ActivityInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        activity = services.log_activity(
            actor=request.user,
            client_id=d.pop("client"),
            opportunity_id=d.pop("opportunity", None),
            corrects_id=d.pop("corrects", None),
            **d,
        )
        return Response(self.get_serializer(activity).data, status=status.HTTP_201_CREATED)


class OpportunityListView(_ListCreate):
    permission_classes = [READERS]
    serializer_class = s.OpportunitySerializer
    selector = staticmethod(selectors.opportunities)

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("stage", str), OpenApiParameter("client", int)],
        responses={200: s.OpportunitySerializer(many=True)},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        tags=[TAG],
        request=s.OpportunityInputSerializer,
        responses={201: s.OpportunitySerializer, **_ERR},
    )
    def post(self, request):
        if not request.user.has_perm(perms.WORK_OWN_ACTIVITIES):
            raise services.CrmNotAllowed()
        ser = s.OpportunityInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        opp = services.create_opportunity(
            actor=request.user, client_id=d.pop("client", None), lead_id=d.pop("lead", None), **d
        )
        return Response(self.get_serializer(opp).data, status=status.HTTP_201_CREATED)


class OpportunityCloseView(GenericAPIView):
    permission_classes = [WRITERS]
    serializer_class = s.OpportunityCloseSerializer

    @extend_schema(tags=[TAG], responses={200: s.OpportunitySerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        opp = services.close_opportunity(
            actor=request.user, opportunity_id=pk, **ser.validated_data
        )
        return Response(s.OpportunitySerializer(opp).data)


class IapListView(_ListCreate):
    permission_classes = [READERS]
    serializer_class = s.IapSerializer
    selector = staticmethod(selectors.iaps)

    @extend_schema(tags=[TAG], responses={200: s.IapSerializer(many=True)})
    def get(self, request):
        return self._list(request)

    @extend_schema(
        tags=[TAG], request=s.IapInputSerializer, responses={201: s.IapSerializer, **_ERR}
    )
    def post(self, request):
        if not request.user.has_perm(perms.WORK_OWN_ACTIVITIES):
            raise services.CrmNotAllowed()
        ser = s.IapInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        iap = services.create_iap(actor=request.user, **ser.validated_data)
        return Response(self.get_serializer(iap).data, status=status.HTTP_201_CREATED)


class IapStepView(GenericAPIView):
    permission_classes = [WRITERS]
    serializer_class = s.IapStepInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.IapSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        iap = services.advance_iap(actor=request.user, iap_id=pk, **ser.validated_data)
        return Response(s.IapSerializer(iap).data)


class IapSessionView(GenericAPIView):
    permission_classes = [WRITERS]
    serializer_class = s.IapSessionInputSerializer

    @extend_schema(tags=[TAG], responses={201: s.IapSessionSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        session = services.record_iap_session(actor=request.user, iap_id=pk, **ser.validated_data)
        return Response(s.IapSessionSerializer(session).data, status=status.HTTP_201_CREATED)


class IapReviewQueueView(GenericAPIView):
    """N5 (27 Oct 2026): HR's queue of IAP sessions to verify (?state=pending, the default) or
    already decided (?state=decided)."""

    permission_classes = [require_perm(perms.VERIFY_IAP_SESSION)]
    serializer_class = s.IapReviewSessionSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("state", str, required=False)],
        responses={200: s.IapReviewSessionSerializer(many=True)},
    )
    def get(self, request):
        from ..models import IapSession

        qs = IapSession.objects.select_related("engagement__rm").order_by("filed_at", "id")
        if request.query_params.get("state") == "decided":
            qs = qs.filter(decision__isnull=False).order_by("-decision__decided_at", "-id")
        else:
            qs = qs.filter(decision__isnull=True)
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class IapSessionDecideView(GenericAPIView):
    """N5: HR verifies or rejects (with a reason) one session's evidence, once."""

    permission_classes = [require_perm(perms.VERIFY_IAP_SESSION)]
    serializer_class = s.IapDecisionInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.IapReviewSessionSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        session = services.decide_iap_session(
            actor=request.user, session_id=pk, **ser.validated_data
        )
        return Response(s.IapReviewSessionSerializer(session).data)


class TransactionListView(_ListCreate):
    permission_classes = [TransactionReaders]  # CRM readers + department verifiers (N4)
    serializer_class = s.TransactionSerializer
    selector = staticmethod(selectors.transactions)

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("status", str),
            OpenApiParameter("client", int),
            OpenApiParameter("rm", int),
            OpenApiParameter("q", str),
        ],
        responses={200: s.TransactionSerializer(many=True)},
    )
    def get(self, request):
        return self._list(request)

    @extend_schema(
        tags=[TAG],
        request=s.TransactionInputSerializer,
        responses={
            201: s.TransactionSerializer,
            202: IntakeReceiptSerializer,
            **_ERR,
        },
    )
    def post(self, request):
        if not request.user.has_perm(perms.WORK_OWN_ACTIVITIES):
            raise services.CrmNotAllowed()
        ser = s.TransactionInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        idempotency_key = d.pop("idempotency_key", None)
        arguments = {
            "actor": request.user,
            "client_id": d.pop("client"),
            "opportunity_id": d.pop("opportunity", None),
            **d,
        }
        # Digital Marketing access (role, group or direct grant): EVERY submission waits for
        # an independent reviewer, whatever its reference. The same 202 for each one.
        if confidentiality.is_restricted_viewer(request.user):
            intake = transaction_intake.submit_intake(idempotency_key=idempotency_key, **arguments)
            receipt = {"id": intake.pk, "message": transaction_intake.RECEIVED_MESSAGE}
            return Response(IntakeReceiptSerializer(receipt).data, status=status.HTTP_202_ACCEPTED)
        txn = services.submit_transaction(**arguments)
        return Response(self.get_serializer(txn).data, status=status.HTTP_201_CREATED)


class TransactionDecideView(GenericAPIView):
    permission_classes = [TransactionVerifiers]  # role or department verifier (N4)
    serializer_class = s.TransactionDecisionSerializer

    @extend_schema(tags=[TAG], responses={200: s.TransactionSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        txn = services.decide_transaction(actor=request.user, txn_id=pk, **ser.validated_data)
        return Response(s.TransactionSerializer(txn).data)


class TransactionReverseView(GenericAPIView):
    permission_classes = [TransactionVerifiers]  # role or department verifier (N4)
    serializer_class = s.TransactionReverseSerializer

    @extend_schema(tags=[TAG], responses={200: s.TransactionSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        txn = services.reverse_transaction(actor=request.user, txn_id=pk, **ser.validated_data)
        return Response(s.TransactionSerializer(txn).data)


class TransactionCommissionView(GenericAPIView):
    permission_classes = [TransactionVerifiers]  # role or department verifier (N4)
    serializer_class = s.CommissionSerializer

    @extend_schema(tags=[TAG], responses={200: s.TransactionSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        txn = services.record_commission(actor=request.user, txn_id=pk, **ser.validated_data)
        return Response(s.TransactionSerializer(txn).data)


class MyDashboardView(GenericAPIView):
    permission_classes = [WRITERS, AggregateAccess]
    serializer_class = s.RmSummarySerializer

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("year", int, required=True),
            OpenApiParameter("month", int, required=True),
        ],
    )
    def get(self, request):
        q = s.MonthQuerySerializer(data=request.query_params)
        q.is_valid(raise_exception=True)
        employee = getattr(request.user, "employee", None)
        if employee is None:
            raise services.CrmNotFound()
        return Response(
            self.get_serializer(
                dashboards.rm_summary(
                    employee,
                    q.validated_data["year"],
                    q.validated_data["month"],
                    viewer=request.user,
                )
            ).data
        )


class MyDayDashboardView(GenericAPIView):
    """RM daily KPI tracker (24 Oct 2026): the signed-in RM's own day and month-to-date figures
    with the targets the KRA engine resolves. The employee is always request.user.employee; no
    employee can be chosen. Read-only."""

    permission_classes = [WRITERS, AggregateAccess]
    serializer_class = s.RmDaySummarySerializer

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter(
                "date",
                OpenApiTypes.DATE,
                required=False,
                description="IST date (YYYY-MM-DD); default today",
            )
        ],
        responses={200: s.RmDaySummarySerializer, **_ERR},
    )
    def get(self, request):
        from django.utils import timezone

        from apps.core.timeutils import to_ist

        from ..daily import NoEmployeeRecord, rm_day_summary

        q = s.DayQuerySerializer(data=request.query_params)
        q.is_valid(raise_exception=True)
        employee = getattr(request.user, "employee", None)
        if employee is None:
            raise NoEmployeeRecord()
        now = timezone.now()
        day = q.validated_data.get("date") or to_ist(now).date()
        summary = rm_day_summary(employee, day, now=now, viewer=request.user)
        return Response(self.get_serializer(summary).data)


class RmOverviewView(GenericAPIView):
    permission_classes = [require_perm(perms.VIEW_RM_DASHBOARDS), AggregateAccess]
    serializer_class = s.RmSummarySerializer
    pagination_class = None

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("year", int, required=True),
            OpenApiParameter("month", int, required=True),
        ],
        responses={200: s.RmSummarySerializer(many=True)},
    )
    def get(self, request):
        q = s.MonthQuerySerializer(data=request.query_params)
        q.is_valid(raise_exception=True)
        return Response(
            self.get_serializer(
                dashboards.rms_overview(
                    q.validated_data["year"], q.validated_data["month"], viewer=request.user
                ),
                many=True,
            ).data
        )


# --- R-06 (round 2): Admin management of the CRM option lists ----------------------------------


class CategoryAdminListView(GenericAPIView):
    permission_classes = [require_perm(perms.MANAGE_CRM_OPTIONS)]
    serializer_class = s.ProductCategorySerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.ProductCategorySerializer(many=True)})
    def get(self, request):  # every category, the retired ones included
        return Response(self.get_serializer(ProductCategory.objects.all(), many=True).data)

    @extend_schema(
        tags=[TAG],
        request=s.ProductCategoryInputSerializer,
        responses={201: s.ProductCategorySerializer, **_ERR},
    )
    def post(self, request):
        ser = s.ProductCategoryInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        item = options.save_category(actor=request.user, **ser.validated_data)
        return Response(self.get_serializer(item).data, status=status.HTTP_201_CREATED)


class CategoryAdminDetailView(GenericAPIView):
    permission_classes = [require_perm(perms.MANAGE_CRM_OPTIONS)]
    serializer_class = s.ProductCategoryInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.ProductCategorySerializer, **_ERR})
    def patch(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = {k: v for k, v in ser.validated_data.items() if k != "code"}
        item = options.save_category(actor=request.user, category_id=pk, **data)
        return Response(s.ProductCategorySerializer(item).data)


class ActivityKindAdminListView(GenericAPIView):
    permission_classes = [require_perm(perms.MANAGE_CRM_OPTIONS)]
    serializer_class = s.ActivityKindSerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.ActivityKindSerializer(many=True)})
    def get(self, request):
        return Response(self.get_serializer(ActivityKind.objects.all(), many=True).data)

    @extend_schema(
        tags=[TAG],
        request=s.ActivityKindInputSerializer,
        responses={201: s.ActivityKindSerializer, **_ERR},
    )
    def post(self, request):
        ser = s.ActivityKindInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        item = options.save_activity_kind(actor=request.user, **ser.validated_data)
        return Response(self.get_serializer(item).data, status=status.HTTP_201_CREATED)


class ActivityKindAdminDetailView(GenericAPIView):
    permission_classes = [require_perm(perms.MANAGE_CRM_OPTIONS)]
    serializer_class = s.ActivityKindInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.ActivityKindSerializer, **_ERR})
    def patch(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = {k: v for k, v in ser.validated_data.items() if k != "code"}
        item = options.save_activity_kind(actor=request.user, kind_id=pk, **data)
        return Response(s.ActivityKindSerializer(item).data)


class FlowReportView(GenericAPIView):
    """Phase 3: read-only verified-transaction flows by approved classification (investment
    inflows, SIP run-rate, insurance / loan booked, unclassified), with category / client / RM
    totals, optional month or quarter series and an as-of view. Outflows are "not recorded" and
    Net Flow "unavailable". Scope is exactly the transaction list's (crm.selectors.transactions):
    the filters only narrow it."""

    # the same readers as the transaction list
    permission_classes = [TransactionReaders, AggregateAccess]
    serializer_class = s.FlowQuerySerializer

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("start_date", str),
            OpenApiParameter("end_date", str),
            OpenApiParameter("client", int),
            OpenApiParameter("rm", int),
            OpenApiParameter("category", str),
            OpenApiParameter("as_of", str),
            OpenApiParameter("group_by", str, enum=["month", "quarter"]),
        ],
        responses={200: OpenApiTypes.OBJECT, **_ERR},
    )
    def get(self, request):
        query = s.FlowQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        return Response(flows.report(request.user, **query.validated_data))
