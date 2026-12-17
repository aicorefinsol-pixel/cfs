"""P3/P4 (27 Oct 2026): My Schedule endpoints. RM only (crm.work_own_activities); every query
and change is limited to the signed-in RM's own bookings (another RM's booking answers 404)."""

from datetime import date

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer

from .. import perms, schedule
from ..models import IapScheduledSession, RmAppointment
from . import schedule_serializers as s

TAG = "my schedule"
RMS = require_perm(perms.WORK_OWN_ACTIVITIES)
_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}


def _day(value, field):
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise FieldValidationError(fields={field: ["Use the format YYYY-MM-DD."]}) from None


class MyScheduleView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.ScheduleEventSerializer
    pagination_class = None

    @extend_schema(
        tags=[TAG],
        parameters=[
            OpenApiParameter("from", str, required=False),
            OpenApiParameter("to", str, required=False),
        ],
        responses={200: s.ScheduleEventSerializer(many=True), **_ERR},
    )
    def get(self, request):
        events = schedule.feed(
            request.user,
            _day(request.query_params.get("from"), "from"),
            _day(request.query_params.get("to"), "to"),
        )
        return Response(s.ScheduleEventSerializer(events, many=True).data)


class AppointmentListView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.AppointmentInputSerializer

    @extend_schema(
        tags=[TAG],
        request=s.AppointmentInputSerializer,
        responses={201: s.AppointmentSerializer, **_ERR},
    )
    def post(self, request):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        appointment = schedule.book_appointment(actor=request.user, **data.validated_data)
        return Response(s.AppointmentSerializer(appointment).data, status=status.HTTP_201_CREATED)


class AppointmentDetailView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.AppointmentSerializer
    queryset = RmAppointment.objects.none()

    @extend_schema(tags=[TAG], responses={200: s.AppointmentSerializer, **_ERR})
    def get(self, request, pk):
        return Response(s.AppointmentSerializer(schedule.own_appointment(request.user, pk)).data)


class AppointmentRescheduleView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.RescheduleInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.AppointmentSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        appointment = schedule.reschedule_appointment(
            actor=request.user, appointment_id=pk, **data.validated_data
        )
        return Response(s.AppointmentSerializer(appointment).data)


class AppointmentCancelView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.CancelInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.AppointmentSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        appointment = schedule.cancel_appointment(
            actor=request.user, appointment_id=pk, **data.validated_data
        )
        return Response(s.AppointmentSerializer(appointment).data)


class AppointmentCompleteView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.VersionInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.AppointmentSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        appointment = schedule.complete_appointment(
            actor=request.user, appointment_id=pk, **data.validated_data
        )
        return Response(s.AppointmentSerializer(appointment).data)


class IapScheduleListView(GenericAPIView):
    """GET: the RM's scheduled IAP sessions (?status=); POST /crm/iaps/<pk>/schedule/ plans one."""

    permission_classes = [RMS]
    serializer_class = s.IapScheduledSessionSerializer
    pagination_class = None

    @extend_schema(
        tags=[TAG],
        parameters=[OpenApiParameter("status", str, required=False)],
        responses={200: s.IapScheduledSessionSerializer(many=True)},
    )
    def get(self, request):
        from ..services import _employee

        qs = (
            IapScheduledSession.objects.filter(engagement__rm=_employee(request.user))
            .select_related("engagement")
            .order_by("starts_at", "id")
        )
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return Response(s.IapScheduledSessionSerializer(qs, many=True).data)


class IapScheduleCreateView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.IapScheduleInputSerializer

    @extend_schema(tags=[TAG], responses={201: s.IapScheduledSessionSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        scheduled = schedule.schedule_iap(actor=request.user, iap_id=pk, **data.validated_data)
        return Response(
            s.IapScheduledSessionSerializer(scheduled).data, status=status.HTTP_201_CREATED
        )


class IapScheduleRescheduleView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.RescheduleInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.IapScheduledSessionSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        scheduled = schedule.reschedule_iap(
            actor=request.user, scheduled_id=pk, **data.validated_data
        )
        return Response(s.IapScheduledSessionSerializer(scheduled).data)


class IapScheduleCancelView(GenericAPIView):
    permission_classes = [RMS]
    serializer_class = s.CancelInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.IapScheduledSessionSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        scheduled = schedule.cancel_iap(actor=request.user, scheduled_id=pk, **data.validated_data)
        return Response(s.IapScheduledSessionSerializer(scheduled).data)


class IapScheduleFileView(GenericAPIView):
    """Record the session that took place (existing filing and HR verification apply)."""

    permission_classes = [RMS]
    serializer_class = s.IapFileInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.IapScheduledSessionSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        scheduled = schedule.file_scheduled_iap(
            actor=request.user, scheduled_id=pk, **data.validated_data
        )
        return Response(s.IapScheduledSessionSerializer(scheduled).data)


class IapScheduleLinkView(GenericAPIView):
    """Link the plan to a session the RM already filed directly (review M1)."""

    permission_classes = [RMS]
    serializer_class = s.IapLinkInputSerializer

    @extend_schema(tags=[TAG], responses={200: s.IapScheduledSessionSerializer, **_ERR})
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        scheduled = schedule.link_scheduled_iap(
            actor=request.user,
            scheduled_id=pk,
            version=data.validated_data["version"],
            session_id=data.validated_data["session"],
        )
        return Response(s.IapScheduledSessionSerializer(scheduled).data)
