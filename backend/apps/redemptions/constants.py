"""Fixed facts of the redemption module (owner decisions D1-D18, 2 Nov 2026)."""

from datetime import date

# Supported products: the existing investment categories (crm.ProductCategory codes). A test keeps
# this equal to crm.flows.INVESTMENT_CATEGORIES so the two can never drift apart.
REDEEMABLE_CATEGORIES = ("LUMPSUM_MF", "PMS", "AIF", "BONDS")

REFERENCE_MAX_LENGTH = 60
# The only characters an execution reference may contain (plus single spaces between words).
REFERENCE_ALLOWED = "A-Za-z0-9./_:#-"
# PostgreSQL form of the same rule: one or more allowed characters, words separated by exactly
# one space, no leading / trailing / doubled space. Used by the database CHECK constraint.
REFERENCE_SQL_REGEX = "^[A-Za-z0-9./_:#-]+( [A-Za-z0-9./_:#-]+)*$"

# Single-person exception kinds (owner decision D3 + accepted defaults, 2 Nov 2026).
EXCEPTION_KINDS = (
    "INITIATOR_APPROVER",  # an Operations member initiated and approved the same request
    "APPROVER_VERIFIER",  # the approver also verified an execution of that request
    "RECORDER_VERIFIER",  # the person who recorded an execution also verified it
    "VERIFIER_VOIDER",  # the person who verified an execution also voided it
)
EXCEPTION_REASON_MIN = 10

# Executions dated before this day are refused (decision D10: outflow recording goes live on
# 2026-11-06). The setting OUTFLOW_RECORDING_START (a date or an ISO string) overrides it.
OUTFLOW_RECORDING_START_DEFAULT = date(2026, 11, 6)
VOID_REASON_MIN = 10  # voiding a verified execution is a financial correction
