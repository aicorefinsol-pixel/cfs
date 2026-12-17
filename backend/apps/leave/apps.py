from django.apps import AppConfig


class LeaveConfig(AppConfig):
    """Leave Management (Phase 1, Nov 2026): versioned leave policies, the leave year and the
    working-day snapshot foundation. Technically separate from performance (KRA), Package 0,
    Release A/B and Redemption; the legacy performance.ApprovedLeave is untouched."""

    name = "apps.leave"
    label = "leave"
