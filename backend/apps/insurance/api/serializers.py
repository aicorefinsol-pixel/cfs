from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.clients import confidentiality

from .. import business_link
from ..models import (
    InsuranceContact,
    InsuranceFollowUp,
    InsuranceOption,
    InsurancePolicyTerm,
    PremiumInstallment,
    Prospect,
    ProspectConversion,
    ProspectEvent,
    ProspectStatus,
)


def _person(user) -> str | None:
    return None if user is None else (user.get_full_name() or user.email)


class OptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = InsuranceOption
        fields = ["id", "code", "label", "requires_details"]
        read_only_fields = fields


class StatusChoiceSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=ProspectStatus.choices)
    label = serializers.CharField()


class OptionListsSerializer(serializers.Serializer):
    insurance_types = OptionSerializer(many=True)
    source_categories = OptionSerializer(many=True)
    statuses = StatusChoiceSerializer(many=True)


class InsuranceEmployeeRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    is_active = serializers.BooleanField()


class AccessSerializer(serializers.Serializer):
    authenticated = serializers.BooleanField()
    user_active = serializers.BooleanField()
    employee_active = serializers.BooleanField()
    has_insurance_role = serializers.BooleanField()
    in_insurance_department = serializers.BooleanField()
    granted = serializers.BooleanField()
    renewal_manager = serializers.BooleanField(
        required=False, help_text="Insurance Manager: reassigns renewals, sees employee reports"
    )


class ProspectConversionSerializer(serializers.ModelSerializer):
    client = serializers.SerializerMethodField()
    policy = serializers.SerializerMethodField()
    converted_by_name = serializers.SerializerMethodField()
    source_employee = InsuranceEmployeeRefSerializer(read_only=True, allow_null=True)
    processing_employee = InsuranceEmployeeRefSerializer(read_only=True, allow_null=True)

    class Meta:
        model = ProspectConversion
        fields = [
            "id",
            "client",
            "policy",
            "source_employee",
            "processing_employee",
            "converted_by_name",
            "converted_at",
            "policy_issued_on",
            "first_year_premium",
            "evidence_ref",
        ]
        read_only_fields = fields

    def get_client(self, obj) -> dict:
        return {"id": obj.client_id, "name": obj.client.name}

    def get_policy(self, obj) -> dict:
        return {"id": obj.policy_id, "policy_number": obj.policy_number}

    def get_converted_by_name(self, obj) -> str | None:
        return _person(obj.converted_by)


