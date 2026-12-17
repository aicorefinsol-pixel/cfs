from django.apps import AppConfig


class HrHiringConfig(AppConfig):
    """HR Hiring & Recruitment (H10, Dec 2026): Admin-initiated requirements, the HR stages with
    evidence, one end-to-end 7-working-day SLA clock, SLA holds, overdue reasons and their review,
    and the H10 metric. Lead SLA records are NOT used here: they belong to sourced prospects."""

    name = "apps.hr_hiring"
    label = "hr_hiring"
