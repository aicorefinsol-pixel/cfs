"""Call history / follow-up serializers shared by the RM and Marketing views. No source."""

from rest_framework import serializers

from ..models import CallOutcome


def serialize_call(call, *, actor_label: str | None = None) -> dict:
    """`actor_label` is set for RM-facing payloads ("You" / "Previous RM"): the real name and the
    user id of another RM are then never returned. None = Marketing/Admin, who see the real name."""
    user = call.logged_by
    correction = getattr(call, "correction", None)
    return {
        "id": call.id,
        "called_at": call.called_at,
        "logged_at": call.logged_at,
        "outcome": call.outcome,
        "outcome_label": CallOutcome(call.outcome).label,
        "notes": call.notes,
        "next_followup_at": call.next_followup_at,
        "logged_by": actor_label or user.get_full_name() or user.email,
        # Item I: a voided duplicate stays visible (evidence), marked and excluded from counts.
        "voided": correction is not None,
        "duplicate_of": correction.duplicate_of_id if correction else None,
        "void_reason": correction.reason if correction else "",
        "voided_at": correction.corrected_at if correction else None,
    }


class CallSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    called_at = serializers.DateTimeField()
    logged_at = serializers.DateTimeField()
    outcome = serializers.ChoiceField(choices=CallOutcome.choices)
    outcome_label = serializers.CharField()
    notes = serializers.CharField()
    next_followup_at = serializers.DateTimeField(allow_null=True)
    logged_by = serializers.CharField()
    voided = serializers.BooleanField()
    duplicate_of = serializers.IntegerField(allow_null=True)
    void_reason = serializers.CharField(allow_blank=True)
    voided_at = serializers.DateTimeField(allow_null=True)


class CallVoidSerializer(serializers.Serializer):
    """Item I: mark one of my calls as a duplicate of an earlier call of mine (reason required)."""

    duplicate_of = serializers.IntegerField()
    reason = serializers.CharField(max_length=1000)


class CallCreateSerializer(serializers.Serializer):
    """Only these keys are read. logged_by / logged_at / lead / assignment are server-controlled:
    anything else in the body is ignored and can never set them."""

    outcome = serializers.ChoiceField(choices=CallOutcome.choices)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=2000)
    called_at = serializers.DateTimeField(required=False)
    next_followup_at = serializers.DateTimeField(required=False, allow_null=True)


class FollowupItemSerializer(serializers.Serializer):
    lead_id = serializers.IntegerField()
    ref = serializers.CharField()
    name = serializers.CharField()
    phone = serializers.CharField()
    city = serializers.CharField()
    call_id = serializers.IntegerField()
    next_followup_at = serializers.DateTimeField()
    last_outcome = serializers.CharField(allow_null=True)
    last_outcome_label = serializers.CharField(allow_null=True)


class FollowupCountsSerializer(serializers.Serializer):
    overdue = serializers.IntegerField()
    today = serializers.IntegerField()
    upcoming = serializers.IntegerField()


class FollowupQueueSerializer(serializers.Serializer):
    as_of = serializers.DateTimeField()
    counts = FollowupCountsSerializer()
    overdue = FollowupItemSerializer(many=True)
    today = FollowupItemSerializer(many=True)
    upcoming = FollowupItemSerializer(many=True)


# ---- Not Interested closure requests (S6) ----
def _person(user):
    return user.get_full_name() or user.email


def serialize_closure_for_rm(req, viewer) -> dict:
    """RM-facing: who asked is only "You" or "Previous RM"; the Marketing decider is not named."""
    return {
        "id": req.id,
        "status": req.status,
        "reason": req.reason,
        "requested_at": req.requested_at,
        "requested_by": "You" if req.requested_by_id == viewer.id else "Previous RM",
        "decision_note": req.decision_note,
        "decided_at": req.decided_at,
        "denied_at": req.denied_at,
        "evidence_kind": req.evidence_kind,
        "evidence_ref": req.evidence_ref,
    }


def serialize_closure_for_marketing(req) -> dict:
    return {
        "id": req.id,
        "status": req.status,
        "reason": req.reason,
        "requested_at": req.requested_at,
        "requested_by": _person(req.requested_by),
        "decided_at": req.decided_at,
        "decided_by": _person(req.decided_by) if req.decided_by_id else None,
        "decision_note": req.decision_note,
        "denied_at": req.denied_at,
        "evidence_kind": req.evidence_kind,
        "evidence_ref": req.evidence_ref,
    }


class ClosureRmSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    status = serializers.CharField()
    reason = serializers.CharField()
    requested_at = serializers.DateTimeField()
    requested_by = serializers.CharField()
    decision_note = serializers.CharField()
    decided_at = serializers.DateTimeField(allow_null=True)
    denied_at = serializers.DateTimeField(allow_null=True)
    evidence_kind = serializers.CharField()
    evidence_ref = serializers.CharField()


class ClosureMarketingSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    status = serializers.CharField()
    reason = serializers.CharField()
    requested_at = serializers.DateTimeField()
    requested_by = serializers.CharField()
    decided_at = serializers.DateTimeField(allow_null=True)
    decided_by = serializers.CharField(allow_null=True)
    decision_note = serializers.CharField()
    denied_at = serializers.DateTimeField(allow_null=True)
    evidence_kind = serializers.CharField()
    evidence_ref = serializers.CharField()


class ClosureRequestInputSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=1000)
    # RM policy v3 s11: the recorded denial (validated in the service).
    evidence_kind = serializers.CharField(required=False, allow_blank=True, default="")
    evidence_ref = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=300
    )
    denied_at = serializers.DateTimeField(required=False, allow_null=True, default=None)


class ClosureDecisionInputSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["APPROVE", "REJECT"])
    version = serializers.IntegerField()
    note = serializers.CharField(required=False, allow_blank=True, max_length=1000)


class ClosureQueueItemSerializer(serializers.Serializer):
    request_id = serializers.IntegerField()
    lead_id = serializers.IntegerField()
    ref = serializers.CharField()
    name = serializers.CharField()
    phone = serializers.CharField()
    assigned_rm_name = serializers.CharField(allow_null=True)
    version = serializers.IntegerField()
    reason = serializers.CharField()
    requested_by = serializers.CharField()
    requested_at = serializers.DateTimeField()
    evidence_kind = serializers.CharField()
    evidence_ref = serializers.CharField()
