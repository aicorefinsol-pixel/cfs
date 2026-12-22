"""Clients API. Every view declares its permission classes; the services re-check scope
(own client vs all clients) under a row lock. Not-yours and missing clients give the same 404."""

from django.db.models import Count
from django.http import FileResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.pagination import StandardPagination
from apps.core.permissions import require_any_perm, require_perm
from apps.core.serializers import ErrorSerializer
from apps.leads import perms as lead_perms
from apps.org import department_access

from .. import confidentiality, conversion, intake, perms, portfolio, selectors, services
from ..errors import ClientNotFound
from ..models import ClientChoice, PortfolioReview
from . import serializers as s

_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
_ROLE_READERS = require_any_perm(perms.WORK_OWN_CLIENTS, perms.VIEW_ALL_CLIENTS)


class READERS(_ROLE_READERS):
    """Client readers by role, plus department-wide KYC verifiers (N4, 27 Oct 2026: the
    Operations Team verifies onboarding / KYC). They read like MIS: PAN and mobile masked."""

    def has_permission(self, request, view):
        return super().has_permission(request, view) or department_access.verifies_kyc(request.user)


class KYC_VERIFIERS(BasePermission):  # noqa: N801 (named like the other permission constants)
    """K1 (28 Oct 2026): only the department KYC verifiers of the persisted verification rules
    (the Operations Team). A role permission (clients.update_kyc) admits nobody."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and selectors.can_record_kyc(user))


TAG = "clients"


class _NotBoss(BasePermission):
    """Admin-only portfolio review (30 Oct 2026): a Boss always also holds Admin and so inherits
    the review permissions, but has no authority in this workflow. The service re-checks."""

    def has_permission(self, request, view):
        return not portfolio._is_boss(request.user)


def final_authority(*codes: str) -> type[BasePermission]:
    """The final-decision gate (Release B D1): a non-Boss holder of at least one of `codes`, via
    the ONE central check portfolio.holds_final_authority. The services re-check per review."""

    class _FinalAuthority(BasePermission):
        required_perms = codes

        def has_permission(self, request, view):
            return any(portfolio.holds_final_authority(request.user, c) for c in codes)

    _FinalAuthority.__name__ = f"FinalAuthority[{','.join(codes)}]"
    return _FinalAuthority


def _client(request, pk):
    client = selectors.visible_clients(request.user).filter(pk=pk).first()
    if client is None:
        raise ClientNotFound()
    return client


class ClientListView(GenericAPIView):
    permission_classes = [READERS]
    serializer_class = s.ClientListSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("q", str),
            OpenApiParameter("is_active", str),
            OpenApiParameter("client_type", str),
            OpenApiParameter("potential", str),
            OpenApiParameter("kyc_status", str),
            OpenApiParameter("assigned_rm", int),
        ],
        responses={200: s.ClientListSerializer(many=True)},
    )
    def get(self, request):
        qs = selectors.search(
            selectors.visible_clients(request.user),
            request.query_params,
            minimal=selectors.is_department_only_reader(request.user),
        )
        page = self.paginate_queryset(qs.order_by("-id"))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class ClientDetailView(GenericAPIView):
    permission_classes = [READERS]
    serializer_class = s.ClientDetailSerializer

    @extend_schema(tags=[TAG], responses={200: s.ClientDetailSerializer, **_ERR})
    def get(self, request, pk):
        return Response(self.get_serializer(_client(request, pk)).data)

    @extend_schema(
        tags=[TAG],
        request=s.ClientUpdateSerializer,
        responses={200: s.ClientDetailSerializer, **_ERR},
    )
    def patch(self, request, pk):
        ser = s.ClientUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        version = data.pop("version")
        client = services.update_client(
            actor=request.user, client_id=pk, version=version, data=data
        )
        return Response(self.get_serializer(_client(request, client.pk)).data)


class ClientReassignView(GenericAPIView):
    permission_classes = [require_perm(perms.REASSIGN_CLIENT)]
    serializer_class = s.ClientReassignSerializer

    @extend_schema(tags=[TAG], responses={200: s.ClientDetailSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        client = services.reassign(
            actor=request.user,
            client_id=pk,
            rm_id=ser.validated_data["rm"],
            reason=ser.validated_data["reason"],
            version=ser.validated_data["version"],
        )
        return Response(s.ClientDetailSerializer(client, context={"request": request}).data)


class ClientActivationView(GenericAPIView):
    permission_classes = [require_perm(perms.DEACTIVATE_CLIENT)]
    serializer_class = s.ClientReasonSerializer
    active = True

    @extend_schema(tags=[TAG], responses={200: s.ClientDetailSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        client = services.set_active(
            actor=request.user,
            client_id=pk,
            active=self.active,
            reason=ser.validated_data["reason"],
            version=ser.validated_data["version"],
        )
        return Response(s.ClientDetailSerializer(client, context={"request": request}).data)


class ClientDeactivateView(ClientActivationView):
    permission_classes = [require_perm(perms.DEACTIVATE_CLIENT)]
    active = False


class ClientReactivateView(ClientActivationView):
    permission_classes = [require_perm(perms.DEACTIVATE_CLIENT)]
    active = True


class ClientKycView(GenericAPIView):
    permission_classes = [KYC_VERIFIERS]
    serializer_class = s.KycSerializer

    @extend_schema(tags=[TAG], responses={200: s.ClientDetailSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        client = services.set_kyc(actor=request.user, client_id=pk, **ser.validated_data)
        return Response(s.ClientDetailSerializer(client, context={"request": request}).data)


class ClientHistoryView(GenericAPIView):
    """RM-safe history: ClientEvent only (masked); never the Marketing lead feed or source.
    P5 (27 Oct 2026, review H3): role readers only - the events carry remarks, the lead
    reference and portfolio amounts, which a KYC-only reader (Operations) must not see."""

    permission_classes = [_ROLE_READERS]
    serializer_class = s.EventSerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.EventSerializer(many=True), **_ERR})
    def get(self, request, pk):
        client = _client(request, pk)
        return Response(self.get_serializer(client.events.select_related("actor"), many=True).data)


class PortfolioView(GenericAPIView):
    # P5 (27 Oct 2026): portfolio values are not part of the KYC duty - role readers only.
    permission_classes = [_ROLE_READERS]
    serializer_class = s.PortfolioRowSerializer
    pagination_class = None

    @extend_schema(tags=[TAG], responses={200: s.PortfolioRowSerializer(many=True), **_ERR})
    def get(self, request, pk):
        return Response(
            self.get_serializer(portfolio.portfolio_rows(_client(request, pk)), many=True).data
        )


class PortfolioMetricView(GenericAPIView):
    """Release B (30 Oct 2026): official values are never changed directly - the service
    refuses (409 portfolio_change_requires_review); propose the change through a review."""

    permission_classes = [_ROLE_READERS]  # P5: the service also checks who may edit
    serializer_class = s.PortfolioInputSerializer

    @extend_schema(
        tags=[TAG], responses={200: s.PortfolioRowSerializer(many=True), **_ERR}, deprecated=True
    )
    def put(self, request, pk, metric):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        portfolio.set_value(
            actor=request.user,
            client_id=pk,
            metric=metric,
            state=d["state"],
            as_of_date=d["as_of_date"],
            reason=d["reason"],
            amount=d.get("amount"),
            frequency=d.get("frequency") or "",
        )
        return Response(
            s.PortfolioRowSerializer(portfolio.portfolio_rows(_client(request, pk)), many=True).data
        )


class PortfolioChangesView(GenericAPIView):
    permission_classes = [_ROLE_READERS]  # P5
    serializer_class = s.PortfolioChangeSerializer
    pagination_class = None

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("limit", int)],
        responses={200: s.PortfolioChangeSerializer(many=True), **_ERR},
    )
    def get(self, request, pk):
        client = _client(request, pk)
        changes = client.portfolio_changes.select_related("actor")
        query = s.LimitQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        limit = query.validated_data.get("limit")
        if limit:  # Phase 4: the latest `limit` approved changes, newest first
            changes = changes.order_by("-created_at", "-id")[:limit]
        return Response(self.get_serializer(changes, many=True).data)


class ClientReviewListView(GenericAPIView):
    permission_classes = [_ROLE_READERS]  # P5
    serializer_class = s.ReviewSerializer
    pagination_class = None

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("summary", bool), OpenApiParameter("limit", int)],
        responses={200: s.ReviewSerializer(many=True), **_ERR},
    )
    def get(self, request, pk):
        client = _client(request, pk)
        if request.query_params.get("summary"):
            # Phase 4 Client Context: past reviews, newest first, with no per-review capability
            # queries (created_by / decided_by are joined and revisions are counted once).
            query = s.LimitQuerySerializer(data=request.query_params)
            query.is_valid(raise_exception=True)
            rows = (
                client.reviews.select_related("created_by", "decided_by")
                .annotate(revisions_n=Count("revisions"))
                .order_by("-review_date", "-id")
            )
            if query.validated_data.get("limit"):
                rows = rows[: query.validated_data["limit"]]
            return Response(s.ReviewHistoryRowSerializer(rows, many=True).data)
        reviews = client.reviews.select_related("client").prefetch_related("snapshot")
        return Response(self.get_serializer(reviews, many=True).data)

    @extend_schema(
        tags=[TAG], request=s.ReviewCreateSerializer, responses={201: s.ReviewSerializer, **_ERR}
    )
    def post(self, request, pk):
        ser = s.ReviewCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        review = portfolio.create_review(actor=request.user, client_id=pk, **ser.validated_data)
        return Response(self.get_serializer(review).data, status=status.HTTP_201_CREATED)


class ReviewSubmitView(GenericAPIView):
    permission_classes = [_ROLE_READERS]  # P5
    serializer_class = s.ReviewSubmitSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        review = portfolio.submit_review(actor=request.user, review_id=pk, **ser.validated_data)
        return Response(s.ReviewSerializer(review, context={"request": request}).data)


class ReviewSummarySubmitView(GenericAPIView):
    """19 Dec 2026: submit the draft round as a summary (Date - As of, Reason, Attachment)."""

    permission_classes = [_ROLE_READERS]
    serializer_class = s.ReviewSummarySubmitSerializer
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=[TAG], responses={200: s.ReviewSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        review = portfolio.submit_summary(actor=request.user, review_id=pk, **ser.validated_data)
        return Response(s.ReviewSerializer(review, context={"request": request}).data)


class ReviewSummaryDownloadView(GenericAPIView):
    """The attachment of one round: whoever can see the review, and the Operations employee who
    holds the task created from it."""

    permission_classes = [IsAuthenticated]
    serializer_class = s.SummarySerializer

    @extend_schema(tags=[TAG], responses={200: bytes, **_ERR})
    def get(self, request, pk, summary_id):
        from ..models import PortfolioReviewSummary

        row = (
            PortfolioReviewSummary.objects.select_related(
                "revision__review__client", "ops_task__assigned_to"
            )
            .filter(pk=summary_id, revision__review_id=pk)
            .first()
        )
        if row is None:
            raise ClientNotFound()
        review = row.revision.review
        task = row.ops_task
        is_ops_assignee = task is not None and task.assigned_to.user_id == request.user.pk
        visible = selectors.visible_clients(request.user).filter(pk=review.client_id).exists()
        if not (visible or is_ops_assignee):
            raise ClientNotFound()
        return FileResponse(
            row.attachment.open("rb"), as_attachment=True, filename=row.attachment_name
        )


def _review(request, pk):
    review = PortfolioReview.objects.select_related("client", "created_by").filter(pk=pk).first()
    if (
        review is None
        or not selectors.visible_clients(request.user).filter(pk=review.client_id).exists()
    ):
        raise ClientNotFound()
    return review


def _detail(request, pk):
    return Response(
        s.ReviewDetailSerializer(_review(request, pk), context={"request": request}).data
    )


class ReviewDetailView(GenericAPIView):
    """Release B: the complete review package (official values, revisions, decisions)."""

    permission_classes = [_ROLE_READERS]  # P5: never the KYC-only readers
    serializer_class = s.ReviewDetailSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewDetailSerializer, **_ERR})
    def get(self, request, pk):
        return _detail(request, pk)


class ReviewDraftView(GenericAPIView):
    """Release B: the proposer saves the proposed changes of their DRAFT revision."""

    permission_classes = [_ROLE_READERS]
    serializer_class = s.ReviewDraftSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewDetailSerializer, **_ERR})
    def put(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        portfolio.save_draft(
            actor=request.user,
            review_id=pk,
            version=d["version"],
            lines=[dict(x) for x in d["lines"]],
            notes=d.get("notes"),
            confirms_no_change=d.get("confirms_no_change", False),
        )
        return _detail(request, pk)


class ReviewReviseView(GenericAPIView):
    """Release B: after a return, open the next DRAFT revision (prefilled)."""

    permission_classes = [_ROLE_READERS]
    serializer_class = s.ReviewVersionSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewDetailSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        portfolio.revise_review(actor=request.user, review_id=pk, **ser.validated_data)
        return _detail(request, pk)


class ReviewRecommendView(GenericAPIView):
    """Retired: the single-Admin workflow has no recommend step (answers 409)."""

    permission_classes = [require_perm(perms.RECOMMEND_PORTFOLIO_REVIEW), _NotBoss]
    serializer_class = s.ReviewRecommendSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewDetailSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        portfolio.recommend_review(actor=request.user, review_id=pk, **ser.validated_data)
        return _detail(request, pk)


class ReviewReturnView(GenericAPIView):
    """A non-Boss Admin returns a submitted or recommended review to the proposer."""

    permission_classes = [
        final_authority(perms.RECOMMEND_PORTFOLIO_REVIEW, perms.APPROVE_PORTFOLIO_REVIEW)
    ]
    serializer_class = s.ReviewReturnSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewDetailSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        portfolio.return_review(actor=request.user, review_id=pk, **ser.validated_data)
        return _detail(request, pk)


class ReviewQueueView(GenericAPIView):
    """The Admin queue: SUBMITTED reviews (awaiting recommendation) and RECOMMENDED reviews
    (awaiting the final decision), oldest first. `status` narrows it to one of the two. A Boss
    holder is refused (403)."""

    permission_classes = [
        require_any_perm(perms.APPROVE_PORTFOLIO_REVIEW, perms.RECOMMEND_PORTFOLIO_REVIEW),
        _NotBoss,
    ]
    serializer_class = s.ReviewSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("status", str, enum=["SUBMITTED", "RECOMMENDED"])],
        responses={200: s.ReviewSerializer(many=True)},
    )
    def get(self, request):
        wanted = (request.query_params.get("status") or "").upper()
        statuses = (
            [wanted] if wanted in ("SUBMITTED", "RECOMMENDED") else ["SUBMITTED", "RECOMMENDED"]
        )
        qs = (
            PortfolioReview.objects.filter(status__in=statuses)
            .select_related("client", "created_by")
            .prefetch_related("snapshot")
            .order_by("submitted_at", "id")
        )
        qs = confidentiality.hide(qs, request.user)  # before pagination: counts agree
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class ReviewScheduleView(GenericAPIView):
    """The caller's clients with their portfolio-review due date and position. An RM sees only
    their currently assigned clients; an Admin may filter by RM; a Boss is refused (no part in
    the portfolio-review workflow)."""

    permission_classes = [
        require_any_perm(perms.WORK_OWN_CLIENTS, perms.MANAGE_ALL_CLIENTS),
        _NotBoss,
    ]
    serializer_class = s.ReviewScheduleRowSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("state", str, enum=list(selectors.REVIEW_SCHEDULE_STATES)),
            OpenApiParameter("rm", int),
        ],
        responses={200: s.ReviewScheduleRowSerializer(many=True), **_ERR},
    )
    def get(self, request):
        query = s.ReviewScheduleQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        rows = selectors.review_schedule(request.user, query.validated_data)
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class ReviewDecideView(GenericAPIView):
    """The Admin final decision (approve / reject) on a RECOMMENDED review; the same Admin who
    recommended it may take it. A Boss holder is refused (403)."""

    permission_classes = [final_authority(perms.APPROVE_PORTFOLIO_REVIEW)]
    serializer_class = s.ReviewDecisionSerializer

    @extend_schema(tags=[TAG], responses={200: s.ReviewSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        review = portfolio.decide_review(actor=request.user, review_id=pk, **ser.validated_data)
        return Response(s.ReviewSerializer(review, context={"request": request}).data)


class ChoiceListView(GenericAPIView):
    permission_classes = [
        require_any_perm(
            perms.WORK_OWN_CLIENTS,
            perms.VIEW_ALL_CLIENTS,
            perms.MANAGE_CLIENT_OPTIONS,
            lead_perms.WORK_OWN_LEADS,
        )
    ]
    serializer_class = s.ChoiceSerializer
    pagination_class = None

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("kind", str)],
        responses={200: s.ChoiceSerializer(many=True)},
    )
    def get(self, request):
        qs = ClientChoice.objects.all()
        if request.query_params.get("kind"):
            qs = qs.filter(kind=request.query_params["kind"])
        if not request.user.has_perm(perms.MANAGE_CLIENT_OPTIONS):
            qs = qs.filter(is_active=True)
        return Response(self.get_serializer(qs, many=True).data)

    @extend_schema(
        tags=[TAG], request=s.ChoiceInputSerializer, responses={201: s.ChoiceSerializer, **_ERR}
    )
    def post(self, request):
        ser = s.ChoiceInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        item = services.save_choice(actor=request.user, **ser.validated_data)
        return Response(self.get_serializer(item).data, status=status.HTTP_201_CREATED)


class ChoiceDetailView(GenericAPIView):
    permission_classes = [require_perm(perms.MANAGE_CLIENT_OPTIONS)]
    serializer_class = s.ChoiceUpdateSerializer

    @extend_schema(tags=[TAG], responses={200: s.ChoiceSerializer, **_ERR})
    def patch(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        item = services.save_choice(actor=request.user, choice_id=pk, **ser.validated_data)
        return Response(s.ChoiceSerializer(item).data)


# --- RM Add Client (the RM's own new client; no general lead access) --------------------------


class ClientAddAccessView(GenericAPIView):
    """Whether the signed-in user may use Add Client. Says nothing else."""

    permission_classes = [IsAuthenticated]
    serializer_class = s.ClientAddAccessSerializer

    @extend_schema(tags=[TAG], responses={200: s.ClientAddAccessSerializer})
    def get(self, request):
        return Response({"can_add": intake.can_add_client(request.user)})


class ClientIntakeView(GenericAPIView):
    permission_classes = [require_perm(perms.ADD_OWN_CLIENT)]
    serializer_class = s.ClientIntakeInputSerializer

    @extend_schema(
        tags=[TAG],
        request=s.ClientIntakeInputSerializer,
        responses={
            200: s.ClientIntakeResultSerializer,
            201: s.ClientIntakeResultSerializer,
            **_ERR,
        },
    )
    def post(self, request):
        client, created = intake.add_own_client(actor=request.user, data=request.data)
        return Response(
            s.ClientIntakeResultSerializer(client).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


# --- conversion (RM) and the Admin duplicate-mobile override ---------------------------------


class ConvertPrefillView(GenericAPIView):
    permission_classes = [require_perm(lead_perms.WORK_OWN_LEADS)]
    serializer_class = s.ConvertPrefillSerializer

    @extend_schema(tags=["my leads"], responses={200: s.ConvertPrefillSerializer, **_ERR})
    def get(self, request, pk):
        return Response(
            self.get_serializer(conversion.prefill(actor=request.user, lead_id=pk)).data
        )


class ConvertView(GenericAPIView):
    permission_classes = [require_perm(lead_perms.WORK_OWN_LEADS)]
    serializer_class = s.ConvertInputSerializer

    @extend_schema(tags=["my leads"], responses={201: s.ConvertResultSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        version = data.pop("version")
        client = conversion.convert(actor=request.user, lead_id=pk, version=version, data=data)
        return Response(s.ConvertResultSerializer(client).data, status=status.HTTP_201_CREATED)


class MobileOverrideView(GenericAPIView):
    permission_classes = [require_perm(perms.OVERRIDE_DUPLICATE_MOBILE)]
    serializer_class = s.MobileOverrideInputSerializer

    @extend_schema(tags=[TAG], responses={201: s.MobileOverrideSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        ov = conversion.approve_mobile_override(
            actor=request.user, lead_id=pk, **ser.validated_data
        )
        return Response(s.MobileOverrideSerializer(ov).data, status=status.HTTP_201_CREATED)
