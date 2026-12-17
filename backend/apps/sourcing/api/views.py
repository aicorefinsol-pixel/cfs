from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.pagination import StandardPagination
from apps.core.serializers import ErrorSerializer

from .. import (
    access,
    credit_services,
    evidence_services,
    loan_clients,
    reports,
    services,
    stages,
    workflow_services,
    workspace,
)
from ..errors import SourcingDenied
from ..models import CommonTarget, SourcedProspect, SourcingStatus
from . import serializers as s

_ERR = {
    400: ErrorSerializer,
    401: ErrorSerializer,
    403: ErrorSerializer,
    404: ErrorSerializer,
    409: ErrorSerializer,
}
_TAG = ["sourcing"]


def _valid(request, serializer_cls):
    ser = serializer_cls(data=request.data)
    if isinstance(request.data, dict):
        unknown = sorted(k for k in request.data if k not in ser.fields)
        if unknown:
            raise FieldValidationError(fields={k: ["This field cannot be set."] for k in unknown})
    ser.is_valid(raise_exception=True)
    return ser.validated_data


def _one(user, pk, *, scoped=True):
    """After a successful change the answer is built WITHOUT the scope filter (the service has
    proved the caller could act), so handing a prospect over never turns the answer into a 404."""
    if scoped:
        row = services.get_visible(user, pk)
    else:
        row = SourcedProspect.objects.select_related(
            "source_employee", "processing_employee", "processing_department", "credit"
        ).get(pk=pk)
    return s.SourcedProspectSerializer(row).data


class ProspectListCreateView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.SourcedProspectSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=_TAG, responses={200: s.SourcedProspectSerializer(many=True), **_ERR})
    def get(self, request):
        qs = services.visible(request.user)
        p = request.query_params
        scope = p.get("view")
        emp = access.employee_of(request.user)
        if scope == "mine":
            qs = qs.filter(source_employee=emp) if emp else qs.none()
        elif scope == "queue":
            qs = qs.filter(processing_employee__isnull=True, status=SourcingStatus.SUBMITTED)
            if not access.is_admin(request.user):
                qs = qs.filter(processing_department_id=emp.department_id) if emp else qs.none()
        elif scope == "assigned":
            qs = qs.filter(processing_employee=emp) if emp else qs.none()
        if p.get("product"):
            qs = qs.filter(product=p["product"])
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("search"):
            qs = qs.filter(name_key__contains=services.name_key(p["search"]))
        page = self.paginate_queryset(qs.order_by("-id"))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    @extend_schema(
        tags=_TAG, request=s.SubmitSerializer, responses={201: s.SourcedProspectSerializer, **_ERR}
    )
    def post(self, request):
        row = services.submit_prospect(
            actor=request.user, data=dict(_valid(request, s.SubmitSerializer))
        )
        return Response(_one(request.user, row.pk), status=status.HTTP_201_CREATED)


class ProspectDetailView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.SourcedProspectSerializer

    @extend_schema(tags=_TAG, responses={200: s.SourcedProspectSerializer, **_ERR})
    def get(self, request, pk):
        return Response(_one(request.user, pk))


class ProspectEventsView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.TimelineSerializer

    @extend_schema(tags=_TAG, responses={200: s.TimelineSerializer(many=True), **_ERR})
    def get(self, request, pk):
        return Response(services.timeline(request.user, pk))


class TransactionCandidatesView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.TransactionCandidateSerializer

    @extend_schema(
        tags=_TAG,
        parameters=[OpenApiParameter("q", str)],
        responses={200: s.TransactionCandidateSerializer(many=True), **_ERR},
    )
    def get(self, request, pk):
        rows = services.transaction_candidates(request.user, pk, request.query_params.get("q", ""))
        return Response(self.get_serializer(rows, many=True).data)


