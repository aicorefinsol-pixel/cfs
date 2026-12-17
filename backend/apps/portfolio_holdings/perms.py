from apps.accounts import roles

# Defined on PilotClient (models.py), granted to the Admin group only (accounts 0022). A Boss also
# holds Admin, so the grant alone would reach it: access.py (and every later service and view)
# refuses a Boss holder explicitly.
APPROVE_PILOT_SCOPE = roles.PERM_APPROVE_PILOT_SCOPE
# Authorizes BOTH acknowledging and manually resolving a baseline escalation (a non-Boss Admin);
# there is no separate acknowledge permission.
RESOLVE_BASELINE_ESCALATIONS = roles.PERM_RESOLVE_BASELINE_ESCALATIONS
