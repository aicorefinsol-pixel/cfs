"""Independence of the redemption roles and the single-person exception (owner decision D3,
accepted defaults of 2 Nov 2026).

Roles on one request: INITIATOR (who created it), APPROVER (who approved it), RECORDER (who
recorded an execution), VERIFIER (who verified an execution; a REJECTED decision counts as the
verifier's decision), VOIDER. The same person may hold two of these roles only as a recorded
exception: a reason of at least 10 characters, an evidence reference, and the number of eligible
handlers at that moment, with one event row per kind. Different people: nothing is required and
any text supplied is ignored (never stored).

Kinds: INITIATOR_APPROVER, APPROVER_VERIFIER, RECORDER_VERIFIER, VERIFIER_VOIDER.

Locking: when an exception can apply, the REDEMPTION verification-rule row is locked FIRST (before
the request row), so the count of eligible handlers is exact against every change to who is a
handler (PersonChange locks all rule rows; this takes the REDEMPTION row - no cycle).
"""

from apps.core.errors import FieldValidationError
from apps.verification.models import VerificationRule

from . import access
from .constants import EXCEPTION_REASON_MIN


def lock_rule() -> None:
    """Serialise with every change to who is an eligible handler."""
    VerificationRule.objects.get_or_create(category=access.CATEGORY)
    VerificationRule.objects.select_for_update().get(category=access.CATEGORY)


def _evidence(reason, reference):
    reason = (reason or "").strip()
    reference = (reference or "").strip()
    errors = {}
    if len(reason) < EXCEPTION_REASON_MIN:
        errors["exception_reason"] = [
            f"You are acting in two roles on this request. Give the reason (at least "
            f"{EXCEPTION_REASON_MIN} characters)."
        ]
    if not reference:
        errors["exception_reference"] = [
            "Give the evidence reference for acting in two roles (for example a leave note)."
        ]
    elif len(reference) > 300:
        errors["exception_reference"] = ["At most 300 characters."]
    if errors:
        raise FieldValidationError(fields=errors, code="exception_required")
    return reason[:1000], reference


def applicable(actor, pairs) -> list[str]:
    """The exception kinds that apply: those whose counterpart user is the actor."""
    return [
        kind for kind, counterpart in pairs if counterpart is not None and counterpart == actor.pk
    ]


def exceptions_for(actor, pairs, reason, reference) -> list[dict]:
    """One record per applicable kind (empty when the actor is nobody's counterpart). The caller
    already holds the rule lock whenever this can be non-empty."""
    kinds = applicable(actor, pairs)
    if not kinds:
        return []
    reason, reference = _evidence(reason, reference)
    eligible = len(access.handlers())
    return [
        {"kind": kind, "reason": reason, "reference": reference, "eligible_count": eligible}
        for kind in kinds
    ]


def same_person(kind, actor, counterpart_user_id, reason, reference):
    """The phase-3 single-kind form: a record, or None when the two people differ."""
    found = exceptions_for(actor, [(kind, counterpart_user_id)], reason, reference)
    return found[0] if found else None
