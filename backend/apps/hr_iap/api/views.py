"""HR IAP API (/api/v1/hr-iap/). Thin: every rule lives in services.py / rotation.py and is
enforced there again; each view declares its own permission class."""

from django.db.models import Q
from django.http import FileResponse
from drf_spectacular.utils import extend_schema
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.leads import selectors as lead_selectors
from apps.org.models import Employee

from .. import access, rotation, services
from ..errors import HrIapNotFound
from ..models import EventStatus, HrIapEvent, HrIapSettings, IapEvidence, PreIapProspect
from . import presenters as p

TAG = "hr iap"


def _hr_event_qs(user):
    if access.is_hr(user):
        return HrIapEvent.objects.filter(hr_owner=access.employee_of(user))
    if access.can_read_all(user):
        return HrIapEvent.objects.all()
    if access.is_dm(user):
        return HrIapEvent.objects.filter(
            Q(status__in=services.HANDED_FAMILY) | Q(status=EventStatus.DATE_CONFIRMED)
        )
    return HrIapEvent.objects.none()


def _event_for(user, pk):
    try:
        return _hr_event_qs(user).select_related("hr_owner", "prospect").get(pk=pk)
    except HrIapEvent.DoesNotExist:
        raise HrIapNotFound() from None


def _ev(request, event):
    return Response(p.event_dict(event, request.user))


class AccessView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        u = request.user
        cfg = HrIapSettings.objects.filter(pk=1).first()
        return Response(
            {
                "is_hr": access.is_hr(u),
                "is_dm": access.is_dm(u),
                "can_read_all": access.can_read_all(u),
                "can_configure": access.can_configure(u),
                "dm_coordinator_id": cfg.dm_coordinator_id if cfg else None,
                "event_based_from": str(cfg.event_based_from)
                if cfg and cfg.event_based_from
                else None,
            }
        )


class ProspectListView(APIView):
    permission_classes = [access.IsHr]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        rows = PreIapProspect.objects.filter(owner=access.employee_of(request.user)).order_by("-id")
        return Response([p.prospect_dict(r) for r in rows])

    @extend_schema(tags=[TAG], request=dict, responses={201: dict})
    def post(self, request):
        prospect = services.create_prospect(actor=request.user, data=request.data)
        return Response(p.prospect_dict(prospect, detail=True), status=201)


class ProspectDetailView(APIView):
    permission_classes = [access.IsHr]

    @extend_schema(tags=[TAG], responses={200: dict}, operation_id="hr_iap_prospect_detail")
    def get(self, request, pk):
        try:
            prospect = PreIapProspect.objects.get(pk=pk, owner=access.employee_of(request.user))
        except PreIapProspect.DoesNotExist:
            raise HrIapNotFound() from None
        return Response(p.prospect_dict(prospect, detail=True))


class CallView(APIView):
    permission_classes = [access.IsHr]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        d = request.data
        prospect, event = services.log_call(
            actor=request.user,
            prospect_id=pk,
            called_at=d.get("called_at"),
            outcome=d.get("outcome"),
            notes=d.get("notes", ""),
            next_followup_at=d.get("next_followup_at"),
            not_interested_reason=d.get("not_interested_reason", ""),
            version=d.get("version"),
        )
        body = p.prospect_dict(prospect, detail=True)
        body["event_id"] = event.pk if event else None
        return Response(body)


class RescheduleFollowupView(APIView):
    permission_classes = [access.IsHr]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        prospect = services.reschedule_followup(
            actor=request.user,
            prospect_id=pk,
            new_at=request.data.get("next_followup_at"),
            reason=request.data.get("reason"),
            version=request.data.get("version"),
        )
        return Response(p.prospect_dict(prospect, detail=True))


class FollowupQueueView(APIView):
    permission_classes = [access.IsHr]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        services.send_due_reminders()  # idempotent: dedup key per prospect + follow-up time
        q = services.followup_queues(request.user)
        return Response({k: [p.prospect_dict(x) for x in v] for k, v in q.items()})


