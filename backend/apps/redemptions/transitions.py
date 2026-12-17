"""Allowed status transitions (the single table; the database triggers repeat it).

Request:  SUBMITTED -> APPROVED | RETURNED | REJECTED | CANCELLED
          RETURNED  -> SUBMITTED (resubmit by the initiator) | CANCELLED
          APPROVED  -> CLOSED | CANCELLED        (approval is final: never returned or rejected)
          REJECTED, CANCELLED, CLOSED are terminal.
Execution: RECORDED -> VERIFIED | REJECTED ;  VERIFIED -> VOIDED ;  REJECTED, VOIDED are terminal.
A VOIDED execution is the correction of a verified one; BusinessTransaction.REVERSED is never used.
"""

REQUEST_TRANSITIONS = {
    "SUBMITTED": ("APPROVED", "RETURNED", "REJECTED", "CANCELLED"),
    "RETURNED": ("SUBMITTED", "CANCELLED"),
    "APPROVED": ("CLOSED", "CANCELLED"),
    "REJECTED": (),
    "CANCELLED": (),
    "CLOSED": (),
}
EXECUTION_TRANSITIONS = {
    "RECORDED": ("VERIFIED", "REJECTED"),
    "VERIFIED": ("VOIDED",),
    "REJECTED": (),
    "VOIDED": (),
}
# Statuses in which an execution reserves part of the approved amount (D6).
RESERVING_EXECUTION_STATUSES = ("RECORDED", "VERIFIED")


def request_can_move(old: str, new: str) -> bool:
    return new in REQUEST_TRANSITIONS.get(old, ())


def execution_can_move(old: str, new: str) -> bool:
    return new in EXECUTION_TRANSITIONS.get(old, ())
