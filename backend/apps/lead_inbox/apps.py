from django.apps import AppConfig


class LeadInboxConfig(AppConfig):
    """Per-user unread state for leads. Reads apps.leads / apps.sourcing; neither imports it, and
    it never changes a lead, an assignment or a clock."""

    name = "apps.lead_inbox"
    label = "lead_inbox"

    def ready(self):
        from . import signals

        signals.connect()