class EventListView(APIView):
    permission_classes = [access.IsAnyParticipant]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        qs = _hr_event_qs(request.user).select_related("hr_owner", "prospect")
        if request.query_params.get("status"):
            qs = qs.filter(status=request.query_params["status"])
        return Response([p.event_dict(e, request.user, brief=True) for e in qs[:300]])


class EventDetailView(APIView):
    permission_classes = [access.IsAnyParticipant]
    parser_classes = [JSONParser]

    @extend_schema(tags=[TAG], responses={200: dict}, operation_id="hr_iap_event_detail")
    def get(self, request, pk):
        return _ev(request, _event_for(request.user, pk))

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def patch(self, request, pk):
        data = dict(request.data)
        data.pop("version", None)
        event = services.update_event(
            actor=request.user, event_id=pk, version=request.data.get("version"), **data
        )
        return _ev(request, event)


class _EventAction(APIView):
    permission_classes = [access.IsHr]
    parser_classes = [JSONParser]

    def run(self, request, pk):  # pragma: no cover - overridden
        raise NotImplementedError

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        return _ev(request, self.run(request, pk))


class ConfirmDateView(_EventAction):
    permission_classes = [access.IsHr]

    def run(self, request, pk):
        d = request.data
        event, _ = services.confirm_date(
            actor=request.user,
            event_id=pk,
            event_date=d.get("event_date"),
            start_time=d.get("start_time"),
            end_time=d.get("end_time"),
            venue=d.get("venue"),
            title=d.get("title"),
            expected_attendees=d.get("expected_attendees"),
            mode=d.get("mode"),
            version=d.get("version"),
        )
        return event


class RescheduleEventView(_EventAction):
    permission_classes = [access.IsHr]

    def run(self, request, pk):
        d = request.data
        return services.reschedule_event(
            actor=request.user,
            event_id=pk,
            event_date=d.get("event_date"),
            start_time=d.get("start_time"),
            end_time=d.get("end_time"),
            reason=d.get("reason"),
            version=d.get("version"),
        )


class CancelEventView(_EventAction):
    permission_classes = [access.IsHr]

    def run(self, request, pk):
        return services.cancel_event(
            actor=request.user,
            event_id=pk,
            reason=request.data.get("reason"),
            version=request.data.get("version"),
        )


class SessionView(_EventAction):
    permission_classes = [access.IsHr]

    def run(self, request, pk):
        d = request.data
        return services.record_session(
            actor=request.user,
            event_id=pk,
            held=bool(d.get("held")),
            actual_date=d.get("actual_date"),
            actual_start=d.get("actual_start"),
            actual_end=d.get("actual_end"),
            attendees=d.get("attendees"),
            notes=d.get("notes", ""),
            cancel_reason=d.get("cancel_reason", ""),
            version=d.get("version"),
        )


class SubmitView(_EventAction):
    permission_classes = [access.IsHr]

    def run(self, request, pk):
        return services.submit_to_dm(
            actor=request.user, event_id=pk, version=request.data.get("version")
        )


class EvidenceUploadView(APIView):
    permission_classes = [access.IsHr]
    parser_classes = [MultiPartParser]

    @extend_schema(tags=[TAG], request=dict, responses={201: dict})
    def post(self, request, pk):
        upload = request.FILES.get("file")
        if upload is None:
            from apps.core.errors import FieldValidationError

            raise FieldValidationError(fields={"file": ["Choose a file."]})
        services.upload_evidence(
            actor=request.user, event_id=pk, kind=request.data.get("kind"), upload=upload
        )
        return Response(p.event_dict(_event_for(request.user, pk), request.user), status=201)


