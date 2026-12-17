from django.apps import AppConfig


class HrIapConfig(AppConfig):
    """HR IAP event workflow (Dec 2026): Pre-IAP prospects, HR-owned IAP events, evidence handover
    to
    Digital Marketing, lead rotation and the event-derived H05-H07 figures. Separate from the RM IAP
    workflow (apps.crm) and from the manual HR submissions (apps.hr_performance): no row or key is
    shared with either."""

    name = "apps.hr_iap"
    label = "hr_iap"
