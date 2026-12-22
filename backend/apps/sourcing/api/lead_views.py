from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.errors import FieldValidationError
from apps.core.pagination import StandardPagination

from .. import (
    contribution,
    insurance_flow,
    lead_lists,
    loan_flow,
    ops_flow,
    rm_flow,
    sla_services,
    workspace,
)
from ..errors import SourcingDenied
from . import lead_serializers as ls
from .views import _ERR, _valid

_TAG = ["leads"]


class _Flow(GenericAPIView):
    """POST an action on one lead; answer with the refreshed workspace (the screen's only
    source)."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.LeadVersion
    input_serializer = ls.LeadVersion

    def get_serializer_class(self):
        return self.input_serializer

    def run(self, request, pk, d):  # pragma: no cover
        raise NotImplementedError

    @extend_schema(tags=_TAG, responses={200: OpenApiTypes.OBJECT, **_ERR})
    def post(self, request, pk):
        self.run(request, pk, _valid(request, self.input_serializer))
        # the service proved the caller may act; re-read through the same scope the page uses
        return Response(workspace.workspace(request.user, pk))


class QuotationView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.QuotationIn
    parser_classes = [
        MultiPartParser,
        FormParser,
        JSONParser,
    ]  # JSON without a file is refused: the file is mandatory

    def run(self, request, pk, d):
        data = dict(d)
        upload = data.pop("file", None)
        insurance_flow.prepare_quotation(
            actor=request.user, prospect_id=pk, version=d["version"], data=data, upload=upload
        )


class QuotationAttachmentDownloadView(GenericAPIView):
    """Authorised download of a quotation file: only a user who can see the lead (the same scope the
    lead page uses) may fetch it; anyone else gets 404. Always served as an attachment."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.LeadVersion

    @extend_schema(
        tags=_TAG, responses={(200, "application/octet-stream"): OpenApiTypes.BINARY, **_ERR}
    )
    def get(self, request, pk, quotation_id):
        from django.http import FileResponse
        from rest_framework.exceptions import NotFound

        from .. import services
        from ..models import QuotationAttachment

        p = services.get_visible(request.user, pk)  # 404 unless the caller may see the lead
        att = (
            QuotationAttachment.objects.filter(quotation_id=quotation_id, quotation__prospect=p)
            .order_by("-id")
            .first()
        )
        if att is None:
            raise NotFound()
        return FileResponse(
            att.file.open("rb"),
            as_attachment=True,
            filename=att.original_filename,
            content_type="application/octet-stream",
        )


class QuotationDecisionView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.QuoteDecisionIn

    def run(self, request, pk, d):
        insurance_flow.decide_quotation(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            quotation_id=d["quotation"],
            decision=d["decision"],
            note=d["note"],
        )


class PaymentLinkView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.PaymentLinkIn

    def run(self, request, pk, d):
        insurance_flow.share_payment_link(
            actor=request.user, prospect_id=pk, version=d["version"], data=dict(d)
        )


class PaymentConfirmView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.PaymentConfirmIn

    def run(self, request, pk, d):
        insurance_flow.confirm_payment(
            actor=request.user, prospect_id=pk, version=d["version"], data=dict(d)
        )


class ProposalView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.ProposalIn

    def run(self, request, pk, d):
        rm_flow.propose_product(
            actor=request.user, prospect_id=pk, version=d["version"], data=dict(d)
        )


class ProposalResponseView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.ProposalResponseIn

    def post(self, request, pk, proposal_id):
        self._proposal = proposal_id
        return super().post(request, pk)

    def run(self, request, pk, d):
        rm_flow.record_response(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            proposal_id=self._proposal,
            data=dict(d),
        )


class GoalPlanningView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.GoalPlanningIn

    def run(self, request, pk, d):
        rm_flow.save_goal_planning(
            actor=request.user, prospect_id=pk, version=d["version"], note=d["note"]
        )


class SelectProductView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.SelectProductIn

    def run(self, request, pk, d):
        rm_flow.select_product(
            actor=request.user, prospect_id=pk, version=d["version"], product=d["product"]
        )


class OpsKycView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.KycIn

    def run(self, request, pk, d):
        ops_flow.record_kyc(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            status=d["status"],
            note=d["note"],
        )


class OpsCollectFromRmView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.CollectFromRmIn

    def run(self, request, pk, d):
        ops_flow.collect_from_rm(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            required_documents=d["required_documents"],
        )


