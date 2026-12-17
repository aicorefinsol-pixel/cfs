from django.apps import AppConfig


class IncentivesConfig(AppConfig):
    """RM incentives: plan -> eligibility calculation -> Boss/Admin approval -> separate PAID
    record."""

    name = "apps.incentives"
    label = "incentives"