class ProspectListSerializer(serializers.ModelSerializer):
    serial = serializers.CharField(read_only=True)
    source_employee = InsuranceEmployeeRefSerializer(read_only=True, allow_null=True)
    conversion = serializers.SerializerMethodField()
    is_converted = serializers.SerializerMethodField()
    insurance_type = OptionSerializer(read_only=True)
    source_category = OptionSerializer(read_only=True)
    status_label = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )
    responsible_employee = InsuranceEmployeeRefSerializer(
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = Prospect
        fields = [
            "id",
            "serial",
            "name",
            "insurance_type",
            "insurance_type_details",
            "source_category",
            "estimated_premium",
            "status",
            "status_label",
            "responsible_employee",
            "source_employee",
            "is_converted",
            "conversion",
            "version",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def _conversion(self, obj):
        try:
            return obj.conversion
        except ProspectConversion.DoesNotExist:
            return None

    def get_is_converted(self, obj) -> bool:
        """True only for a VERIFIED conversion (policy issued). A status label alone is not."""
        return self._conversion(obj) is not None

    def get_conversion(self, obj) -> dict | None:
        row = self._conversion(obj)
        return ProspectConversionSerializer(row).data if row else None


class ProspectDetailSerializer(ProspectListSerializer):
    created_by_name = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()

    class Meta(ProspectListSerializer.Meta):
        fields = [
            *ProspectListSerializer.Meta.fields,
            "source_details",
            "estimated_premium_input",
            "initial_remarks",
            "created_by_name",
            "updated_by_name",
        ]
        read_only_fields = fields

    def get_created_by_name(self, obj) -> str | None:
        return _person(obj.created_by)

    def get_updated_by_name(self, obj) -> str | None:
        return _person(obj.updated_by)


class _ProspectInput(serializers.Serializer):
    """Shape checks only; business rules are enforced in services."""

    name = serializers.CharField(max_length=150, trim_whitespace=True)
    insurance_type = serializers.IntegerField(min_value=1)
    insurance_type_details = serializers.CharField(
        max_length=200,
        allow_blank=True,
        required=False,
        default="",
    )
    source_category = serializers.IntegerField(min_value=1)
    source_details = serializers.CharField(
        max_length=200,
        allow_blank=True,
        required=False,
        default="",
    )
    estimated_premium = serializers.CharField(
        max_length=64,
        allow_blank=True,
        allow_null=True,
        required=False,
        default=None,
    )
    initial_remarks = serializers.CharField(
        max_length=2000,
        allow_blank=True,
        required=False,
        default="",
    )
    status = serializers.ChoiceField(
        choices=ProspectStatus.choices,
        required=False,
    )
    responsible_employee = serializers.IntegerField(
        min_value=1,
        allow_null=True,
        required=False,
    )
    confirm_duplicate = serializers.BooleanField(
        required=False,
        default=False,
    )


class ProspectCreateSerializer(_ProspectInput):
    pass


class ProspectConvertClientSerializer(serializers.Serializer):
    """Client details the prospect does not hold. The name defaults to the prospect's name."""

    name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    mobile = serializers.CharField(max_length=24)
    email = serializers.CharField(max_length=254, allow_blank=True, required=False, default="")
    address = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    remarks = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    confirm_duplicate = serializers.BooleanField(required=False, default=False)


class ProspectUpdateSerializer(_ProspectInput):
    """Partial update; version must match the version loaded by the form."""

    version = serializers.IntegerField(min_value=1)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != "version":
                field.required = False
                field.default = serializers.empty


class ProspectEventSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(
        source="get_kind_display",
        read_only=True,
    )
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = ProspectEvent
        fields = [
            "id",
            "kind",
            "kind_label",
            "old_status",
            "new_status",
            "changes",
            "actor_name",
            "created_at",
        ]
        read_only_fields = fields

    def get_actor_name(self, obj) -> str | None:
        return _person(obj.actor)


class InsuranceContactSerializer(serializers.ModelSerializer):
    """Read-only representation of an immutable Insurance contact log."""

    mode_label = serializers.CharField(
        source="get_mode_display",
        read_only=True,
    )
    outcome_label = serializers.CharField(
        source="get_outcome_display",
        read_only=True,
    )
    logged_by_name = serializers.SerializerMethodField()

    class Meta:
        model = InsuranceContact
        fields = [
            "id",
            "contacted_at",
            "mode",
            "mode_label",
            "outcome",
            "outcome_label",
            "notes",
            "next_followup_at",
            "logged_by_name",
            "created_at",
        ]
        read_only_fields = fields

    def get_logged_by_name(self, obj) -> str | None:
        return _person(obj.logged_by)


class InsuranceContactCreateSerializer(serializers.Serializer):
    """Only contact details are writable; identity and audit fields are server-managed."""

    contacted_at = serializers.DateTimeField()
    mode = serializers.ChoiceField(
        choices=InsuranceContact.ContactMode.choices,
    )
    outcome = serializers.ChoiceField(
        choices=InsuranceContact.ContactOutcome.choices,
    )
    notes = serializers.CharField(
        max_length=4000,
        trim_whitespace=True,
        allow_blank=False,
    )
    next_followup_at = serializers.DateTimeField(
        required=False,
        allow_null=True,
        default=None,
    )


class InsuranceFollowUpSerializer(serializers.ModelSerializer):
    prospect_serial = serializers.CharField(
        source="prospect.serial",
        read_only=True,
    )
    prospect_name = serializers.CharField(
        source="prospect.name",
        read_only=True,
    )
    assigned_employee_name = serializers.CharField(
        source="assigned_employee.full_name",
        read_only=True,
    )
    status_label = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )
    is_overdue = serializers.BooleanField(read_only=True)

    class Meta:
        model = InsuranceFollowUp
        fields = [
            "id",
            "prospect",
            "prospect_serial",
            "prospect_name",
            "scheduled_at",
            "assigned_employee",
            "assigned_employee_name",
            "status",
            "status_label",
            "is_overdue",
            "created_by",
            "created_at",
            "completed_contact",
            "completed_by",
            "completed_at",
            "cancelled_by",
            "cancelled_at",
        ]
        read_only_fields = fields


class InsuranceFollowUpCreateSerializer(serializers.Serializer):
    prospect_id = serializers.IntegerField(min_value=1)
    scheduled_at = serializers.DateTimeField()


class InsuranceFollowUpCompleteSerializer(serializers.Serializer):
    contacted_at = serializers.DateTimeField()
    mode = serializers.ChoiceField(
        choices=InsuranceContact.ContactMode.choices,
    )
    outcome = serializers.ChoiceField(
        choices=InsuranceContact.ContactOutcome.choices,
    )
    notes = serializers.CharField(
        max_length=4000,
        trim_whitespace=True,
        allow_blank=False,
    )
    next_followup_at = serializers.DateTimeField(
        required=False,
        allow_null=True,
        default=None,
    )


# --- Insurance Client Master, insurers, policies (2 Nov 2026) ----------------------------------
# Separate from apps.clients. Shape checks only; business rules are in client_policy_services.

from ..models import (  # noqa: E402
    InsuranceClient,
    InsuranceCompany,
    InsurancePolicy,
    InsurancePolicyTerm,
)


def _partial(serializer, keep=("version",)):
    for name, field in serializer.fields.items():
        if name not in keep:
            field.required = False
            field.default = serializers.empty


class InsuranceCompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = InsuranceCompany
        fields = [
            "id",
            "name",
            "portal_name",
            "portal_url",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class InsuranceCompanyCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=160)
    portal_name = serializers.CharField(
        max_length=120, allow_blank=True, required=False, default=""
    )
    # CharField, not URLField: the service gives one consistent "https://" message.
    portal_url = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class InsuranceCompanyUpdateSerializer(InsuranceCompanyCreateSerializer):
    """Partial: name, portal details, is_active (deactivate / reactivate). Never deleted."""

    is_active = serializers.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _partial(self, keep=())


class InsuranceProspectRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    serial = serializers.CharField()
    name = serializers.CharField()
    status = serializers.CharField()


class RecordCapabilitiesSerializer(serializers.Serializer):
    view_crm_links = serializers.BooleanField()
    hand_over_responsibility = serializers.BooleanField()


class InsuranceClientSerializer(serializers.ModelSerializer):
    responsible_employee = InsuranceEmployeeRefSerializer(read_only=True, allow_null=True)
    source_prospect = InsuranceProspectRefSerializer(read_only=True, allow_null=True)
    active_policy_count = serializers.SerializerMethodField()
    # Requirement 4: the RM of the client's FIRST business received (attribution); independent
    # of responsible_employee, who may change.
    original_business_rm = serializers.SerializerMethodField()
    first_business_received_on = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()

    class Meta:
        model = InsuranceClient
        fields = [
            "id",
            "name",
            "mobile",
            "email",
            "address",
            "remarks",
            "responsible_employee",
            "source_prospect",
            "is_active",
            "active_policy_count",
            "original_business_rm",
            "first_business_received_on",
            "version",
            "created_by_name",
            "updated_by_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def to_representation(self, obj):
        """The linked prospect is shown only to someone who may see that prospect (a prospect has
        its own owner); with no request in the context it is never shown."""
        data = super().to_representation(obj)
        if data.get("source_prospect") is not None:
            from .. import scope

            request = self.context.get("request")
            user = getattr(request, "user", None)
            if user is None or not scope.can_see_prospect(user, obj.source_prospect_id):
                data["source_prospect"] = None
        return data

    def _first_receipt(self, obj):
        if hasattr(obj, "first_rm_id"):
            return None
        return (
            business_link.without_revoked(obj.business_receipts.all())
            .select_related("referring_rm")
            .order_by("received_on", "id")
            .first()
        )

    @extend_schema_field(InsuranceEmployeeRefSerializer(allow_null=True))
    def get_original_business_rm(self, obj):
        if hasattr(obj, "first_rm_id"):
            if obj.first_rm_id is None:
                return None
            return {
                "id": obj.first_rm_id,
                "full_name": obj.first_rm_name,
                "is_active": obj.first_rm_active,
            }
        receipt = self._first_receipt(obj)
        if receipt is None:
            return None
        rm = receipt.referring_rm
        return {"id": rm.pk, "full_name": rm.full_name, "is_active": rm.is_active}

    @extend_schema_field(serializers.DateField(allow_null=True))
    def get_first_business_received_on(self, obj):
        if hasattr(obj, "first_received_on"):
            return obj.first_received_on
        receipt = self._first_receipt(obj)
        return None if receipt is None else receipt.received_on

    def get_active_policy_count(self, obj) -> int:
        value = getattr(obj, "active_policy_count", None)
        if value is None:
            value = obj.policies.filter(status=InsurancePolicy.Status.ACTIVE).count()
        return value

    def get_created_by_name(self, obj) -> str | None:
        return _person(obj.created_by)

    def get_updated_by_name(self, obj) -> str | None:
        return _person(obj.updated_by)


class InsuranceClientDetailSerializer(InsuranceClientSerializer):
    """One record, with what the signed-in user may be offered on its CRM-link controls."""

    capabilities = serializers.SerializerMethodField()

    class Meta(InsuranceClientSerializer.Meta):
        fields = [*InsuranceClientSerializer.Meta.fields, "capabilities"]
        read_only_fields = fields

    @extend_schema_field(RecordCapabilitiesSerializer)
    def get_capabilities(self, obj) -> dict:
        from .. import work

        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is None:
            return {"view_crm_links": False, "hand_over_responsibility": False}
        return work.record_capabilities(user, obj.pk)


class InsuranceClientCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    mobile = serializers.CharField(max_length=24)
    email = serializers.EmailField(max_length=254, allow_blank=True, required=False, default="")
    address = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    remarks = serializers.CharField(max_length=2000, allow_blank=True, required=False, default="")
    responsible_employee = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    source_prospect = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    confirm_duplicate = serializers.BooleanField(required=False, default=False)


class InsuranceClientUpdateSerializer(serializers.Serializer):
    """Partial edit. Prospect links: link/unlink endpoints. Activation: the active endpoint."""

    version = serializers.IntegerField(min_value=1)
    name = serializers.CharField(max_length=150)
    mobile = serializers.CharField(max_length=24)
    email = serializers.EmailField(max_length=254, allow_blank=True)
    address = serializers.CharField(max_length=2000, allow_blank=True)
    remarks = serializers.CharField(max_length=2000, allow_blank=True)
    responsible_employee = serializers.IntegerField(min_value=1, allow_null=True)
    confirm_duplicate = serializers.BooleanField(default=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _partial(self)


class InsuranceClientActiveSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    active = serializers.BooleanField()  # strict: "false" is False, junk is a 400


class InsuranceClientLinkSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    prospect = serializers.IntegerField(min_value=1)


class InsuranceVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class InsuranceClientAssignSerializer(serializers.Serializer):
    """Insurance Manager: assign / hand over a client to an Insurance-department employee."""

    version = serializers.IntegerField(min_value=1)
    responsible_employee = serializers.IntegerField(min_value=1)


class InsuranceHistorySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    event_type = serializers.CharField()
    changes = serializers.JSONField()
    actor_name = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not hasattr(self, "_hidden_insurance_ids"):
            request = self.context.get("request")
            self._hidden_insurance_ids = confidentiality.hidden_insurance_client_ids(
                getattr(request, "user", None)
            )
        data["changes"] = confidentiality.without_hidden_clients(
            data["changes"], self._hidden_insurance_ids
        )
        return data

    def get_actor_name(self, obj) -> str | None:
        return _person(obj.actor)


class InsurancePolicyTermSerializer(serializers.ModelSerializer):
    premium_frequency_label = serializers.CharField(
        source="get_premium_frequency_display", read_only=True
    )

    class Meta:
        model = InsurancePolicyTerm
        fields = [
            "id",
            "sequence",
            "policy_number",
            "premium_amount",
            "premium_input",
            "premium_frequency",
            "premium_frequency_label",
            "sum_insured",
            "sum_insured_input",
            "start_date",
            "expiry_date",
            "renewal_date",
            "renewal_due",
            "renewal_date_basis",
            "renewal_anchor_day",
            "renewed_from",
            "renewed_on",
            "superseded_at",
            "created_at",
        ]
        read_only_fields = fields


class InsuranceClientRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    mobile = serializers.CharField()
    is_active = serializers.BooleanField()


class InsuranceCompanyRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    portal_name = serializers.CharField()
    portal_url = serializers.CharField()
    is_active = serializers.BooleanField()


def type_display(option, details: str) -> str:
    """ "Other: Marine cargo" for a custom type; the option's label otherwise."""
    if option is None:
        return ""
    return f"{option.label}: {details}" if details else option.label


class InsuranceRenewalDeclinedSerializer(serializers.Serializer):
    reason = serializers.CharField()
    declined_at = serializers.DateTimeField()
    declined_by_name = serializers.CharField(allow_null=True)


class InsuranceRenewalDecisionSerializer(serializers.Serializer):
    """Decline (client refused) or reopen a renewal. The reason is mandatory for both."""

    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=1000, allow_blank=True)


class InsurancePolicySerializer(serializers.ModelSerializer):
    client = InsuranceClientRefSerializer(read_only=True)
    company = InsuranceCompanyRefSerializer(read_only=True)
    insurance_type = OptionSerializer(read_only=True)
    responsible_employee = InsuranceEmployeeRefSerializer(read_only=True, allow_null=True)
    # Plain text (not an enum) so the schema adds no enum-name collision with other "status".
    status = serializers.CharField(read_only=True, help_text="ACTIVE, LAPSED or CANCELLED")
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    current_term = InsurancePolicyTermSerializer(read_only=True, allow_null=True)
    # Requirement 3: custom text for "Other"; display = "Other: <text>" or the type's label.
    insurance_type_display = serializers.SerializerMethodField()
    # Renewal OUTCOME (3 Nov 2026), separate from the lifecycle status above.
    renewal_status = serializers.SerializerMethodField(
        help_text=(
            "Current term: its renewal case status (PENDING, CONTACTED, QUOTATION_SENT, "
            "AWAITING_CLIENT, DECLINED, LOST, NOT_APPLICABLE), or without a case PENDING "
            "(due within 30 days), RENEWED (current term from a completed renewal, not yet "
            "due), UPCOMING (within 90 days), NOT_DUE; NOT_APPLICABLE when cancelled"
        )
    )
    renewal_declined = serializers.SerializerMethodField()
    renewal_case_id = serializers.SerializerMethodField(
        help_text="The current term's renewal case, when one has been opened"
    )

    class Meta:
        model = InsurancePolicy
        fields = [
            "id",
            "client",
            "company",
            "insurance_type",
            "insurance_type_details",
            "insurance_type_display",
            "responsible_employee",
            "portal_name",
            "portal_url",
            "status",
            "status_label",
            "current_term",
            "renewal_status",
            "renewal_declined",
            "renewal_case_id",
            "version",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_insurance_type_display(self, obj) -> str:
        return type_display(obj.insurance_type, obj.insurance_type_details)

    def get_renewal_status(self, obj) -> str:
        from ..client_policy_services import renewal_status

        return renewal_status(obj)

    def get_renewal_case_id(self, obj) -> int | None:
        if hasattr(obj, "renewal_case_id"):
            return obj.renewal_case_id
        from ..models import RenewalCase

        return (
            RenewalCase.objects.filter(term_id=obj.current_term_id)
            .values_list("id", flat=True)
            .first()
        )

    @extend_schema_field(InsuranceRenewalDeclinedSerializer(allow_null=True))
    def get_renewal_declined(self, obj):
        from ..client_policy_services import RENEWAL_DECLINED

        if getattr(obj, "renewal_decision", None) != RENEWAL_DECLINED:
            return None
        name = (getattr(obj, "renewal_decision_actor_name", "") or "").strip()
        return {
            "reason": obj.renewal_decision_reason or "",
            "declined_at": obj.renewal_decision_at,
            "declined_by_name": name or getattr(obj, "renewal_decision_actor_email", None),
        }


class InsurancePolicyDetailSerializer(InsurancePolicySerializer):
    terms = InsurancePolicyTermSerializer(many=True, read_only=True)

    class Meta(InsurancePolicySerializer.Meta):
        fields = [*InsurancePolicySerializer.Meta.fields, "terms"]
        read_only_fields = fields


class _TermInput(serializers.Serializer):
    premium_amount = serializers.CharField(max_length=64, help_text="Annual total premium")
    premium_frequency = serializers.ChoiceField(choices=InsurancePolicyTerm.Frequency.choices)
    sum_insured = serializers.CharField(
        max_length=64, allow_blank=True, allow_null=True, required=False, default=None
    )
    start_date = serializers.DateField()
    expiry_date = serializers.DateField()
    renewal_date = serializers.DateField(
        required=False,
        allow_null=True,
        default=None,
        help_text="Separate renewal anchor date (drives the renewal scheduler and Renewal Sheet); "
        "it does not replace the start or expiry date. Blank = not recorded.",
    )


class ProspectConvertPolicySerializer(_TermInput):
    """The ISSUED policy. A proposal or quotation is not a conversion."""

    company = serializers.IntegerField(min_value=1)
    policy_number = serializers.CharField(max_length=100)
    insurance_type_details = serializers.CharField(
        max_length=200, allow_blank=True, required=False, default=""
    )
    policy_issued_on = serializers.DateField()
    portal_name = serializers.CharField(
        max_length=120, allow_blank=True, required=False, default=""
    )
    portal_url = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")
    evidence_ref = serializers.CharField(
        max_length=300, allow_blank=True, required=False, default=""
    )


class ProspectConvertSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    confirm_policy_issued = serializers.BooleanField(
        help_text="Must be true: the purchase is confirmed and the policy has been ISSUED."
    )
    client = ProspectConvertClientSerializer()
    policy = ProspectConvertPolicySerializer()


class PolicyRenewalDateSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    renewal_date = serializers.DateField()
    reason = serializers.CharField(max_length=1000, allow_blank=True, required=False, default="")


class InsurancePolicyCreateSerializer(_TermInput):
    client = serializers.IntegerField(min_value=1)
    company = serializers.IntegerField(min_value=1)
    insurance_type = serializers.IntegerField(min_value=1)
    insurance_type_details = serializers.CharField(
        max_length=200,
        allow_blank=True,
        required=False,
        default="",
        help_text='Required when the type is "Other"; blank otherwise',
    )
    policy_number = serializers.CharField(max_length=100)
    responsible_employee = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    portal_name = serializers.CharField(
        max_length=120, allow_blank=True, required=False, default=""
    )
    portal_url = serializers.CharField(max_length=500, allow_blank=True, required=False, default="")


class InsurancePolicyUpdateSerializer(serializers.Serializer):
    """D-C: only these change after creation."""

    version = serializers.IntegerField(min_value=1)
    responsible_employee = serializers.IntegerField(min_value=1, allow_null=True)
    portal_name = serializers.CharField(max_length=120, allow_blank=True)
    portal_url = serializers.CharField(max_length=500, allow_blank=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _partial(self)


class InsurancePolicyRenewSerializer(_TermInput):
    version = serializers.IntegerField(min_value=1)
    renewed_on = serializers.DateField(
        required=False,
        allow_null=True,
        default=None,
        help_text="Actual renewal completion date (default today, IST; not in the future)",
    )
    policy_number = serializers.CharField(
        max_length=100, allow_blank=True, required=False, help_text="Blank: keep the current number"
    )


class InsuranceRenewalBucketsSerializer(serializers.Serializer):
    overdue = serializers.IntegerField()
    today = serializers.IntegerField()
    days_1_7 = serializers.IntegerField()
    days_8_15 = serializers.IntegerField()
    days_16_30 = serializers.IntegerField()
    days_30_plus = serializers.IntegerField()


class InsuranceRenewalSummarySerializer(serializers.Serializer):
    as_of = serializers.DateField()
    month = serializers.CharField()
    buckets = InsuranceRenewalBucketsSerializer()
    pending_count = serializers.IntegerField(help_text="Active, not declined: the six buckets")
    lapsed_count = serializers.IntegerField()
    declined_count = serializers.IntegerField(help_text="Current term declined; not cancelled")
    renewed_count = serializers.IntegerField()


# --- Business RM onboarding (Requirement 4, 3 Nov 2026) ---------------------------------------

from ..models import InsuranceBusinessReceipt  # noqa: E402


class InsuranceRmBusinessClientSerializer(serializers.Serializer):
    name = serializers.CharField()
    mobile = serializers.CharField(source="mobile_raw")


class InsuranceRmBusinessOnboardedSerializer(serializers.Serializer):
    receipt_id = serializers.IntegerField()
    client_id = serializers.IntegerField()
    client_name = serializers.CharField()


class InsuranceRmBusinessSerializer(serializers.Serializer):
    """A CRM business record from an RM (Insurance KPI bucket), read only."""

    id = serializers.IntegerField()
    transaction_date = serializers.DateField()
    client = InsuranceRmBusinessClientSerializer()
    rm = InsuranceEmployeeRefSerializer()
    product = serializers.CharField(source="product_category.name")
    amount = serializers.DecimalField(max_digits=18, decimal_places=2)
    frequency = serializers.CharField()
    external_ref = serializers.CharField()
    record_status = serializers.CharField(source="status", help_text="SUBMITTED or VERIFIED")
    onboarded = serializers.SerializerMethodField()

    @extend_schema_field(InsuranceRmBusinessOnboardedSerializer(allow_null=True))
    def get_onboarded(self, obj):
        if getattr(obj, "receipt_id", None) is None:
            return None
        return {
            "receipt_id": obj.receipt_id,
            "client_id": obj.receipt_client_id,
            "client_name": obj.receipt_client_name,
        }


class InsuranceReceiptSourceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    external_ref = serializers.CharField()
    product = serializers.CharField(source="product_category.name")
    transaction_date = serializers.DateField()
    status = serializers.CharField(  # 4 Nov 2026: read-only CRM status (VERIFIED / REVERSED)
        help_text="The CRM business record's current status (read only)"
    )
    # 5 Nov 2026: the verified business details, read only from the CRM record. They are not
    # receipt fields and the receipt correction cannot change them.
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    frequency = serializers.CharField(read_only=True)
    frequency_display = serializers.CharField(source="get_frequency_display", read_only=True)
    annualized_amount = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    verified_at = serializers.DateTimeField(read_only=True, allow_null=True)
    verified_by_name = serializers.SerializerMethodField()

    def get_verified_by_name(self, obj) -> str | None:
        return _person(obj.verified_by)


class InsuranceBusinessReceiptSerializer(serializers.ModelSerializer):
    client = InsuranceClientRefSerializer(read_only=True)
    referring_rm = InsuranceEmployeeRefSerializer(read_only=True)
    # The effective CRM record: a replacement receipt has it through its verified link.
    source_transaction = serializers.SerializerMethodField()
    company = InsuranceCompanyRefSerializer(read_only=True, allow_null=True)
    insurance_type = OptionSerializer(read_only=True, allow_null=True)
    insurance_type_display = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()
    identity_verified = serializers.SerializerMethodField(
        help_text="Whether a reviewer verified the CRM identity link; null without a CRM record"
    )

    class Meta:
        model = InsuranceBusinessReceipt
        fields = [
            "id",
            "client",
            "referring_rm",
            "received_on",
            "source_transaction",
            "identity_verified",
            "company",
            "insurance_type",
            "insurance_type_details",
            "insurance_type_display",
            "policy_details",
            "version",
            "created_by_name",
            "created_at",
            "updated_by_name",
            "updated_at",
        ]
        read_only_fields = fields

    @extend_schema_field(InsuranceReceiptSourceSerializer(allow_null=True))
    def get_source_transaction(self, obj):
        source = business_link.source_of(obj)
        return None if source is None else InsuranceReceiptSourceSerializer(source).data

    def get_identity_verified(self, obj) -> bool | None:
        return business_link.identity_verified(obj)

    def get_insurance_type_display(self, obj) -> str:
        return type_display(obj.insurance_type, obj.insurance_type_details)

    def get_created_by_name(self, obj) -> str | None:
        return _person(obj.created_by)

    def get_updated_by_name(self, obj) -> str | None:
        return _person(obj.updated_by)


class InsuranceBusinessOnboardSerializer(serializers.Serializer):
    """Exactly one of client (existing Insurance client) and new_client. With
    source_transaction the RM and date come from the CRM record. Never creates a policy."""

    client = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    new_client = InsuranceClientCreateSerializer(required=False, allow_null=True)
    source_transaction = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    referring_rm = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    received_on = serializers.DateField(allow_null=True, required=False)
    company = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    insurance_type = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    insurance_type_details = serializers.CharField(
        max_length=200, allow_blank=True, required=False, default=""
    )
    policy_details = serializers.CharField(
        max_length=2000, allow_blank=True, required=False, default=""
    )


class InsuranceBusinessCorrectionSerializer(serializers.Serializer):
    """Partial correction; the reason is mandatory and kept in the client's history."""

    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=1000, allow_blank=True)
    referring_rm = serializers.IntegerField(min_value=1)
    received_on = serializers.DateField()
    company = serializers.IntegerField(min_value=1, allow_null=True)
    insurance_type = serializers.IntegerField(min_value=1, allow_null=True)
    insurance_type_details = serializers.CharField(max_length=200, allow_blank=True)
    policy_details = serializers.CharField(max_length=2000, allow_blank=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _partial(self, keep=("version", "reason"))


class InsuranceOnboardResultSerializer(serializers.Serializer):
    receipt = InsuranceBusinessReceiptSerializer()
    client = InsuranceClientSerializer()


# --- Insurance Client call log (4 Nov 2026, approved plan Part E) ------------------------------

from ..client_call_services import can_correct_time, can_edit  # noqa: E402
from ..models import InsuranceClientCall  # noqa: E402


class InsuranceClientCallSerializer(serializers.ModelSerializer):
    call_type_label = serializers.CharField(source="get_call_type_display", read_only=True)
    outcome_label = serializers.CharField(source="get_outcome_display", read_only=True)
    called_by_name = serializers.SerializerMethodField()
    updated_by_name = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_correct_time = serializers.SerializerMethodField()

    class Meta:
        model = InsuranceClientCall
        fields = [
            "id",
            "client",
            "called_at",
            "called_by",
            "called_by_name",
            "call_type",
            "call_type_label",
            "contact_person",
            "duration_minutes",
            "notes",
            "outcome",
            "outcome_label",
            "next_follow_up_on",
            "version",
            "created_at",
            "updated_at",
            "updated_by_name",
            "can_edit",
            "can_correct_time",
        ]
        read_only_fields = fields

    def _user(self):
        request = self.context.get("request")
        return getattr(request, "user", None)

    def get_called_by_name(self, obj) -> str | None:
        return _person(obj.called_by)

    def get_updated_by_name(self, obj) -> str | None:
        return _person(obj.updated_by)

    def get_can_edit(self, obj) -> bool:
        user = self._user()
        return bool(user) and can_edit(user, obj)

    def get_can_correct_time(self, obj) -> bool:
        user = self._user()
        return bool(user) and can_edit(user, obj) and can_correct_time(user)


class InsuranceClientCallCreateSerializer(serializers.Serializer):
    """client comes from the URL; called_by and called_at are set by the server."""

    call_type = serializers.ChoiceField(choices=InsuranceClientCall.CallType.choices)
    contact_person = serializers.CharField(max_length=150)
    duration_minutes = serializers.IntegerField(
        min_value=0, max_value=600, allow_null=True, required=False
    )
    notes = serializers.CharField(max_length=2000)
    outcome = serializers.ChoiceField(choices=InsuranceClientCall.Outcome.choices)
    next_follow_up_on = serializers.DateField(allow_null=True, required=False)


class InsuranceClientCallUpdateSerializer(serializers.Serializer):
    """Partial edit. called_at: Insurance Manager only (checked by the service)."""

    version = serializers.IntegerField(min_value=1)
    called_at = serializers.DateTimeField()
    call_type = serializers.ChoiceField(choices=InsuranceClientCall.CallType.choices)
    contact_person = serializers.CharField(max_length=150)
    duration_minutes = serializers.IntegerField(min_value=0, max_value=600, allow_null=True)
    notes = serializers.CharField(max_length=2000)
    outcome = serializers.ChoiceField(choices=InsuranceClientCall.Outcome.choices)
    next_follow_up_on = serializers.DateField(allow_null=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _partial(self)


# --- Combined Insurance Follow-ups view (4 Nov 2026, correction 2; read only) -------------------


class FollowUpOverviewLinkSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["prospect", "client", "renewal_case", "lead"])
    id = serializers.IntegerField()


class FollowUpOverviewRowSerializer(serializers.Serializer):
    """One row of apps.insurance.followup_overview (built from the original record)."""

    id = serializers.CharField()
    source = serializers.CharField(help_text="PROSPECT, CLIENT_CALL, RENEWAL or CFS_LEAD.")
    source_label = serializers.CharField()
    record_type = serializers.CharField()
    record_label = serializers.CharField()
    record_id = serializers.IntegerField()
    due_on = serializers.DateField()
    due_at = serializers.DateTimeField(allow_null=True)
    state = serializers.ChoiceField(choices=["OPEN", "DONE", "CANCELLED"])
    state_label = serializers.CharField()
    state_detail = serializers.CharField(allow_null=True)
    timing = serializers.CharField(allow_null=True)
    timing_label = serializers.CharField(allow_null=True)
    actionable = serializers.BooleanField()
    name = serializers.CharField()
    reference = serializers.CharField(allow_null=True)
    link = FollowUpOverviewLinkSerializer()
    contact_person = serializers.CharField(allow_null=True)
    context_at = serializers.DateTimeField(allow_null=True)
    outcome_label = serializers.CharField(allow_null=True)
    notes = serializers.CharField(allow_blank=True)
    assigned_to_name = serializers.CharField(allow_null=True)
    policy_number = serializers.CharField(allow_null=True)
    insurer = serializers.CharField(allow_null=True)
    renewal_due_date = serializers.DateField(allow_null=True)
    case_status_label = serializers.CharField(allow_null=True)
    lead_status = serializers.CharField(required=False, allow_null=True)



# --- Recurring premium instalments (30 Dec 2026) -----------------------------------------------


class PremiumInstallmentSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    paid_by_name = serializers.SerializerMethodField()
    is_overdue = serializers.SerializerMethodField()
    days_until_due = serializers.SerializerMethodField()

    class Meta:
        model = PremiumInstallment
        fields = [
            "id",
            "sequence",
            "due_date",
            "amount_due",
            "status",
            "status_label",
            "paid_on",
            "payment_reference",
            "payment_notes",
            "paid_by_name",
            "is_overdue",
            "days_until_due",
            "version",
        ]
        read_only_fields = fields

    def get_paid_by_name(self, obj):
        return _person(obj.paid_by)

    def get_is_overdue(self, obj):
        from django.utils import timezone

        return obj.status == PremiumInstallment.Status.PENDING and obj.due_date < timezone.localdate()

    def get_days_until_due(self, obj):
        from django.utils import timezone

        return (obj.due_date - timezone.localdate()).days


class PremiumInstallmentScheduleSerializer(serializers.Serializer):
    term_id = serializers.IntegerField(allow_null=True)
    premium_frequency = serializers.CharField(allow_null=True)
    annual_premium = serializers.DecimalField(max_digits=14, decimal_places=2, allow_null=True)
    total_installments = serializers.IntegerField()
    pending_count = serializers.IntegerField()
    unverified_count = serializers.IntegerField()
    unverified_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    paid_count = serializers.IntegerField()
    paid_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    due_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    installments = PremiumInstallmentSerializer(many=True)


class PremiumInstallmentPaymentSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    paid_on = serializers.DateField(required=False, allow_null=True, default=None)
    payment_reference = serializers.CharField(max_length=120, allow_blank=True, required=False, default="")
    notes = serializers.CharField(max_length=1000, allow_blank=True, required=False, default="")
