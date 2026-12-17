"""N6 (27 Oct 2026): RM Daily Action Center endpoints. GET only; the RM's own data only; 404
while ACTION_CENTER_ENABLED is off (the default), so nothing changes until it is switched on."""

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from apps.clients.confidentiality import AggregateAccess
from apps.core.serializers import ErrorSerializer
from apps.crm.daily import NoEmployeeRecord
from apps.leads import perms as lead_perms

from .. import cards
from . import serializers as s

TAG = "action center"
_ERR = {403: ErrorSerializer, 404: ErrorSerializer}


class ActionCenterEnabled(BasePermission):
    """Checked first: with the flag off the endpoints do not exist (404 for everyone)."""

    def has_permission(self, request, view):
        if not getattr(settings, "ACTION_CENTER_ENABLED", False):
            raise NotFound()
        return True


class RelationshipManagers(BasePermission):
    """Phase 1 cards are RM-only (holders of leads.work_own_leads), as in Rev 2.1."""

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.has_perm(lead_perms.WORK_OWN_LEADS)
        )


def _own_employee(user):
    employee = getattr(user, "employee", None)  # reverse one-to-one: None when not linked
    if employee is None or not employee.is_active:
        raise NoEmployeeRecord()
    return employee


class AwaitingFirstCallView(GenericAPIView):
    permission_classes = [ActionCenterEnabled, RelationshipManagers]
    serializer_class = s.AwaitingFirstCallSerializer

    @extend_schema(tags=[TAG], responses={200: s.AwaitingFirstCallSerializer, **_ERR})
    def get(self, request):
        _own_employee(request.user)
        return Response(s.AwaitingFirstCallSerializer(cards.awaiting_first_call(request.user)).data)


class MyWorkView(GenericAPIView):
    permission_classes = [ActionCenterEnabled, RelationshipManagers, AggregateAccess]
    serializer_class = s.MyWorkSerializer

    @extend_schema(tags=[TAG], responses={200: s.MyWorkSerializer, **_ERR})
    def get(self, request):
        _own_employee(request.user)
        return Response(s.MyWorkSerializer(cards.my_work(request.user)).data)


class PortfolioUpdatesView(GenericAPIView):
    """Redemption Phase 5 (package 3): the RM's own outstanding portfolio updates. Same gate as the
    other cards (ACTION_CENTER_ENABLED, RM-only). The actions (details, unable to assess) are the
    portfolio-updates API, whose own permissions apply."""

    permission_classes = [ActionCenterEnabled, RelationshipManagers, AggregateAccess]
    serializer_class = s.PortfolioUpdatesCardSerializer

    @extend_schema(tags=[TAG], responses={200: s.PortfolioUpdatesCardSerializer, **_ERR})
    def get(self, request):
        _own_employee(request.user)
        card = cards.portfolio_updates(request.user)
        return Response(s.PortfolioUpdatesCardSerializer(card).data)
