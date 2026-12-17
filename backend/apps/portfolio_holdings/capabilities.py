"""Who may MAKE and who may VERIFY a baseline (Phase 2A). Decided on the server for every request.

Both capabilities come from the PORTFOLIO verification category (apps.verification.rules), exactly
like KYC: no role permission authorizes them, and nothing is granted here.

- Maker: an ACTIVE login linked to an ACTIVE employee who passes the PORTFOLIO eligibility check
  (a department in DEPARTMENT_PORTFOLIO_VERIFIERS - Operations by default - and never an Admin, a
  Boss, a Relationship Manager / originator, or a KRA / Digital Marketing separated role).
- Verifier: the same eligibility AND the PORTFOLIO rule mode (DEPARTMENT: every eligible employee;
  ASSIGNED: only assigned verifiers). apps.verification.rules.can_verify.

Being able to verify is never enough: the independence rules of the services and of the database
(a creator, a submitter, a content author or the import initiator never reviews the same baseline)
apply on top. Whether the baseline flag is on is decided by the services, not here.

Staffing note: the approved operation mapping needs more than one eligible person in the department
for any baseline to be verifiable by someone other than its authors; that is an organizational
condition, not something this module can create."""

from apps.verification import rules
from apps.verification.models import VerificationCategory


def _employee(user):
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return None
    employee = getattr(user, "employee", None)
    if employee is None or employee.user_id != user.pk:
        return None
    return employee


def can_make_baseline(user) -> bool:
    employee = _employee(user)
    return (
        employee is not None
        and rules.ineligibility(employee, VerificationCategory.PORTFOLIO) is None
    )


def can_verify_baseline(user) -> bool:
    return _employee(user) is not None and rules.can_verify(user, VerificationCategory.PORTFOLIO)


# The approved mapping of operations to capabilities. Every service uses this table; a test pins it.
OPERATION_CAPABILITY = {
    "create_draft": "maker",
    "revise_source_date": "maker",
    "add_line": "maker",
    "add_lot": "maker",
    "add_mandate_line": "maker",
    "add_evidence": "maker",
    "declare_no_holdings": "maker",  # Package 2: the Maker's explicit "the client holds nothing"
    "remove_line": "maker",
    "remove_lot": "maker",
    "remove_mandate_line": "maker",
    "submit": "maker",
    "withdraw": "maker",
    "return_to_draft": "verifier",
    "verify": "verifier",
    "reject": "verifier",
}
CAPABILITY_CHECK = {"maker": can_make_baseline, "verifier": can_verify_baseline}


def may(user, operation: str) -> bool:
    return CAPABILITY_CHECK[OPERATION_CAPABILITY[operation]](user)
