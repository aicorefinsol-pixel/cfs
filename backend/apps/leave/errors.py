from rest_framework import status

from apps.core.errors import AppError, ConflictError, FieldValidationError


class LeavePermissionDenied(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "leave_permission_denied"
    message = "You are not authorised to do this in Leave Management."


class MakerCheckerViolation(AppError):
    """The user who prepared or edited a draft tried to activate it (maker-checker)."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "leave_maker_checker"
    message = (
        "A policy version must be activated by a different authorised user than the one "
        "who prepared or edited it."
    )


class LeaveNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class LeaveStateError(ConflictError):
    code = "leave_state"
    message = "This record is not in a state that allows this change."


class PeriodOverlap(ConflictError):
    code = "leave_period_overlap"
    message = "Another active version already covers part of this period."


class LeaveYearVersionConflict(ConflictError):
    """Two leave-year drafts competed for the same version number and this one lost."""

    code = "leave_year_version_conflict"
    message = (
        "Another leave-year draft was created at the same moment and took this version "
        "number; nothing was saved. Please try again."
    )


class SnapshotIntegrityError(ConflictError):
    """A stored snapshot no longer matches its own digest (altered outside the application)."""

    code = "working_day_snapshot_integrity"
    message = "A stored snapshot does not match its digest; it is not accepted."


class SnapshotExists(ConflictError):
    code = "working_day_snapshot_exists"
    message = (
        "A snapshot already exists for this employee, period and metric; correct it "
        "through the audited correction."
    )


class IncompleteConfiguration(FieldValidationError):
    """Activation refused: required values are not configured (nothing is defaulted)."""

    code = "leave_configuration_incomplete"
    message = "Required values are not configured, so this cannot be activated."


class EntitlementMakerChecker(AppError):
    """The user who prepared or edited an entitlement tried to verify or reject it."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "leave_entitlement_maker_checker"
    message = (
        "An entitlement must be verified or rejected by a different authorised user than the one "
        "who prepared or edited it."
    )


class EntitlementSelfService(AppError):
    """Nobody enters, edits, verifies or rejects their own entitlement."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "leave_entitlement_self"
    message = "You cannot enter, verify or reject your own leave entitlement."


class EntitlementDraftExists(ConflictError):
    code = "leave_entitlement_draft_exists"
    message = (
        "An entitlement for this employee, leave type and leave year is already awaiting "
        "verification; edit or discard it, or have it decided first."
    )


class EntitlementExists(ConflictError):
    code = "leave_entitlement_exists"
    message = (
        "This employee already has a verified entitlement for this leave type and leave year; "
        "use a correction or a revocation to change it."
    )


class EntitlementChanged(ConflictError):
    """What the verifier saw is no longer what is stored (it was edited, or its facts moved)."""

    code = "leave_entitlement_changed"
    message = "This entitlement changed after you opened it; review it again before deciding."


class EntitlementPolicyChanged(ConflictError):
    """The leave policy in force on the effective date is no longer the one the record kept."""

    code = "leave_entitlement_policy_changed"
    message = (
        "The leave policy in force on the effective date is no longer the version this "
        "entitlement was prepared with; discard it and prepare it again."
    )


class LedgerInsufficientBalance(ConflictError):
    """A posting would take the available balance below zero (no borrowing, no automatic LWP)."""

    code = "leave_ledger_insufficient_balance"
    message = "This would take the available leave balance below zero; nothing was changed."


class LedgerLimitExceeded(ConflictError):
    """A release, consumption or reversal beyond what its parent entry allows, or a second
    reversal of one credit."""

    code = "leave_ledger_limit_exceeded"
    message = "This is more than the original entry still allows; nothing was changed."


class LedgerIdempotencyConflict(ConflictError):
    """The same idempotency key was used again for different facts."""

    code = "leave_ledger_idempotency_conflict"
    message = "This idempotency key was already used for a different posting."


class LedgerCorrectionNotIndependent(AppError):
    """A consumption correction must be verified by a different Admin than the one who made it."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "leave_ledger_correction_maker_checker"
    message = (
        "A correction of consumed leave must be verified by a different authorised user than "
        "the one who prepared it."
    )


# --- Phase 4: leave requests ---


class LeaveRequestsDisabled(AppError):
    """The module switch LEAVE_REQUESTS_ENABLED is off (the default): the endpoints do not exist."""

    status_code = status.HTTP_404_NOT_FOUND
    code = "leave_requests_disabled"
    message = "Not found."


class RequestStale(ConflictError):
    code = "leave_request_stale"
    message = "This request changed since you opened it; reload it and try again."


class RequestOverlap(ConflictError):
    code = "leave_request_overlap"
    message = "The employee already has leave on one of these dates or half-day slots."


class RequestDuplicate(ConflictError):
    code = "leave_request_duplicate"
    message = "This request was already submitted with a different content."


class RequestSelfReview(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "leave_request_self_review"
    message = "Nobody may review their own leave request."


class RequestReviewerNotEligible(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "leave_request_reviewer_not_eligible"
    message = "You are not an eligible reviewer for this applicant's leave request."


class RequestBeyondLeavingDate(ConflictError):
    code = "leave_request_after_leaving_date"
    message = (
        "A requested date is after the employee's official last working day, so the whole request "
        "cannot be approved. The employee should withdraw it and submit a valid one."
    )


class RequestNothingToRevoke(ConflictError):
    code = "leave_request_nothing_to_revoke"
    message = "No approved, untaken day can be revoked."


class RequestBalanceChanged(ConflictError):
    """At approval the authoritative ledger balance no longer covers the request."""

    code = "leave_request_insufficient_balance"
    message = (
        "The employee's available leave balance no longer covers this request (another request "
        "may have been approved first). Nothing was reserved and the request stays pending."
    )
