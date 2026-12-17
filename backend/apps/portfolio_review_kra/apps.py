from django.apps import AppConfig


class PortfolioReviewKraConfig(AppConfig):
    """Quarterly Portfolio Review Completion (Package 4, Nov 2026): the frozen quarter-start
    RM-to-client snapshot, the append-only completion result and the automatic RM tracker.

    REPORT ONLY. It is deliberately independent of the monthly KRA engine: nothing here is
    registered in apps.performance.metrics.REGISTRY (no RM_ code), no plan line references it, and
    nothing writes to a performance table. Gated by PORTFOLIO_REVIEW_TRACKER_ENABLED (default
    OFF)."""

    name = "apps.portfolio_review_kra"
    label = "portfolio_review_kra"