class RmDocumentFileDownloadView(GenericAPIView):
    """A file the RM attached to the document-collection task: Operations (or anyone who can see
        the lead) downloads it
    through the lead's own scope. Anyone else gets 404. Always served as an attachment."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.LeadVersion

    @extend_schema(
        tags=_TAG, responses={(200, "application/octet-stream"): OpenApiTypes.BINARY, **_ERR}
    )
    def get(self, request, pk, attachment_id):
        from django.http import FileResponse
        from rest_framework.exceptions import NotFound

        from apps.tasks.models import TaskAttachment

        from .. import services

        p = services.get_visible(request.user, pk)
        att = TaskAttachment.objects.filter(
            pk=attachment_id, task__rm_document_request__prospect=p
        ).first()
        if att is None:
            raise NotFound()
        return FileResponse(
            att.file.open("rb"),
            as_attachment=True,
            filename=att.original_filename,
            content_type="application/octet-stream",
        )


class ReassignRmView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.ReassignRmIn

    def run(self, request, pk, d):
        rm_flow.reassign_rm(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            rm_id=d["rm"],
            reason=d["reason"],
        )


class OpsDocumentsDoneView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.NoteIn

    def run(self, request, pk, d):
        ops_flow.complete_documents(
            actor=request.user, prospect_id=pk, version=d["version"], note=d["note"]
        )


class OpsOnboardView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.NoteIn

    def run(self, request, pk, d):
        ops_flow.onboard_client(
            actor=request.user, prospect_id=pk, version=d["version"], note=d["note"]
        )


class OpsPurchaseLinkView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.PurchaseLinkIn

    def run(self, request, pk, d):
        ops_flow.share_purchase_link(
            actor=request.user, prospect_id=pk, version=d["version"], data=dict(d)
        )


class OpsOutcomeView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.OutcomeIn

    def run(self, request, pk, d):
        d = dict(d)
        ev = {
            k: d.pop(k)
            for k in (
                "reference",
                "event_date",
                "amount",
                "instalment_amount",
                "category",
                "proof_ref",
                "details",
                "crm_transaction",
            )
        }
        ev = {k: v for k, v in ev.items() if v not in (None, "")}
        ops_flow.record_outcome(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            outcome=d["outcome"],
            data=ev,
            reason=d["reason"],
        )


class OverdueReasonView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ls.OverdueReasonIn

    @extend_schema(
        tags=_TAG, request=ls.OverdueReasonIn, responses={200: OpenApiTypes.OBJECT, **_ERR}
    )
    def post(self, request, sla_id):
        d = _valid(request, ls.OverdueReasonIn)
        row = sla_services.submit_overdue_reason(
            actor=request.user, sla_id=sla_id, reason=d["reason"]
        )
        return Response({"sla": sla_id, "submitted_at": row.submitted_at})


class OverdueReportView(GenericAPIView):
    """Admin only: every missed stage, with or without the employee's reason."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.OverdueReasonIn

    @extend_schema(
        tags=_TAG,
        responses={200: OpenApiTypes.OBJECT, **_ERR},
        parameters=[OpenApiParameter("missing_reason", bool, required=False)],
    )
    def get(self, request):
        only = request.query_params.get("missing_reason") in ("1", "true", "True")
        return Response(
            {"results": sla_services.overdue_report(request.user, only_without_reason=only)}
        )


class OverdueCaseView(GenericAPIView):
    """Admin only: one overdue case in full (lead, employee, source, department, deadline, overdue
    duration, explanation, review status, comments, trail)."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.OverdueReasonIn

    @extend_schema(tags=_TAG, responses={200: OpenApiTypes.OBJECT, **_ERR})
    def get(self, request, sla_id):
        return Response(sla_services.review_case(request.user, sla_id))


class OverdueReviewView(GenericAPIView):
    """Admin accepts, rejects or asks clarification on an overdue reason. Accountability only."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.OverdueReviewIn

    @extend_schema(
        tags=_TAG, request=ls.OverdueReviewIn, responses={200: OpenApiTypes.OBJECT, **_ERR}
    )
    def post(self, request, sla_id):
        d = _valid(request, ls.OverdueReviewIn)
        rv = sla_services.review_overdue_reason(
            actor=request.user, sla_id=sla_id, decision=d["decision"], comment=d["comment"]
        )
        return Response({"sla": sla_id, "status": rv.status, "reviewed_at": rv.reviewed_at})


