"""RM Workspace endpoints (read only). Gated by the same permission as My leads."""

from datetime import UTC, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.core.permissions import require_perm
from apps.leads import perms as lead_perms

from .. import rm_workspace


class WorkspaceFollowUpSerializer(serializers.Serializer):
    lead_type = serializers.ChoiceField(choices=["DM_ASSIGNED", "BUSINESS"])
    lead_id = serializers.IntegerField()
    ref = serializers.CharField()
    name = serializers.CharField()
    phone = serializers.CharField(allow_blank=True)
    city = serializers.CharField(allow_blank=True)
    product = serializers.CharField(allow_null=True)
    due_at = serializers.DateTimeField()
    call_id = serializers.IntegerField(allow_null=True)
    followup_id = serializers.IntegerField(allow_null=True)
    note = serializers.CharField(allow_blank=True)
    outcome = serializers.CharField(allow_null=True)


class _Counts(serializers.Serializer):
    overdue = serializers.IntegerField()
    today = serializers.IntegerField()
    upcoming = serializers.IntegerField()


class WorkspaceFollowUpsSerializer(serializers.Serializer):
    as_of = serializers.DateTimeField()
    counts = _Counts()
    overdue = WorkspaceFollowUpSerializer(many=True)
    today = WorkspaceFollowUpSerializer(many=True)
    upcoming = WorkspaceFollowUpSerializer(many=True)


SNAPSHOT_TOLERANCE = timedelta(minutes=30)


def parse_snapshot(raw, now=None):
    """The `as_of` a client sends back with Load more. Accepted only when it is a timezone-aware
        ISO timestamp within 30 minutes of the
    server clock; anything else (missing, malformed, naive, far past or future) yields None and the
    caller starts a NEW snapshot, which the
    client sees as a changed `as_of`. Returned in UTC so every request that reuses it classifies
    and answers with the same instant."""
    if not raw:
        return None
    try:
        value = parse_datetime(str(raw).strip())
    except (ValueError, OverflowError):
        return None
    if value is None or value.tzinfo is None or value.utcoffset() is None:
        return None
    now = now or timezone.now()
    if abs(now - value) > SNAPSHOT_TOLERANCE:
        return None
    return value.astimezone(UTC)


class RmWorkspaceFollowUpsView(GenericAPIView):
    permission_classes = [require_perm(lead_perms.WORK_OWN_LEADS)]
    serializer_class = WorkspaceFollowUpsSerializer

    @extend_schema(
        tags=["rm workspace"],
        responses={200: WorkspaceFollowUpsSerializer},
        parameters=[
            OpenApiParameter(
                "section",
                str,
                description="overdue | today | upcoming: fill only this section (load more).",
            ),
            OpenApiParameter(
                "offset",
                int,
                description="Rows of the section already shown (default 0, at most 10000).",
            ),
            OpenApiParameter(
                "as_of",
                str,
                description=(
                    "The snapshot time returned by the first request. Load "
                    "more sends it back so every page is classified "
                    "at the same instant. Must be timezone-aware and within "
                    "30 minutes of the server clock, otherwise a new "
                    "snapshot is made."
                ),
            ),
        ],
    )
    def get(self, request):
        section = request.query_params.get("section")
        if section not in (None, "", "overdue", "today", "upcoming"):
            section = None
        try:
            offset = min(max(int(request.query_params.get("offset", 0)), 0), 10_000)
        except (TypeError, ValueError):
            offset = 0
        return Response(
            self.get_serializer(
                rm_workspace.follow_ups(
                    request.user,
                    now=parse_snapshot(request.query_params.get("as_of")),
                    offset=offset,
                    section=section or None,
                )
            ).data
        )