class _Action(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.SourcedProspectSerializer
    input_serializer = s.VersionSerializer

    def run(self, request, pk, data):  # pragma: no cover - overridden
        raise NotImplementedError

    @extend_schema(tags=_TAG, responses={200: s.SourcedProspectSerializer, **_ERR})
    def post(self, request, pk):
        self.run(request, pk, _valid(request, self.input_serializer))
        return Response(_one(request.user, pk, scoped=False))


class AssignView(_Action):
    permission_classes = [
        IsAuthenticated
    ]  # explicit (guarded by tests/test_views_declare_permissions.py)
    input_serializer = s.AssignSerializer

    def run(self, request, pk, d):
        services.assign(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            employee_id=d["employee"],
            claim=d["claim"],
            reason=d["reason"],
        )


class StatusView(_Action):
    permission_classes = [
        IsAuthenticated
    ]  # explicit (guarded by tests/test_views_declare_permissions.py)
    input_serializer = s.StatusSerializer

    def run(self, request, pk, d):
        services.set_status(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            status=d["status"],
            note=d["note"],
        )


class ActivityView(_Action):
    permission_classes = [
        IsAuthenticated
    ]  # explicit (guarded by tests/test_views_declare_permissions.py)
    input_serializer = s.ActivitySerializer

    def run(self, request, pk, d):
        services.log_activity(actor=request.user, prospect_id=pk, kind=d["kind"], note=d["note"])


class LinkTransactionView(_Action):
    permission_classes = [
        IsAuthenticated
    ]  # explicit (guarded by tests/test_views_declare_permissions.py)
    input_serializer = s.LinkTransactionSerializer

    def run(self, request, pk, d):
        services.link_transaction(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            transaction_id=d["transaction"],
        )


class TargetsView(GenericAPIView):
    """Readable by any employee; changed only by Admin (a new version, effective from a quarter)."""

    permission_classes = [IsAuthenticated]
    serializer_class = s.CommonTargetSerializer

    @extend_schema(tags=_TAG, responses={200: s.CommonTargetSerializer(many=True), **_ERR})
    def get(self, request):
        return Response(
            self.get_serializer(
                CommonTarget.objects.order_by("code", "-effective_from", "-version"), many=True
            ).data
        )

    @extend_schema(
        tags=_TAG, request=s.SetTargetSerializer, responses={201: s.CommonTargetSerializer, **_ERR}
    )
    def post(self, request):
        if not access.is_admin(request.user):
            raise SourcingDenied()
        row = services.set_target(actor=request.user, **_valid(request, s.SetTargetSerializer))
        return Response(self.get_serializer(row).data, status=status.HTTP_201_CREATED)


class FinalizeQuarterView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.FinalizeSerializer

    @extend_schema(
        tags=_TAG, request=s.FinalizeSerializer, responses={200: s.FinalizeSerializer, **_ERR}
    )
    def post(self, request):
        if not access.is_admin(request.user):
            raise SourcingDenied()
        d = _valid(request, s.FinalizeSerializer)
        services.finalize_quarter(actor=request.user, quarter_start=d["quarter_start"])
        return Response({"quarter_start": d["quarter_start"]})


class CorrectCreditView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.CorrectCreditSerializer

    @extend_schema(
        tags=_TAG,
        request=s.CorrectCreditSerializer,
        responses={200: s.CorrectCreditSerializer, **_ERR},
    )
    def post(self, request, pk):
        if not access.is_admin(request.user):
            raise SourcingDenied()
        d = _valid(request, s.CorrectCreditSerializer)
        c = credit_services.correct_credit(
            actor=request.user, credit_id=pk, amount=d["amount"], reason=d["reason"]
        )
        return Response({"amount": c.amount, "reason": d["reason"]})


class InsuranceTypeOptionsView(GenericAPIView):
    """Insurance types for the common sourcing form. The Insurance module's own option endpoint is
    limited to Insurance users; any employee who sources needs the same list, read only."""

    permission_classes = [IsAuthenticated]
    serializer_class = s.InsuranceTypeListSerializer

    @extend_schema(tags=_TAG, responses={200: s.InsuranceTypeListSerializer, **_ERR})
    def get(self, request):
        from apps.insurance.api.serializers import OptionSerializer
        from apps.insurance.selectors import option_lists

        if access.employee_of(request.user) is None and not access.is_admin(request.user):
            raise SourcingDenied()
        return Response(
            {"insurance_types": OptionSerializer(option_lists()["insurance_types"], many=True).data}
        )


# --- interactive workflow ----------------------------------------------------------------------


class WorkspaceView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.WorkspaceSerializer

    @extend_schema(tags=_TAG, responses={200: s.WorkspaceSerializer, **_ERR})
    def get(self, request, pk):
        return Response(workspace.workspace(request.user, pk))


class StagesView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.RMSerializer  # placeholder for the schema: the payload is a plain dict

    @extend_schema(tags=_TAG, responses={200: dict, **_ERR})
    def get(self, request):
        return Response(
            {
                product: [{"code": c, "label": lab, "kind": kind} for c, lab, kind in rows]
                for product, rows in stages.FLOWS.items()
            }
        )


class StageView(_Action):
    permission_classes = [IsAuthenticated]
    input_serializer = s.StageSerializer

    def run(self, request, pk, d):
        workflow_services.set_stage(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            stage=d["stage"],
            note=d["note"],
        )


class NotInterestedView(_Action):
    permission_classes = [IsAuthenticated]
    input_serializer = s.VersionReasonSerializer

    def run(self, request, pk, d):
        workflow_services.mark_not_interested(
            actor=request.user, prospect_id=pk, version=d["version"], reason=d["reason"]
        )


class ReopenView(_Action):
    permission_classes = [IsAuthenticated]
    input_serializer = s.VersionReasonSerializer

    def run(self, request, pk, d):
        workflow_services.reopen(
            actor=request.user, prospect_id=pk, version=d["version"], reason=d["reason"]
        )


class ClientOwnerView(_Action):
    permission_classes = [IsAuthenticated]
    input_serializer = s.ClientOwnerSerializer

    def run(self, request, pk, d):
        workflow_services.select_client_owner(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            rm_id=d["rm"],
            reason=d["reason"],
        )


class ReverseView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.EvidenceResultSerializer

    @extend_schema(
        tags=_TAG,
        request=s.SourcingReasonSerializer,
        responses={200: s.EvidenceResultSerializer, **_ERR},
    )
    def post(self, request, pk):
        d = _valid(request, s.SourcingReasonSerializer)
        return Response(
            evidence_services.reverse_completion(
                actor=request.user, prospect_id=pk, reason=d["reason"]
            )
        )


class EvidenceView(GenericAPIView):
    """Automatic verification: valid evidence completes the prospect in the same request."""

    permission_classes = [IsAuthenticated]
    serializer_class = s.EvidenceResultSerializer

    @extend_schema(
        tags=_TAG, request=s.EvidenceSerializer, responses={200: s.EvidenceResultSerializer, **_ERR}
    )
    def post(self, request, pk):
        data = dict(_valid(request, s.EvidenceSerializer))
        return Response(
            evidence_services.submit_evidence(actor=request.user, prospect_id=pk, data=data)
        )


class ContactView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.ContactSerializer

    @extend_schema(
        tags=_TAG, request=s.ContactSerializer, responses={201: s.ContactSerializer, **_ERR}
    )
    def post(self, request, pk):
        row = workflow_services.log_contact(
            actor=request.user, prospect_id=pk, data=dict(_valid(request, s.ContactSerializer))
        )
        return Response({"id": row.pk}, status=status.HTTP_201_CREATED)


class DocumentView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.DocumentSerializer

    @extend_schema(
        tags=_TAG, request=s.DocumentSerializer, responses={201: s.DocumentSerializer, **_ERR}
    )
    def post(self, request, pk):
        d = _valid(request, s.DocumentSerializer)
        row = workflow_services.add_document(
            actor=request.user, prospect_id=pk, title=d["title"], reference=d["reference"]
        )
        return Response({"id": row.pk}, status=status.HTTP_201_CREATED)


class FollowUpCreateView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.FollowUpSerializer

    @extend_schema(
        tags=_TAG, request=s.FollowUpCreateSerializer, responses={201: s.FollowUpSerializer, **_ERR}
    )
    def post(self, request, pk):
        d = _valid(request, s.FollowUpCreateSerializer)
        fu = workflow_services.add_followup(
            actor=request.user, prospect_id=pk, due_at=d["due_at"], note=d["note"]
        )
        return Response(self.get_serializer(fu).data, status=status.HTTP_201_CREATED)


class FollowUpDetailView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.FollowUpSerializer

    @extend_schema(
        tags=_TAG, request=s.FollowUpEditSerializer, responses={200: s.FollowUpSerializer, **_ERR}
    )
    def patch(self, request, pk):
        d = _valid(request, s.FollowUpEditSerializer)
        fu = workflow_services.edit_followup(
            actor=request.user, followup_id=pk, due_at=d.get("due_at"), note=d.get("note")
        )
        return Response(self.get_serializer(fu).data)


class FollowUpCompleteView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.FollowUpSerializer

    @extend_schema(
        tags=_TAG,
        request=s.FollowUpCompleteSerializer,
        responses={200: s.FollowUpSerializer, **_ERR},
    )
    def post(self, request, pk):
        d = _valid(request, s.FollowUpCompleteSerializer)
        fu = workflow_services.complete_followup(
            actor=request.user, followup_id=pk, outcome=d["outcome"]
        )
        return Response(self.get_serializer(fu).data)


class FollowUpRescheduleView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.FollowUpSerializer

    @extend_schema(
        tags=_TAG,
        request=s.FollowUpRescheduleSerializer,
        responses={200: s.FollowUpSerializer, **_ERR},
    )
    def post(self, request, pk):
        d = _valid(request, s.FollowUpRescheduleSerializer)
        fu = workflow_services.reschedule_followup(
            actor=request.user, followup_id=pk, due_at=d["due_at"], reason=d["reason"]
        )
        return Response(self.get_serializer(fu).data)


class FollowUpCancelView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.FollowUpSerializer

    @extend_schema(
        tags=_TAG, request=s.SourcingReasonSerializer, responses={200: s.FollowUpSerializer, **_ERR}
    )
    def post(self, request, pk):
        d = _valid(request, s.SourcingReasonSerializer)
        fu = workflow_services.cancel_followup(
            actor=request.user, followup_id=pk, reason=d["reason"]
        )
        return Response(self.get_serializer(fu).data)


class RelationshipManagersView(GenericAPIView):
    """Active RMs a SIP / Lumpsum prospect can be dropped onto. Processing, manager and Admin
    only."""

    permission_classes = [IsAuthenticated]
    serializer_class = s.RMSerializer

    @extend_schema(tags=_TAG, responses={200: s.RMSerializer(many=True), **_ERR})
    def get(self, request):
        if not (
            access.is_admin(request.user)
            or access.processes_product(request.user, "SIP")
            or access.can_assign(request.user, "SIP")
        ):
            raise SourcingDenied()
        return Response(
            [
                {"id": e.pk, "full_name": e.full_name, "department": e.department.name}
                for e in workflow_services.active_rms()
            ]
        )


class AdminDashboardView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.DashboardSerializer

    @extend_schema(tags=_TAG, responses={200: s.DashboardSerializer, **_ERR})
    def get(self, request):
        return Response(reports.dashboard(request.user, request.query_params))


class AdminProspectsView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.SourcedProspectSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=_TAG, responses={200: s.SourcedProspectSerializer(many=True), **_ERR})
    def get(self, request):
        qs = reports.filtered(request.user, request.query_params).order_by("-id")
        page = self.paginate_queryset(qs)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