class EvidenceDownloadView(APIView):
    """Private download: HR owner, Admin/Boss, and Digital Marketing once the event was handed
    over."""

    permission_classes = [access.IsAnyParticipant]

    @extend_schema(tags=[TAG], responses={200: bytes})
    def get(self, request, pk):
        try:
            row = IapEvidence.objects.select_related("event").get(pk=pk)
        except IapEvidence.DoesNotExist:
            raise HrIapNotFound() from None
        event = _event_for(request.user, row.event_id)
        if (
            access.is_dm(request.user)
            and not access.can_read_all(request.user)
            and event.handed_over_at is None
        ):
            raise HrIapNotFound()
        return FileResponse(row.file.open("rb"), as_attachment=True, filename=row.original_filename)


# ---- Digital Marketing -----------------------------------------------------------------------
class DmHandoverListView(APIView):
    permission_classes = [access.IsDm]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        qs = HrIapEvent.objects.filter(status__in=services.HANDED_FAMILY).select_related(
            "hr_owner", "prospect"
        )
        return Response(
            [
                p.event_dict(e, request.user, brief=True)
                for e in qs.order_by("-handed_over_at")[:300]
            ]
        )


class DmScheduleView(APIView):
    permission_classes = [access.IsDm]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        from ..models import ScheduleEntry

        rows = (
            ScheduleEntry.objects.filter(is_cancelled=False)
            .select_related("event__hr_owner", "task")
            .order_by("event_date")
        )
        return Response([p.schedule_dict(r) for r in rows])


class DmRmListView(APIView):
    permission_classes = [access.IsDm]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        return Response(
            [{"id": e.pk, "name": e.full_name} for e in lead_selectors.assignable_rms()]
        )


class AcceptView(APIView):
    permission_classes = [access.IsDm]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        return _ev(request, rotation.accept_handover(actor=request.user, event_id=pk))


class RotationPreviewView(APIView):
    permission_classes = [access.IsDm]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        return Response(rotation.preview(actor=request.user, event_id=pk, rm_ids=_ids(request)))


class RotationCommitView(APIView):
    permission_classes = [access.IsDm]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        return Response(
            rotation.commit(
                actor=request.user,
                event_id=pk,
                rm_ids=_ids(request),
                token=request.data.get("token"),
            )
        )


class RotationResultView(APIView):
    permission_classes = [access.IsAnyParticipant]

    @extend_schema(tags=[TAG], responses={200: dict}, operation_id="hr_iap_detail_retrieve")
    def get(self, request, pk):
        return Response(rotation.result(_event_for(request.user, pk)))


class CompleteView(APIView):
    permission_classes = [access.IsAnyParticipant]

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def post(self, request, pk):
        return _ev(request, rotation.complete(actor=request.user, event_id=pk))


def _ids(request):
    raw = request.data.get("rm_ids") or []
    return [int(i) for i in raw if str(i).isdigit()]


# ---- Admin / Boss ----------------------------------------------------------------------------
class SettingsView(APIView):
    permission_classes = [access.IsConfigurer]

    @extend_schema(tags=[TAG], responses={200: dict})
    def get(self, request):
        from apps.org.models import Department

        cfg = HrIapSettings.objects.filter(pk=1).select_related("dm_coordinator").first()
        dm = Department.objects.filter(code="DM").first()
        candidates = (
            Employee.objects.filter(department=dm, is_active=True, user__is_active=True)
            if dm
            else []
        )
        return Response(
            {
                "dm_live": bool(dm and dm.is_live),
                "dm_coordinator_id": cfg.dm_coordinator_id if cfg else None,
                "event_based_from": str(cfg.event_based_from)
                if cfg and cfg.event_based_from
                else None,
                "candidates": [{"id": e.pk, "name": e.full_name} for e in candidates],
            }
        )

    @extend_schema(tags=[TAG], request=dict, responses={200: dict})
    def put(self, request):
        d = request.data
        if "dm_coordinator_id" in d:
            services.set_dm_coordinator(actor=request.user, employee_id=d.get("dm_coordinator_id"))
        if "event_based_from" in d:
            from datetime import date

            raw = d.get("event_based_from")
            services.set_event_based_from(
                actor=request.user, start=date.fromisoformat(raw) if raw else None
            )
        return self.get(request)
