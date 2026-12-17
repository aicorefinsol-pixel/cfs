from rest_framework import status

from apps.core.errors import AppError, ConflictError, FieldValidationError


class VersionConflict(ConflictError):
    code = "version_conflict"
    message = "This lead was changed by someone else. Reload and try again."


class LeadTerminal(ConflictError):
    """CONVERTED and CLOSED leads accept no further action; they are never reopened (C-9)."""

    code = "lead_terminal"
    message = "This lead is converted or closed and can no longer be changed."


class DuplicatePhoneFound(ConflictError):
    code = "duplicate_phone_found"
    message = "A lead with this phone number already exists."


class ClosureAlreadyPending(ConflictError):
    code = "closure_already_pending"
    message = "A Not Interested request is already pending for this lead."


class ClosureNotPending(ConflictError):
    code = "closure_not_pending"
    message = (
        "There is no pending Not Interested request for this lead (it may already be decided)."
    )


class NotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class CallAlreadyVoided(ConflictError):
    code = "call_already_voided"
    message = "This call is already marked as a duplicate."


class CallMonthLocked(ConflictError):
    """Item I: a call of a KRA month that is under review or finalized is never voided (the month's
    figures are frozen or being reviewed); HR returns the month first if a correction is needed."""

    code = "kra_month_locked"
    message = (
        "This call belongs to a KRA month that is under review or finalized, so it can no "
        "longer be corrected."
    )


class LeadNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


__all__ = [
    "CallAlreadyVoided",
    "CallMonthLocked",
    "ClosureAlreadyPending",
    "ClosureNotPending",
    "FieldValidationError",
    "VersionConflict",
    "LeadTerminal",
    "DuplicatePhoneFound",
    "LeadNotFound",
    "NotAllowed",
]
