"""Errors of the baseline snapshot services. None of them names another client, another user's
private data or a mandate reference that belongs to someone else."""

from rest_framework import status

from apps.core.errors import AppError, ConflictError


class BaselineNotEnabled(AppError):
    """The baseline flag is not exactly True: every baseline operation behaves as if it does not
    exist."""

    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class BaselineNotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"
    message = "You may not do this on a baseline."


class BaselineNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Baseline not found."


class BaselineIndependenceError(AppError):
    """The actor made, submitted or changed the content (or started its import): a different
    eligible person must return, verify, reject or supersede it."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "not_independent"
    message = "You helped prepare this baseline, so you cannot review it."


class BaselineVersionConflict(ConflictError):
    code = "version_conflict"
    message = "The baseline changed since you opened it. Reload and try again."


class BaselineStateError(ConflictError):
    code = "baseline_state"
    message = "The baseline is not in a state that allows this."


class BaselineDigestMismatch(ConflictError):
    code = "digest_mismatch"
    message = "The content changed after you opened it. Reload and review it again."


class BaselineMandateConflict(ConflictError):
    """A mandate reference of the baseline conflicts with an ownership record. It never says
    whose."""

    code = "mandate_reference_conflict"
    message = (
        "A mandate reference on this baseline cannot be submitted because it conflicts with an "
        "existing ownership record. Ask the owner of the process to review it."
    )


class BaselineIntegrityError(ConflictError):
    """The database refused the change (an integrity rule). Nothing was saved."""

    code = "baseline_integrity"
    message = "The database refused this change. Nothing was saved."


class MandateOwnershipChangeBlocked(ConflictError):
    """Correction or reassignment of mandate-reference ownership is not available: the roles that
    would approve it are not yet decided."""

    code = "mandate_ownership_change_blocked"
    message = (
        "Correcting or reassigning a mandate reference's owner is not available yet: the approving "
        "roles are still to be decided."
    )
