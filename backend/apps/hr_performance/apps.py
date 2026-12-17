from django.apps import AppConfig


class HrPerformanceConfig(AppConfig):
    """HR Performance submissions (Dec 2026): HR submits its own monthly H05-H07 figures (IAPs it
    led) with private evidence, Admin verifies them, and only an APPROVED baseline can ever supply
    an actual to the KRA engine. It is separate from the RM IAP workflow (apps.crm): no table,
    foreign key, permission or screen is shared with it. Scoring stays gated (see metrics.py)."""

    name = "apps.hr_performance"
    label = "hr_performance"
