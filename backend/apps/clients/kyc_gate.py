"""KYC gate (N5, 27 Oct 2026; decision register N5-5).

The owner stated that onboarding / KYC verification comes before RM business or portfolio work.
The gated stages are configuration; K2 (owner approval, 28 Oct 2026, replacing P1's
"submission stays open") sets
    KYC_GATE_STAGES = ["TRANSACTION_SUBMIT", "TRANSACTION_VERIFY"]   # no override
A gated stage refuses (409, code "kyc_not_verified") while the client's KYC is not COMPLETED:
UNKNOWN and PENDING (and any other non-COMPLETED status) are refused.
Conversion, assignment, reassignment and the KYC recording itself are never gated.
"""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from rest_framework import status

from apps.core.errors import AppError

TRANSACTION_SUBMIT = "TRANSACTION_SUBMIT"
TRANSACTION_VERIFY = "TRANSACTION_VERIFY"
PORTFOLIO_REVIEW_SUBMIT = "PORTFOLIO_REVIEW_SUBMIT"
STAGES = (TRANSACTION_SUBMIT, TRANSACTION_VERIFY, PORTFOLIO_REVIEW_SUBMIT)


class KycNotVerified(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "kyc_not_verified"
    message = "This client's KYC is not verified yet, so this step is not allowed."


def gated_stages() -> frozenset[str]:
    stages = frozenset(getattr(settings, "KYC_GATE_STAGES", ()) or ())
    unknown = stages - set(STAGES)
    if unknown:
        raise ImproperlyConfigured(f"KYC_GATE_STAGES has unknown stages: {sorted(unknown)}")
    return stages


def blocks(client, stage: str) -> bool:
    """True when the stage is gated and the client's KYC is not COMPLETED. No override exists."""
    from .models import KycStatus

    return stage in gated_stages() and client.kyc_status != KycStatus.COMPLETED


# K2 (28 Oct 2026): what the user is told, per stage (the code stays "kyc_not_verified").
STAGE_MESSAGES = {
    TRANSACTION_SUBMIT: (
        "This client's KYC is not verified yet, so new business cannot be "
        "submitted. Ask the Operations team to verify the client's KYC; you can "
        "submit business once it is completed."
    ),
}


def message_for(stage: str) -> str:
    return STAGE_MESSAGES.get(stage, KycNotVerified.message)


def require_kyc(client, stage: str) -> None:
    if blocks(client, stage):
        raise KycNotVerified(message_for(stage))
