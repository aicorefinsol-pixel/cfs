from rest_framework import status

from apps.core.errors import AppError, ConflictError


class InsuranceAccessDenied(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You do not have permission to do this."


class ProspectNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Not found."


class VersionConflict(ConflictError):
    code = "version_conflict"
    message = "This prospect was changed by someone else. Reload and try again."


class DuplicateProspectFound(ConflictError):
    code = "duplicate_prospect_found"
    message = (
        "A prospect with this name and insurance type already exists. Review it, then confirm "
        "to continue."
    )


class SelfInsuranceChangeRefused(AppError):
    """Nobody grants themselves Insurance access (role, department INS, or login link)."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "self_insurance_change_refused"
    message = (
        "You cannot change your own Insurance access. Ask another administrator to make this "
        "change."
    )


class InsuranceGrantAuthorityRequired(AppError):
    """Granting the Insurance role or resetting an Insurance user's password requires
    user-management permission (accounts.manage_users)."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "insurance_grant_authority_required"
    message = (
        "You do not have permission to grant the Insurance role or reset an Insurance user's "
        "password."
    )


# --- Insurance Client Master, insurers and policies (2 Nov 2026) ------------------------------


class InsuranceClientNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Insurance client not found."


class InsuranceCompanyNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Insurer not found."


class InsurancePolicyNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Insurance policy not found."


class InsuranceRecordVersionConflict(ConflictError):
    code = "version_conflict"
    message = "This record was changed by someone else. Reload and try again."


class DuplicateInsuranceClientFound(ConflictError):
    code = "duplicate_client_found"
    message = (
        "An Insurance client with the same name or mobile number already exists. Review the "
        "matches, then confirm to continue."
    )


class InsurerNameInUse(ConflictError):
    code = "insurer_name_in_use"
    message = "An insurer with this name already exists."


class PolicyNumberInUse(ConflictError):
    code = "policy_number_in_use"
    message = "This policy number is already used by another policy."


class InsuranceStateConflict(ConflictError):
    code = "invalid_state"
    message = "This action is not possible in the record's current state."


class InsuranceBusinessReceiptNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Business record not found."


class RenewalCaseNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Renewal case not found."


class RenewalFollowUpNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Follow-up not found."


class InsuranceClientCallNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Call log entry not found."


class InsuranceClientCallEditDenied(AppError):
    """4 Nov 2026 (D5-A): the creator edits their own entries; an Insurance Manager edits any
    entry and alone corrects the call date and time."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "permission_denied"
    message = "You can edit only call log entries you recorded."


class InsuranceFollowUpNotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"
    message = "Follow-up not found."
