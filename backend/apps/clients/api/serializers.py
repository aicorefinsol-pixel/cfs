from datetime import date

from rest_framework import serializers

from apps.core.masking import mask_email, mask_mobile, mask_pan

from .. import perms, portfolio, selectors
from ..models import (
    AcquisitionSource,
    ChoiceKind,
    ClientChoice,
    KycStatus,
    MetricState,
    PortfolioMetric,
    ReviewStatus,
)


def _full_pii(user, client) -> bool:
    """Full PAN / mobile only for Admin (manage_all_clients) and the assigned RM (Stage B 1.2);
    everyone else who may read the client (Boss, MIS) sees masked values."""
    return user.has_perm(perms.MANAGE_ALL_CLIENTS) or selectors.is_assigned_rm(user, client)


class ChoiceSerializer(serializers.ModelSerializer):
    class Meta:
        model = ClientChoice
        fields = ["id", "kind", "code", "label", "sort_order", "is_active"]


class ChoiceInputSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=ChoiceKind.choices)
    code = serializers.CharField(max_length=40, required=False, allow_blank=True)
    label = serializers.CharField(max_length=80)
    sort_order = serializers.IntegerField(min_value=0, required=False, default=0)
    is_active = serializers.BooleanField(required=False, default=True)


class ChoiceUpdateSerializer(serializers.Serializer):
    """PATCH: kind and label are required; sort_order / is_active keep their value when absent."""

    kind = serializers.ChoiceField(choices=ChoiceKind.choices)
    label = serializers.CharField(max_length=80)
    sort_order = serializers.IntegerField(min_value=0, required=False)
    is_active = serializers.BooleanField(required=False)


class ClientListSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client_code = serializers.CharField()
    name = serializers.CharField()
    mobile = serializers.SerializerMethodField()
    email = serializers.SerializerMethodField()
    city = serializers.CharField()
    client_type = serializers.SerializerMethodField()
    potential = serializers.SerializerMethodField()
    kyc_status = serializers.ChoiceField(choices=KycStatus.choices)
    assigned_rm = serializers.IntegerField(source="assigned_rm_id")
    assigned_rm_name = serializers.SerializerMethodField()
    is_active = serializers.BooleanField()
    onboarded_at = serializers.DateTimeField()
    version = serializers.IntegerField()

    def _user(self):
        return self.context["request"].user

    def _minimal(self) -> bool:
        """P5 (27 Oct 2026): a department-only reader (Operations, for KYC) - cached per call."""
        if not hasattr(self, "_minimal_reader"):
            self._minimal_reader = selectors.is_department_only_reader(self._user())
        return self._minimal_reader

    def get_mobile(self, obj) -> str:
        return (
            obj.mobile_raw if _full_pii(self._user(), obj) else mask_mobile(obj.mobile_normalized)
        )

    def get_email(self, obj) -> str:
        return mask_email(obj.email) if self._minimal() else obj.email

    def get_client_type(self, obj) -> dict | None:
        return (
            {"code": obj.client_type.code, "label": obj.client_type.label}
            if obj.client_type_id
            else None
        )

    def get_potential(self, obj) -> dict | None:
        return (
            {"code": obj.potential.code, "label": obj.potential.label} if obj.potential_id else None
        )

    def get_assigned_rm_name(self, obj) -> str:
        return obj.assigned_rm.full_name


