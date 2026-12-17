"""Insurance permission codes. Declared on Prospect.Meta.permissions (default_permissions is
empty). Holding the code is necessary but never sufficient: every endpoint also checks the four
access conditions in apps.insurance.access."""

ACCESS_PROSPECTS = "insurance.access_prospects"
