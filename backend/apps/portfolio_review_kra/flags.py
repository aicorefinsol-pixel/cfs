"""PORTFOLIO_REVIEW_TRACKER_ENABLED: OFF unless the setting is exactly True (a missing, empty or
mistyped value is OFF), read at call time like the other Portfolio flags. It gates the read API, the
screens and the scheduled job; merging this code activates nothing."""

from django.conf import settings


def tracker_enabled() -> bool:
    return getattr(settings, "PORTFOLIO_REVIEW_TRACKER_ENABLED", False) is True
