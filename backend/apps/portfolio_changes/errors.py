from rest_framework import status

from apps.core.errors import AppError, ConflictError


class ProductNotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"
    message = "You may not manage the Product Master."


class ProductNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Product not found."


class ProductVersionConflict(ConflictError):
    code = "version_conflict"
    message = "The product changed since you opened it. Reload and try again."


class DuplicateProductCode(ConflictError):
    code = "duplicate_code"
    message = "A product with this code already exists."


class ProductStateError(ConflictError):
    code = "product_state"
    message = "The product is already in that state."


class ProductIntegrityError(ConflictError):
    """The database refused the change (an integrity rule). Nothing was saved."""

    code = "product_integrity"
    message = "The database refused this change. Nothing was saved."


# --- Package 3: product-change workflow
# ----------------------------------------------------------------


class ChangesNotFound(AppError):
    """The workflow does not exist (flags off) or the record is not visible to the caller."""

    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class ChangesNotAllowed(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"
    message = "You may not do this."


class ChangesStale(ConflictError):
    code = "holdings_stale"
    message = (
        "The client's holdings changed since this review was submitted. "
        "Reject it so the RM can correct it."
    )


class ChangesVersionConflict(ConflictError):
    code = "version_conflict"
    message = "This record changed since you opened it. Reload and try again."


class ChangesStateError(ConflictError):
    code = "changes_state"
    message = "This record is not in a state that allows that."


class ChangesIntegrityError(ConflictError):
    """The database refused the change (an integrity rule). Nothing was saved."""

    code = "changes_integrity"
    message = "The database refused this change. Nothing was saved."
