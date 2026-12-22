from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.insurance.api.serializers import (
    ProspectConvertClientSerializer,
    ProspectConvertPolicySerializer,
)

from ..models import (
    CommonTarget,
    EventKind,
    Product,
    SourcedProspect,
    SourcedProspectEvent,
    SourcingCredit,
    SourcingStatus,
)


def _emp(e):
    """Employee reference. One contract for the whole app: {id, full_name} (matches the frontend
    EmpRef and the other employee references in the API)."""
    return None if e is None else {"id": e.pk, "full_name": e.full_name}


class SourcedProspectSerializer(serializers.ModelSerializer):
    source_employee = serializers.SerializerMethodField()
    processing_employee = serializers.SerializerMethodField()
    processing_department = serializers.SerializerMethodField()
    credit = serializers.SerializerMethodField()
    linked_transaction = serializers.SerializerMethodField()
    stage = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    stage_code = serializers.CharField(source="stage", read_only=True)
    stage_label = serializers.SerializerMethodField()
    client_owner = serializers.SerializerMethodField()

    class Meta:
        model = SourcedProspect
        fields = [
            "id",
            "product",
            "name",
            "mobile",
            "details",
            "estimated_value",
            "status",
            "status_label",
            "source_employee",
            "processing_department",
            "processing_employee",
            "client_owner",
            "insurance_prospect",
            "transaction",
            "linked_transaction",
            "stage",
            "stage_code",
            "stage_label",
            "closed_at",
            "close_reason",
            "credit",
            "version",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    @extend_schema_field(OpenApiTypes.STR)
    def get_stage_label(self, obj):
        from .. import stages

        return stages.label(obj.product, obj.stage)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_client_owner(self, obj):
        return _emp(obj.client_owner)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_source_employee(self, obj):
        return _emp(obj.source_employee)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_processing_employee(self, obj):
        return _emp(obj.processing_employee)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_processing_department(self, obj):
        d = obj.processing_department
        return {"id": d.pk, "code": d.code, "name": d.name}

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_credit(self, obj):
        try:
            c = obj.credit
        except SourcingCredit.DoesNotExist:
            return None
        return {
            "state": c.state,
            "amount": str(c.amount),
            "quarter_start": c.quarter_start,
            "credited_at": c.credited_at,
        }

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_linked_transaction(self, obj):
        """The linked CRM BusinessTransaction and ITS verification status (read through, never
        copied)."""
        t = obj.transaction
        if t is None:
            return None
        return {
            "id": t.pk,
            "status": t.status,
            "status_label": t.get_status_display(),
            "amount": str(t.amount),
            "annualized_amount": str(t.annualized_amount),
            "transaction_date": t.transaction_date,
            "client_name": t.client.name,
            "client_code": t.client.client_code,
            "external_ref": t.external_ref,
            "verified_at": t.verified_at,
            "reversed_at": t.reversed_at,
        }

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_stage(self, obj):
        """Current processing stage. Insurance reuses the Insurance module's own prospect status;
        Loan / SIP / Lumpsum use the sourcing status, refined by the linked transaction's state.
        No completion event is invented: completion needs the verified policy / transaction."""
        if obj.insurance_prospect_id:
            ip = obj.insurance_prospect
            return {"source": "insurance", "code": ip.status, "label": ip.get_status_display()}
        t = obj.transaction
        if t is not None:
            return {
                "source": "crm",
                "code": t.status,
                "label": "Transaction " + t.get_status_display().lower(),
            }
        return {"source": "sourcing", "code": obj.status, "label": obj.get_status_display()}


class SourcedProspectEventSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = SourcedProspectEvent
        fields = ["id", "kind", "old_status", "new_status", "note", "actor_name", "created_at"]
        read_only_fields = fields


class TimelineSerializer(serializers.Serializer):
    """One line of the source employee's progress view (sourcing history plus the Insurance module's
    own stage changes and contact log)."""

    id = serializers.CharField()
    origin = serializers.ChoiceField(choices=["sourcing", "insurance"])
    kind = serializers.CharField()
    old_status = serializers.CharField(allow_blank=True)
    new_status = serializers.CharField(allow_blank=True)
    note = serializers.CharField(allow_blank=True)
    meta = serializers.DictField(required=False)
    actor_name = serializers.CharField(allow_null=True)
    created_at = serializers.DateTimeField()


class TransactionCandidateSerializer(serializers.Serializer):
    """A CRM BusinessTransaction the processing employee may link (read only, from crm
    selectors)."""

    id = serializers.IntegerField()
    client_name = serializers.CharField(source="client.name")
    client_code = serializers.CharField(source="client.client_code")
    rm_name = serializers.CharField(source="rm.full_name")
    product_category_name = serializers.CharField(source="product_category.name")
    kpi_bucket = serializers.CharField(source="product_category.kpi_bucket")
    transaction_date = serializers.DateField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    annualized_amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    external_ref = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")

    @extend_schema_field(OpenApiTypes.STR)
    def get_actor_name(self, obj):
        a = obj.actor
        return None if a is None else (a.get_full_name() or a.get_username())


class SubmitSerializer(serializers.Serializer):
    product = serializers.ChoiceField(choices=Product.choices)
    name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    organization_name = serializers.CharField(
        max_length=150, required=False, allow_blank=True, default=""
    )  # optional metadata on company-sourcing leads
    mobile = serializers.CharField(max_length=24, required=False, allow_blank=True, default="")
    details = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    estimated_value = serializers.DecimalField(
        max_digits=16, decimal_places=2, required=False, allow_null=True, default=None
    )
    insurance_type = serializers.IntegerField(required=False, allow_null=True, default=None)
    insurance_type_details = serializers.CharField(
        max_length=200, allow_blank=True, required=False, default=""
    )
    assigned_rm = serializers.IntegerField(required=False, allow_null=True, default=None)
    existing_client = serializers.IntegerField(required=False, allow_null=True, default=None)
    loan_need = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    documents_held = serializers.ListField(
        child=serializers.CharField(max_length=120), required=False, default=list, max_length=40
    )


class VersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class AssignSerializer(VersionSerializer):
    employee = serializers.IntegerField(required=False, allow_null=True, default=None)
    claim = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class StatusSerializer(VersionSerializer):
    status = serializers.ChoiceField(
        choices=[SourcingStatus.IN_PROGRESS, SourcingStatus.FAILED, SourcingStatus.CANCELLED]
    )
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class ActivitySerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=[EventKind.CALL, EventKind.NOTE])
    note = serializers.CharField(max_length=2000)


