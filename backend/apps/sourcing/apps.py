from django.apps import AppConfig


class SourcingConfig(AppConfig):
    """Company-wide common business sourcing (Dec 2026): any employee sources a prospect for
    Insurance, Loan, SIP or Lumpsum; the source employee is permanent and is credited only after a
    verified completion event. Reuses insurance.Prospect, crm.BusinessTransaction and org models."""

    name = "apps.sourcing"
    label = "sourcing"
