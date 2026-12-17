"""Insurance work shapes. Everything except the oversight rows is returned only after the
service has proved the reader is an eligible Insurance verifier without Digital Marketing
access."""

from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.timeutils import to_ist

from .. import work
from ..models import InsuranceWorkAttention


def _person(user):
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    return employee.full_name if employee is not None else user.email


def _submitted_at(item):
    """When the RM originally submitted: the intake's time for reviewed intakes."""
    txn = item.business_transaction
    intake = getattr(txn, "intake", None)
    return txn.submitted_at if intake is None else intake.submitted_at


class _ItemBase(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.CharField()
    kind_label = serializers.CharField(source="get_kind_display")
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    product = serializers.CharField(source="business_transaction.product_category.name")
    submitted_at = serializers.SerializerMethodField()
    waiting_days = serializers.SerializerMethodField()
    next_action = serializers.SerializerMethodField()
    version = serializers.IntegerField()

    def get_submitted_at(self, item) -> str:
        return _submitted_at(item).isoformat()

    def get_waiting_days(self, item) -> int:
        until = item.completed_at or timezone.now()
        return max((until - item.created_at).days, 0)

    def get_next_action(self, item) -> str:
        return work.next_action(item)


class WorkRowSerializer(_ItemBase):
    client_code = serializers.CharField(source="cfs_client.client_code")
    client_name = serializers.CharField(source="cfs_client.name")
    rm_name = serializers.CharField(source="rm.full_name")


class OversightRowSerializer(_ItemBase):
    """No client, record or evidence: only what is needed to get the work moving."""

    attention = serializers.CharField()
    assignee_name = serializers.SerializerMethodField()
    # Only for ACCESS_REQUIRED: whether an authorized Insurance Manager can unblock it. It
    # says nothing about any record.
    access_resolution = serializers.SerializerMethodField()

    def get_access_resolution(self, item) -> str | None:
        if item.attention != InsuranceWorkAttention.ACCESS_REQUIRED:
            return None
        if not hasattr(self, "_people"):
            self._people = (
                work.insurance_managers(),
                to_ist(timezone.now()).date(),
                work.eligible_reviewers(),
            )
        return work.access_resolution(item, *self._people)

    def get_assignee_name(self, item) -> str | None:
        return None if item.assignee is None else item.assignee.full_name


class CandidateSerializer(serializers.Serializer):
    """Minimum identity fields of a possible record. A hint, never proof."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    mobile = serializers.CharField()
    email = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()
    matched_on = serializers.ListField(child=serializers.CharField())
    # the identity of this CRM client and record is already decided: no new proof needed
    already_verified = serializers.BooleanField()
    # it was decided, but the record's name or mobile changed since: verify again with proof
    identity_changed = serializers.BooleanField()


def _candidate(record, matched):
    return {
        "id": record.pk,
        "name": record.name,
        "mobile": record.mobile,
        "email": record.email,
        "created_at": record.created_at,
        "matched_on": matched,
        "already_verified": work.ALREADY in matched,
        "identity_changed": work.CHANGED in matched,
    }


def link_rows(links, user) -> list[dict]:
    """CRM links as `user` may see them. A record the user cannot already open is never named;
    a link on such a record appears only to whoever decided it, with only their own words."""
    links = list(links)
    open_records = work.can_access(user, [x.insurance_client_id for x in links])
    rows = []
    for link in links:
        open_record = link.insurance_client_id in open_records
        verified_mine = link.verified_by_id == user.pk
        revoked_mine = link.revoked_by_id == user.pk
        if not (open_record or verified_mine or revoked_mine):
            continue
        rows.append(
            {
                "id": link.pk,
                "work_item_id": link.work_item_id,
                "insurance_client_id": link.insurance_client_id if open_record else None,
                "insurance_client_name": link.insurance_client.name if open_record else None,
                "client_code": link.cfs_client.client_code,
                "business_transaction_id": link.business_transaction_id,
                "method": link.method,
                "method_label": link.get_method_display(),
                "status": link.status,
                "evidence_ref": link.evidence_ref if open_record or verified_mine else "",
                "note": link.note if open_record or verified_mine else "",
                "verified_by": link.verified_by,
                "verified_at": link.verified_at,
                "revoked_by": link.revoked_by,
                "revoked_at": link.revoked_at,
                "revoke_reason": link.revoke_reason if open_record or revoked_mine else "",
                "can_revoke": work.can_revoke(user, link),
            }
        )
    return rows


class CrmLinkSerializer(serializers.Serializer):
    """Serializes the rows of link_rows()."""

    id = serializers.IntegerField()
    work_item = serializers.IntegerField(source="work_item_id")
    insurance_client = serializers.IntegerField(source="insurance_client_id", allow_null=True)
    insurance_client_name = serializers.CharField(allow_null=True)
    client_code = serializers.CharField()
    crm_transaction = serializers.IntegerField(source="business_transaction_id")
    method = serializers.CharField()
    method_label = serializers.CharField()
    can_revoke = serializers.BooleanField()
    status = serializers.CharField()
    evidence_ref = serializers.CharField(allow_blank=True)
    note = serializers.CharField(allow_blank=True)
    verified_by_name = serializers.SerializerMethodField()
    verified_at = serializers.DateTimeField(allow_null=True)
    revoked_by_name = serializers.SerializerMethodField()
    revoked_at = serializers.DateTimeField(allow_null=True)
    revoke_reason = serializers.CharField(allow_blank=True)

    def get_verified_by_name(self, row) -> str | None:
        return _person(row["verified_by"])

    def get_revoked_by_name(self, row) -> str | None:
        return _person(row["revoked_by"])


class CrmContextSerializer(serializers.Serializer):
    client_code = serializers.CharField()
    name = serializers.CharField()
    mobile = serializers.CharField(allow_blank=True)
    email = serializers.CharField(allow_blank=True)
    rm_name = serializers.CharField()
    transaction = serializers.IntegerField()
    transaction_date = serializers.DateField()
    amount = serializers.CharField()
    frequency = serializers.CharField()
    reference = serializers.CharField()
    description = serializers.CharField(allow_blank=True)


class WorkHistorySerializer(serializers.Serializer):
    event_type = serializers.CharField()
    actor_name = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()


class WorkDetailSerializer(_ItemBase):
    """context: mine (the reader is the assigned reviewer), user."""

    crm = serializers.SerializerMethodField()
    can_decide = serializers.SerializerMethodField()
    blocked_reason = serializers.SerializerMethodField()
    legacy_record = serializers.SerializerMethodField()
    candidates = serializers.SerializerMethodField()
    links = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()

    def _blocked(self, item):
        if not hasattr(self, "_problem"):
            self._problem = (
                work.decision_block(self.context["user"], item) if self.context["mine"] else None
            )
        return self._problem

    @extend_schema_field(CrmContextSerializer)
    def get_crm(self, item):
        client, txn = item.cfs_client, item.business_transaction
        return CrmContextSerializer(
            {
                "client_code": client.client_code,
                "name": client.name,
                "mobile": client.mobile_raw,
                "email": client.email or "",
                "rm_name": item.rm.full_name,
                "transaction": txn.pk,
                "transaction_date": txn.transaction_date,
                "amount": str(txn.amount),
                "frequency": txn.frequency,
                "reference": txn.external_ref,
                "description": txn.description,
            }
        ).data

    def get_can_decide(self, item) -> bool:
        return self.context["mine"] and self._blocked(item) is None

    def get_blocked_reason(self, item) -> str | None:
        return self._blocked(item)

    def _needs_legacy_decision(self, item) -> bool:
        return item.source_receipt_id is not None and not item.links.exists()

    @extend_schema_field(CandidateSerializer(allow_null=True))
    def get_legacy_record(self, item):
        if not self.get_can_decide(item) or not self._needs_legacy_decision(item):
            return None
        record = item.source_receipt.client  # can_decide proves the reader may open it
        found = next((m for c, m in work.candidate_hints(item) if c.pk == record.pk), [])
        row = _candidate(record, ["linked earlier without identity verification"])
        row["already_verified"] = work.ALREADY in found
        row["identity_changed"] = work.CHANGED in found
        return CandidateSerializer(row).data

    @extend_schema_field(CandidateSerializer(many=True))
    def get_candidates(self, item):
        # only the assigned, independent reviewer sees possible records
        if not self.get_can_decide(item):
            return []
        hints = work.candidate_hints(item)
        # only records the reviewer could open anyway, or was given for this item
        allowed = work.reviewable(self.context["user"], item, [c.pk for c, _ in hints])
        return CandidateSerializer(
            [_candidate(c, matched) for c, matched in hints if c.pk in allowed], many=True
        ).data

    @extend_schema_field(CrmLinkSerializer(many=True))
    def get_links(self, item):
        rows = item.links.select_related(
            "insurance_client",
            "cfs_client",
            "verified_by__employee",
            "revoked_by__employee",
        ).order_by("id")
        return CrmLinkSerializer(link_rows(rows, self.context["user"]), many=True).data

    @extend_schema_field(WorkHistorySerializer(many=True))
    def get_history(self, item):
        user = self.context["user"]
        private = work.sees_private_notes(user, item)
        return WorkHistorySerializer(
            [
                {
                    "event_type": e.event_type,
                    "actor_name": _person(e.actor),
                    # another person's typed reason may name a record the reader cannot open
                    "reason": (
                        str(e.changes.get("reason", "")) if private or e.actor_id == user.pk else ""
                    ),
                    "created_at": e.created_at,
                }
                for e in item.events.select_related("actor__employee").order_by("id")
            ],
            many=True,
        ).data


class WorkSummarySerializer(serializers.Serializer):
    open = serializers.IntegerField()
    unassigned = serializers.IntegerField()
    legacy_open = serializers.IntegerField()


class SweepResultSerializer(serializers.Serializer):
    created = serializers.IntegerField()
    completed = serializers.IntegerField()
    deferred = serializers.IntegerField(help_text="Open items left for later runs")
    uncreated = serializers.IntegerField(help_text="Items still to be created")
    assigned = serializers.IntegerField()
    reassigned = serializers.IntegerField()
    escalated = serializers.IntegerField()
    cancelled = serializers.IntegerField()
    failed = serializers.IntegerField()


class WorkVersionSerializer(serializers.Serializer):
    version = serializers.IntegerField(min_value=1)


class CreateRecordSerializer(WorkVersionSerializer):
    note = serializers.CharField(max_length=1000, allow_blank=True, required=False, default="")


class ConfirmLegacySerializer(WorkVersionSerializer):
    same_person_confirmed = serializers.BooleanField(required=False, default=False)
    evidence_ref = serializers.CharField(
        max_length=300, allow_blank=True, required=False, default=""
    )
    note = serializers.CharField(max_length=1000, allow_blank=True, required=False, default="")


class VerifyRecordSerializer(ConfirmLegacySerializer):
    insurance_client = serializers.IntegerField(min_value=1)


class ApplyVerifiedSerializer(WorkVersionSerializer):
    insurance_client = serializers.IntegerField(min_value=1)


class HandoverChoiceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()


class BlockingRecordSerializer(serializers.Serializer):
    """A record a blocked item needs compared. `name` is null when the record is outside the
    reading manager's own reach: then only its number and responsible employee are shown."""

    id = serializers.IntegerField()
    name = serializers.CharField(allow_null=True)
    owner_name = serializers.CharField(allow_null=True)
    version = serializers.IntegerField()
    reviewers = HandoverChoiceSerializer(many=True)


class AccessRequestSerializer(serializers.Serializer):
    work_item = serializers.IntegerField()
    waiting_days = serializers.IntegerField()
    records = BlockingRecordSerializer(many=True)


class WorkRowStateSerializer(serializers.Serializer):
    """No client or record: where the item stands after a manager's action."""

    id = serializers.IntegerField()
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    attention = serializers.CharField(allow_blank=True)


class AccessGrantSerializer(serializers.Serializer):
    insurance_client = serializers.IntegerField(min_value=1)
    client_version = serializers.IntegerField(min_value=1)
    reviewer = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=1000, allow_blank=True)


class HandoverSerializer(WorkVersionSerializer):
    responsible_employee = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=1000, allow_blank=True)


class HandoverResultSerializer(serializers.Serializer):
    version = serializers.IntegerField()


class WorkReasonSerializer(WorkVersionSerializer):
    reason = serializers.CharField(max_length=1000, allow_blank=True)


class RevokeSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000, allow_blank=True)