class LinkTransactionSerializer(VersionSerializer):
    transaction = serializers.IntegerField(min_value=1)


class CommonTargetSerializer(serializers.ModelSerializer):
    class Meta:
        model = CommonTarget
        fields = [
            "id",
            "code",
            "effective_from",
            "version",
            "target_value",
            "min_average_ticket",
            "weight",
            "reason",
            "created_at",
        ]
        read_only_fields = fields


class SetTargetSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=["I15", "I16", "I17", "I18"])
    effective_from = serializers.DateField()
    target_value = serializers.DecimalField(max_digits=18, decimal_places=2)
    min_average_ticket = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, default=None
    )
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class FinalizeSerializer(serializers.Serializer):
    quarter_start = serializers.DateField()


class CorrectCreditSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    reason = serializers.CharField(max_length=500)


class InsuranceTypeListSerializer(serializers.Serializer):
    """The Insurance module's own active insurance-type options (selector reused unchanged)."""

    insurance_types = serializers.ListField(child=serializers.DictField())


# --- interactive workflow ----------------------------------------------------------------------


class StageSerializer(VersionSerializer):
    stage = serializers.CharField(max_length=24)
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class ContactSerializer(serializers.Serializer):
    contacted_at = serializers.DateTimeField()
    mode = serializers.CharField(max_length=10, required=False, default="CALL")
    outcome = serializers.CharField(max_length=16)
    notes = serializers.CharField(max_length=2000)
    next_followup_at = serializers.DateTimeField(required=False, allow_null=True, default=None)


class FollowUpCreateSerializer(serializers.Serializer):
    due_at = serializers.DateTimeField()
    note = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class FollowUpEditSerializer(serializers.Serializer):
    due_at = serializers.DateTimeField(required=False)
    note = serializers.CharField(max_length=500, allow_blank=True, required=False)


class FollowUpCompleteSerializer(serializers.Serializer):
    outcome = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class FollowUpRescheduleSerializer(serializers.Serializer):
    due_at = serializers.DateTimeField()
    reason = serializers.CharField(max_length=500)


class SourcingReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)


class VersionReasonSerializer(VersionSerializer):
    reason = serializers.CharField(max_length=500)


class DocumentSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=150)
    reference = serializers.CharField(max_length=300)


class ClientOwnerSerializer(VersionSerializer):
    rm = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class EvidenceSerializer(serializers.Serializer):
    """Loan / SIP / Lumpsum evidence. Insurance sends `client` + `policy` (the issued policy)."""

    reference = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    event_date = serializers.DateField(required=False, allow_null=True, default=None)
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, default=None
    )
    instalment_amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True, default=None
    )
    category = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    folio_no = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    proof_ref = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    crm_transaction = serializers.IntegerField(required=False, allow_null=True, default=None)
    confirm_policy_issued = serializers.BooleanField(required=False, default=False)
    client = ProspectConvertClientSerializer(required=False)
    policy = ProspectConvertPolicySerializer(required=False)


class EvidenceResultSerializer(serializers.Serializer):
    prospect_id = serializers.IntegerField()
    status = serializers.CharField()
    stage = serializers.CharField()
    already_completed = serializers.BooleanField()
    client = serializers.DictField(allow_null=True)
    credit = serializers.DictField(allow_null=True)


class WorkspaceSerializer(serializers.Serializer):
    """The interactive prospect page read model (see workspace.py)."""

    id = serializers.IntegerField()
    info = serializers.DictField()
    version = serializers.IntegerField()
    flow = serializers.ListField(child=serializers.DictField())
    stage_options = serializers.ListField(child=serializers.DictField())
    abilities = serializers.DictField()
    contacts = serializers.ListField(child=serializers.DictField())
    followups = serializers.ListField(child=serializers.DictField())
    assignments = serializers.ListField(child=serializers.DictField())
    documents = serializers.ListField(child=serializers.DictField())
    evidence = serializers.ListField(child=serializers.DictField())
    business_transactions = serializers.ListField(child=serializers.DictField(), required=False)
    insurance_record = serializers.DictField(allow_null=True, required=False)
    client = serializers.DictField(allow_null=True)
    credit = serializers.DictField(allow_null=True)
    assignable_employees = serializers.ListField(child=serializers.DictField())
    relationship_managers = serializers.ListField(child=serializers.DictField())


class FollowUpSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    prospect = serializers.IntegerField(source="prospect_id")
    due_at = serializers.DateTimeField()
    note = serializers.CharField()
    status = serializers.CharField()


class RMSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    department = serializers.CharField()


class DashboardSerializer(serializers.Serializer):
    quarter_start = serializers.DateField()
    quarter_label = serializers.CharField()
    totals = serializers.DictField()
    by_product = serializers.ListField(child=serializers.DictField())
    by_department = serializers.ListField(child=serializers.DictField())
    employees = serializers.ListField(child=serializers.DictField())
    targets = serializers.ListField(child=serializers.DictField())


class LoanClientSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client_code = serializers.CharField()
    name = serializers.CharField()
    mobile = serializers.CharField()
    email = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    owner = serializers.SerializerMethodField()
    source_employee = serializers.SerializerMethodField()
    prospect = serializers.IntegerField(source="prospect_id")
    loan_count = serializers.IntegerField(required=False)
    total_disbursed = serializers.DecimalField(max_digits=18, decimal_places=2, required=False)
    last_disbursed_on = serializers.DateField(required=False, allow_null=True)
    last_loan_type = serializers.CharField(required=False, allow_null=True)
    last_reference = serializers.CharField(required=False, allow_null=True)
    version = serializers.IntegerField()
    created_at = serializers.DateTimeField()

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_owner(self, obj):
        return _emp(obj.owner)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_source_employee(self, obj):
        return _emp(obj.source_employee)


class LoanClientStatusSerializer(VersionSerializer):
    status = serializers.CharField(max_length=10)
    reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class LoanClientOwnerSerializer(VersionSerializer):
    employee = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class SourcingNoteSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=2000)


class LoanClientDetailSerializer(serializers.Serializer):
    client = LoanClientSerializer()
    loans = serializers.ListField(child=serializers.DictField())
    history = serializers.ListField(child=serializers.DictField())
    owners = serializers.ListField(child=serializers.DictField())
    abilities = serializers.DictField()
