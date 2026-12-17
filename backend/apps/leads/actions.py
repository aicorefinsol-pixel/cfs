"""Audit action codes and lead event actions. The original source is never part of any of them."""

AUDIT_LEAD_CREATED = "lead.created"
AUDIT_LEAD_UPDATED = "lead.updated"
AUDIT_LEAD_ASSIGNED = "lead.assigned"
AUDIT_LEAD_REASSIGNED = "lead.reassigned"
AUDIT_LEAD_CALL_LOGGED = "lead.call_logged"
AUDIT_LEAD_CALL_VOIDED = "lead.call_voided"

EV_CREATED = "CREATED"
EV_DUPLICATE_OVERRIDE = "DUPLICATE_OVERRIDE"
EV_DETAILS_EDITED = "DETAILS_EDITED"
EV_ASSIGNED = "ASSIGNED"
EV_REASSIGNED = "REASSIGNED"

AUDIT_LEAD_CLOSURE_REQUESTED = "lead.closure_requested"
AUDIT_LEAD_CLOSURE_APPROVED = "lead.closure_approved"
AUDIT_LEAD_CLOSURE_REJECTED = "lead.closure_rejected"

EV_CLOSURE_REQUESTED = "CLOSURE_REQUESTED"
EV_CLOSURE_APPROVED = "CLOSURE_APPROVED"
EV_CLOSURE_REJECTED = "CLOSURE_REJECTED"

# Stage C: conversion to a client, and the closure request it cancels.
AUDIT_LEAD_CLOSURE_CANCELLED = "lead.closure_cancelled"
AUDIT_LEAD_CONVERTED = "lead.converted"
EV_CLOSURE_CANCELLED = "CLOSURE_CANCELLED"
EV_CONVERTED = "CONVERTED"
EV_CALL_VOIDED = "CALL_VOIDED"
# Bulk import (DME).
AUDIT_LEAD_IMPORT = "lead.import_committed"
