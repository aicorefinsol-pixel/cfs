"""P3/P4 (27 Oct 2026): My Schedule endpoints. RM only (crm.work_own_activities); every query
and change is limited to the signed-in RM's own bookings (another RM's booking answers 404)."""

from datetime import date

from django.http import FileResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import FieldValidationError
from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer

from .. import iap_handover, perms, schedule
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


class IapHandoverSubmitView(GenericAPIView):
    """Attach the attendance sheet of the session that was held and hand it over to Digital
    Marketing; the session is filed and its R12 result recorded."""

    permission_classes = [RMS]
    serializer_class = s.IapHandoverInputSerializer
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        tags=[TAG],
        request={"multipart/form-data": s.IapHandoverInputSerializer},
        responses={200: s.IapScheduledSessionSerializer, **_ERR},
    )
    def post(self, request, pk):
        data = self.get_serializer(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        iap_handover.submit_handover(
            actor=request.user,
            scheduled_id=pk,
            version=values["version"],
            held_on=values["held_on"],
            attendee_count=values["attendee_count"],
            upload=values["file"],
            notes=values.get("notes", ""),
            confirm_distinct=values.get("confirm_distinct", False),
        )
        scheduled = schedule.own_scheduled_iap(request.user, pk)
        return Response(s.IapScheduledSessionSerializer(scheduled).data)


class IapHandoverFileView(APIView):
    """Private download of the attendance sheet: the RM who submitted it, Digital Marketing (once
    handed over) and Admin/Boss."""

    permission_classes = [IsAuthenticated]  # the row-level rule is can_download (404 otherwise)

    @extend_schema(tags=[TAG], responses={200: bytes, 404: ErrorSerializer})
    def get(self, request, pk):
        from ..models import IapHandover
        from ..services import CrmNotFound

        row = (
            IapHandover.objects.select_related("scheduled_session__engagement__rm")
            .filter(pk=pk)
            .first()
        )
        if row is None or not iap_handover.can_download(request.user, row):
            raise CrmNotFound()
        iap_handover.record_download(request.user, row)
        return FileResponse(row.file.open("rb"), as_attachment=True, filename=row.original_filename)


class IapTaskHandoverView(APIView):
    """The handover behind a pamphlet task, found from the TASK (the DM never needs a handover
    id): who submitted, when, the attendee count and R12 result, plus the secure download link."""

    permission_classes = [
        IsAuthenticated
    ]  # the row-level rule is handover_for_task (404 otherwise)

    @extend_schema(tags=[TAG], responses={200: dict, 404: ErrorSerializer})
    def get(self, request, task_id):
        from ..services import CrmNotFound

        row = iap_handover.handover_for_task(request.user, task_id)
        if row is None:
            raise CrmNotFound()
        session = row.session
        return Response(
            {
                "company": row.scheduled_session.engagement.company,
                "rm_name": row.scheduled_session.engagement.rm.full_name,
                "held_on": session.held_on,
                "attendee_count": session.attendee_count,
                "submitted_at": row.submitted_at,
                "original_filename": row.original_filename,
                "size_bytes": row.size_bytes,
                "download_url": f"/api/v1/crm/iap-tasks/{task_id}/attendance-sheet/",
            }
        )


class IapTaskAttendanceSheetView(APIView):
    """Private download of the attendance sheet through the pamphlet task."""

    permission_classes = [IsAuthenticated]

    @extend_schema(tags=[TAG], responses={200: bytes, 404: ErrorSerializer})
    def get(self, request, task_id):
        from ..services import CrmNotFound

        row = iap_handover.handover_for_task(request.user, task_id)
        if row is None:
            raise CrmNotFound()
        iap_handover.record_download(request.user, row, via_task=task_id)
        return FileResponse(row.file.open("rb"), as_attachment=True, filename=row.original_filename)
