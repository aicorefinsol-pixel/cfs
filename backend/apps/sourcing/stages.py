"""Product-specific working stages of a sourced prospect, and the only moves between them.

System stages (SUBMITTED, ASSIGNED, RM_ASSIGNED, EVIDENCE_SUBMITTED, VERIFIED, NOT_INTERESTED) are
written by their own service (submit, assign, RM selection, evidence, not-interested). They can
never
be chosen through the stage endpoint, so VERIFIED / COMPLETED cannot be set by a dropdown.

A manual move goes FORWARD to a later manual stage (steps may be skipped: real work does), or to /
from FOLLOW_UP. A move backwards is a correction: Admin only, with a reason.
"""

from .models import Product

# (code, label, kind)  kind: "system" | "manual"
_INSURANCE = [
    ("SUBMITTED", "Prospect Submitted", "system"),
    ("ASSIGNED", "Assigned", "system"),
    ("CONTACT_PENDING", "Contact Pending", "manual"),
    ("CONTACTED", "Contacted", "manual"),
    ("INTERESTED", "Interested", "manual"),
    ("FOLLOW_UP", "Follow-up Scheduled", "manual"),
    ("DOCS_PENDING", "Documents Pending", "manual"),
    ("DOCS_RECEIVED", "Documents Received", "manual"),
    ("PROPOSAL_SUBMITTED", "Proposal Submitted", "manual"),
    ("INSURER_PROCESSING", "Insurer Processing", "manual"),
    ("POLICY_ISSUED", "Policy Issued", "manual"),
    ("EVIDENCE_SUBMITTED", "Evidence Submitted", "system"),
    ("VERIFIED", "Verified / Completed", "system"),
]
_LOAN = [
    ("SUBMITTED", "Prospect Submitted", "system"),
    ("ASSIGNED", "Assigned", "system"),
    ("CONTACTED", "Contacted", "manual"),
    ("INTERESTED", "Interested", "manual"),
    ("FOLLOW_UP", "Follow-up", "manual"),
    ("DOCS_PENDING", "Documents Pending", "manual"),
    ("DOCS_RECEIVED", "Documents Received", "manual"),
    ("APPLICATION_SUBMITTED", "Application Submitted", "manual"),
    ("PROCESSING", "Processing", "manual"),
    ("SANCTIONED", "Sanctioned", "manual"),
    ("DISBURSEMENT_PENDING", "Disbursement Pending", "manual"),
    ("DISBURSED", "Disbursed", "manual"),
    ("EVIDENCE_SUBMITTED", "Evidence Submitted", "system"),
    ("VERIFIED", "Verified / Completed", "system"),
]
_SIP = [
    ("SUBMITTED", "Prospect Submitted", "system"),
    ("ASSIGNED", "Assigned to Operations", "system"),
    ("CONTACTED", "Contacted", "manual"),
    ("INTERESTED", "Interested", "manual"),
    ("RM_ASSIGNED", "RM Assigned", "system"),
    ("FOLLOW_UP", "Follow-up", "manual"),
    ("KYC_PENDING", "KYC / Documents Pending", "manual"),
    ("APPLICATION_SUBMITTED", "Application Submitted", "manual"),
    ("MANDATE_PENDING", "Mandate Pending", "manual"),
    ("FIRST_INSTALMENT_PENDING", "First Instalment Pending", "manual"),
    ("FIRST_INSTALMENT_CLEARED", "First Instalment Cleared", "manual"),
    ("EVIDENCE_SUBMITTED", "Evidence Submitted", "system"),
    ("VERIFIED", "Verified / Completed", "system"),
]
_LUMPSUM = [
    ("SUBMITTED", "Prospect Submitted", "system"),
    ("ASSIGNED", "Assigned to Operations", "system"),
    ("CONTACTED", "Contacted", "manual"),
    ("INTERESTED", "Interested", "manual"),
    ("RM_ASSIGNED", "RM Assigned", "system"),
    ("FOLLOW_UP", "Follow-up", "manual"),
    ("DOCS_PENDING", "Documents Pending", "manual"),
    ("INVESTMENT_PROCESSING", "Investment Processing", "manual"),
    ("FUNDS_PENDING", "Funds Pending", "manual"),
    ("FUNDS_CREDITED", "Funds Credited", "manual"),
    ("EVIDENCE_SUBMITTED", "Evidence Submitted", "system"),
    ("VERIFIED", "Verified / Completed", "system"),
]

FLOWS = {
    Product.INSURANCE: _INSURANCE,
    Product.LOAN: _LOAN,
    Product.SIP: _SIP,
    Product.LUMPSUM: _LUMPSUM,
}
LATERAL = "FOLLOW_UP"
NOT_INTERESTED = "NOT_INTERESTED"
NOT_INTERESTED_LABEL = "Not Interested"


def flow(product: str) -> list[tuple[str, str, str]]:
    return FLOWS[Product(product)]


def codes(product: str) -> list[str]:
    return [c for c, _, _ in flow(product)]


WORKFLOW_LABELS = {
    "CONTACTED": "First Contact done",
    "PROPOSED": "Products proposed",
    "IN_PIPELINE": "In pipeline (Operations)",
    "REQUESTED": "Sent to Operations",
    "DOCS_COLLECTED": "Documents collected",
    "ONBOARDED": "Client onboarded",
    "AWAITING_PURCHASE": "Awaiting purchase",
    "PURCHASE_FAILED": "Purchase failed",
    "PROPOSAL_SUBMITTED": "Quotation shared",
    "INTERESTED": "Quotation accepted",
    "INSURER_PROCESSING": "Payment confirmed: policy pending",
    "KYC_DONE": "KYC done: documents skipped",
    "KYC_NOT_DONE": "KYC not done: documents required",
}


def label(product: str, code: str) -> str:
    if code == NOT_INTERESTED:
        return NOT_INTERESTED_LABEL
    if code in WORKFLOW_LABELS:
        return WORKFLOW_LABELS[code]
    return next((lab for c, lab, _ in flow(product) if c == code), code)


def index(product: str, code: str) -> int:
    try:
        return codes(product).index(code)
    except ValueError:
        return -1


def manual_codes(product: str) -> list[str]:
    return [c for c, _, kind in flow(product) if kind == "manual"]


def final_business_stage(product: str) -> str:
    """The last manual stage: the business is done, evidence is the next (system) step."""
    return manual_codes(product)[-1]


def can_move(product: str, current: str, target: str) -> tuple[bool, bool]:
    """(allowed, is_backward). `allowed` covers forward moves and FOLLOW_UP laterals; a backward
    move is reported allowed with is_backward=True so the caller can demand Admin + reason."""
    manual = manual_codes(product)
    if target not in manual:
        return False, False
    if current in ("EVIDENCE_SUBMITTED", "VERIFIED", NOT_INTERESTED):
        return False, False
    if target == current:
        return False, False
    if target == LATERAL or current == LATERAL:
        return True, False
    ci, ti = index(product, current), index(product, target)
    if ci < 0:
        return False, False
    if ti > ci:
        return True, False
    if ti == ci:
        return False, False
    return True, True


def options(product: str, current: str) -> list[dict]:
    """The manual stages a normal employee may move to now (used by the UI dropdown)."""
    out = []
    for code in manual_codes(product):
        if code == LATERAL:
            # Dec 2026: Follow-up is a call/follow-up record, not a stage. can_move() still accepts
            # it
            continue
            # (old records and API callers keep working); it is only no longer offered as a new
            # manual choice.
        ok, backward = can_move(product, current, code)
        if ok and not backward:
            out.append({"code": code, "label": label(product, code)})
    return out
