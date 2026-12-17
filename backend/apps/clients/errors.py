from rest_framework import status

from apps.core.errors import AppError, ConflictError


class ClientNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class ClientNotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class ClientVersionConflict(ConflictError):
    code = "version_conflict"
    message = "This record changed since you opened it. Reload and try again."


class LeadChanged(ConflictError):
    code = "lead_changed"
    message = "This lead changed since you opened it. Reload and try again."


class DuplicateClientMobile(ConflictError):
    """Generic on purpose: never names the other client (Stage B 1.2)."""

    code = "duplicate_client_mobile"
    message = "A client with this mobile number already exists."


class DuplicateClientPan(ConflictError):
    code = "duplicate_client_pan"
    message = "A client with this PAN already exists."


class ClientIntakeRefused(ConflictError):
    """RM Add Client: ONE answer for every existing lead or client and every conflict. It never
    says which record exists, whose it is, or whether anyone asked not to be contacted."""

    code = "client_cannot_be_added"
    message = "This client can't be added here."


class IntakeKeyReused(ConflictError):
    code = "idempotency_key_reused"
    message = "This form was already submitted with different details. Reopen it to start again."


class ClientInactive(ConflictError):
    code = "client_inactive"
    message = "This client is deactivated."


class ReviewStateError(ConflictError):
    code = "review_state"
    message = "This review cannot be changed in its current status."


class PortfolioChangeRequiresReview(ConflictError):
    """Release B (30 Oct 2026): official portfolio values change only through a portfolio review
    proposal and its final Admin approval - never directly."""

    code = "portfolio_change_requires_review"
    message = (
        "Portfolio values are changed through a portfolio review proposal: propose the "
        "change with a reason; it applies after an Admin recommends it and an Admin "
        "approves it."
    )


class PortfolioStale(ConflictError):
    """Release B: the official portfolio changed after the proposal was submitted, so it can no
    longer be applied as reviewed. Return it for a fresh comparison and resubmission."""

    code = "portfolio_stale"
    message = (
        "The client's official portfolio changed after this proposal was submitted. "
        "Return it to the proposer for a fresh comparison and resubmission."
    )


class ReviewMonthFinalized(ConflictError):
    """R13 safeguard (29 Oct 2026): the review is dated in a month whose KRA record is already
    finalized for the Relationship Manager R13 attributes the client to."""

    code = "review_month_finalized"
    message = (
        "The KRA month of this review date is already finalized for the client's Relationship "
        "Manager, so a review dated in it can no longer be approved."
    )
