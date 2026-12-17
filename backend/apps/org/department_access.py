"""Department-wide verifier access (owner rule, 27 Oct 2026; batch N4).

Approved rule: every member of the Operations, Insurance and Loan departments may perform the
actions permitted to their department. Combined with the owner's 27 Oct statements:
- the Operations Team verifies RM business transactions (and confirms instalment / credit
  receipt) and verifies client onboarding / KYC;
- the Insurance Team verifies issued policies and premium (R03, bucket INSURANCE);
- the Loan Team verifies loan disbursement (R04, bucket LOAN).

Implemented narrowly (decision register N4-3): only these verification actions are derived from
the department; tasks, team management and every other module keep their role permissions.
The mapping is configuration (settings), not code:
    DEPARTMENT_TRANSACTION_VERIFIER_BUCKETS = {"OPS": [...], "INS": [...], "LOAN": [...]}
    DEPARTMENT_KYC_VERIFIERS = ["OPS"]
Only an ACTIVE employee record linked to an ACTIVE login counts, and never a business
originator: a login holding any of ORIGINATOR_PERMISSIONS (the Relationship Manager's own-work
permissions) gets no department-derived verifier access even when filed under one of these
departments (separation of duties: no one verifies the kind of business they originate); nor a
login holding any of SEPARATED_PERMISSIONS (KRA reviewers and Digital Marketing, N4-4).
No role permission authorizes verification any more: P1 (accounts 0016) removed MIS's
crm.verify_transaction and clients.update_kyc, and K1 (28 Oct 2026, accounts 0018) removed
Admin's clients.update_kyc; a hand-granted one gives no power either (crm/verifiers.py,
clients/selectors.can_record_kyc). Separation of duties stays in the services: nobody verifies a
transaction they submitted or that is credited to them, or the KYC of their own client.
"""

# Defaults mirror the owner's statements; settings may override them (decision register N4-1).
DEFAULT_TRANSACTION_VERIFIER_BUCKETS = {
    "OPS": ("SIP", "LUMPSUM", "NONE"),
    "INS": ("INSURANCE",),
    "LOAN": ("LOAN",),
}
DEFAULT_KYC_VERIFIERS = ("OPS",)
# Redemption approval / execution verification (2 Nov 2026): the Operations department only.
DEFAULT_REDEMPTION_VERIFIERS = ("OPS",)
# Portfolio redesign (Nov 2026): baseline and product-change verification - the Operations
# department, through the same department-based framework (no new group or role).
DEFAULT_PORTFOLIO_VERIFIERS = ("OPS",)
ALL_BUCKETS = ("SIP", "LUMPSUM", "INSURANCE", "LOAN", "NONE")

# Holders of these record business themselves, so they never verify by department.
ORIGINATOR_PERMISSIONS = (
    "crm.work_own_activities",
    "clients.work_own_clients",
    "leads.work_own_leads",
)
# Independent review (27 Oct 2026; decision register N4-4): the existing role separation
# (accounts.roles.EXCLUSIVE_ROLE_PAIRS - "MIS verifies RM business ... HR reviews: never the same
# person"; MIS + DME forbidden) must not be undone by a department. Holders of these - the KRA
# reviewers / finalizers (HR, Boss, Admin) and Digital Marketing (lead origination and
# assignment) - get no department-derived verifier access, whatever department they are filed in.
SEPARATED_PERMISSIONS = (
    "performance.manage_performance",
    "performance.finalize_performance",
    "performance.reopen_performance",
    "performance.review_hr_performance",
    "leads.create_lead",
    "leads.assign_lead",
)

CAP_VERIFY_TRANSACTIONS = "department.verify_transactions"
CAP_VERIFY_KYC = "department.verify_kyc"


def _active_employee(user):
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return None
    if any(user.has_perm(p) for p in ORIGINATOR_PERMISSIONS + SEPARATED_PERMISSIONS):
        return None
    employee = getattr(user, "employee", None)  # reverse one-to-one: None when not linked
    if employee is None or not employee.is_active or employee.department_id is None:
        return None
    return employee


def department_code(user) -> str | None:
    employee = _active_employee(user)
    return employee.department.code if employee is not None else None


def transaction_buckets(user) -> frozenset[str]:
    """KPI buckets whose transactions the user may verify (empty if none). P2 (27 Oct 2026):
    decided by the persisted verification rules (apps/verification/rules.py) inside the
    protected department scope above; DEPARTMENT mode (the seeded default) is the N4 rule."""
    if _active_employee(user) is None:
        return frozenset()
    from apps.verification import rules
    from apps.verification.models import TRANSACTION_CATEGORIES

    return frozenset(c for c in TRANSACTION_CATEGORIES if rules.can_verify(user, c))


def verifies_kyc(user) -> bool:
    """True when the user may verify onboarding / KYC under the verification rules."""
    if _active_employee(user) is None:
        return False
    from apps.verification import rules

    return rules.can_verify(user, rules.KYC)


def capabilities(user) -> list[str]:
    """Department-derived capabilities, for the screens (the services re-check everything)."""
    found = []
    if transaction_buckets(user):
        found.append(CAP_VERIFY_TRANSACTIONS)
    if verifies_kyc(user):
        found.append(CAP_VERIFY_KYC)
    return found
