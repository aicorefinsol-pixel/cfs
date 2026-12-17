from rest_framework import serializers

from ..models import PaymentStatus, Product, ProposalResponse, QuoteDecision


class LeadVersion(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class QuotationIn(LeadVersion):
    insurer = serializers.CharField(max_length=150)
    insurance_type = serializers.CharField(
        max_length=100, allow_blank=True, required=False, default=""
    )
    premium = serializers.DecimalField(max_digits=14, decimal_places=2)
    details = serializers.CharField(max_length=3000, allow_blank=True, required=False, default="")
    # The quotation FILE is mandatory. It is enforced in insurance_flow.prepare_quotation (after the
    # authorisation and stage checks, so a stranger still gets 403/404 and not a validation error).
    # The old evidence_ref text is no longer accepted for new quotations.
    file = serializers.FileField(required=False, allow_empty_file=False, max_length=255)
    revision_reason = serializers.CharField(
        max_length=500, allow_blank=True, required=False, default=""
    )


class QuoteDecisionIn(LeadVersion):
    quotation = serializers.IntegerField()
    decision = serializers.ChoiceField(
        choices=[QuoteDecision.ACCEPTED, QuoteDecision.REVISE, QuoteDecision.DECLINED]
    )
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class PaymentLinkIn(LeadVersion):
    link_ref = serializers.CharField(max_length=300)
    channel = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")


class PaymentConfirmIn(LeadVersion):
    status = serializers.ChoiceField(
        choices=[PaymentStatus.PAID, PaymentStatus.FAILED, PaymentStatus.EXPIRED]
    )
    payment_ref = serializers.CharField(
        max_length=200, allow_blank=True, required=False, default=""
    )
    amount = serializers.DecimalField(
        max_digits=14, decimal_places=2, required=False, allow_null=True, default=None
    )
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class ProposalIn(LeadVersion):
    product = serializers.ChoiceField(choices=Product.choices)
    notes = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class ProposalResponseIn(LeadVersion):
    response = serializers.ChoiceField(
        choices=[
            ProposalResponse.INTERESTED,
            ProposalResponse.CALLBACK,
            ProposalResponse.NOT_INTERESTED,
        ]
    )
    interest_level = serializers.CharField(
        max_length=10, allow_blank=True, required=False, default=""
    )
    objection = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    next_followup_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    expected_amount = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, allow_null=True, default=None
    )


class GoalPlanningIn(LeadVersion):
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class SelectProductIn(LeadVersion):
    # Validated by the service as well (the backend is the authority): SIP, LUMPSUM, LOAN or
    # INSURANCE.
    product = serializers.CharField(max_length=10, allow_blank=True, required=False, default="")


class KycIn(LeadVersion):
    status = serializers.CharField(max_length=3, allow_blank=True, required=False, default="")
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class CollectFromRmIn(LeadVersion):
    required_documents = serializers.CharField(
        max_length=4000, allow_blank=True, required=False, default=""
    )


class ReassignRmIn(LeadVersion):
    rm = serializers.IntegerField()
    reason = serializers.CharField(max_length=500)


class NoteIn(LeadVersion):
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class PurchaseLinkIn(LeadVersion):
    link_ref = serializers.CharField(max_length=300)
    channel = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")


class OutcomeIn(LeadVersion):
    outcome = serializers.ChoiceField(choices=["SUCCESS", "FAILED"])
    reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    # SUCCESS carries the product evidence exactly as the evidence endpoint takes it.
    reference = serializers.CharField(max_length=200, allow_blank=True, required=False, default="")
    event_date = serializers.DateField(required=False, allow_null=True, default=None)
    amount = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, allow_null=True, default=None
    )
    instalment_amount = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, allow_null=True, default=None
    )
    category = serializers.CharField(max_length=100, allow_blank=True, required=False, default="")
    proof_ref = serializers.CharField(max_length=300, allow_blank=True, required=False, default="")
    details = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    crm_transaction = serializers.IntegerField(required=False, allow_null=True, default=None)


class OverdueReasonIn(serializers.Serializer):
    reason = serializers.CharField(max_length=2000)


class OverdueReviewIn(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["ACCEPT", "REJECT", "REQUEST_CLARIFICATION"])
    comment = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class OverdueResponseIn(serializers.Serializer):
    response = serializers.CharField(max_length=2000)


class LeadRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    lead_no = serializers.CharField()
    name = serializers.CharField()
    product = serializers.CharField()
    workflow = serializers.CharField()
    stage = serializers.CharField()
    stage_label = serializers.CharField()
    status = serializers.CharField()
    source_employee = serializers.DictField(allow_null=True)
    created_by_name = serializers.CharField(allow_null=True)
    assigned_rm = serializers.DictField(allow_null=True)
    processing_employee = serializers.DictField(allow_null=True)
    parent_lead_no = serializers.CharField(allow_null=True)
    expected_value = serializers.CharField(allow_null=True)
    current_clock = serializers.DictField(allow_null=True)
    overdue = serializers.BooleanField()
    created_at = serializers.DateTimeField()
    actual_amount = serializers.CharField(allow_null=True)
    converted = serializers.BooleanField()
    payment_status = serializers.CharField(allow_null=True)
    existing_client_id = serializers.IntegerField(allow_null=True)
    origin = serializers.CharField()


class RmOptionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    department = serializers.CharField()


class LeadLinkSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    lead_no = serializers.CharField()


class _DocList(serializers.ListField):
    def __init__(self, **kw):
        super().__init__(child=serializers.CharField(max_length=120), max_length=60, **kw)


class LoanChecklistIn(LeadVersion):
    checklist = _DocList()
    channel = serializers.CharField(max_length=20)
    checklist_ref = serializers.CharField(
        max_length=60, allow_blank=True, required=False, default=""
    )
    occurred_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    remarks = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class LoanChaseIn(LeadVersion):
    channel = serializers.CharField(max_length=20)
    client_responded = serializers.BooleanField(required=False, default=False)
    received = _DocList(required=False, default=list)
    occurred_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    remarks = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class LoanInformRmIn(LeadVersion):
    method = serializers.CharField(max_length=20)
    occurred_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    remarks = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class LoanRmDocsIn(LeadVersion):
    received = _DocList()
    channel = serializers.CharField(max_length=20)
    evidence_ref = serializers.CharField(
        max_length=120, allow_blank=True, required=False, default=""
    )
    occurred_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    remarks = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class LoanCompleteIn(LeadVersion):
    channel = serializers.CharField(max_length=20)
    occurred_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    remarks = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")


class LoanReassignRmIn(LeadVersion):
    employee = serializers.IntegerField()
    reason = serializers.CharField(max_length=500)


class LoanReviewLineIn(serializers.Serializer):
    prospect = serializers.IntegerField()
    comment = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    next_action = serializers.CharField(
        max_length=1000, allow_blank=True, required=False, default=""
    )
    next_owner = serializers.IntegerField(required=False, allow_null=True, default=None)
    next_due = serializers.DateField(required=False, allow_null=True, default=None)


class LoanReviewIn(serializers.Serializer):
    held_at = serializers.DateTimeField()
    attendees = serializers.ListField(
        child=serializers.CharField(max_length=100), required=False, default=list, max_length=40
    )
    summary = serializers.CharField(max_length=4000, allow_blank=True, required=False, default="")
    lines = LoanReviewLineIn(many=True)


class ClientMatchSerializer(serializers.Serializer):
    match = serializers.DictField(allow_null=True)
