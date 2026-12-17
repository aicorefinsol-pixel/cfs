from rest_framework import status

from apps.core.errors import AppError


class HiringError(AppError):
    code = "hr_hiring_error"


class HiringNotFound(HiringError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class HiringNotAllowed(HiringError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"
    message = "You do not have access to this."


class HiringConflict(HiringError):
    status_code = status.HTTP_409_CONFLICT
    code = "conflict"
