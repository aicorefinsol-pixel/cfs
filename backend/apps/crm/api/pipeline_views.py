"""RM pipeline API (Dec 2026). Every view needs crm.work_own_activities; the service re-checks that
the pipeline item belongs to the caller."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers as sr
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.core.permissions import require_perm

from .. import perms, pipeline

TAG = "crm-pipeline"
WRITERS = require_perm(perms.WORK_OWN_ACTIVITIES)


class PipelineBaseIn(sr.Serializer):
    pass


class PipelineInterestedIn(PipelineBaseIn):
    lead = sr.IntegerField()
    note = sr.CharField(required=False, allow_blank=True, default="")


class PipelineClientOpenIn(PipelineBaseIn):
    client = sr.IntegerField()
    notes = sr.CharField(required=False, allow_blank=True, default="")
    potential_value = sr.CharField(required=False, allow_blank=True, default="")


class PipelineNotInterestedIn(PipelineBaseIn):
    reason = sr.CharField()
    evidence_kind = sr.CharField(required=False, allow_blank=True, default="")
    evidence_ref = sr.CharField(required=False, allow_blank=True, default="")
    denied_at = sr.DateTimeField(required=False, allow_null=True, default=None)


class PipelineNoteIn(PipelineBaseIn):
    note = sr.CharField(required=False, allow_blank=True, default="")


class PipelineGoalIn(PipelineNoteIn):
    goal_name = sr.CharField(required=False, allow_blank=True, default="", max_length=120)
    purpose = sr.CharField(required=False, allow_blank=True, default="", max_length=300)
    target_amount = sr.CharField(required=False, allow_blank=True, default="")
    target_date = sr.DateField(required=False, allow_null=True, default=None)
    horizon_years = sr.CharField(required=False, allow_blank=True, default="")
    preferences = sr.CharField(required=False, allow_blank=True, default="", max_length=500)


class PipelineCloseIn(PipelineBaseIn):
    outcome = sr.ChoiceField(choices=["WON", "LOST"])
    reason = sr.CharField(required=False, allow_blank=True, default="")
    version = sr.IntegerField(required=False)


class PipelineProposeIn(PipelineBaseIn):
    product = sr.CharField(max_length=10, help_text="SIP, LUMPSUM, INSURANCE or LOAN")
    expected_amount = sr.CharField(required=False, allow_blank=True, default="")
    notes = sr.CharField(required=False, allow_blank=True, default="")


class PipelineResponseIn(PipelineBaseIn):
    version = sr.IntegerField()
    response = sr.CharField()
    interest_level = sr.CharField(required=False, allow_blank=True, default="")
    objection = sr.CharField(required=False, allow_blank=True, default="")
    next_followup_at = sr.DateTimeField(required=False, allow_null=True, default=None)
    expected_amount = sr.CharField(required=False, allow_blank=True, default="")
    insurance_type = sr.IntegerField(required=False)
    insurance_type_details = sr.CharField(required=False, allow_blank=True)
    loan_need = sr.CharField(required=False, allow_blank=True)


class PipelineFollowupIn(PipelineBaseIn):
    due_at = sr.DateTimeField()
    note = sr.CharField(required=False, allow_blank=True, default="")


class PipelineCallIn(PipelineBaseIn):
    outcome = sr.CharField()
    notes = sr.CharField(required=False, allow_blank=True, default="")
    called_at = sr.DateTimeField(required=False, allow_null=True, default=None)
    next_followup_at = sr.DateTimeField(required=False, allow_null=True, default=None)


def _parse(cls, request):
    ser = cls(data=request.data)
    ser.is_valid(raise_exception=True)
    return dict(ser.validated_data)


class _Base(GenericAPIView):
    permission_classes = [WRITERS]
    serializer_class = PipelineBaseIn
    pagination_class = None


class PipelineListView(_Base):
    permission_classes = [WRITERS]

    @extend_schema(tags=[TAG], operation_id="crm_pipeline_list", responses={200: dict})
    def get(self, request):
        return Response(pipeline.pipeline_rows(request.user))


class PipelineDetailView(_Base):
    permission_classes = [WRITERS]

    @extend_schema(tags=[TAG], operation_id="crm_pipeline_detail", responses={200: dict})
    def get(self, request, pk):
        return Response(pipeline.detail(request.user, pk))


class PipelineScoringView(_Base):
    """21 Dec 2026: read-only KPI scoring status of the three pipeline activities."""

    permission_classes = [WRITERS]

    @extend_schema(tags=[TAG], operation_id="crm_pipeline_scoring", responses={200: dict})
    def get(self, request, pk):
        from .. import kpi_scoring

        return Response(kpi_scoring.scoring(request.user, pk))


class InterestedView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineInterestedIn

    @extend_schema(tags=[TAG], request=PipelineInterestedIn, responses={200: dict, 201: dict})
    def post(self, request):
        d = _parse(PipelineInterestedIn, request)
        opp, created = pipeline.mark_interested(
            actor=request.user, lead_id=d["lead"], note=d["note"]
        )
        return Response(
            {"id": opp.pk, "created": created},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ClientOpenView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineClientOpenIn

    @extend_schema(tags=[TAG], request=PipelineClientOpenIn, responses={200: dict, 201: dict})
    def post(self, request):
        d = _parse(PipelineClientOpenIn, request)
        opp, created = pipeline.open_for_client(
            actor=request.user,
            client_id=d["client"],
            notes=d["notes"],
            potential_value=d["potential_value"],
        )
        return Response(
            {"id": opp.pk, "created": created},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class NotInterestedView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineNotInterestedIn

    @extend_schema(tags=[TAG], request=PipelineNotInterestedIn, responses={200: dict})
    def post(self, request, pk):
        d = _parse(PipelineNotInterestedIn, request)
        out = pipeline.not_interested(actor=request.user, opportunity_id=pk, **d)
        return Response({"mode": out["mode"], "closure_request": out.get("closure_request")})


class GoalPlanningView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineGoalIn

    @extend_schema(tags=[TAG], request=PipelineGoalIn, responses={201: dict})
    def post(self, request, pk):
        d = _parse(PipelineGoalIn, request)
        note = d.pop("note")
        ev = pipeline.record_goal_planning(actor=request.user, opportunity_id=pk, note=note, goal=d)
        return Response({"id": ev.pk}, status=status.HTTP_201_CREATED)


class CloseClientItemView(_Base):
    """WON / LOST of a CLIENT opportunity. A lead pipeline item cannot use it (409)."""

    permission_classes = [WRITERS]
    serializer_class = PipelineCloseIn

    @extend_schema(
        tags=[TAG],
        operation_id="crm_pipeline_close",
        request=PipelineCloseIn,
        responses={200: dict},
    )
    def post(self, request, pk):
        d = _parse(PipelineCloseIn, request)
        out = pipeline.close_client_item(
            actor=request.user,
            opportunity_id=pk,
            outcome=d["outcome"],
            reason=d["reason"],
            version=d.get("version"),
        )
        return Response({"mode": out["mode"], "stage": out["opportunity"].stage})


class ProposeView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineProposeIn

    @extend_schema(tags=[TAG], request=PipelineProposeIn, responses={201: dict})
    def post(self, request, pk):
        d = _parse(PipelineProposeIn, request)
        p = pipeline.propose_product(actor=request.user, opportunity_id=pk, **d)
        return Response(pipeline.proposal_dict(p), status=status.HTTP_201_CREATED)


class ProposalResponseView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineResponseIn

    @extend_schema(tags=[TAG], request=PipelineResponseIn, responses={200: dict})
    def post(self, request, pk):
        d = _parse(PipelineResponseIn, request)
        extra = {
            k: d.pop(k) for k in ("insurance_type", "insurance_type_details", "loan_need") if k in d
        }
        p = pipeline.record_response(actor=request.user, proposal_id=pk, extra=extra, **d)
        return Response(pipeline.proposal_dict(p))


class FollowupView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineFollowupIn

    @extend_schema(tags=[TAG], request=PipelineFollowupIn, responses={201: dict})
    def post(self, request, pk):
        d = _parse(PipelineFollowupIn, request)
        ev = pipeline.set_followup(actor=request.user, opportunity_id=pk, **d)
        return Response({"id": ev.pk}, status=status.HTTP_201_CREATED)


class CallView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineCallIn

    @extend_schema(tags=[TAG], request=PipelineCallIn, responses={201: dict})
    def post(self, request, pk):
        d = _parse(PipelineCallIn, request)
        return Response(
            pipeline.log_call(actor=request.user, opportunity_id=pk, **d),
            status=status.HTTP_201_CREATED,
        )


class PipelineMeetingIn(sr.Serializer):
    starts_at = sr.DateTimeField()
    ends_at = sr.DateTimeField()
    purpose = sr.CharField(allow_blank=True)
    mode = sr.CharField()
    location = sr.CharField(required=False, allow_blank=True, default="")
    notes = sr.CharField(required=False, allow_blank=True, default="")


class PipelineMeetingHeldIn(sr.Serializer):
    version = sr.IntegerField(min_value=1)


class PipelineMeetingNotHeldIn(sr.Serializer):
    version = sr.IntegerField(min_value=1)
    starts_at = sr.DateTimeField()
    ends_at = sr.DateTimeField()
    reason = sr.CharField(allow_blank=True)


class MeetingBookView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineMeetingIn

    @extend_schema(tags=[TAG], request=PipelineMeetingIn, responses={201: dict})
    def post(self, request, pk):
        d = _parse(PipelineMeetingIn, request)
        return Response(
            pipeline.book_meeting(actor=request.user, opportunity_id=pk, **d),
            status=status.HTTP_201_CREATED,
        )


class MeetingHeldView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineMeetingHeldIn

    @extend_schema(tags=[TAG], request=PipelineMeetingHeldIn, responses={200: dict})
    def post(self, request, pk, appointment_id):
        d = _parse(PipelineMeetingHeldIn, request)
        return Response(
            pipeline.meeting_held(
                actor=request.user, opportunity_id=pk, appointment_id=appointment_id, **d
            )
        )


class MeetingNotHeldView(_Base):
    permission_classes = [WRITERS]
    serializer_class = PipelineMeetingNotHeldIn

    @extend_schema(tags=[TAG], request=PipelineMeetingNotHeldIn, responses={201: dict})
    def post(self, request, pk, appointment_id):
        d = _parse(PipelineMeetingNotHeldIn, request)
        return Response(
            pipeline.meeting_not_held(
                actor=request.user, opportunity_id=pk, appointment_id=appointment_id, **d
            ),
            status=status.HTTP_201_CREATED,
        )