class ClientDetailSerializer(ClientListSerializer):
    pan = serializers.SerializerMethodField()
    kyc_completed_on = serializers.DateField(allow_null=True)
    remarks = serializers.SerializerMethodField()
    mobile_override = serializers.BooleanField()
    source_lead = serializers.SerializerMethodField()
    allowed_actions = serializers.SerializerMethodField()
    review_due_on = serializers.SerializerMethodField()
    # K2 (28 Oct 2026): why new business cannot be submitted for this client now (None = it can,
    # as far as KYC goes). Display only: crm.services.submit_transaction refuses it anyway.
    submit_blocked_reason = serializers.SerializerMethodField()

    def get_pan(self, obj) -> str | None:
        if not obj.pan:
            return None
        return obj.pan if _full_pii(self._user(), obj) else mask_pan(obj.pan)

    def get_remarks(self, obj) -> str:
        return "" if self._minimal() else obj.remarks  # P5: not needed for KYC

    def get_source_lead(self, obj) -> str | None:
        if self._minimal():
            return None
        return obj.source_lead.ref if obj.source_lead_id else None

    def get_review_due_on(self, obj) -> date | None:
        if self._minimal():
            return None
        last = obj.reviews.filter(status=ReviewStatus.APPROVED).order_by("-review_date").first()
        return portfolio.review_due_date(obj, last.review_date if last else None)

    def get_submit_blocked_reason(self, obj) -> str | None:
        from .. import kyc_gate

        if kyc_gate.blocks(obj, kyc_gate.TRANSACTION_SUBMIT):
            return kyc_gate.message_for(kyc_gate.TRANSACTION_SUBMIT)
        return None

    def get_allowed_actions(self, obj) -> list[str]:
        user = self._user()
        actions = []
        if selectors.can_edit(user, obj):
            # Release B (30 Oct 2026): no direct portfolio update; changes are proposed through a
            # review (never by a Boss holder, who has no part in portfolio reviews).
            actions.append("edit")
            if not portfolio._is_boss(user):
                actions.append("create_review")
        if user.has_perm(perms.MANAGE_ALL_CLIENTS):
            actions.append("edit_mobile_pan")
        if user.has_perm(perms.REASSIGN_CLIENT):
            actions.append("reassign")
        if user.has_perm(perms.DEACTIVATE_CLIENT):
            actions.append("reactivate" if not obj.is_active else "deactivate")
        if selectors.can_record_kyc(user, obj):  # K1: the Operations rule only, never own client
            actions.append("record_kyc")
        return actions


class ClientUpdateSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    reason = serializers.CharField(required=False, allow_blank=True)
    name = serializers.CharField(required=False)
    email = serializers.CharField(required=False, allow_blank=True)
    city = serializers.CharField(required=False, allow_blank=True)
    remarks = serializers.CharField(required=False, allow_blank=True)
    client_type = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    potential = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    mobile = serializers.CharField(required=False)
    pan = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class ClientReasonSerializer(serializers.Serializer):
    reason = serializers.CharField()
    # N3 (27 Oct 2026): the client version the user saw; a stale one is refused (409).
    version = serializers.IntegerField(min_value=1)


class ClientReassignSerializer(ClientReasonSerializer):
    rm = serializers.IntegerField()


class KycSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)  # N3: stale versions are refused (409)
    status = serializers.ChoiceField(choices=KycStatus.choices)
    completed_on = serializers.DateField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True)


class ConvertPrefillSerializer(serializers.Serializer):
    lead = serializers.IntegerField()
    lead_ref = serializers.CharField()
    version = serializers.IntegerField()
    name = serializers.CharField()
    mobile = serializers.CharField()
    email = serializers.CharField()
    city = serializers.CharField()


class ConvertInputSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    name = serializers.CharField(allow_blank=True)
    mobile = serializers.CharField(allow_blank=True)
    email = serializers.CharField(required=False, allow_blank=True)
    pan = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    city = serializers.CharField(required=False, allow_blank=True)
    client_type = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    potential = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    remark = serializers.CharField(required=False, allow_blank=True)


class ClientAddAccessSerializer(serializers.Serializer):
    can_add = serializers.BooleanField()