# --- Loan clients ------------------------------------------------------------------------------


def _loan_detail(user, pk):
    c = loan_clients.get(user, pk)
    loans = [
        {
            "id": e.pk,
            "prospect": e.prospect_id,
            "reference": e.reference,
            "event_date": e.event_date,
            "amount": str(e.amount),
            "loan_type": e.category,
            "proof_ref": e.proof_ref,
            "crm_transaction": e.transaction_id,
            "source_employee": s._emp(e.prospect.source_employee),
            "processing_employee": s._emp(e.prospect.processing_employee),
        }
        for e in loan_clients.loans_of(c)
    ]
    history = [
        {
            "id": h.pk,
            "action": h.action,
            "note": h.note,
            "changes": h.changes,
            "actor_name": None
            if h.actor is None
            else (h.actor.get_full_name() or h.actor.get_username()),
            "created_at": h.created_at,
        }
        for h in loan_clients.history(c)
    ]
    manager = access.is_loan_manager(user)
    owners = []
    if manager:
        from apps.org.models import Employee

        owners = [
            {"id": e.pk, "full_name": e.full_name}
            for e in Employee.objects.filter(is_active=True, department__code="LOAN").order_by(
                "full_name"
            )
        ]
    return {
        "client": s.LoanClientSerializer(c).data,
        "loans": loans,
        "history": history,
        "owners": owners,
        "abilities": {"can_change_owner": manager, "can_set_status": True, "can_note": True},
    }


