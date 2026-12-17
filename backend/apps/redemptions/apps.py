from django.apps import AppConfig


class RedemptionsConfig(AppConfig):
    """Redemption management (2 Nov 2026): requests, externally executed redemptions and their
    independent verification. Execution happens outside CFS (no NISM / NSE integration); CFS
    records and verifies it. Separate from crm.BusinessTransaction on purpose: a redemption is
    never an inflow, and REVERSED keeps its meaning (correction of a verified inflow)."""

    name = "apps.redemptions"
    label = "redemptions"

    def ready(self):
        # Its privacy lookups plug into the Clients app's rule (see restricted_viewers.py).
        from apps.clients import confidentiality

        from . import restricted_viewers

        confidentiality.register_audit_hook(restricted_viewers.audit_rows)
        confidentiality.register_notice_hook(restricted_viewers.hidden_notice_ids)
