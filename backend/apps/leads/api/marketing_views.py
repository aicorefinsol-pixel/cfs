"""Marketing / Admin lead endpoints. Authorisation is by permission, never by role name."""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView, ListAPIView
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.pagination import StandardPagination
from apps.core.permissions import require_any_perm, require_perm
from apps.core.serializers import ErrorSerializer
from apps.insurance.models import InsuranceOption, OptionKind

from .. import perms, selectors, services
from ..errors import LeadNotFound
from ..models import PUBLIC_LEAD_SOURCES
from . import call_serializers as cs
from . import marketing_serializers as s

_ERR = {400: ErrorSerializer, 403: ErrorSerializer, 404: ErrorSerializer, 409: ErrorSerializer}


def _ctx(view):
    return {"request": view.request}


def _fresh(request, lead_id):
    lead = selectors.marketing_leads(request.user).get(pk=lead_id)
    return lead


class LeadListCreateView(GenericAPIView):
    permission_classes = [require_perm(perms.VIEW_ALL_LEADS)]
    serializer_class = s.LeadListSerializer
    pagination_class = StandardPagination

    def get_serializer_context(self):
        return _ctx(self)

    @extend_schema(tags=["leads"], responses={200: s.LeadListSerializer(many=True)})
    def get(self, request):
        qs = selectors.apply_marketing_filters(
            selectors.marketing_leads(request.user), request.user, request.query_params
        )
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @extend_schema(
        tags=["leads"],
        request=s.LeadCreateSerializer,
        responses={201: s.LeadDetailSerializer, **_ERR},
    )
    def post(self, request):
        if not request.user.has_perm(perms.CREATE_LEAD):
            return Response(
                {
                    "code": "permission_denied",
                    "message": "You do not have permission to do this.",
                    "fields": {},
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        ser = s.LeadCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        lead = services.create_lead(
            actor=request.user, data=data, override_reason=data.pop("override_reason", None)
        )
        out = s.LeadDetailSerializer(_fresh(request, lead.pk), context=_ctx(self))
        return Response(out.data, status=status.HTTP_201_CREATED)


class LeadDetailView(GenericAPIView):
    permission_classes = [require_perm(perms.VIEW_ALL_LEADS)]
    serializer_class = s.LeadDetailSerializer

    def get_serializer_context(self):
        return _ctx(self)

    def _get(self, request, pk):
        try:
            return _fresh(request, pk)
        except Exception:
            raise LeadNotFound() from None

    @extend_schema(tags=["leads"], responses={200: s.LeadDetailSerializer, 404: ErrorSerializer})
    def get(self, request, pk):
        return Response(self.get_serializer(self._get(request, pk)).data)

    @extend_schema(
        tags=["leads"],
        request=s.LeadUpdateSerializer,
        responses={200: s.LeadDetailSerializer, **_ERR},
    )
    def patch(self, request, pk):
        ser = s.LeadUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = dict(ser.validated_data)
        # Reject any key the serializer would have dropped (e.g. source): never silently ignore.
        extra = {k: request.data[k] for k in request.data if k not in ser.fields}
        data.update(extra)
        version, reason = data.pop("version"), data.pop("reason")
        override = data.pop("override_reason", None)
        services.update_lead_details(
            actor=request.user,
            lead_id=pk,
            data=data,
            version=version,
            reason=reason,
            override_reason=override,
        )
        return Response(self.get_serializer(self._get(request, pk)).data)


class LeadAssignView(GenericAPIView):
    permission_classes = [require_perm(perms.ASSIGN_LEAD)]
    serializer_class = s.LeadAssignSerializer

    @extend_schema(
        tags=["leads"],
        request=s.LeadAssignSerializer,
        responses={200: s.LeadDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        ser = s.LeadAssignSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        services.assign_lead(
            actor=request.user,
            lead_id=pk,
            rm_id=d["rm"],
            version=d["version"],
            reason=d.get("reason", ""),
        )
        out = s.LeadDetailSerializer(_fresh(request, pk), context=_ctx(self))
        return Response(out.data)


class AssignableRmListView(ListAPIView):
    # Marketing assignees and Admin read-only viewers both need RM names for the list filter.
    # This does not grant assignment: LeadAssignView remains ASSIGN_LEAD-only.
    permission_classes = [require_any_perm(perms.ASSIGN_LEAD, perms.VIEW_ALL_LEADS)]
    serializer_class = s.AssignableRmSerializer
    pagination_class = None

    def get_queryset(self):
        return selectors.assignable_rms()


class LeadInsuranceTypeChoicesView(GenericAPIView):
    """Active managed insurance types for Marketing lead capture and editing."""

    permission_classes = [require_any_perm(perms.CREATE_LEAD, perms.EDIT_LEAD_DETAILS)]

    @extend_schema(tags=["leads"], responses={200: dict})
    def get(self, request):
        return Response(
            [
                {
                    "id": row.id,
                    "code": row.code,
                    "label": row.label,
                    "requires_details": row.requires_details,
                }
                for row in InsuranceOption.objects.filter(
                    kind=OptionKind.INSURANCE_TYPE, is_active=True
                ).order_by("sort_order", "label", "id")
            ]
        )


class LeadSourceChoicesView(GenericAPIView):
    """The approved source list, for the create form. Only holders of create_lead."""

    permission_classes = [require_perm(perms.CREATE_LEAD)]
    serializer_class = s.AssignableRmSerializer

    @extend_schema(tags=["leads"], responses={200: {"type": "array", "items": {"type": "object"}}})
    def get(self, request):
        return Response([{"code": s.value, "label": s.label} for s in PUBLIC_LEAD_SOURCES])


class ClosureQueueView(GenericAPIView):
    """Pending Not Interested requests. Read: anyone who may view all leads (Marketing, Admin)."""

    permission_classes = [require_perm(perms.VIEW_ALL_LEADS)]
    serializer_class = cs.ClosureQueueItemSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=["leads"], responses={200: cs.ClosureQueueItemSerializer(many=True)})
    def get(self, request):
        page = self.paginate_queryset(selectors.pending_closure_queue())
        rows = [
            {
                "request_id": r.pk,
                "lead_id": r.lead_id,
                "ref": r.lead.ref,
                "name": r.lead.name,
                "phone": r.lead.phone_raw,
                "version": r.lead.version,
                "reason": r.reason,
                "assigned_rm_name": r.lead.assigned_rm.full_name if r.lead.assigned_rm_id else None,
                "requested_by": cs._person(r.requested_by),
                "requested_at": r.requested_at,
                "evidence_kind": r.evidence_kind,
                "evidence_ref": r.evidence_ref,
            }
            for r in page
        ]
        return self.get_paginated_response(self.get_serializer(rows, many=True).data)


class LeadClosureDecisionView(GenericAPIView):
    """Approve or reject the pending Not Interested request. Only leads.decide_closure."""

    permission_classes = [require_perm(perms.DECIDE_CLOSURE)]
    serializer_class = cs.ClosureDecisionInputSerializer

    @extend_schema(
        tags=["leads"],
        request=cs.ClosureDecisionInputSerializer,
        responses={200: s.LeadDetailSerializer, **_ERR},
    )
    def post(self, request, pk):
        ser = cs.ClosureDecisionInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        services.decide_closure(
            actor=request.user,
            lead_id=pk,
            decision=d["decision"],
            version=d["version"],
            note=d.get("note", ""),
        )
        return Response(s.LeadDetailSerializer(_fresh(request, pk), context=_ctx(self)).data)


class LeadImportPreviewView(GenericAPIView):
    """DME: validate a CSV / XLSX file and show what would be imported (nothing is written)."""

    permission_classes = [require_perm(perms.IMPORT_LEADS)]
    serializer_class = s.LeadImportUploadSerializer
    parser_classes = [MultiPartParser]

    @extend_schema(
        tags=["leads"],
        request={"multipart/form-data": s.LeadImportUploadSerializer},
        responses={200: s.LeadImportResultSerializer, **_ERR},
    )
    def post(self, request):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from .. import imports

        return Response(
            s.LeadImportResultSerializer(
                imports.preview(actor=request.user, upload=ser.validated_data["file"])
            ).data
        )


class LeadImportCommitView(GenericAPIView):
    """DME: import every valid, non-duplicate row of the file in one transaction."""

    permission_classes = [require_perm(perms.IMPORT_LEADS)]
    serializer_class = s.LeadImportUploadSerializer
    parser_classes = [MultiPartParser]

    @extend_schema(
        tags=["leads"],
        request={"multipart/form-data": s.LeadImportUploadSerializer},
        responses={201: s.LeadImportResultSerializer, **_ERR},
    )
    def post(self, request):
        ser = self.get_serializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from .. import imports

        result = imports.commit(actor=request.user, upload=ser.validated_data["file"])
        return Response(s.LeadImportResultSerializer(result).data, status=status.HTTP_201_CREATED)


class SourceJourneyView(GenericAPIView):
    """Read-only trace of one lead from submission to first verified business (DM / Admin only)."""

    permission_classes = [require_perm(perms.VIEW_LEAD_SOURCE)]
    serializer_class = None
    pagination_class = None

    @extend_schema(tags=["leads"], responses={200: dict, 404: ErrorSerializer})
    def get(self, request, pk):
        from .. import source_journey

        data = source_journey.journey(pk)
        if data is None:
            raise LeadNotFound()
        return Response(data)


class SourceAnalyticsView(GenericAPIView):
    permission_classes = [require_perm(perms.VIEW_LEAD_SOURCE)]
    serializer_class = None
    pagination_class = None

    @extend_schema(
        tags=["leads"],
        parameters=[
            OpenApiParameter("dimension", str),
            OpenApiParameter("start", str),
            OpenApiParameter("end", str),
            OpenApiParameter("source", str),
            OpenApiParameter("rm", int),
            OpenApiParameter("page", int),
            OpenApiParameter("page_size", int),
        ],
        responses={200: dict},
    )
    def get(self, request):
        from .. import source_journey

        dim = request.query_params.get("dimension", "source")
        if dim not in source_journey.DIMENSIONS:
            raise FieldValidationError(
                fields={"dimension": ["Choose one of: " + ", ".join(source_journey.DIMENSIONS)]}
            )
        qp = request.query_params

        def _date(name):
            from django.utils.dateparse import parse_date

            raw = qp.get(name)
            if not raw:
                return None
            value = parse_date(raw)
            if value is None:
                raise FieldValidationError(fields={name: ["Use a real date as YYYY-MM-DD."]})
            return value

        def _int(name, default):
            raw = qp.get(name)
            if raw in (None, ""):
                return default
            if not str(raw).isdigit():
                raise FieldValidationError(fields={name: ["Enter a whole number."]})
            return int(raw)

        return Response(
            source_journey.analytics(
                dim,
                start=_date("start"),
                end=_date("end"),
                source=(qp.get("source") or "").strip(),
                rm=_int("rm", None),
                page=_int("page", 1),
                page_size=_int("page_size", 50),
            )
        )
