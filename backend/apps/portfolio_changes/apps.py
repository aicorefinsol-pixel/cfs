from django.apps import AppConfig


class PortfolioChangesConfig(AppConfig):
    """Portfolio holdings and product changes (Phase 1, Nov 2026): the foundation only - the
    Investment Product Master and its database-written audit events. Verified holdings, product
    switching, Operations instructions and execution are later phases. Both feature flags
    (PORTFOLIO_BASELINE_ENABLED, PORTFOLIO_CHANGES_ENABLED) are OFF by default and fail closed."""

    name = "apps.portfolio_changes"
    label = "portfolio_changes"