class ClientIntakeInputSerializer(serializers.Serializer):
    """The API schema of RM Add Client. apps.clients.intake validates the values itself and
    refuses any other field."""

    name = serializers.CharField(max_length=150)
    mobile = serializers.CharField(max_length=32)
    email = serializers.CharField(max_length=254, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    acquisition_source = serializers.ChoiceField(choices=AcquisitionSource.choices)
    referral_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    remarks = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    idempotency_key = serializers.UUIDField()


class ClientIntakeResultSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client_code = serializers.CharField()
    name = serializers.CharField()


class ConvertResultSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client_code = serializers.CharField()
    name = serializers.CharField()
    converted_at = serializers.DateTimeField(source="onboarded_at")
    assigned_rm = serializers.IntegerField(source="assigned_rm_id")
    assigned_rm_name = serializers.SerializerMethodField()

    def get_assigned_rm_name(self, obj) -> str:
        return obj.assigned_rm.full_name


class MobileOverrideInputSerializer(serializers.Serializer):
    mobile = serializers.CharField()
    reason = serializers.CharField()


class MobileOverrideSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    lead = serializers.IntegerField(source="lead_id")
    masked_mobile = serializers.CharField()
    reason = serializers.CharField()
    approved_at = serializers.DateTimeField()
    consumed_at = serializers.DateTimeField(allow_null=True)


class EventSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    action = serializers.CharField()
    actor = serializers.SerializerMethodField()
    reason = serializers.CharField()
    changes = serializers.JSONField()
    created_at = serializers.DateTimeField()

    def get_actor(self, obj) -> str:
        return obj.actor.get_full_name() or obj.actor.email


class PortfolioRowSerializer(serializers.Serializer):
    metric = serializers.ChoiceField(choices=PortfolioMetric.choices)
    label = serializers.CharField()
    state = serializers.ChoiceField(choices=MetricState.choices)
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    as_of_date = serializers.DateField(allow_null=True)
    entered_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    entered_frequency = serializers.CharField()
    recorded = serializers.BooleanField()


class PortfolioInputSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=MetricState.choices)
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True
    )
    # Validated in the service (insurance premium only): MONTHLY, QUARTERLY, HALF_YEARLY, ANNUAL.
    frequency = serializers.CharField(required=False, allow_blank=True)
    as_of_date = serializers.DateField()
    reason = serializers.CharField(allow_blank=True)


class PortfolioChangeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    metric = serializers.CharField()
    old_state = serializers.CharField()
    old_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    old_as_of_date = serializers.DateField(allow_null=True)
    new_state = serializers.CharField()
    new_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    new_as_of_date = serializers.DateField()
    new_source_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    new_source_frequency = serializers.CharField()
    reason = serializers.CharField()
    actor = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def get_actor(self, obj) -> str:
        return obj.actor.get_full_name() or obj.actor.email


class SnapshotValueSerializer(serializers.Serializer):
    metric = serializers.CharField()
    state = serializers.CharField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    as_of_date = serializers.DateField(allow_null=True)
    source_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    source_frequency = serializers.CharField()


def _name(user) -> str:
    return (user.get_full_name() or user.email) if user else ""


class ReviewSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    client = serializers.IntegerField(source="client_id")
    client_code = serializers.CharField(source="client.client_code")
    status = serializers.ChoiceField(choices=ReviewStatus.choices)
    review_date = serializers.DateField()
    notes = serializers.CharField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    decision_remarks = serializers.CharField()
    version = serializers.IntegerField()
    snapshot = SnapshotValueSerializer(many=True)
    # Release B (30 Oct 2026): `can_decide` = the Admin final decision (kept name).
    can_decide = serializers.SerializerMethodField()
    revisions_count = serializers.SerializerMethodField()
    proposer_name = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()

    def get_can_decide(self, obj) -> bool:
        return obj.status == ReviewStatus.RECOMMENDED and portfolio.can_final_decide(
            self.context["request"].user, obj
        )

    def get_revisions_count(self, obj) -> int:
        return obj.revisions.count()

    def get_proposer_name(self, obj) -> str:
        return _name(obj.created_by)

    def get_capabilities(self, obj) -> dict[str, bool]:
        return portfolio.capabilities(self.context["request"].user, obj)