class LoanClientListView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.LoanClientSerializer
    pagination_class = StandardPagination

    @extend_schema(tags=_TAG, responses={200: s.LoanClientSerializer(many=True), **_ERR})
    def get(self, request):
        page = self.paginate_queryset(loan_clients.listing(request.user, request.query_params))
        return self.get_paginated_response(self.get_serializer(page, many=True).data)


class LoanClientDetailView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.LoanClientDetailSerializer

    @extend_schema(tags=_TAG, responses={200: s.LoanClientDetailSerializer, **_ERR})
    def get(self, request, pk):
        return Response(_loan_detail(request.user, pk))


class _LoanAction(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.LoanClientDetailSerializer
    input_serializer = s.SourcingNoteSerializer

    def run(self, request, pk, d):  # pragma: no cover
        raise NotImplementedError

    @extend_schema(tags=_TAG, responses={200: s.LoanClientDetailSerializer, **_ERR})
    def post(self, request, pk):
        self.run(request, pk, _valid(request, self.input_serializer))
        return Response(_loan_detail(request.user, pk))


class LoanClientStatusView(_LoanAction):
    permission_classes = [IsAuthenticated]
    input_serializer = s.LoanClientStatusSerializer

    def run(self, request, pk, d):
        loan_clients.set_status(
            actor=request.user,
            client_id=pk,
            version=d["version"],
            status=d["status"],
            reason=d["reason"],
        )


class LoanClientOwnerView(_LoanAction):
    permission_classes = [IsAuthenticated]
    input_serializer = s.LoanClientOwnerSerializer

    def run(self, request, pk, d):
        loan_clients.change_owner(
            actor=request.user,
            client_id=pk,
            version=d["version"],
            employee_id=d["employee"],
            reason=d["reason"],
        )


class LoanClientNoteView(_LoanAction):
    permission_classes = [IsAuthenticated]
    input_serializer = s.SourcingNoteSerializer

    def run(self, request, pk, d):
        loan_clients.add_note(actor=request.user, client_id=pk, note=d["note"])
