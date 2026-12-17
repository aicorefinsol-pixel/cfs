from rest_framework import status

from apps.core.errors import AppError


class HrPerfError(AppError):
    code = "hr_performance_error"


class HrPerfNotFound(HrPerfError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class HrPerfNotAllowed(HrPerfError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"
    message = "You do not have access to this."