class OverdueResponseView(GenericAPIView):
    """The employee answers a rejection / clarification request."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.OverdueResponseIn

    @extend_schema(
        tags=_TAG, request=ls.OverdueResponseIn, responses={200: OpenApiTypes.OBJECT, **_ERR}
    )
    def post(self, request, sla_id):
        d = _valid(request, ls.OverdueResponseIn)
        rv = sla_services.respond_to_review(
            actor=request.user, sla_id=sla_id, response=d["response"]
        )
        return Response({"sla": sla_id, "status": rv.status})


class LeadListView(GenericAPIView):
    """?view=sent | received | all (Admin). Backend-scoped: nothing outside the caller's scope."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.LeadRowSerializer
    pagination_class = StandardPagination

    @extend_schema(
        tags=_TAG,
        responses={200: ls.LeadRowSerializer(many=True), **_ERR},
        parameters=[OpenApiParameter("view", str, required=True)],
    )
    def get(self, request):
        view = request.query_params.get("view", "received")
        if view not in ("sent", "received", "all"):
            raise FieldValidationError(fields={"view": ["Use sent, received or all."]})
        if view == "all" and not request.user.groups.filter(name="ADMIN").exists():
            from .. import access

            if not access.is_admin(request.user):
                raise SourcingDenied()
        qs = lead_lists.queryset(request.user, view)
        p = request.query_params
        if p.get("product"):
            qs = qs.filter(product=p["product"])
        if p.get("status"):
            qs = qs.filter(status=p["status"])
        if p.get("stage"):
            qs = qs.filter(stage=p["stage"])
        if p.get("converted") in ("1", "true"):
            qs = qs.filter(status="COMPLETED")
        if p.get("q"):
            qs = qs.filter(name__icontains=p["q"])
        # Dec 2026: RM-wise filter on the real responsible-RM relationship (assigned_rm). It narrows
        # the already-scoped queryset, so it can never reveal a lead outside the caller's scope.
        rm = p.get("assigned_rm")
        if rm not in (None, ""):
            if not str(rm).isdigit():
                raise FieldValidationError(fields={"assigned_rm": ["Choose a valid RM."]})
            qs = qs.filter(assigned_rm_id=int(rm))
        page = self.paginate_queryset(
            qs.select_related("parent", "existing_client", "payment").order_by("-id")
        )
        return self.get_paginated_response(lead_lists.rows(page))


class ContributionView(GenericAPIView):
    """Target, achieved, pending pipeline, remaining, converted and failed by product, department,
    employee and quarter. Admin sees everyone; any other employee sees only their own."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.OverdueReasonIn

    @extend_schema(
        tags=_TAG,
        responses={200: OpenApiTypes.OBJECT, **_ERR},
        parameters=[
            OpenApiParameter("quarter", str, required=False),
            OpenApiParameter("employee", int, required=False),
        ],
    )
    def get(self, request):
        return Response(contribution.report(request.user, request.query_params))


# --- Loan P4 -----------------------------------------------------------------------------------


class LoanChecklistView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.LoanChecklistIn

    def run(self, request, pk, d):
        loan_flow.send_checklist(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            checklist=d["checklist"],
            channel=d["channel"],
            checklist_ref=d["checklist_ref"],
            occurred_at=d["occurred_at"],
            remarks=d["remarks"],
        )


class LoanChaseView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.LoanChaseIn

    def run(self, request, pk, d):
        loan_flow.record_chase(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            channel=d["channel"],
            client_responded=d["client_responded"],
            received=d["received"],
            occurred_at=d["occurred_at"],
            remarks=d["remarks"],
        )


class LoanInformRmView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.LoanInformRmIn

    def run(self, request, pk, d):
        loan_flow.inform_rm_of_silence(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            method=d["method"],
            remarks=d["remarks"],
            occurred_at=d["occurred_at"],
        )


class LoanRmDocsView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.LoanRmDocsIn

    def run(self, request, pk, d):
        loan_flow.rm_record_documents(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            received=d["received"],
            channel=d["channel"],
            evidence_ref=d["evidence_ref"],
            remarks=d["remarks"],
            occurred_at=d["occurred_at"],
        )


class LoanCompleteView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.LoanCompleteIn

    def run(self, request, pk, d):
        loan_flow.confirm_file_complete(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            channel=d["channel"],
            remarks=d["remarks"],
            occurred_at=d["occurred_at"],
        )


class LoanReassignRmView(_Flow):
    permission_classes = [IsAuthenticated]
    input_serializer = ls.LoanReassignRmIn

    def run(self, request, pk, d):
        loan_flow.reassign_referring_rm(
            actor=request.user,
            prospect_id=pk,
            version=d["version"],
            employee_id=d["employee"],
            reason=d["reason"],
        )


class LoanPipelineView(GenericAPIView):
    """Wednesday review view and the 17:30 day-end control. Read-only; viewing records nothing."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.LeadVersion

    @extend_schema(
        tags=_TAG,
        parameters=[
            OpenApiParameter("view", str, description="pipeline (default), day_end or rm_flags"),
            OpenApiParameter("status", str, description="open (default) or all"),
        ],
        responses={200: OpenApiTypes.OBJECT, **_ERR},
    )
    def get(self, request):
        view = request.query_params.get("view") or "pipeline"
        if view == "day_end":
            return Response(loan_flow.day_end_control(request.user))
        if view == "rm_flags":
            return Response(loan_flow.rm_weekly_flags(request.user))
        return Response(loan_flow.pipeline(request.user, request.query_params))


