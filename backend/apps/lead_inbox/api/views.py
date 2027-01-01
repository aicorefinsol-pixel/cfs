"""The signed-in user's own unread leads. No user parameter exists anywhere: counts are always
computed for request.user. 404 while LEAD_UNREAD_BADGE_ENABLED is off."""

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer
from apps.leads import perms as lead_perms

from .. import services
from . import serializers as s

TAG = ["lead inbox"]
_ERR = {403: ErrorSerializer, 404: ErrorSerializer}


class LeadInboxEnabled(BasePermission):
    def has_permission(self, request, view):
        if not settings.LEAD_UNREAD_BADGE_ENABLED:
            raise NotFound()
        return True


class UnreadSummaryView(GenericAPIView):
    permission_classes = [LeadInboxEnabled, IsAuthenticated]
    serializer_class = s.UnreadSummarySerializer

    @extend_schema(tags=TAG, responses={200: s.UnreadSummarySerializer, **_ERR})
    def get(self, request):
        return Response(s.UnreadSummarySerializer(services.summary(request.user)).data)


class MarkDmLeadReadView(GenericAPIView):
    permission_classes = [LeadInboxEnabled, require_perm(lead_perms.WORK_OWN_LEADS)]

    @extend_schema(tags=TAG, request=None, responses={204: None, **_ERR})
    def post(self, request, pk: int):
        services.mark_dm_read(request.user, pk)
        return Response(status=204)


class MarkBusinessLeadReadView(GenericAPIView):
    permission_classes = [LeadInboxEnabled, IsAuthenticated]

    @extend_schema(tags=TAG, request=None, responses={204: None, **_ERR})
    def post(self, request, pk: int):
        services.mark_business_read(request.user, pk)
        return Response(status=204)
