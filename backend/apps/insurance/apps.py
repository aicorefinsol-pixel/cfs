from django.apps import AppConfig


class InsuranceConfig(AppConfig):
    """Insurance Prospects (Batch 1). Separate from Leads and CRM: it reuses only the login
    (accounts.User) and the employee record (org.Employee) and imports nothing from leads, crm,
    clients, tasks, sla, recurring or performance."""

    name = "apps.insurance"
    label = "insurance"
