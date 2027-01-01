"""Read-only endpoint behind the Leads page Follow-ups panel (Loan and Operations)."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .. import follow_up_panel


class PanelEmployeeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()


class PanelDepartmentSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class PanelRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    lead_id = serializers.IntegerField()
    lead_no = serializers.CharField()
    name = serializers.CharField()
    department = PanelDepartmentSerializer()
    product = serializers.CharField()
    assigned_employee = PanelEmployeeSerializer(allow_null=True)
    due_at = serializers.DateTimeField()
    note = serializers.CharField(allow_blank=True)
    outcome = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    state = serializers.ChoiceField(choices=["OVERDUE", "TODAY", "UPCOMING", "COMPLETED"])
    closed_at = serializers.DateTimeField(allow_null=True)
    can_manage = serializers.BooleanField()


class PanelCountsSerializer(serializers.Serializer):
    overdue = serializers.IntegerField()
    today = serializers.IntegerField()
    upcoming = serializers.IntegerField()
    completed = serializers.IntegerField()


class FollowUpPanelSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    as_of = serializers.DateTimeField()
    departments = serializers.ListField(child=serializers.CharField())
    view = serializers.ChoiceField(choices=["pending", "completed"])
    counts = PanelCountsSerializer()
    truncated = serializers.BooleanField()
    results = PanelRowSerializer(many=True)


class FollowUpPanelView(GenericAPIView):
    """Any signed-in user may call it; the service decides what (if anything) they get back."""

    permission_classes = [IsAuthenticated]
    serializer_class = FollowUpPanelSerializer

    @extend_schema(
        tags=["sourcing"],
        responses={200: FollowUpPanelSerializer},
        parameters=[
            OpenApiParameter("view", str, description="pending (default) or completed"),
            OpenApiParameter("department", str, description="LOAN or OPS (Admin only narrows)"),
        ],
    )
    def get(self, request):
        completed = request.query_params.get("view") == "completed"
        dept = (request.query_params.get("department") or "").upper() or None
        return Response(
            follow_up_panel.follow_up_panel(request.user, completed=completed, department=dept)
        )
