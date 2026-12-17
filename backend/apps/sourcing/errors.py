from rest_framework import status

from apps.core.errors import AppError, ConflictError


class SourcingDenied(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class SourcingNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class SourcingConflict(ConflictError):
    code = "invalid_state"
    message = "This action is not possible in the record's current state."


class SourcingVersionConflict(ConflictError):
    code = "version_conflict"
    message = "This prospect was changed by someone else. Reload and try again."


class DuplicateSourcedProspect(ConflictError):
    code = "duplicate_sourced_prospect"
    message = "An open prospect for this product with the same name and mobile already exists."
