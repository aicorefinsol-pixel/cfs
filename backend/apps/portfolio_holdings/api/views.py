"""Verified-holdings read API (Package 2): ONE read-only endpoint.

    GET /api/v1/clients/<id>/holdings/   ->  {"state", "rows", "baseline", "sip_mandates", "totals"}

Order of checks (each is independent and none trusts the frontend):
  1. PORTFOLIO_BASELINE_ENABLED must be exactly true, else 404 for everyone (the feature does not
     exist). Checked first, before authentication details leak anything.
  2. The caller must be authenticated and hold a holdings-reading role (access.can_view_holdings):
     an RM, an Admin or a Boss. A department-only reader (KYC / Operations), HR, Digital Marketing
     and
     MIS get 403 and never receive holdings data.
  3. The client must be visible to the caller (clients.selectors.visible_clients): an RM sees only
  the
     clients assigned to them; anything else answers 404.
GET only. Nothing here writes, and nothing reads the official financial-metric tables."""

from drf_spectacular.utils import extend_schema
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.clients import selectors as client_selectors
from apps.clients.errors import ClientNotFound
from apps.core.serializers import ErrorSerializer
from apps.portfolio_changes.api.views import PortfolioBaselineEnabled

from .. import access, selectors
from . import serializers as s


class HoldingsReader(BasePermission):
    message = "Client holdings are not available to your role."

    def has_permission(self, request, view):
        return access.can_view_holdings(request.user)


class ClientHoldingsView(APIView):
    permission_classes = [PortfolioBaselineEnabled, IsAuthenticated, HoldingsReader]

    @extend_schema(
        tags=["portfolio holdings"],
        responses={200: s.HoldingsSerializer, 403: ErrorSerializer, 404: ErrorSerializer},
    )
    def get(self, request, pk):
        client = client_selectors.visible_clients(request.user).filter(pk=pk).first()
        if client is None:
            raise ClientNotFound()
        return Response(s.HoldingsSerializer(selectors.holdings_for_client(client)).data)
