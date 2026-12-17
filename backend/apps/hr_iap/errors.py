from rest_framework import status

from apps.core.errors import AppError


class HrIapError(AppError):
    code = "hr_iap_error"


class HrIapNotFound(HrIapError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class HrIapNotAllowed(HrIapError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"
    message = "You do not have access to this."


class HrIapConflict(HrIapError):
    status_code = status.HTTP_409_CONFLICT
    code = "conflict"


class DmNotConfigured(HrIapConflict):
    """Digital Marketing is not live or has no active coordinator: an Admin configuration error."""

    code = "dm_not_configured"
    message = (
        "Digital Marketing is not ready to receive the pamphlet task. An Admin must make the "
        "Digital Marketing department live and choose an active DM coordinator first."
    )
