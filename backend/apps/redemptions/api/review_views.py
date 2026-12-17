"""Portfolio-review declarations API (Package 8). Reachable only while REDEMPTIONS_ENABLED is on.

Thin: the views admit the caller and hand the body to `portfolio_updates.declare_items` /
`withdraw_declaration`, which decide ownership, draft state, client, PENDING status, evidence and
duplicates in one transaction. A declaration never covers an item: only the Admin's approval of the
review does (`on_review_approved`), and only when the round was submitted after the redemption
was verified. The answer is the privacy-safe state of the review's redemption items."""

from drf_spectacular.utils import extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.serializers import ErrorSerializer

from .. import portfolio_updates, review_items
from . import review_serializers as s
from .views import RedemptionsEnabled

TAG = "portfolio updates"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}
BASE = [RedemptionsEnabled, IsAuthenticated]


def _state(request, review_id):
    review = review_items.visible_review(request.user, review_id)
    data = review_items.state(request.user, review)
    return Response(s.ReviewRedemptionStateSerializer(data).data)


class ReviewRedemptionItemsView(APIView):
    permission_classes = BASE

    @extend_schema(tags=[TAG], responses={200: s.ReviewRedemptionStateSerializer, **_ERR})
    def get(self, request, review_id):
        return _state(request, review_id)


class ReviewRedemptionDeclareView(GenericAPIView):
    permission_classes = BASE
    serializer_class = s.ReviewRedemptionDeclareSerializer

    @extend_schema(
        tags=[TAG],
        request=s.ReviewRedemptionDeclareSerializer,
        responses={200: s.ReviewRedemptionStateSerializer, **_ERR},
    )
    def post(self, request, review_id):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        review_items.visible_review(request.user, review_id)  # unreadable -> 404 before anything
        portfolio_updates.declare_items(
            actor=request.user,
            review_id=review_id,
            declarations=[dict(row) for row in ser.validated_data["declarations"]],
        )
        return _state(request, review_id)


class ReviewRedemptionWithdrawView(GenericAPIView):
    permission_classes = BASE
    serializer_class = s.ReviewRedemptionWithdrawSerializer

    @extend_schema(
        tags=[TAG],
        request=s.ReviewRedemptionWithdrawSerializer,
        responses={200: s.ReviewRedemptionStateSerializer, **_ERR},
    )
    def post(self, request, review_id):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        review_items.visible_review(request.user, review_id)
        portfolio_updates.withdraw_declaration(
            actor=request.user, review_id=review_id, item_id=ser.validated_data["item"]
        )
        return _state(request, review_id)
