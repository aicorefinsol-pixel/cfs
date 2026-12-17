"""Relationship Manager endpoints. Separate URLs, selector and serializer from Marketing (C-1).
Not-yours, converted, closed and missing leads give the identical 404."""

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response

from apps.core.pagination import StandardPagination
from apps.core.permissions import require_perm
from apps.core.serializers import ErrorSerializer

from .. import perms, selectors, services
from ..errors import LeadNotFound
from ..models import CallOutcome
from . import call_serializers as cs
from .rm_serializers import RmLeadSerializer

_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}


class MyLeadListView(GenericAPIView):
    permission_classes = [require_perm(perms.WORK_OWN_LEADS)]
    serializer_class = RmLeadSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=["my leads"], responses={200: RmLeadSerializer(many=True)})
    def get(self, request):
        page = self.paginate_queryset(
            selectors.rm_assigned_leads(request.user).order_by("-assigned_at", "-id")
        )
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class MyLeadDetailView(GenericAPIView):
    permission_classes = [require_perm(perms.WORK_OWN_LEADS)]
    serializer_class = RmLeadSerializer

    @extend_schema(tags=["my leads"], responses={200: RmLeadSerializer, 404: ErrorSerializer})
    def get(self, request, pk):
        lead = selectors.rm_leads(request.user).filter(pk=pk).first()
        if lead is None:
            raise LeadNotFound()
        return Response(self.get_serializer(lead).data)


class MyLeadCallView(GenericAPIView):
    """Log a call on a lead assigned to the caller. The lead is looked up ONLY in the caller's own
    queryset (404 otherwise, identical for missing, not-yours, converted and closed), and the
    service re-checks ownership under the row lock."""

    permission_classes = [require_perm(perms.WORK_OWN_LEADS)]
    serializer_class = cs.CallCreateSerializer

    @extend_schema(
        tags=["my leads"],
        request=cs.CallCreateSerializer,
        responses={201: cs.CallSerializer, **_ERR},
    )
    def post(self, request, pk):
        lead = selectors.rm_leads(request.user).filter(pk=pk).first()
        if lead is None:
            raise LeadNotFound()
        ser = cs.CallCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        call = services.log_call(actor=request.user, lead_id=lead.pk, **ser.validated_data)
        # RM-facing payload: the caller is the logger by construction, so the label is always "You".
        return Response(cs.serialize_call(call, actor_label="You"), status=status.HTTP_201_CREATED)


class MyLeadCallVoidView(GenericAPIView):
    """Item I: the RM who logged a call marks it as a duplicate of an earlier call they logged on
    the same lead. The lead is looked up only in the caller's own queryset (404 otherwise); the
    service re-checks ownership under the row lock, refuses other people's calls (403) and locked
    KRA months (409). Nothing is deleted: the call stays in the history, marked as voided."""

    permission_classes = [require_perm(perms.WORK_OWN_LEADS)]
    serializer_class = cs.CallVoidSerializer

    @extend_schema(
        tags=["my leads"], request=cs.CallVoidSerializer, responses={201: cs.CallSerializer, **_ERR}
    )
    def post(self, request, pk, call_id):
        lead = selectors.rm_leads(request.user).filter(pk=pk).first()
        if lead is None:
            raise LeadNotFound()
        ser = cs.CallVoidSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        correction = services.void_duplicate_call(
            actor=request.user,
            lead_id=lead.pk,
            call_id=call_id,
            duplicate_of_id=ser.validated_data["duplicate_of"],
            reason=ser.validated_data["reason"],
        )
        call = selectors.lead_calls(lead).get(pk=correction.call_id)
        return Response(cs.serialize_call(call, actor_label="You"), status=status.HTTP_201_CREATED)


class MyLeadClosureRequestView(GenericAPIView):
    """Submit a Not Interested request for a lead assigned to the caller (404 otherwise)."""

    permission_classes = [require_perm(perms.WORK_OWN_LEADS)]
    serializer_class = cs.ClosureRequestInputSerializer

    @extend_schema(
        tags=["my leads"],
        request=cs.ClosureRequestInputSerializer,
        responses={201: cs.ClosureRmSerializer, **_ERR},
    )
    def post(self, request, pk):
        lead = selectors.rm_leads(request.user).filter(pk=pk).first()
        if lead is None:
            raise LeadNotFound()
        ser = cs.ClosureRequestInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        req = services.request_closure(
            actor=request.user,
            lead_id=lead.pk,
            reason=d["reason"],
            evidence_kind=d["evidence_kind"],
            evidence_ref=d["evidence_ref"],
            denied_at=d["denied_at"],
        )
        return Response(
            cs.serialize_closure_for_rm(req, request.user), status=status.HTTP_201_CREATED
        )


class MyFollowupQueueView(GenericAPIView):
    permission_classes = [require_perm(perms.WORK_OWN_LEADS)]
    serializer_class = cs.FollowupQueueSerializer

    @extend_schema(tags=["my leads"], responses={200: cs.FollowupQueueSerializer})
    def get(self, request):
        now, sections, counts = selectors.followup_queue(request.user)
        out = {"as_of": now, "counts": counts}
        for key, items in sections.items():
            out[key] = [
                {
                    "lead_id": i["lead"].pk,
                    "ref": i["lead"].ref,
                    "name": i["lead"].name,
                    "phone": i["lead"].phone_raw,
                    "city": i["lead"].city,
                    "call_id": i["call_id"],
                    "next_followup_at": i["next_followup_at"],
                    "last_outcome": i["last_outcome"],
                    "last_outcome_label": (
                        CallOutcome(i["last_outcome"]).label if i["last_outcome"] else None
                    ),
                }
                for i in items
            ]
        return Response(self.get_serializer(out).data)
