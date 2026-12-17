"""Errors of the redemption services. Each carries a stable machine-readable code."""

from rest_framework import status

from apps.core.errors import AppError, ConflictError


class RedemptionNotFound(AppError):
    """Also raised for a request the caller may not see, so its existence is not revealed."""

    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class RedemptionNotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class RedemptionStateError(ConflictError):
    code = "redemption_invalid_state"
    message = "This request cannot be changed in its current status."


class RedemptionVersionConflict(ConflictError):
    code = "version_conflict"
    message = "This request changed since you opened it. Reload and try again."


class CloseBlocked(ConflictError):
    code = "close_blocked_pending_executions"
    message = (
        "An execution is still recorded and waiting for verification. Verify or reject it "
        "before closing the request."
    )


class CancelBlocked(ConflictError):
    code = "cancel_blocked_active_executions"
    message = (
        "A recorded or verified execution exists, so the request cannot be cancelled. "
        "Resolve the recorded execution, then close the request instead."
    )


class ClientInactive(ConflictError):
    code = "client_inactive"
    message = "This client is not active, so a redemption cannot be requested."


class ClientKycNotCompleted(ConflictError):
    code = "kyc_not_verified"  # the same code the transaction KYC gate uses
    message = (
        "This client's KYC is not completed, so a redemption cannot be requested. Ask the "
        "Operations team to complete the KYC first."
    )


class DuplicateReference(ConflictError):
    code = "duplicate_reference"
    message = "This reference is already used by an active execution."


class PortfolioUpdateStateError(ConflictError):
    code = "portfolio_update_invalid_state"
    message = "This portfolio update item cannot be used in its current status."


class AmountExceedsApproved(ConflictError):
    code = "amount_exceeds_approved"
    message = "The executions would exceed the approved amount."
