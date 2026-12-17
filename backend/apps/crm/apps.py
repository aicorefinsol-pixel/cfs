from django.apps import AppConfig


class CrmConfig(AppConfig):
    """RM activities, opportunities, IAP register and business transactions (WS4/WS5)."""

    name = "apps.crm"
    label = "crm"

    def ready(self):
        from . import checks  # noqa: F401  (registers crm.E012, P6)
