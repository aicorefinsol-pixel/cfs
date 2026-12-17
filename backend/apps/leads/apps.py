from django.apps import AppConfig


class LeadsConfig(AppConfig):
    """Lead Management core. Imports nothing from tasks, recurring, sla, overdue or performance,
    and none of them import it (approved plan, principle 1)."""

    name = "apps.leads"
    label = "leads"