class LoanReviewView(GenericAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ls.LoanReviewIn

    @extend_schema(tags=_TAG, request=ls.LoanReviewIn, responses={201: OpenApiTypes.OBJECT, **_ERR})
    def post(self, request):
        d = _valid(request, ls.LoanReviewIn)
        review = loan_flow.record_review(
            actor=request.user,
            held_at=d["held_at"],
            attendees=d["attendees"],
            summary=d["summary"],
            lines=[dict(x) for x in d["lines"]],
        )
        return Response(
            {
                "id": review.pk,
                "scheduled_for": review.scheduled_for,
                "held_at": review.held_at,
                "lines": review.lines.count(),
                "refs": review.refs,
            },
            status=201,
        )


class LeadRmOptionsView(GenericAPIView):
    """The active Relationship Managers a creator may choose for a SIP / Lumpsum (required) or Loan
    (optional) lead. Any active employee may create a lead, so any active employee may read this
    list;
    it carries names and departments only, from the same authoritative service the lead uses."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.RmOptionSerializer

    @extend_schema(tags=_TAG, responses={200: ls.RmOptionSerializer(many=True), **_ERR})
    def get(self, request):
        from .. import access, workflow_services

        if access.employee_of(request.user) is None and not access.is_admin(request.user):
            # any active employee, or an Admin who may have no employee record
            raise SourcingDenied()
        return Response(
            [
                {
                    "id": e.pk,
                    "full_name": e.full_name,
                    "department": e.department.name if e.department_id else "",
                }
                for e in workflow_services.active_rms()
            ]
        )


class LeadClientMatchView(GenericAPIView):
    """Does this exact mobile number belong to an active CFS client? Returns only what the creator
        needs to
    link the lead: client id, name and the responsible RM. An exact 10-digit match is required (no
    search, no
    partial list), so the endpoint cannot be used to browse clients."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.ClientMatchSerializer

    @extend_schema(
        tags=_TAG,
        parameters=[OpenApiParameter("mobile", str, required=True)],
        responses={200: ls.ClientMatchSerializer, **_ERR},
    )
    def get(self, request):
        from apps.clients.models import Client

        from .. import access
        from ..services import _mobile

        if access.employee_of(request.user) is None and not access.is_admin(request.user):
            raise SourcingDenied()
        mobile = _mobile(request.query_params.get("mobile"))
        c = None
        if len(mobile) == 10:
            c = (
                Client.objects.filter(mobile_normalized=mobile, is_active=True)
                .select_related("assigned_rm")
                .first()
            )
        if c is None:
            return Response({"match": None})
        rm = c.assigned_rm
        return Response(
            {
                "match": {
                    "id": c.pk,
                    "name": c.name,
                    "rm": {"id": rm.pk, "full_name": rm.full_name} if rm else None,
                }
            }
        )


class LeadByInsuranceProspectView(GenericAPIView):
    """Old Insurance Prospect links resolve to the one canonical lead. Same visibility rules as the
        lead
    itself: someone who cannot see the lead gets 404, never a hint that it exists."""

    permission_classes = [IsAuthenticated]
    serializer_class = ls.LeadLinkSerializer

    @extend_schema(tags=_TAG, responses={200: ls.LeadLinkSerializer, **_ERR})
    def get(self, request, pk):
        from .. import services
        from ..errors import SourcingNotFound

        p = services.visible(request.user).filter(insurance_prospect_id=pk).first()
        if p is None:
            raise SourcingNotFound()
        return Response({"id": p.pk, "lead_no": p.lead_no})