class ProposalLineSerializer(serializers.Serializer):
    metric = serializers.CharField()
    old_state = serializers.CharField()
    old_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    old_as_of_date = serializers.DateField(allow_null=True)
    old_source_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    old_source_frequency = serializers.CharField()
    new_state = serializers.CharField()
    new_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    new_as_of_date = serializers.DateField()
    new_source_amount = serializers.DecimalField(max_digits=18, decimal_places=2, allow_null=True)
    new_source_frequency = serializers.CharField()
    reason = serializers.CharField()
    evidence_reference = serializers.CharField()


class SummarySerializer(serializers.Serializer):
    """19 Dec 2026: the RM's Date - As of / Reason / Attachment of one round."""

    id = serializers.IntegerField()
    as_of_date = serializers.DateField()
    reason = serializers.CharField()
    nothing_changes = serializers.BooleanField()
    attachment_name = serializers.CharField()
    ops_task_id = serializers.IntegerField(allow_null=True)
    ops_task_note = serializers.CharField()
    created_at = serializers.DateTimeField()


class RevisionSerializer(serializers.Serializer):
    summary = serializers.SerializerMethodField()
    id = serializers.IntegerField()
    number = serializers.IntegerField()
    status = serializers.CharField()
    notes = serializers.CharField()
    confirms_no_change = serializers.BooleanField()
    base_portfolio_version = serializers.IntegerField(allow_null=True)
    created_by = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()
    submitted_by = serializers.SerializerMethodField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    version = serializers.IntegerField()
    lines = ProposalLineSerializer(many=True)

    def get_summary(self, obj) -> dict | None:
        row = getattr(obj, "summary", None)
        return SummarySerializer(row).data if row is not None else None

    def get_created_by(self, obj) -> str:
        return _name(obj.created_by)

    def get_submitted_by(self, obj) -> str:
        return _name(obj.submitted_by)


class DecisionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    revision_number = serializers.IntegerField(
        source="revision.number", allow_null=True, default=None
    )
    stage = serializers.CharField()
    action = serializers.CharField()
    comment = serializers.CharField()
    recommendation = serializers.CharField()
    field_comments = serializers.DictField(child=serializers.CharField())
    observed_portfolio_version = serializers.IntegerField()
    actor = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    def get_actor(self, obj) -> str:
        return _name(obj.actor)


class ReviewDetailSerializer(ReviewSerializer):
    """Release B: the complete review package - official values now, every revision with its
    per-metric old / new values and reasons, every decision (Boss-stage rows are history), and staleness."""  # noqa: E501 - docstring is the OpenAPI description

    official = serializers.SerializerMethodField()
    portfolio_version = serializers.SerializerMethodField()
    stale = serializers.SerializerMethodField()
    revisions = serializers.SerializerMethodField()
    decisions = serializers.SerializerMethodField()

    def get_official(self, obj) -> list[dict]:
        return PortfolioRowSerializer(portfolio.portfolio_rows(obj.client), many=True).data

    def get_portfolio_version(self, obj) -> int:
        return portfolio.portfolio_version(obj.client)

    def get_stale(self, obj) -> bool:
        return portfolio.is_stale(obj)

    def get_revisions(self, obj) -> list[dict]:
        qs = obj.revisions.select_related("created_by", "submitted_by").prefetch_related("lines")
        return RevisionSerializer(qs.order_by("number"), many=True).data

    def get_decisions(self, obj) -> list[dict]:
        qs = obj.decisions.select_related("actor", "revision").order_by("created_at", "id")
        return DecisionSerializer(qs, many=True).data


