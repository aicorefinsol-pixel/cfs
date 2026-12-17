"""Portfolio update obligations API (Phase 5, package 3). The module is reachable only while
REDEMPTIONS_ENABLED is on (404 for everyone otherwise, like the rest of the module). Reads are
scoped server-side by `selectors.visible_portfolio_updates` (the responsible RM, the escalation
recipients, view-all roles and the Operations handlers); a record the caller may not read is a 404.
Marking an obligation unable to assess (and resuming it) is the responsible RM alone."""

from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.generics import GenericAPIView, ListAPIView, RetrieveAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.serializers import ErrorSerializer
from apps.core.timeutils import to_ist

from .. import access, portfolio_updates, privacy, selectors
from ..models import ObligationKind, ObligationStatus
from . import serializers as s

TAG = "portfolio updates"
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}


class RedemptionsEnabled(BasePermission):
    """Checked first: with the module switched off these endpoints do not exist."""

    def has_permission(self, request, view):
        if not getattr(settings, "REDEMPTIONS_ENABLED", False):
            raise NotFound()
        return True


def _today():
    return to_ist(timezone.now()).date()


class PortfolioUpdateListView(ListAPIView):
    permission_classes = [RedemptionsEnabled, IsAuthenticated]
    serializer_class = s.PortfolioUpdateSerializer

    def get_queryset(self):
        qs = selectors.visible_portfolio_updates(self.request.user)
        params = self.request.query_params
        status = params.get("status")
        if status:
            if status not in ObligationStatus.values:
                raise FieldValidationError(fields={"status": ["Choose a valid status."]})
            qs = qs.filter(status=status)
        elif params.get("open") in ("1", "true"):
            qs = qs.filter(status__in=portfolio_updates.OPEN)
        kind = params.get("kind")
        if kind:
            if kind not in ObligationKind.values:
                raise FieldValidationError(fields={"kind": ["Choose a valid kind."]})
            qs = qs.filter(kind=kind)
        if params.get("client"):
            if not params["client"].isdigit():
                raise FieldValidationError(fields={"client": ["Give a client id."]})
            qs = qs.filter(client_id=int(params["client"]))
        return qs.order_by("-opened_at", "-id")

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("status", str),
            OpenApiParameter("kind", str),
            OpenApiParameter("client", int),
            OpenApiParameter("open", bool),
        ],
        responses={200: s.PortfolioUpdateSerializer(many=True), **_ERR},
    )
    def get(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.get_queryset())
        today = _today()
        rows = [selectors.portfolio_update_row(o, today) for o in page]
        return self.get_paginated_response(self.get_serializer(rows, many=True).data)


class PortfolioUpdateDetailView(RetrieveAPIView):
    permission_classes = [RedemptionsEnabled, IsAuthenticated]
    serializer_class = s.PortfolioUpdateDetailSerializer

    @extend_schema(tags=[TAG], responses={200: s.PortfolioUpdateDetailSerializer, **_ERR})
    def get(self, request, pk):
        obligation = selectors.visible_portfolio_updates(request.user).filter(pk=pk).first()
        if obligation is None:
            raise NotFound()
        row = selectors.portfolio_update_row(obligation, _today())
        row["items"] = list(
            obligation.items.select_related("product_category", "frozen_rm").order_by(
                "basis_at", "pk"
            )
        )
        row["events"] = privacy.portfolio_events(
            obligation.events.select_related("actor", "actor__employee").order_by(
                "created_at", "pk"
            )
        )
        mine = access.is_responsible_rm(request.user, obligation)
        row["can_mark_unable"] = mine and obligation.status in portfolio_updates.OPEN
        row["can_resume"] = mine and obligation.status == ObligationStatus.UNABLE
        return Response(self.get_serializer(row).data)


class PortfolioUpdateUnableView(GenericAPIView):
    permission_classes = [RedemptionsEnabled, IsAuthenticated]
    serializer_class = s.PortfolioUpdateUnableSerializer

    @extend_schema(tags=[TAG], responses={200: s.PortfolioUpdateSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obligation = portfolio_updates.record_unable(
            actor=request.user,
            obligation_id=pk,
            reason=ser.validated_data["reason"],
            next_followup_on=ser.validated_data["next_followup_on"],
            version=ser.validated_data.get("version"),
        )
        obligation = selectors.visible_portfolio_updates(request.user).get(pk=obligation.pk)
        return Response(
            s.PortfolioUpdateSerializer(selectors.portfolio_update_row(obligation, _today())).data
        )


class PortfolioUpdateResumeView(GenericAPIView):
    permission_classes = [RedemptionsEnabled, IsAuthenticated]
    serializer_class = s.PortfolioUpdateResumeSerializer

    @extend_schema(tags=[TAG], responses={200: s.PortfolioUpdateSerializer, **_ERR})
    def post(self, request, pk):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obligation = portfolio_updates.resume_assessment(
            actor=request.user, obligation_id=pk, version=ser.validated_data.get("version")
        )
        obligation = selectors.visible_portfolio_updates(request.user).get(pk=obligation.pk)
        return Response(
            s.PortfolioUpdateSerializer(selectors.portfolio_update_row(obligation, _today())).data
        )
