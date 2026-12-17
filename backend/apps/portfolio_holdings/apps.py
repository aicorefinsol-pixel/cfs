from django.apps import AppConfig


class PortfolioHoldingsConfig(AppConfig):
    """Client Portfolio Holdings Baseline (Phase 2A, Nov 2026): the SNAPSHOT foundation only - the
    pilot allow-list, import batches, baseline snapshots with their lines, lots, mandate lines and
    append-only evidence, and the database-written snapshot events. Holdings positions, the
    holdings ledger, SIP mandate records, escalations, imports, the read API and every screen are
    later phases (2B-2E). Gated by PORTFOLIO_BASELINE_ENABLED (Phase 1); no new feature flag."""

    name = "apps.portfolio_holdings"
    label = "portfolio_holdings"