class ProposalLineInputSerializer(serializers.Serializer):
    metric = serializers.ChoiceField(choices=PortfolioMetric.choices)
    state = serializers.ChoiceField(choices=MetricState.choices)
    amount = serializers.DecimalField(
        max_digits=18, decimal_places=2, required=False, allow_null=True
    )
    frequency = serializers.CharField(required=False, allow_blank=True)
    as_of_date = serializers.DateField()
    reason = serializers.CharField(allow_blank=True)
    evidence_reference = serializers.CharField(required=False, allow_blank=True, max_length=500)


class ReviewDraftSerializer(serializers.Serializer):
    version = serializers.IntegerField(help_text="The draft revision's version")
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    confirms_no_change = serializers.BooleanField(required=False, default=False)
    lines = ProposalLineInputSerializer(many=True)


class ReviewVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class ReviewRecommendSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    comment = serializers.CharField(allow_blank=True)
    note = serializers.CharField(required=False, allow_blank=True)


class ReviewReturnSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(allow_blank=True)
    recommendation = serializers.CharField(required=False, allow_blank=True)
    field_comments = serializers.DictField(
        child=serializers.CharField(allow_blank=True), required=False
    )


class ReviewCreateSerializer(serializers.Serializer):
    review_date = serializers.DateField()
    notes = serializers.CharField(required=False, allow_blank=True)


class ReviewSubmitSerializer(serializers.Serializer):
    version = serializers.IntegerField()
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    # Release B: a review that changes nothing must say so explicitly.
    confirms_no_change = serializers.BooleanField(required=False, allow_null=True, default=None)


class ReviewDecisionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)  # N3: stale versions are refused (409)
    decision = serializers.ChoiceField(choices=[("APPROVED", "Approve"), ("REJECTED", "Reject")])
    remarks = serializers.CharField(required=False, allow_blank=True)


class ReviewScheduleQuerySerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=selectors.REVIEW_SCHEDULE_STATES, required=False)
    rm = serializers.IntegerField(
        required=False, min_value=1, help_text="Admin only: show one Relationship Manager's clients"
    )


class ReviewScheduleRowSerializer(serializers.Serializer):
    """One client's portfolio-review position (see selectors.review_schedule)."""

    client = serializers.IntegerField()
    client_code = serializers.CharField()
    client_name = serializers.CharField()
    assigned_rm = serializers.IntegerField(allow_null=True)
    assigned_rm_name = serializers.CharField()
    last_approved_review_date = serializers.DateField(allow_null=True)
    due_on = serializers.DateField()
    days_overdue = serializers.IntegerField()
    state = serializers.ChoiceField(
        choices=["due", "overdue", "in_progress", "submitted", "not_due"]
    )
    open_review = serializers.IntegerField(allow_null=True)
    open_review_status = serializers.CharField(allow_blank=True)
    counts_in_current_r13_month = serializers.BooleanField()
    reviewed_this_month = serializers.BooleanField()
    allowed_action = serializers.ChoiceField(choices=["start", "resume", "view"])


class LimitQuerySerializer(serializers.Serializer):
    limit = serializers.IntegerField(required=False, min_value=1, max_value=200)


class ReviewHistoryRowSerializer(serializers.Serializer):
    """Phase 4 Client Context: one past review without the heavy per-review capability checks
    (the list needs `created_by`, `decided_by` and `revisions_n` from the view's queryset)."""

    id = serializers.IntegerField()
    status = serializers.ChoiceField(choices=ReviewStatus.choices)
    review_date = serializers.DateField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    decision_remarks = serializers.CharField()
    proposer_name = serializers.SerializerMethodField()
    decided_by_name = serializers.SerializerMethodField()
    revisions_count = serializers.IntegerField(source="revisions_n")

    def get_proposer_name(self, obj) -> str:
        return _name(obj.created_by)

    def get_decided_by_name(self, obj) -> str:
        return _name(obj.decided_by)


class ReviewSummarySubmitSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)
    as_of_date = serializers.DateField(required=False, allow_null=True, default=None)
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    nothing_changes = serializers.BooleanField(required=False, default=False)
    attachment = serializers.FileField(required=False, allow_null=True, default=None)
